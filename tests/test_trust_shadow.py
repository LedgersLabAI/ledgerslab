"""The new rules beside today's gates (#303): recorded, and changing nothing."""
import json

import pytest

import runtime.__main__ as cli
from runtime.github_app import AppAuthError, WriteClient
from runtime.store import Store
from runtime.trust import shadow
from runtime.trust.policy import NO_POLICY, load
from runtime.trust.shadow import beside, saw, total

SHA = "a" * 40
WRITES = [("POST", "/issues/5/comments", {"body": "secret words"}), ("DELETE", "/issues/5/labels/needs-human", {}),
          ("PUT", "/pulls/5/merge", {"sha": SHA}), ("POST", "/pulls/5/reviews", {"event": "APPROVE"}),
          ("POST", "/actions/workflows/1/dispatches", {}), ("POST", "/issues/5/labels", {"labels": ["x"]})]


def client(sent, status=200):
    def transport(method, url, headers, body, timeout):
        sent.append((method, url, headers, body, timeout))
        return (200, json.dumps({"base": {"ref": "staging"}}).encode()) if method == "GET" else (status, b'{"number": 7}')
    gh = WriteClient("token", {}, transport, "org/private")
    gh.merge_base = "staging"
    return gh


def work(status=200):
    """Everything a run would see: each answer or refusal, and every request sent."""
    sent, out = [], []
    gh = client(sent, status)
    for write in WRITES:
        try:
            out.append(gh.write(*write))
        except AppAuthError as exc:
            out.append((str(exc), exc.status))
    return out, sent


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "s.db"))


def rows(store):
    return [json.loads(r["detail"]) for r in store.db.execute("SELECT * FROM audit WHERE action='trust_shadow'")]


def test_a_run_records_its_policy_and_every_difference(store):
    with beside("run", lambda: store):
        work()
    row, = rows(store)
    assert row == {"policy": load(shadow.POLICY.read_text()).digest, "decisions": 6, "failures": 0, "differences": [
        {"action": "hold.clear", "gate": "allow", "policy_says": "needs_approval", "rules": ["TR-HOLD"], "times": 1}]}
    assert "private" not in json.dumps(row) and "secret" not in json.dumps(row)


def broken(*a, **k):
    raise RuntimeError("the shadow code is broken")


@pytest.mark.parametrize("status", [200, 500])
@pytest.mark.parametrize("where", ["nothing", "evaluate", "github", "Shadow", "load", "Action", "store", "slow words"])
def test_a_run_is_the_same_with_it_without_it_and_when_it_fails(monkeypatch, store, where, status):
    without = work(status)
    keep = broken if where == "store" else lambda: store
    if where == "slow words":
        monkeypatch.setattr(shadow, "evaluate", lambda *a: "not a decision")
    elif where not in ("nothing", "store"):
        monkeypatch.setattr(shadow, where, broken)
    with beside("run", keep):
        assert work(status) == without
    assert work(status) == without and shadow._active is None
    if where in ("evaluate", "github", "Action", "slow words"):
        assert rows(store)[0]["failures"] == 6             # counted, so a silent comparison isn't taken for agreement


def test_the_runs_own_error_is_the_one_that_comes_out(store):
    with pytest.raises(KeyError):
        with beside("run", broken):
            raise KeyError("the run's")
    with pytest.raises(SystemExit):
        with beside("run", lambda: store):
            raise SystemExit(3)
    assert len(rows(store)) == 1


def test_a_missing_policy_is_recorded_as_such(store, monkeypatch, tmp_path):
    monkeypatch.setattr(shadow.Shadow.__init__, "__defaults__", (lambda: 1_800_000_000, tmp_path / "none.json"))
    with beside("run", lambda: store):
        work()
    row, = rows(store)
    assert row["policy"] == NO_POLICY and {d["policy_says"] for d in row["differences"]} == {"deny"}


def test_a_failed_read_is_not_a_refusal(store):
    gh = client([])
    gh.transport = lambda *a: (500, b"")
    with beside("run", lambda: store):
        with pytest.raises(AppAuthError):
            gh.write("PUT", "/pulls/5/merge", {"sha": SHA})
    assert rows(store)[0]["decisions"] == 0


def test_outside_a_run_nothing_is_watched():
    assert saw("org/x", "POST", "/pulls", {}, True) is None and shadow._active is None


@pytest.mark.parametrize("command, watched", [("run", True), ("qa", True), ("usage", False)])
def test_only_real_runs_are_watched(monkeypatch, tmp_path, command, watched):
    seen = []
    monkeypatch.setattr(cli, {"run": "cmd_run", "qa": "cmd_qa_reported", "usage": "cmd_usage"}[command],
                        lambda args: seen.append(shadow._active is not None) or 7)
    extra = ["--discover"] if command == "run" else []
    assert cli.main(["--state", str(tmp_path / "r.db"), command, *extra]) == 7
    assert cli.main(["--state", ":memory:", command, *extra]) == 7
    assert seen == [watched, False]


def test_the_phase_gate_adds_up_every_run(store, tmp_path, capsys):
    for _ in range(34):
        with beside("run", lambda: store):
            work()
    assert shadow.main(["--state", str(tmp_path / "s.db")]) == 0
    found = json.loads(capsys.readouterr().out)
    assert (found["runs"], found["decisions"], found["enough_decisions"]) == (34, 204, True)
    assert [d["times"] for d in found["differences"]] == [34] and len(found["policies"]) == 1
    with beside("run", lambda: Store(str(tmp_path / "few.db"))):
        work()
    assert not total(Store(str(tmp_path / "few.db")).db)["enough_decisions"]
    assert shadow.main(["--state", str(tmp_path / "nothing.db")]) == 2
