"""An administrator's stop set after verification still holds back the merge."""
from dataclasses import replace

import pytest

from runtime import control, live_pilot
from runtime.control import LocalControlStore
from runtime.github_app import AppAuthError
from runtime.live_pilot import STAGING, ensure_staging
from tests.test_autonomous import CI_GREEN, StagingAPI, cycle
from tests.test_caliber_agent import remote, writer  # noqa: F401
from tests.test_live_pilot import PROJECT


@pytest.fixture
def staged(remote):  # noqa: F811
    api = StagingAPI(remote, checks=CI_GREEN)
    gh = writer(api)
    gh.merge_base = STAGING
    ensure_staging(gh, "ledger/core")
    return api, gh, remote


def _run(staged, monkeypatch, late):
    """One full cycle in which ``late`` happens once every check has passed."""
    api, gh, remote = staged  # noqa: F811
    original = live_pilot.PilotRunner.held_for_approval

    def held(self, task, head):
        late()
        return original(self, task, head)
    with monkeypatch.context() as patch:
        patch.setattr(live_pilot.PilotRunner, "held_for_approval", held)
        out, _ = cycle(api, remote, patch, replace(PROJECT, base_branch=STAGING), gh)
    return out


def _assert_held(api, out, reason):
    assert out["ready_for_human_approver"] is True, out      # verified, and only the stop held it
    assert reason in out["paused_by_control"] and "merged_to_staging" not in out
    assert not any(path.endswith("/merge") for _, path in api.writes)
    assert not api.prs[100]["merged_at"] and api.issues[7]["state"] == "open"


@pytest.fixture
def controls(tmp_path, monkeypatch):
    path = str(tmp_path / "control.db")
    monkeypatch.setenv("LEDGERSLAB_CONTROL_DB", path)
    return LocalControlStore(path)


def test_a_master_stop_after_verification_holds_the_merge_until_it_is_cleared(
        staged, controls, monkeypatch):
    out = _run(staged, monkeypatch, lambda: controls.update(
        {"master_stop": True}, "admin", "stop now", None))
    _assert_held(staged[0], out, "master kill switch is on")

    controls.update({"master_stop": False, "confirm": "RESUME"}, "admin", "safe again", None)
    out = _run(staged, monkeypatch, lambda: None)
    assert out["merged_to_staging"] is True and "paused_by_control" not in out, out


def test_a_team_stop_opened_while_the_controls_are_read_holds_the_merge(staged, monkeypatch):
    api = staged[0]
    read = live_pilot.PilotRunner.check_admin_stop

    def slow(self, task):
        read(self, task)
        api.issues[99] = {"number": 99, "title": "stop", "state": "open", "user": {"login": "maintainer"},
                          "body": "", "labels": [{"name": "team:stop"}]}
    monkeypatch.setattr(live_pilot.PilotRunner, "check_admin_stop", slow)
    with pytest.raises(AppAuthError, match="stopped, held"):
        _run(staged, monkeypatch, lambda: None)
    assert 99 in api.issues and not any(path.endswith("/merge") for _, path in api.writes)


def test_controls_that_become_unreadable_after_verification_hold_the_merge(
        staged, controls, monkeypatch):
    out = _run(staged, monkeypatch, lambda: controls.db.execute(
        "INSERT INTO control_versions VALUES (99, 0, 'x', 'x', '{}', 'not json')"))
    _assert_held(staged[0], out, "controls unavailable")


def test_a_paused_project_holds_the_merge(staged, controls, monkeypatch):
    monkeypatch.setenv("LEDGERSLAB_REPOSITORY", staged[1].repo)
    out = _run(staged, monkeypatch, lambda: controls.update(
        {"project": "ledgerslab", "paused": True}, "admin", "pause", None))
    _assert_held(staged[0], out, "project ledgerslab is paused")


def test_required_controls_with_no_source_hold_the_merge(staged, monkeypatch):
    out = _run(staged, monkeypatch,
               lambda: monkeypatch.setenv("LEDGERSLAB_CONTROL_REQUIRED", "true"))
    _assert_held(staged[0], out, "controls are required")


def test_the_stop_variable_holds_the_merge(staged, monkeypatch):
    out = _run(staged, monkeypatch, lambda: monkeypatch.setenv("LEDGERSLAB_STOP", "true"))
    _assert_held(staged[0], out, "LEDGERSLAB_STOP is set")


def test_the_control_issue_is_read_again_and_never_from_a_cache(monkeypatch):
    built = []

    class Source:
        def __init__(self, *_):
            built.append(self)

        def current(self):
            return 1, {**control.default_state(), "master_stop": len(built) == 2}
    monkeypatch.setattr(control, "GitHubControlSource", Source)
    monkeypatch.setenv("LEDGERSLAB_CONTROL_ISSUE", "23")
    runner = live_pilot.PilotRunner.__new__(live_pilot.PilotRunner)
    runner.gh = type("GH", (), {"repo": "acme/app"})()
    task = type("Task", (), {"issue": 7})()
    runner.check_admin_stop(task)
    with pytest.raises(control.ControlBlocked, match="master kill switch"):
        runner.check_admin_stop(task)
