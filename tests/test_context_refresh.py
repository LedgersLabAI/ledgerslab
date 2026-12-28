"""Stale context is refreshed before every paid stage (#192): the whole pilot
cycle on a local repository, with scripted models and no network."""
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from runtime.budget import Budget
from runtime.context import ContextError, ContextLog
from runtime.github_app import AppAuthError
from runtime.handover import Journal, task_digest
from runtime.live_pilot import STAGING, PilotRunner, advance_pilot, ensure_staging
from runtime.store import Store
from tests.test_autonomous import CI_GREEN, Scripted, StagingAPI
from tests.test_caliber_agent import LOGIN, REPO, git, remote, team, writer  # noqa: F401
from tests.test_live_pilot import AUTHOR, PROJECT, SECRET, issue

TESTS = {"action": "run_tests"}
PASSED = {"action": "verdict", "verdict": "pass", "summary": "Checked"}


class Cycle:
    def __init__(self, remote, monkeypatch, on_call=lambda vendor: None):
        self.remote = remote
        self.api = StagingAPI(remote, checks=CI_GREEN)
        task = issue(self.api)
        task["user"]["login"] = "maintainer"
        task["body"] = "Change `docs/notes.md`."
        self.gh = writer(self.api)
        self.gh.merge_base = STAGING
        ensure_staging(self.gh, "ledger/core")
        self.store, self.seen, self.on_call = Store(), [], on_call
        self.providers = team(Budget(self.store, None, enabled=True, env={}))
        scripts = {"anthropic": [{"action": "write", "path": "docs/notes.md", "content": "X = 1\n"},
                                 TESTS, {"action": "finish", "summary": "Done"}],
                   "google": [TESTS, PASSED], "openai": [TESTS, PASSED]}
        self.script(scripts)
        monkeypatch.setattr(PilotRunner, "_test_command",
                            lambda *_: f'{sys.executable} -B -c "open(\'docs/notes.md\').read()"')

    def restart(self):
        """A new process: nothing is left but what is on GitHub."""
        self.store = Store()
        budget = Budget(self.store, None, enabled=True, env={})
        for provider in self.providers:
            provider.budget = budget

    def script(self, scripts):
        for provider in self.providers:
            inner = Scripted(provider.vendor, provider.vendor != "anthropic",
                             scripts[provider.vendor], self.seen)

            def transport(*args, inner=inner, vendor=provider.vendor, **kwargs):
                self.on_call(vendor)
                return inner(*args, **kwargs)
            provider.transport = transport

    def run(self):
        return advance_pilot(self.gh, lambda *, workforce: self.providers, self.store, LOGIN,
                             replace(PROJECT, base_branch=STAGING), 7,
                             task_digest(REPO, self.api.issues[7]), {AUTHOR}, SECRET, 8, 0,
                             allow_local=True, clone_url=str(self.remote), autonomous=True,
                             sleep=lambda _: None)

    def records(self):
        return Journal(self.gh, 7, task_digest(REPO, self.api.issues[7]), LOGIN, SECRET,
                       task=self.api.issues[7]).read()

    def vendors(self):
        return [vendor for vendor, _ in self.seen]

    def commit(self, branch, path, content):
        """Push a commit to ``branch`` from outside the pilot."""
        bare = Path(self.api.bare)
        parent = git("rev-parse", f"refs/heads/{branch}", cwd=bare)
        work = bare.parent / f"outside-{len(list(bare.parent.iterdir()))}"
        git("clone", "-q", "-b", branch, str(bare), str(work), cwd=bare.parent)
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(content)
        git("add", "-A", cwd=work)
        git("-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qm", "outside", cwd=work)
        git("push", "-q", "origin", branch, cwd=work)
        assert git("rev-parse", f"refs/heads/{branch}", cwd=bare) != parent


def test_a_quiet_task_signs_one_snapshot_and_tells_no_agent_anything(remote, monkeypatch):  # noqa: F811
    cycle = Cycle(remote, monkeypatch)
    assert cycle.run()["merged_to_staging"] is True
    assert len(ContextLog(cycle.gh, 7, LOGIN, SECRET).read()) == 1
    assert all("CONTEXT CHANGED" not in body for _, body in cycle.seen)


def test_a_base_that_moves_during_the_build_is_told_to_the_reviewer(remote, monkeypatch):  # noqa: F811
    moved = []

    def on_call(vendor):
        if vendor == "anthropic" and not moved:
            moved.append(True)
            cycle.commit(STAGING, "AGENTS.md", "New rule\n")
    cycle = Cycle(remote, monkeypatch, on_call)
    cycle.run()
    builder = [body for vendor, body in cycle.seen if vendor == "anthropic"]
    reviewers = [body for vendor, body in cycle.seen if vendor != "anthropic"]
    assert all("CONTEXT CHANGED" not in body for body in builder)
    assert reviewers and "CONTEXT CHANGED" in reviewers[0]
    assert "rules changed" in reviewers[0] and "the base branch moved" in reviewers[0]


def test_a_failed_refresh_pays_for_nothing_and_uses_no_attempt(remote, monkeypatch):  # noqa: F811
    cycle = Cycle(remote, monkeypatch)
    whole = StagingAPI.__call__

    def partial(self, method, url, headers, body, timeout):
        if "/git/trees/" in url:
            return 200, json.dumps({"truncated": True, "tree": []}).encode()
        return whole(self, method, url, headers, body, timeout)
    monkeypatch.setattr(StagingAPI, "__call__", partial)
    with pytest.raises(ContextError, match="complete file list"):
        cycle.run()
    assert cycle.seen == [] and cycle.records() == []
    monkeypatch.setattr(StagingAPI, "__call__", whole)
    assert cycle.run()["merged_to_staging"] is True  # it resumes once GitHub answers


def test_a_push_just_before_a_review_stops_it_before_any_payment(remote, monkeypatch):  # noqa: F811
    cycle = Cycle(remote, monkeypatch)
    import runtime.context as context
    real, calls = context.refresh, []

    def pushed_meanwhile(*args, **kwargs):
        calls.append(True)
        if len(calls) == 2:  # the review that follows the build
            cycle.commit("agent/issue-7", "docs/notes.md", "X = 9\n")
        return real(*args, **kwargs)
    monkeypatch.setattr(context, "refresh", pushed_meanwhile)
    with pytest.raises(ContextError, match="branch moved"):
        cycle.run()
    assert set(cycle.vendors()) == {"anthropic"}
    assert [r["action"] for r in cycle.records()] == ["start", "passed"]


def test_a_force_push_during_a_review_never_reaches_the_next_stage(remote, monkeypatch):  # noqa: F811
    pushed = []

    def on_call(vendor):
        if vendor != "anthropic" and not pushed:
            pushed.append(vendor)
            base = git("rev-parse", f"refs/heads/{STAGING}", cwd=cycle.api.bare)
            git("update-ref", "refs/heads/agent/issue-7", base, cwd=cycle.api.bare)
    cycle = Cycle(remote, monkeypatch, on_call)
    out = cycle.run()
    assert out["stage_failed"] == "review:1" and "merged_to_staging" not in out
    assert [r["action"] for r in cycle.records()] == ["start", "passed", "start", "failed"]
    assert set(cycle.vendors()) == {"anthropic", pushed[0]}
