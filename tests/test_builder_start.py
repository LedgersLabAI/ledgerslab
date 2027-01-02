"""Before a builder is paid, the project's own tests must pass on the unchanged checkout (#354)."""
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime import elastic_cli
from runtime.__main__ import pause_advice, pause_class
from runtime.bench import BENCH_DIR, is_held_out
from runtime.budget import Budget
from runtime.elastic import BUILD, VERIFY, ElasticQueue
from runtime.elastic_run import ElasticRefused
from runtime.github_app import AppAuthError
from runtime.handover import Handover, Journal, task_digest
from runtime.live_pilot import RED_LABEL, STAGING, PilotRunner, advance_pilot, failing_files
from runtime.projects import OWN_TESTS, dispatch_project
from runtime.qa import PLAIN_PYTEST
from runtime.store import Store
from runtime.workspace import WITHHELD_ENV, NeedsPerson, Workspace, WorkspaceError, is_safeguard
from tests.test_caliber_agent import REPO, remote  # noqa: F401
from tests.test_live_pilot import AUTHOR, LOGIN, PROJECT, SECRET
from tests.test_recovery import Scripted, _staging, team

TESTS = {"action": "run_tests"}
PASSED = {"action": "verdict", "verdict": "pass", "summary": "Checked"}
REJECT = {"action": "verdict", "verdict": "reject", "summary": "X must be 7"}
GIVE_UP = {"action": "abandon", "reason": "cannot"}


def build(value):
    return [{"action": "write", "path": "docs/notes.md", "content": f"X = {value}\n"},
            TESTS, {"action": "finish", "summary": "Done"}]


class Task:
    """Issue 7 on staging, its three vendors scripted, and a test command to choose."""

    def __init__(self, remote, monkeypatch, command, scripts, red=False):  # noqa: F811
        self.api, self.gh = _staging(remote)
        labels = self.api.issues[7]["labels"]
        labels[:] = [x for x in labels if x["name"] != RED_LABEL] + ([{"name": RED_LABEL}] if red else [])
        self.remote, self.store, self.scripts, self.seen = remote, Store(), scripts, []
        self.providers = team(Budget(self.store, None, enabled=True, env={}))
        for p in self.providers:
            p.transport = Scripted(p.vendor, p.vendor != "anthropic", scripts.get(p.vendor, []), self.seen)
        self.monkeypatch = monkeypatch
        self.tests(command)

    def tests(self, code):
        self.monkeypatch.setattr(PilotRunner, "_test_command", lambda *_: f'{sys.executable} -B -c "{code}"')

    def advance(self):
        return advance_pilot(self.gh, lambda *, workforce: self.providers, self.store, LOGIN,
                             replace(PROJECT, base_branch=STAGING), 7,
                             task_digest(REPO, self.api.issues[7]), {AUTHOR}, SECRET, 8, 0,
                             allow_local=True, clone_url=str(self.remote), autonomous=True,
                             sleep=lambda _: None, reserve=lambda usd: True)

    def records(self):
        return Journal(self.gh, 7, task_digest(REPO, self.api.issues[7]), LOGIN, SECRET).read()

    def calls(self):
        return self.store.db.execute("SELECT COUNT(*) FROM invocations").fetchone()[0]


def test_a_task_whose_tests_already_fail_pauses_before_any_model_is_asked(remote, monkeypatch):  # noqa: F811
    task = Task(remote, monkeypatch, "print('FAILED tests/test_x.py::test_y - secret words'); raise SystemExit(1)",
                {"anthropic": build(1), "google": [TESTS, PASSED], "openai": [TESTS, PASSED]})
    with pytest.raises(AppAuthError) as stopped:
        task.advance()
    error = str(stopped.value)
    assert error == "the project's own tests fail here before any change (exit code 1: tests/test_x.py)"
    assert pause_class({"error": error}) == "tests-fail-first"
    assert RED_LABEL in pause_advice({"error": error}) and "Nothing was paid" in pause_advice({"error": error})
    assert task.calls() == 0 and not task.api.prs
    handoff = Handover(task.records())                    # the attempt was given back
    assert handoff.attempts["ready"] == [] and handoff.charged_usd == 0
    task.tests("pass")                                    # repaired: the same task goes on
    assert task.advance()["dispatched"] and task.calls() and task.api.prs


def test_a_task_to_repair_failing_tests_is_built_when_a_person_labels_it(remote, monkeypatch):  # noqa: F811
    task = Task(remote, monkeypatch, "open('docs/notes.md').read()", {"anthropic": build(1)}, red=True)
    task.advance()
    assert task.api.prs and Handover(task.records()).head


def test_a_competition_gives_its_attempt_back_too(remote, monkeypatch):  # noqa: F811
    task = Task(remote, monkeypatch, "raise SystemExit(1)", {"anthropic": build(1), "google": build(1)})
    task.api.issues[7]["labels"].append({"name": "compete"})
    for _ in range(4):                                    # more often than a lane has attempts
        with pytest.raises(AppAuthError, match="own tests fail here before any change"):
            task.advance()
    assert task.calls() == 0
    task.tests("pass")
    with pytest.raises(Exception):                        # the judge has no script here: both were built
        task.advance()
    assert not task.scripts["anthropic"] and not task.scripts["google"]


class Checkout:
    def __init__(self, code, output=""):
        self.result, self.runs = (code, output), 0

    def run(self, command):
        self.runs += 1
        return self.result


def runner(**state):
    made = PilotRunner.__new__(PilotRunner)
    made._test_command = lambda ws: "tests"
    made.__dict__.update(state)
    return made


def test_a_project_without_tests_can_be_given_its_first():
    ws = Checkout(5, "no tests ran")
    runner().check_start(ws)
    assert ws.runs == 1


def test_a_suite_that_cannot_finish_here_is_said_to_have_run_out_of_time():
    with pytest.raises(NeedsPerson, match=r"before any change \(ran out of time\)$"):
        runner().check_start(Checkout(124, "isolated test command timed out"))


@pytest.mark.parametrize("state", [{"revision": ""}, {"revision": "X must be 2"}, {"resumed": "a" * 40}])
def test_work_already_begun_is_not_measured_as_unchanged_code(state):
    ws = Checkout(1)
    runner(**state).check_start(ws)
    assert ws.runs == 0


def test_a_replacement_in_a_later_round_is_not_paid_to_build_on_failing_tests(remote, monkeypatch):  # noqa: F811
    """A failover after a rejected build starts again from staging, so staging is measured (#416, B1)."""
    task = Task(remote, monkeypatch, "pass", {"anthropic": build(1) + [GIVE_UP], "google": [TESTS, PASSED] + build(7),
                                              "openai": [TESTS, REJECT]})
    assert task.advance()["stage_failed"] == "review:2"   # round 1 rejected
    assert task.advance()["stage_failed"] == "ready"      # anthropic gives up on the revision
    paid = task.calls()
    task.tests("raise SystemExit(1)")                     # staging's own tests fail meanwhile
    with pytest.raises(AppAuthError, match="own tests fail here before any change"):
        task.advance()
    assert task.calls() == paid and task.scripts["google"] == build(7)
    handoff = Handover(task.records())
    assert handoff.round == 1 and handoff.fresh_start and handoff.attempts["ready"] == []


def test_only_file_names_leave_the_test_output():
    lines = ["FAILED tests/test_a.py::test_one - AssertionError: a secret", "ERROR tests/test_b.py - boom",
             "FAILED tests/test_a.py::test_two", "FAILED <script>.py", "FAILED tests/../../x.py", "FAILED ../x.py", "see tests/test_c.py",
             "FAILED tests/test_d.py", "FAILED tests/test_e.py"]
    assert failing_files("\n".join(lines)) == ["tests/test_a.py", "tests/test_b.py", "tests/test_d.py"]


def test_a_vendor_blocked_before_a_signed_build_still_counts(remote, monkeypatch):  # noqa: F811
    """Unlike a give-up, a test agents may not edit is still in the way after someone's build (#399, N2)."""
    stuck = [{"action": "write", "path": "docs/notes.md", "content": "X = 9\n"},
             *[{"action": "finish", "summary": "Done"}] * 2]
    task = Task(remote, monkeypatch, "import os; t = os.path.exists('docs/notes.md') and open('docs/notes.md').read();"
                " bad = t and '9' in t; print('FAILED tests/test_hosting.py::test_z' if bad else '');"
                " raise SystemExit(bool(bad))",
                {"anthropic": stuck * 3 + [TESTS, REJECT], "google": build(1) + stuck, "openai": []})
    with pytest.raises(AppAuthError, match="impossible as written.*protected test tests/test_hosting.py"):
        for _ in range(8):
            out = task.advance()
    assert out["stage_failed"] == "review:1"              # google's signed build came in between
    assert not any(task.scripts.values())


def test_a_builder_that_did_not_give_up_is_not_called_impossible(remote, monkeypatch):  # noqa: F811
    """Two vendors gave up, a person restarted the task, and the third ran out of steps (#399, N3)."""
    task = Task(remote, monkeypatch, "pass", {"anthropic": [GIVE_UP], "google": [GIVE_UP], "openai": [TESTS] * 8})
    assert task.advance()["stage_failed"] == "ready"
    with pytest.raises(AppAuthError, match="impossible as written: builders from two vendors gave up"):
        task.advance()
    out = task.advance()
    assert out["failovers"] == [{"from": "google", "to": "openai"}] and out["stage_failed"] == "ready"


# -- big teams (runtime/elastic_cli.py): once, when the plan is made ---------
class Plan:
    """``elastic fanout`` or ``enqueue`` on a real checkout, with the money and GitHub stood in for."""

    def __init__(self, remote, monkeypatch, tmp_path, command, labels=(), during=lambda: None):  # noqa: F811
        self.store, self.out, self.checkouts = Store(), tmp_path / "plan.json", []
        self.issue = {"id": 70, "number": 7, "user": {"id": AUTHOR}, "title": "Two parts", "body": "- a `a.py`\n- b `b.py`\n\nBudget: $8",
                      "labels": [{"name": x} for x in labels]}
        gh = SimpleNamespace(repo=REPO, git_auth_header=lambda: None, secret_values=lambda: [])
        self.ctx = SimpleNamespace(gh=gh, secret=SECRET, policy=SimpleNamespace(weekly_cap=100.0),
                                   project=replace(PROJECT, test_command=f'{sys.executable} -B -c "{command}"'))
        clone = Workspace.clone.__func__

        def checkout(cls, url, branch, *a, **kw):
            assert (url, branch) == (f"https://github.com/{PROJECT.repository}.git", PROJECT.base_branch)
            ws = clone(cls, str(remote), "main", *a, allow_local=True, **kw)
            self.checkouts.append(ws.root)
            during()
            return ws
        monkeypatch.setattr(Workspace, "clone", classmethod(checkout))
        monkeypatch.setattr(elastic_cli, "setup", lambda env: self.ctx)
        monkeypatch.setattr(elastic_cli, "_providers", lambda *a, **kw: (None, [], 100.0, None, None))
        monkeypatch.setattr(elastic_cli, "open_queue", lambda *a, **kw: ElasticQueue(self.store))
        monkeypatch.setattr(elastic_cli, "_issue", self.read)
        for name, value in {"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1", "LEDGERSLAB_WORKER_POOL": "render",
                            "LEDGERSLAB_WORKER_POOL_MAX": "4"}.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("LEDGERSLAB_TEST_IMAGE", "image")
        monkeypatch.setattr(Workspace, "_run_isolated",          # no Docker here: run it directly
                            lambda ws, command, env, timeout: Workspace(ws.root).run(command, timeout))

    def read(self, ctx, number, digest=None):
        if digest is not None and digest != task_digest(REPO, self.issue):
            raise ElasticRefused("the task changed after it was planned: plan it again")
        return dict(self.issue)

    def run(self, command):
        return elastic_cli.cli(SimpleNamespace(elastic_cmd=command, issue=7, out=str(self.out), state=":memory:"))

    def planned(self):
        queued = self.store.db.execute("SELECT COUNT(*) FROM elastic_subtasks").fetchone()[0] \
            if self.store.db.execute("SELECT 1 FROM sqlite_master WHERE name='elastic_subtasks'").fetchone() else 0
        return self.out.exists() or queued > 0


@pytest.mark.parametrize("command", ["fanout", "enqueue"])
def test_a_big_team_is_not_planned_while_the_tests_already_fail(remote, monkeypatch, tmp_path, capsys, command):  # noqa: F811
    plan = Plan(remote, monkeypatch, tmp_path, "print('FAILED tests/test_x.py::t - secret'); raise SystemExit(1)")
    assert plan.run(command) == 2 and not plan.planned()
    said = capsys.readouterr().err                       # the workflow hides stdout
    assert "tests fail here before any change (exit code 1: tests/test_x.py)" in said and "secret" not in said
    assert len(plan.checkouts) == 1 and not plan.checkouts[0].exists()


@pytest.mark.parametrize("command", ["fanout", "enqueue"])
@pytest.mark.parametrize("code, labels, checkouts", [("pass", (), 1), ("raise SystemExit(1)", (RED_LABEL,), 0)])
def test_a_big_team_is_planned_when_they_pass_or_it_is_to_repair_them(
        remote, monkeypatch, tmp_path, command, code, labels, checkouts):  # noqa: F811
    plan = Plan(remote, monkeypatch, tmp_path, code, labels)
    assert plan.run(command) == 0 and plan.planned() and len(plan.checkouts) == checkouts


@pytest.mark.parametrize("command", ["fanout", "enqueue"])
def test_a_task_edited_while_its_tests_ran_is_not_planned(remote, monkeypatch, tmp_path, command):  # noqa: F811
    plan = Plan(remote, monkeypatch, tmp_path, "pass", during=lambda: plan.issue.update(body="- c `c.py`"))
    assert plan.run(command) == 2 and not plan.planned()


def test_a_big_team_runs_tests_only_in_the_container(remote, monkeypatch, tmp_path, capsys):  # noqa: F811
    plan = Plan(remote, monkeypatch, tmp_path, "pass")
    monkeypatch.delenv("LEDGERSLAB_TEST_IMAGE")
    plan.ctx.project = replace(plan.ctx.project, test_image=None)
    assert plan.run("fanout") == 2 and not plan.planned()
    assert "only in the isolated container" in capsys.readouterr().err


@pytest.mark.skipif(os.environ.get(WITHHELD_ENV) == "1", reason="held-out files are withheld from agents")
@pytest.mark.parametrize("role", [BUILD, VERIFY])
def test_no_agent_of_a_big_team_can_read_a_held_out_task(remote, monkeypatch, tmp_path, role):  # noqa: F811
    plan, given = Plan(remote, monkeypatch, tmp_path, "pass"), {}
    monkeypatch.setattr(elastic_cli, "make_agent_fn", lambda *a, **kw: given.update(kw))
    plan.ctx.login = LOGIN
    elastic_cli._agent_fn(plan.ctx, SimpleNamespace(rebuild_base=lambda claim: None, subtasks=lambda task: []),
                          plan.issue, None, live=None)
    head = subprocess.run(["git", "rev-parse", "main"], cwd=remote, capture_output=True, text=True).stdout.strip()
    ws = given["workspace"](SimpleNamespace(role=role), {"task": "t", "depends_on": "[]", "branch": PROJECT.base_branch,
                                                         "head_sha": head})
    try:
        secret = next(p.name for p in BENCH_DIR.iterdir() if is_held_out(p.name))
        path = ws.root / "bench" / "tasks" / secret / "task.md"
        path.parent.mkdir(parents=True)
        path.write_text("the exam")
        with pytest.raises(WorkspaceError):
            ws.read(f"bench/tasks/{secret}/task.md")
        assert secret not in ws.list("bench/tasks") and ws.governance is is_safeguard and ws.test_image == "image"
    finally:
        ws.remove()


def test_this_repositorys_tests_run_four_files_at_a_time_in_an_image_that_can():
    """One file at a time they took most of the time a test run may have."""
    env = {"LEDGERSLAB_REPOSITORY": REPO, "LEDGERSLAB_TEST_IMAGE": "sha256:" + "a" * 64,
           "CALIBER_REPOSITORY": "someone/else", "CALIBER_TEST_IMAGE": "sha256:" + "b" * 64}
    command = dispatch_project("ledgerslab", env).test_command
    assert command == OWN_TESTS and "--numprocesses=4 --dist=loadfile" in command
    assert PLAIN_PYTEST.search(command)                 # QA may still add a pull request's own test files
    pinned = (Path(__file__).resolve().parents[1] / ".github/pilot-requirements.txt").read_text()
    assert "\npytest-xdist==" in pinned and "\nexecnet==" in pinned
    assert dispatch_project("caliber", env).test_command is None      # its tests may not be safe side by side
