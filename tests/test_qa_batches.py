"""A long checklist is fixed a few items at a time, and what passed its tests is kept (#422)."""
import subprocess
from types import SimpleNamespace

import pytest

from runtime import qa
from runtime.agent import UNREADABLE_FAILURE
from runtime.providers import ProviderError
from runtime.workspace import Workspace
from tests.test_qa import BUG, GH, LOGIN, SECRET, Model, answer, ctx, pr


def items(n, severity="major"):
    return [{**BUG, "severity": severity, "file": f"runtime/f{i}.py"} for i in range(1, n + 1)]


def checkout(tmp_path):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    (tmp_path / "base.py").write_text("x = 1\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    return git


class Job:
    """One reviewed pull request with ``findings``, a real checkout, and a fixer following ``script``:
    for each batch, True (fixed), None (nothing changed), False (gave up, leaving half-done work), or an exception."""

    def __init__(self, tmp_path, findings, script, cost=0.1, summary=""):
        checkout(tmp_path)
        self.gh, self.script, self.briefs, self.pushed = GH([pr()]), list(script), [], None
        job = self

        class WS(Workspace):
            def head(self):
                return job.gh.prs[7]["head"]["sha"]

            def commit_and_push(self, branch, message, **_):
                job.pushed = (sorted(self.changed_files()), message)
                return "c" * 40

            def remove(self):
                pass

        class Agent:
            def __init__(self, provider, ws):
                self.provider, self.ws = provider, ws

            def run(self, mode, brief):
                job.briefs.append(brief)
                self.provider.chat("s", [{"role": "user", "content": "x"}], 10, "t")
                k, what = len(job.briefs), job.script.pop(0)
                if what is None:             # finished, its tests pass, and nothing changed
                    return SimpleNamespace(status="finished", tests_passed=True, failure=None, summary="", steps=3)
                (self.ws.root / f"batch{k}.py").write_text("half = 1\n")
                (self.ws.root / "base.py").write_text(f"x = {k}0\n")
                if isinstance(what, Exception):
                    raise what
                if isinstance(what, str):
                    return SimpleNamespace(status="failed", tests_passed=None, failure=what, summary="", steps=2)
                return SimpleNamespace(status="finished" if what else "abandoned", tests_passed=what, failure=None,
                                       summary=summary if what else "too much", steps=30)
        self.fixer = Model("anthropic", ["{}"] * 20, cost=cost)
        self.ctx = ctx(self.gh, [self.fixer, Model("openai", [answer("changes", findings)], cost=0.3)])
        self.ctx.make_ws, self.ctx.make_agent = (lambda branch: WS(tmp_path)), Agent
        qa.run(self.ctx)
        self.out = qa.run(self.ctx)[0]

    @property
    def record(self):
        return [r for r in qa.records(self.gh, 7, LOGIN, SECRET) if r["kind"] == "fix"][-1]


def test_a_short_checklist_is_one_batch_and_a_long_one_keeps_a_files_items_together():
    assert [len(b) for b in qa.batches(items(4))] == [4]
    mixed = items(5) + [{**BUG, "file": "runtime/f1.py", "id": "late"}, {**BUG, "severity": "nit"}]
    got = qa.batches(mixed)
    assert [len(b) for b in got] == [4, 2]
    assert [i["file"] for i in got[0][:2]] == ["runtime/f1.py"] * 2     # its blocker brings the file to the front


def test_every_batch_that_passes_is_pushed_in_one_fix(tmp_path):
    job = Job(tmp_path, items(10), [True, True, True])
    assert job.out["status"] == "fix pushed" and len(job.briefs) == 3
    assert job.pushed[0] == ["base.py", "batch1.py", "batch2.py", "batch3.py"]
    assert "left" not in job.record and "review found 6 more" in job.briefs[0]
    assert "Fixes for 4 of those are already in the files" in job.briefs[1]
    assert "R1-F5" not in job.briefs[0] and "R1-F5" in job.briefs[1] and "R1-F1]" not in job.briefs[1]


def test_a_batch_that_fails_leaves_nothing_behind_and_the_others_are_kept(tmp_path):
    job = Job(tmp_path, items(10), [True, False, True])
    files, message = job.pushed
    assert files == ["base.py", "batch1.py", "batch3.py"]
    assert job.record["ok"] is True and job.record["left"] == ["R1-F5", "R1-F6", "R1-F7", "R1-F8"]
    assert "6 of 10" in message and any("Still open: R1-F5" in c["body"] for c in job.gh.comments[7])


def test_a_later_batch_that_changes_nothing_is_still_open(tmp_path):
    job = Job(tmp_path, items(8), [True, None])
    assert job.out["status"] == "fix pushed" and job.record["left"] == ["R1-F5", "R1-F6", "R1-F7", "R1-F8"]


@pytest.mark.parametrize("n", [2, 6])
def test_what_no_fixer_may_change_and_what_the_fixer_said_are_shown(tmp_path, n):
    guarded = {**BUG, "file": "AGENTS.md"}
    job = Job(tmp_path, [guarded, *items(n)], [True, True], summary="R1-F2 is not a defect <!-- x -->")
    said = [c["body"] for c in job.gh.comments[7] if "fix pushed" in c["body"]][-1]
    assert job.record["left"] == ["R1-F1"] and "For a person, in files QA may not change: R1-F1." in said
    assert "The fixer says: R1-F2 is not a defect" in said and "<!-- x" not in said


def test_what_every_batch_said_is_shown_and_a_cut_is_marked(tmp_path):
    """Two long answers once shared one limit, and the second was lost unseen (#467)."""
    job = Job(tmp_path, items(8), [True, True], summary="R1-F2 is not a defect. " + "word " * 200)
    said = [c["body"] for c in job.gh.comments[7] if "fix pushed" in c["body"]][-1]
    assert said.count("R1-F2 is not a defect.") == 2 == said.count("[shortened]")


def test_a_later_failure_restores_the_last_good_files(tmp_path):
    job = Job(tmp_path, items(8), [True, False])
    assert job.pushed[0] == ["base.py", "batch1.py"] and (tmp_path / "base.py").read_text() == "x = 10\n"


def test_two_failed_batches_end_the_fix(tmp_path):
    job = Job(tmp_path, items(16), [False, False, True, True])
    assert job.out["status"] == "a person decides (no fixer)" and len(job.briefs) == 2 and job.pushed is None
    assert job.record["ok"] is False and job.record["why"] == "too much"


def test_a_broken_model_is_not_given_a_second_batch(tmp_path):
    job = Job(tmp_path, items(8), [UNREADABLE_FAILURE, True])
    assert job.out["status"] == "a person decides (no fixer)" and len(job.briefs) == 1 and job.record["ended"] == UNREADABLE_FAILURE


@pytest.mark.parametrize("error", [ProviderError("openrouter HTTP 500"), qa.OutOfTime("late"), qa.LimitReached("limit")])
def test_what_passed_is_pushed_when_a_later_batch_cannot_go_on(tmp_path, error):
    job = Job(tmp_path, items(8), [True, error])
    assert job.out["status"] == "fix pushed" and job.pushed[0] == ["base.py", "batch1.py"]


def test_a_stop_during_a_later_batch_pushes_nothing(tmp_path):
    job = Job(tmp_path, items(8), [True, qa.Deferred("stopped")])
    assert job.out["status"].startswith("deferred") and job.pushed is None


def test_room_is_kept_to_review_a_partial_fix(tmp_path):
    """Of $3.00: $0.30 for the review, $0.50 a batch, and up to $1.50 held for each call. A third
    batch would fit, but not with the $0.30 that reviewing the fix will cost."""
    job = Job(tmp_path, items(12), [True, True, True], cost=0.5)
    assert job.pushed[0] == ["base.py", "batch1.py", "batch2.py"]
    assert job.record["left"] == ["R1-F9", "R1-F10", "R1-F11", "R1-F12"]


def test_a_snapshot_brings_back_edited_added_and_deleted_files(tmp_path):
    git = checkout(tmp_path)
    ws, head = Workspace(tmp_path), git("rev-parse", "HEAD")
    (tmp_path / "new.py").write_text("a\n")
    (tmp_path / "base.py").unlink()
    good = ws.snapshot()
    (tmp_path / "new.py").write_text("b\n")
    (tmp_path / "base.py").write_text("back\n")
    (tmp_path / "other.py").write_text("c\n")
    ws.restore(good)
    assert (tmp_path / "new.py").read_text() == "a\n"
    assert not (tmp_path / "base.py").exists() and not (tmp_path / "other.py").exists()
    assert sorted(ws.changed_files()) == ["base.py", "new.py"] and git("rev-parse", "HEAD") == head
    ws.restore("HEAD")
    assert not ws.changed() and (tmp_path / "base.py").read_text() == "x = 1\n"
