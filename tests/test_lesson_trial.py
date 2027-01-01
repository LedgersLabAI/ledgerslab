"""Paired runs with memory and without it (#188). Every model here is a stand-in behind the
real provider, budget and memory code, so nothing is paid for. Held-out tasks are never named."""
import json
import re
from pathlib import Path

import pytest

from runtime import agent_definition, bench, lesson_trial, rsi
from runtime.budget import BudgetRefused
from runtime.memory import MIN_PAIRS, Lesson, Memory
from tests.test_caliber_agent import LOGIN
from tests.test_lesson_versions import Hub, memory
from tests.test_live_pilot import AUTHOR, SECRET
from tests.test_rsi import FakeModels, held_out, ledger, team, this_interpreter  # noqa: F401

NOTE = "LESSONS FROM EARLIER TASKS"


def about(task, text="Check the stated edge cases"):
    """A lesson that shares enough words with this task to be retrieved for it."""
    words = sorted({w for w in re.findall(r"[a-z]{5,}", task.brief.lower())})[:12]
    return Lesson(f"{text}: {' '.join(words)}", "review", "unverified", 0.9, ["a.py"], {"issue": 7}, "Earlier work")


def remember(hub, new, confirm="+1"):
    assert memory(hub).record(new)
    if confirm:
        hub.react(new.ref, confirm)
    return new


class Models(FakeModels):
    """A builder whose work depends on whether its brief carries a lesson."""

    def __init__(self, tasks, right_with=True, right_without=True, **kw):
        super().__init__(tasks, **kw)
        self.right = {True: right_with, False: right_without}

    def __call__(self, method, url, headers, body, timeout):
        text = json.dumps(json.loads(body)["messages"])
        right = self.right[NOTE in text]
        self.builds = None if right else [{"action": "write", "path": "notes.md", "content": "Nothing done\n"},
                                          {"action": "finish", "summary": "Done"}]
        return super().__call__(method, url, headers, body, timeout)


def compare(hub, fake, tasks, runs=1, budget=None, **kw):
    budget = budget or ledger()
    return lesson_trial.compare(memory(hub), agent_definition.current(), team(budget, fake), budget,
                                runs=runs, tasks=tasks, evaluator="openai", **kw)


@pytest.fixture
def task():
    return held_out()[0]


def test_a_useful_lesson_shows_in_the_outcome_and_the_reviewer_never_sees_it(task):
    hub = Hub()
    new = remember(hub, about(task))
    fake = Models([task], right_without=False)
    before = len(hub.comments)
    out = compare(hub, fake, [task])
    assert out["lessons_given"] == [new.ref]
    assert (out["with"]["accepted"], out["without"]["accepted"]) == (1, 0)
    assert out["without"]["missed"] == 1           # the reviewer passed it, the hidden tests did not
    assert (out["effect"]["helped"], out["effect"]["hurt"]) == (1, 0)
    assert out["effect"]["verdict"] == out["lessons"][0]["verdict"] == "insufficient"
    told = [c for c in fake.calls if NOTE in c["text"]]
    assert told and all(c["system"].startswith("You are the builder") for c in told)
    assert len(hub.comments) == before             # nothing is written to memory
    assert task.id not in json.dumps(out) and new.text not in json.dumps(out)


def test_a_harmful_lesson_is_reported_as_worse(task):
    hub = Hub()
    new = remember(hub, about(task, "Leave the code as it is"))
    out = compare(hub, Models([task], right_with=False), [task], runs=MIN_PAIRS)
    assert out["effect"]["verdict"] == "harms" and out["effect"]["hurt"] == MIN_PAIRS
    [judged] = out["lessons"]
    assert (judged["ref"], judged["verdict"], judged["missed_with"]) == (new.ref, "worse", MIN_PAIRS)
    assert new.ref in {x.ref for x in memory(hub).relevant(task.brief)}       # a person withdraws it, not this


def test_a_lesson_that_matches_no_task_costs_nothing(task):
    hub = Hub()
    remember(hub, Lesson("Zebra xylophone quartz", "review", "unverified", 0.9, [], {"issue": 7}, "Marimba"))
    fake, budget = Models([task]), ledger()
    out = compare(hub, fake, [task], budget=budget)
    assert (out["matched_tasks"], out["unmatched_tasks"], out["effect"]["pairs"]) == (0, 1, 0)
    assert not fake.calls and budget.spent() == 0 and out["reserved_usd"] == 0


def test_only_confirmed_current_lessons_of_this_project_take_part(task):
    hub, other = Hub(), Hub("someone/else")
    remember(hub, about(task, "Unconfirmed"), confirm=None)
    vetoed = remember(hub, about(task, "Withdrawn"))
    hub.react(vetoed.ref, "-1")
    old = remember(hub, about(task, "Stale"))
    new = memory(hub).replace(old.ref, about(task, "Current").text)
    hub.react(new.ref, "+1")
    foreign = about(task, "Foreign")
    assert Memory(other, LOGIN, SECRET, trusted={AUTHOR}).record(foreign)
    hub.comments.append({**other.comments[-1], "id": 99})
    hub.reactions[99] = [{"content": "+1", "user": {"id": AUTHOR, "type": "User"}}]
    assert [[x.ref for x in found] for found in lesson_trial.retrieve(memory(hub), [task])] == [[new.ref]]


def test_a_lesson_that_names_a_held_out_task_is_refused_before_any_call(task):
    hub = Hub()
    remember(hub, about(task, f"See {task.id}"))
    fake = Models([task])
    with pytest.raises(rsi.Refused) as caught:
        compare(hub, fake, [task])
    assert caught.value.rule == "RSI-4" and not fake.calls and task.id not in caught.value.reason


def test_several_lessons_are_judged_together_and_one_can_be_picked_out(task):
    hub = Hub()
    one, two = remember(hub, about(task, "First point")), remember(hub, about(task, "Second point"))
    both = compare(hub, Models([task]), [task])
    assert both["lessons_given"] == sorted([one.ref, two.ref]) and both["lessons"] == []
    alone = compare(hub, Models([task]), [task], ref=two.ref)
    assert alone["lessons_given"] == [two.ref] and [x["ref"] for x in alone["lessons"]] == [two.ref]


def test_an_unknown_cost_and_an_unknown_result_stay_unknown(task):
    hub = Hub()
    remember(hub, about(task))
    out = compare(hub, Models([task], usage=False), [task])
    assert out["with"]["usd"] == out["without"]["usd"] == rsi.UNKNOWN and out["with"]["accepted"] == 1
    working = Models([task])

    def reviewer_down(method, url, headers, body, timeout):
        if json.loads(body)["model"].startswith("openai/"):
            return 500, b"{}"
        return working(method, url, headers, body, timeout)
    out = compare(hub, reviewer_down, [task])
    assert out["with"]["accepted"] == out["with"]["missed"] == rsi.UNKNOWN
    assert (out["effect"]["pairs"], out["effect"]["unknown"]) == (0, 1) and out["lessons"][0]["unknown"] == 1


def test_retries_and_the_review_are_counted(task):
    hub = Hub()
    remember(hub, about(task))
    fake = Models([task], reviews=("reject", "pass"))
    out = compare(hub, fake, [task])
    assert (out["without"]["retries"], out["with"]["retries"]) == (1, 0)
    assert out["without"]["usd"] + out["with"]["usd"] == pytest.approx(0.02 * len(fake.calls))


def test_the_whole_comparison_is_reserved_first_and_the_allowance_only_goes_down(task):
    hub = Hub()
    remember(hub, about(task))
    fake = Models([task])
    with pytest.raises(BudgetRefused):
        compare(hub, fake, [task], runs=2, budget=ledger(weekly=3.5))       # it needs $4
    assert not fake.calls
    assert compare(hub, fake, [task], runs=2, budget=ledger(weekly=3.5), allowance=0.75)["reserved_usd"] == 3.0
    for bad in (0, 1.5):
        with pytest.raises(rsi.Refused):
            compare(hub, fake, [task], allowance=bad)
    with pytest.raises(rsi.Refused):
        compare(hub, fake, [task], runs=0)


def test_a_revision_after_a_rejection_still_carries_the_lessons(task):
    hub = Hub()
    remember(hub, about(task))
    fake = Models([task], reviews=("pass", "reject", "pass"))              # the "with" side is sent back
    assert compare(hub, fake, [task])["with"]["retries"] == 1
    revised = [c["text"] for c in fake.calls if "REVISION:" in c["text"] and c["system"].startswith("You are the builder")]
    assert revised and all(NOTE in text for text in revised)


def test_both_sides_of_a_pair_have_the_same_builder_and_only_the_brief_differs(task, monkeypatch):
    hub, real, seen, briefs = Hub(), rsi.run_cell, [], []
    remember(hub, about(task))

    def run_cell(copy, version, baseline, builder, evaluator, **kw):
        seen.append((builder.vendor, evaluator.vendor, kw["run"], kw["allowance"], bool(kw["told"])))
        return real(copy, version, baseline, builder, evaluator, **kw)

    class Watched(rsi.Agent):
        def run(self, mode, brief):
            briefs.append((mode, brief))
            return super().run(mode, brief)

    monkeypatch.setattr(rsi, "run_cell", run_cell)
    monkeypatch.setattr(rsi, "Agent", Watched)
    compare(hub, Models([task]), [task], runs=2)
    assert [s[:4] for s in seen[::2]] == [s[:4] for s in seen[1::2]] and [s[4] for s in seen] == [False, True] * 2
    assert seen[0][0] != seen[2][0]                                        # another builder takes the next run
    built = [b for mode, b in briefs if mode == "build"]
    assert built[0] == task.brief and built[1].startswith(task.brief + "\n\n") and NOTE in built[1]


def test_work_the_reviewer_rejected_is_not_a_missed_defect(task):
    hub = Hub()
    remember(hub, about(task))
    out = compare(hub, Models([task], reviews=("reject",)), [task])
    assert (out["with"]["accepted"], out["with"]["missed"]) == (0, 0)


def held(budget):
    return budget.store.db.execute("SELECT COUNT(*) FROM spend WHERE status='reserved'").fetchone()[0]


def test_what_was_reserved_and_not_used_is_given_back(task):
    hub, budget = Hub(), ledger()
    remember(hub, about(task))
    out = compare(hub, Models([task]), [task], budget=budget)
    assert held(budget) == 0
    assert budget.spent() == pytest.approx(out["with"]["usd"] + out["without"]["usd"])


def test_a_comparison_counts_against_self_improvements_weekly_share(task):
    hub, fake, budget = Hub(), Models([task]), ledger()
    remember(hub, about(task))
    share = agent_definition.policy("evaluation")["weekly_share_usd"]
    budget.open("earlier", share - 1, share, 1.0)                          # it needs $2
    with pytest.raises(BudgetRefused, match="weekly share"):
        compare(hub, fake, [task], budget=budget)
    assert not fake.calls


@pytest.mark.parametrize("stopped_at", [4, 5])          # before a pair, and between its two halves
def test_a_stop_part_of_the_way_keeps_the_pairs_already_paid_for(task, monkeypatch, stopped_at):
    hub, real, calls = Hub(), rsi.run_cell, []
    remember(hub, about(task))

    def run_cell(*args, **kw):
        calls.append(kw["key"])
        if len(calls) > stopped_at:
            raise BudgetRefused("weekly cap reached")
        return real(*args, **kw)

    monkeypatch.setattr(rsi, "run_cell", run_cell)
    out = compare(hub, Models([task], right_without=False), [task], runs=3)
    assert out["stopped_early"] is True and out["effect"]["pairs"] == out["effect"]["helped"] == 2
    assert (out["with"]["accepted"], out["without"]["accepted"]) == (2, 0)
    half = out.get("unfinished_pair_usd", 0)              # paid for, and in neither side's cost
    assert half == (pytest.approx(out["without"]["usd"] / 2) if stopped_at == 5 else 0)
    assert out["effect"]["verdict"] == "insufficient"


def test_a_stop_before_the_first_pair_reports_nothing(task, monkeypatch):
    hub = Hub()
    remember(hub, about(task))

    def refuse(*args, **kw):
        raise BudgetRefused("weekly cap reached")
    monkeypatch.setattr(rsi, "run_cell", refuse)
    with pytest.raises(BudgetRefused):
        compare(hub, Models([task]), [task])


def test_the_reviewer_is_never_the_builders_company(task):
    hub, budget = Hub(), ledger()
    remember(hub, about(task))
    only = [p for p in team(budget, Models([task])) if p.vendor == "openai"]
    with pytest.raises(rsi.Refused) as caught:
        lesson_trial.compare(memory(hub), agent_definition.current(), only, budget, runs=1, tasks=[task])
    assert caught.value.rule == "QH-2" and budget.spent() == 0


def cells(*pairs):
    return [tuple(rsi.Cell("t", 0, "google", "openai", success=s) for s in pair) for pair in pairs]


@pytest.mark.parametrize("pairs, verdict", [
    ([(False, True)] * 4 + [(True, True)] * 6, "no effect shown"),            # 1 in 16 by luck
    ([(False, True)] * 5 + [(True, True)] * 5, "helps"),                      # 1 in 32
    ([(False, True)] * 5 + [(True, False)] + [(True, True)] * 4, "no effect shown"),
    ([(True, False)] * 5 + [(True, True)] * 5, "harms"),
    ([(True, True)] * 10, "no effect shown"),
    ([(False, True)] * 9 + [(None, True)], "insufficient")])
def test_a_few_lucky_runs_do_not_show_that_memory_helps(pairs, verdict):
    assert lesson_trial.effect(cells(*pairs))["verdict"] == verdict


def test_no_command_or_workflow_can_start_a_comparison_yet():
    root = Path(bench.__file__).parents[1]
    files = [root / "runtime" / "__main__.py", *(root / ".github" / "workflows").glob("*.yml")]
    assert not [f.name for f in files if "lesson_trial" in f.read_text()]
