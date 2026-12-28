"""Verified work is carried from one agent to the next (#194)."""
import pytest

from runtime.handover import REVIEW1, REVIEW2, READY, REDTEAM, Handover
from tests.test_caliber_agent import remote  # noqa: F401
from tests.test_context_refresh import PASSED, TESTS, Cycle

A, B = "a" * 40, "b" * 40


def journal(*steps):
    """Signed-shaped records from (action, vendor, result or findings) steps."""
    records = []
    for action, vendor, value in steps:
        intent = Handover(records).next_intent(vendor, f"peer-{vendor}")
        end = {**intent, "action": action, "tests_passed": action == "passed"}
        end.update({"result": value} if action == "passed" else {"findings": value})
        if intent["stage"] == REDTEAM and action == "passed":
            end["redteam"] = "held"
        records += [intent, end]
    return Handover(records)


def test_a_pass_counts_only_at_the_commit_it_was_signed_for():
    task = journal(("passed", "anthropic", A), ("rejected", "google", "wrong total"),
                   ("passed", "anthropic", B))
    assert task.stage == REVIEW1 and task.head == B
    told = task.state_brief(True)
    assert f"current commit: {B}" in told and "round 2 of at most" in told
    assert f"round 1, build: passed at {A[:12]}, an earlier commit, so it no longer counts" in told
    assert "round 2, build: passed at the current commit" in told


def test_a_reviewer_is_not_told_who_passed_the_change():
    task = journal(("passed", "anthropic", A), ("passed", "google", A))
    assert task.stage == REDTEAM
    told = task.state_brief(False)
    assert A in told and "passed" not in told
    assert not any(vendor in told for vendor in ("anthropic", "google"))


def test_the_findings_of_every_earlier_round_reach_the_third_round():
    task = journal(("passed", "anthropic", A), ("rejected", "google", "wrong total"),
                   ("passed", "anthropic", B), ("rejected", "openai", "wrong sign"))
    assert task.stage == READY and task.findings == "wrong sign"
    assert "wrong total" in task.earlier_findings and "wrong sign" not in task.earlier_findings
    second = journal(("passed", "anthropic", A), ("rejected", "google", "wrong total"))
    assert second.earlier_findings == ""


def test_nothing_is_said_before_there_is_any_work():
    assert Handover([]).state_brief(True) == "" and Handover([]).earlier_findings == ""


class WorkerDied(BaseException):
    """The process is gone: nothing after this line runs."""


def test_a_worker_that_dies_after_a_correction_is_resumed_without_redoing_it(remote, monkeypatch):  # noqa: F811
    calls = {"reviews": 0, "dead": False}

    def on_call(vendor):
        # The first reviewer rejects (two calls). The next reviewer's process dies.
        if vendor != "anthropic":
            calls["reviews"] += 1
            if calls["reviews"] == 3:
                calls["dead"] = True
                raise WorkerDied
    cycle = Cycle(remote, monkeypatch, on_call)

    def build(value):
        return [{"action": "write", "path": "docs/notes.md", "content": f"X = {value}\n"}, TESTS,
                {"action": "finish", "summary": "Done"}]
    reject = {"action": "verdict", "verdict": "reject", "summary": "X must be 2, not 1"}
    script = {"anthropic": build(1) + build(2), "google": [TESTS, reject, TESTS, PASSED],
              "openai": [TESTS, PASSED, TESTS, PASSED]}
    cycle.script(script)
    with pytest.raises(WorkerDied):
        for _ in range(3):
            cycle.run()
    corrected = Handover(cycle.records())
    assert calls["dead"] and corrected.stage == REVIEW1 and corrected.round == 1
    builds = cycle.vendors().count("anthropic")

    cycle.restart()
    for _ in range(3):
        if cycle.run().get("merged_to_staging"):
            break
    else:
        pytest.fail("the task did not finish after the restart")
    done = Handover(cycle.records())
    assert cycle.vendors().count("anthropic") == builds  # the correction was not paid for again
    assert done.head == corrected.head == done.verified_head
    assert [p["stage"] for p in done.passes if p["head"] == done.head] == [READY, REVIEW1, REDTEAM, REVIEW2]
