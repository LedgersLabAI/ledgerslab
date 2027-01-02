"""Why idle agents are waiting: open agent-task counts, not a second queue."""

from runtime.overview import build_overview


def _overview(*tasks, status="connected"):
    return build_overview({"projects": [{"status": status, "tasks": list(tasks), "workers": []}]})


def _task(state="open", labels=("agent-task",)):
    return {"state": state, "labels": list(labels)}


def test_each_waiting_reason_is_counted_once_in_priority_order():
    overview = _overview(
        _task(labels=["agent-task", "needs-human"]),
        _task(labels=["agent-task", "hold"]),
        _task(labels=["agent-task"]),
        _task(labels=["agent-task", "needs-human", "hold"]),
        _task(labels=["agent-task", "hold", "ready"]),
        _task(labels=["agent-task", "ready"]),
        _task(state="closed", labels=["agent-task", "needs-human", "hold"]),
        _task(labels=["needs-human", "hold"]),
    )
    assert overview["waiting"] == {"needs_human": 2, "on_hold": 2, "not_ready": 1}
    assert set(overview["queue"]) == {"queued", "in_progress", "idle", "last_agent_activity_at"}


def test_unread_tasks_leave_waiting_unknown_not_zero():
    overview = build_overview({"projects": [
        {"status": "not authorised", "tasks": [_task(labels=["agent-task", "hold"])], "workers": []},
        {"status": "unavailable", "tasks": [], "workers": []},
    ]})
    assert overview["waiting"] == {"needs_human": None, "on_hold": None, "not_ready": None}
    assert overview["tasks"]["queued"] is None


def test_an_observed_empty_queue_reports_zero_waiting():
    assert _overview()["waiting"] == {"needs_human": 0, "on_hold": 0, "not_ready": 0}
