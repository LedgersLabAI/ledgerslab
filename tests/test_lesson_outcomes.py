"""What a lesson did, from signed records and paired runs, never from a model's word (#197, #198)."""
import json

import pytest

from runtime.handover import READY, REVIEW1, REVIEW2, Handover
from runtime.memory import MAX_GIVEN, MIN_PAIRS, Lesson, Memory, lesson_outcomes, regressions
from tests.test_caliber_agent import LOGIN, remote  # noqa: F401
from tests.test_context_refresh import PASSED, TESTS, Cycle
from tests.test_lesson_versions import given, hub, memory, workflow  # noqa: F401
from tests.test_live_pilot import AUTHOR, SECRET
from tests.test_verified_handoff import journal

A, B = "a" * 40, "b" * 40
ONE, TWO, THREE = ("L-" + c * 12 for c in "123")


def records(*steps, **told):
    """A signed-shaped journal whose builds were told ``told``."""
    seen = []
    for action, vendor, value in steps:
        intent = Handover(seen).next_intent(vendor, f"peer-{vendor}")
        end = {**intent, "action": action, "tests_passed": action == "passed"}
        end.update({"result": value} if action == "passed" else {"findings": value})
        if action == "passed" and intent["stage"] == "redteam":
            end["redteam"] = "held"
        if action == "passed" and intent["stage"] == READY:
            end.update(told)
        seen += [intent, end]
    return seen


VERIFIED = (("passed", "anthropic", A), ("passed", "google", A), ("passed", "openai", A), ("passed", "openai", A))
TOLD = {"lesson_state": "supplied", "lesson_refs": [ONE, TWO], "lessons_matched": [ONE, THREE, TWO],
        "lessons_touched": [ONE], "lessons_withdrawn": []}


def test_only_verified_work_on_a_file_the_lesson_names_is_evidence():
    assert lesson_outcomes(records(*VERIFIED, **TOLD)) == {
        "retrieval": "supplied", "withdrawals_unread": False,
        "lessons": {ONE: "evidenced", TWO: "not evidenced", THREE: "not supplied"}}
    assert lesson_outcomes(records(*VERIFIED[:2], **TOLD))["lessons"][ONE] == "supplied"


def test_a_builders_claim_is_not_evidence():
    claimed = {**TOLD, "lessons_touched": [], "notes": [f"I applied {ONE} and {TWO}, as told."]}
    assert set(lesson_outcomes(records(*VERIFIED, **claimed))["lessons"].values()) == {"not evidenced", "not supplied"}


def test_a_lesson_withdrawn_during_the_build_is_never_evidence():
    told = {**TOLD, "lessons_withdrawn": [ONE]}
    assert lesson_outcomes(records(*VERIFIED, **told))["lessons"][ONE] == "withdrawn"
    assert lesson_outcomes(records(*VERIFIED, **{**TOLD, "lessons_withdrawn": None}))["withdrawals_unread"]


@pytest.mark.parametrize("told,state", [({"lesson_state": "unavailable"}, "unavailable"),
                                        ({"lesson_state": "empty", "lesson_refs": []}, "empty"), ({}, None)])
def test_unavailable_empty_and_unstated_are_told_apart(told, state):
    out = lesson_outcomes(records(*VERIFIED, **told))
    assert out["retrieval"] == state and out["lessons"] == {}


def test_a_correction_keeps_the_evidence_of_the_round_before():
    steps = (VERIFIED[0], ("rejected", "google", "wrong"), ("passed", "anthropic", B))
    done = records(*steps, **TOLD)
    done[-1]["lessons_touched"] = []
    assert lesson_outcomes(done)["lessons"][ONE] == "supplied"
    assert journal(*steps).stage == REVIEW1


def test_a_real_task_signs_which_lessons_were_given_and_used(remote, monkeypatch):  # noqa: F811
    cycle = Cycle(remote, monkeypatch)
    title = cycle.api.issues[7]["title"]
    team = Memory(cycle.gh, LOGIN, SECRET, trusted={AUTHOR})
    refs = []
    for n in range(MAX_GIVEN + 1):
        item = Lesson(f"Point {n} about {title}", "review", "unverified", 0.9 - n / 10,
                      ["docs/notes.md"] if n == 0 else ["other.py"], {"issue": 3, "head": str(n)}, title)
        assert team.record(item)
        refs.append(item.ref)
    user = {"id": AUTHOR, "type": "User"}
    cycle.api.reactions = {c["id"]: [{"content": "+1", "user": user}]
                           for c in cycle.api.comments[team.issue()]}
    cycle.script({"anthropic": [{"action": "write", "path": "docs/notes.md", "content": "X = 1\n"}, TESTS,
                                {"action": "finish", "summary": "Done"}],
                  "google": [TESTS, PASSED] * 2, "openai": [TESTS, PASSED] * 2})
    for _ in range(3):
        if cycle.run().get("merged_to_staging"):
            break
    signed = cycle.records()
    assert Handover(signed).verified_head and signed[-1]["stage"] == REVIEW2
    out = lesson_outcomes(signed)
    assert out["retrieval"] == "supplied" and set(out["lessons"]) == set(refs)
    assert out["lessons"][refs[0]] == "evidenced"
    assert sorted(out["lessons"].values()) == ["evidenced"] + ["not evidenced"] * (MAX_GIVEN - 1) + ["not supplied"]


# ----------------------------------------------------------------- paired runs ---

def pairs(ref, n=MIN_PAIRS, with_=(True, 0), without=(True, 0), start=0):
    def side(value):
        return {"accepted": value[0], "missed": value[1]}
    return [{"ref": ref, "task": f"secret-task-{i}", "seed": 1, "with": side(with_), "without": side(without)}
            for i in range(start, start + n)]


def test_a_lesson_is_judged_only_on_enough_known_pairs():
    [few] = regressions(pairs(ONE, MIN_PAIRS - 1, with_=(False, 3)))
    assert few["verdict"] == "insufficient"
    unknown = pairs(ONE, MIN_PAIRS - 1, with_=(False, 0)) + pairs(ONE, 3, with_=(None, 0), start=50)
    [found] = regressions(unknown)
    assert found["verdict"] == "insufficient" and found["unknown"] == 3 and found["pairs"] == MIN_PAIRS - 1


@pytest.mark.parametrize("bad", [(False, 0), (True, 1)])
def test_fewer_accepted_or_more_missed_is_worse(bad):
    rows = pairs(ONE, MIN_PAIRS - 1) + pairs(ONE, 1, with_=bad, start=90) + pairs(TWO)
    assert [(x["ref"], x["verdict"]) for x in regressions(rows)] == [(ONE, "worse"), (TWO, "no harm shown")]
    assert "secret-task" not in json.dumps(regressions(rows))


@pytest.mark.parametrize("rows", [pairs(ONE, 1) * 2, [{"ref": "#7", "task": "t"}], [{"ref": ONE}]])
def test_a_repeated_or_nameless_pair_is_refused(rows):
    with pytest.raises(ValueError):
        regressions(rows)


def test_harm_is_told_to_a_person_and_changes_nothing_by_itself(hub):  # noqa: F811
    new = memory(hub).replace(hub.first.ref, "Round invoice totals half to even")
    hub.react(new.ref, "+1")
    [worse] = regressions(pairs(new.ref, with_=(False, 0)))
    assert memory(hub).flag(worse) is True and memory(hub).flag(worse) is False        # told once
    told = hub.comments[-1]["body"]
    assert new.ref in told and f"The earlier version, `{hub.first.ref}`" in told and "secret-task" not in told
    assert given(hub) == ["Round invoice totals half to even"]                         # still in use
    hub.react(new.ref, "-1")                                                           # the person decides
    assert given(hub) == ["Round invoice totals half up"]
    hub.reactions[2].pop()                                                             # and may undo it
    assert given(hub) == ["Round invoice totals half to even"]


def test_nothing_is_flagged_without_harm_or_without_the_lesson(hub):  # noqa: F811
    before = len(hub.comments)
    for rows in (pairs(hub.first.ref), pairs(hub.first.ref, 2, with_=(False, 0)), pairs(ONE, with_=(False, 0))):
        assert memory(hub).flag(regressions(rows)[0]) is False
    assert len(hub.comments) == before


def test_harm_by_a_lesson_nobody_confirmed_is_not_flagged(hub):  # noqa: F811
    new = memory(hub).replace(hub.first.ref, "Round invoice totals half to even")      # a candidate only
    before = len(hub.comments)
    [worse] = regressions(pairs(new.ref, with_=(False, 0)))
    assert worse["verdict"] == "worse" and memory(hub).flag(worse) is False and len(hub.comments) == before


def test_the_command_judges_and_flags(hub, workflow, tmp_path, capsys):  # noqa: F811
    from runtime.__main__ import main
    results = tmp_path / "pairs.json"
    results.write_text(json.dumps(pairs(hub.first.ref, with_=(False, 0))))
    assert main(["lessons", "judge", "--results", str(results)]) == 0
    assert "flagged" not in json.loads(capsys.readouterr().out)["lessons"][0] and len(hub.comments) == 1
    assert main(["lessons", "judge", "--results", str(results), "--flag"]) == 0
    assert json.loads(capsys.readouterr().out)["lessons"][0]["flagged"] is True and len(hub.comments) == 2
    assert main(["lessons", "judge", "--results", str(tmp_path / "none.json")]) == 2
