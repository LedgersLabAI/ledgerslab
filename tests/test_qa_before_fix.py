"""No fixer is paid while the tests fail in its container before anything is changed (#469)."""
from types import SimpleNamespace

import pytest

from runtime import qa
from runtime.pr_status import reason
from runtime.workspace import Workspace
from tests.test_qa import GH, LOGIN, SECRET, Model, answer, ctx, pr
from tests.test_qa_batches import checkout, items

RED = "F.\nFAILED tests/test_a.py::test_x[1] - StopIteration\n1 failed, 1 passed"


class Job:
    """One reviewed pull request whose tests give ``results``, one (code, output) for each run."""

    def __init__(self, tmp_path, results, ci="passed", left=None, **kw):
        checkout(tmp_path)
        self.gh, self.ran, self.fixed, self.limits = GH([pr()], ci=ci), [], [], []
        job, results = self, list(results)

        class WS(Workspace):
            hidden_text = kw.pop("hidden_text", None)

            def head(self):
                return job.gh.prs[7]["head"]["sha"]

            def run(self, command, timeout=900):
                job.ran.append(command)
                job.limits.append(self.time_left and self.time_left())
                (self.root / "left-behind.txt").write_text("x")
                got = results.pop(0)
                if isinstance(got, Exception):
                    raise got
                return got

            def commit_and_push(self, *a, **k):
                return "c" * 40

            def remove(self):
                pass

        class Agent:
            test_command = "python -m pytest -q"

            def __init__(self, provider, ws):
                self.provider, self.ws = provider, ws

            def run(self, mode, brief):
                assert not (self.ws.root / "left-behind.txt").exists()
                self.provider.chat("s", [{"role": "user", "content": "x"}], 10, "t")
                job.fixed.append(brief)
                (self.ws.root / "base.py").write_text("x = 2\n")
                return SimpleNamespace(status="finished", tests_passed=True, failure=None, summary="", steps=1)
        self.fixer = Model("anthropic", ["{}"] * 5, cost=0.1)
        self.ctx = ctx(self.gh, [self.fixer, Model("openai", [answer("changes", items(2))], cost=0.3)], **kw)
        self.ctx.make_ws, self.ctx.make_agent = (lambda branch: WS(tmp_path)), Agent
        qa.run(self.ctx)
        if left is not None:
            self.ctx.ends = self.ctx.clock() + left
        self.out = qa.run(self.ctx)[0]
        self.records = qa.records(self.gh, 7, LOGIN, SECRET)
        self.said = self.gh.comments[7][-1]["body"]


def test_nobody_is_paid_while_the_tests_fail_before_the_fix(tmp_path):
    job = Job(tmp_path, [(1, RED), (1, RED)])
    assert len(job.ran) == 2 and not job.fixed and not job.fixer.calls
    assert job.out["status"] == "a person decides (tests fail before a fix)"
    assert "its tests fail in the container" in reason(job.out)
    assert "`tests/test_a.py::test_x[1]`" in job.said and "StopIteration" not in job.said
    assert not [r for r in job.records if r["kind"] == "fix"]
    assert qa._counted(job.records) == pytest.approx(0.3)         # its reservation is given back
    assert qa.run(job.ctx)[0]["status"] == "waiting for a person" and len(job.ran) == 2     # asked once for a head


@pytest.mark.parametrize("results", [
    [(0, "")],
    [(1, RED), (0, "")],                      # chance
    [(124, "test command timed out")],
    [(125, "docker: no such image")],
    [OSError("no container")],
])
def test_a_pass_or_no_verdict_lets_the_fix_go_ahead(tmp_path, results):
    job = Job(tmp_path, results)
    assert job.fixed and job.out["status"] == "fix pushed"


def test_only_time_the_pass_can_spare_is_used(tmp_path):
    job = Job(tmp_path, [(0, "")], left=qa.STEP_S["fix"] + 300)
    assert 0 < job.limits[0] <= 300 - qa.TESTS_S and job.fixed


def test_a_withheld_name_is_not_shown(tmp_path):
    job = Job(tmp_path, [(1, RED)] * 2, hidden_text=lambda self, text: "test_x" in text)
    assert "test_x" not in job.said and "its test command fails" in job.said


def test_red_ci_is_what_the_fixer_repairs(tmp_path):
    job = Job(tmp_path, [], ci="failed")
    assert not job.ran and job.fixed


def test_a_suite_left_to_ci_with_no_test_beside_the_change_is_not_run(tmp_path):
    ws = SimpleNamespace(run=lambda command: pytest.fail("the whole suite ran here"))
    agent = SimpleNamespace(test_command="make test")
    assert qa.broken_before(SimpleNamespace(suite_in_ci=True, ends=None), ws, agent, [], []) is None
