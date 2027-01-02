"""A QA pass steps aside only when a newer pass that covers the same work already waits."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from runtime import qa_turn


def api(runs, jobs=None, asked=None):
    def get(path):
        if asked is not None:
            asked.append(path)
        if "/workflows/" in path:
            return {"workflow_runs": [{"id": n * 10, "run_number": n, "event": e} for n, e in runs]}
        return {"jobs": (jobs or {}).get(int(path.split("/runs/")[1].split("/")[0]) // 10,
                                         [{"name": "qa", "status": "pending"}])}
    return get


def aside(tmp_path, get, event="workflow_run", number="5", **env):
    out = tmp_path / "out"
    assert qa_turn.main({"GITHUB_EVENT_NAME": event, "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_NUMBER": number,
                         "GITHUB_TOKEN": "t", "GITHUB_OUTPUT": str(out), **env}, get) == 0
    return out.read_text() == "aside=yes\n"


def test_an_older_pass_steps_aside_and_the_newest_works(tmp_path):
    line = [(7, "workflow_run"), (6, "workflow_run"), (4, "workflow_run")]
    assert aside(tmp_path, api(line))
    (tmp_path / "out").unlink()
    assert not aside(tmp_path, api(line), number="7")


@pytest.mark.parametrize("runs,jobs", [
    ([], None),
    ([(4, "workflow_run")], None),                                            # older
    ([(6, "workflow_dispatch")], None),                                       # may be for one pull request
    ([(6, "push")], None),
    ([(6, "schedule")], None),                                                # keeps time for other repositories
    ([(6, "workflow_run")], {6: [{"name": "qa", "status": "completed"}]}),    # its QA was skipped
    ([(6, "workflow_run")], {6: [{"name": "work", "status": "pending"}]}),    # it waits for something else
])
def test_a_pass_runs_when_no_newer_one_does_its_work(tmp_path, runs, jobs):
    assert not aside(tmp_path, api(runs, jobs))


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_a_scheduled_or_manual_pass_never_steps_aside(tmp_path, event):
    asked = []
    assert not aside(tmp_path, api([(6, "workflow_run")], asked=asked), event=event) and not asked


def test_all_the_questions_share_one_time_limit():
    now, given = [100.0], []

    def slow(path, left):
        given.append(left)
        now[0] += 20
        return {}
    ask = qa_turn.in_time(slow, lambda: now[0])
    ask("/a")
    ask("/b")
    with pytest.raises(TimeoutError):
        ask("/c")
    assert given == [30, 10]


def test_a_failed_or_odd_answer_means_the_pass_runs(tmp_path, capsys):
    def broken(path):
        raise OSError("secret-looking detail")
    assert not aside(tmp_path, broken)
    assert "OSError" in (said := capsys.readouterr().out) and "secret-looking" not in said
    (tmp_path / "out").unlink()
    assert not aside(tmp_path, lambda path: {})


def test_the_workflow_asks_before_it_prepares_or_spends():
    text = (Path(__file__).parents[1] / ".github/workflows/ledgerslab.yml").read_text()
    job = re.split(r"\n  [a-z-]+:\n", text.split("\n  qa:\n", 1)[1])[0]
    head, *steps = re.split(r"\n(?=      - )", job)
    turn = next(i for i, s in enumerate(steps) if "python -m runtime.qa_turn" in s)
    assert "id: turn" in steps[turn] and "secrets." not in steps[turn]
    assert len(steps) > turn + 2
    for step in steps[turn + 1:]:
        assert "\n        if: steps.turn.outputs.aside != 'yes'\n" in step
    rights = head.split("    permissions:\n", 1)[1].split("    concurrency:", 1)[0]
    assert re.findall(r"^      ([a-z-]+): (\w+)", rights, re.MULTILINE) == [
        ("contents", "read"), ("issues", "read"), ("pull-requests", "read"), ("actions", "read")]
