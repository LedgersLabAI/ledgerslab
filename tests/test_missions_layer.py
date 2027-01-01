"""Builds on private repositories go to models only through the AJ LLM Layer,
within their own part of the week. Synthetic data only."""
import json

import pytest

from runtime import __main__ as m
from runtime import autonomous, github_app, handover, live_pilot, pilot_gates, pilot_spend
from runtime import mission_records as mr
from runtime import mission_run as run
from runtime.__main__ import main
from runtime.budget import Budget, BudgetPolicy
from runtime.github_app import AppAuthError
from runtime.providers import AJLayerProvider
from runtime.store import Store
from tests.test_missions_controls import LOGIN, SECRET, Repo
from tests.test_missions_runner import ENV, KEY, MID, NOW, Reader, approved, as_comment
from tests.test_qa_ajllm import Layer

WEEK = 7 * 86400
LAYER = {"AJ_LLM_LAYER_URL": "https://layer.example", "AJ_LLM_LAYER_KEY": "k" * 40}


def ledger(weekly=40.0):
    return Budget(Store(":memory:"), BudgetPolicy(None, {}, None, None, weekly), prices={})


@pytest.fixture(autouse=True)
def paid(monkeypatch):
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")


# ---- which route ---------------------------------------------------------------

@pytest.mark.parametrize("answer, layer", [({"private": False}, False), ({"private": True}, True),
                                           ({}, True), ({"private": None}, True), (None, True)])
def test_only_a_repository_github_calls_public_avoids_the_layer(answer, layer):
    gh = Repo()
    gh.get = lambda path: answer
    assert run.uses_layer(gh) is layer


def test_the_team_is_three_companies_pinned_and_only_qa_is_encoded():
    t = Layer()
    team = run.layer_team(LAYER, ledger(), t)
    assert [p.vendor for p in team] == ["openai", "anthropic", "x-ai"]
    for p in team:
        p.complete("s", "SELECT * FROM users")
    assert [c["providers"] for c in t.calls] == [["openai"], ["anthropic"], ["xai"]]
    assert {c["data_class"] for c in t.calls} == {"code"}
    assert t.encoded is False                       # AJ allowed the encoded route for QA only


@pytest.mark.parametrize("extra", [{"AJ_LLM_LAYER_KEY": ""}, {"AJ_LLM_LAYER_URL": " "},
                                   {"LEDGERSLAB_MISSION_VENDORS": "openai,anthropic"},
                                   {"LEDGERSLAB_MISSION_VENDORS": "openai,xai,x-ai"},
                                   {"LEDGERSLAB_MISSION_VENDORS": "openai,anthropic,x-ai,google"}])
def test_an_incomplete_team_is_refused(extra):
    with pytest.raises(ValueError) as e:
        run.layer_team({**LAYER, **extra}, ledger(), Layer())
    assert "LEDGERSLAB_QA" not in str(e.value)               # names the setting to change


def test_personal_data_requests_are_sent_as_before():
    seen = []

    def transport(method, url, headers, body, timeout):
        seen.append((headers, body))
        return Layer()(method, url, headers, body, timeout)
    b = ledger(None)
    AJLayerProvider("https://layer.example", b, api_key="k" * 40, pin="openai",
                    data_class="personal", transport=transport).complete("s", "hi")
    assert "X-AJ-Body-Encoding" not in seen[0][0] and json.loads(seen[0][1])


# ---- the budget ----------------------------------------------------------------

def test_a_projects_policy_drops_the_labs_shares():
    """The live agents share is above most projects' caps: keeping it refused every mission."""
    rec = mr.validate(approved(issued_at=NOW))
    policy = run.policy_for(rec, BudgetPolicy(None, {}, None, None, 300.0, 250.0, 30.0))
    assert policy.weekly_cap <= rec["weekly_usd"]
    assert policy.agents_weekly_usd is None and policy.missions_weekly_usd is None


@pytest.mark.parametrize("missions, agents, ok", [(30, 250, True), (50, 250, True), (51, 250, False),
                                                  (30, None, False), (-1, 250, False), (True, 250, False)])
def test_the_missions_share_must_fit_beside_the_agents_share(missions, agents, ok):
    value = {"on": True, "weekly_usd": 300, "missions_weekly_usd": missions}
    if agents is not None:
        value["agents_weekly_usd"] = agents
    env = {"LEDGERSLAB": json.dumps(value)}
    if ok:
        assert autonomous.settings(env)["missions_weekly_usd"] == missions
    else:
        with pytest.raises(autonomous.SettingsError):
            autonomous.settings(env)


def test_a_missions_share_without_the_agents_share_is_refused():
    with pytest.raises(ValueError, match="needs agents_weekly_usd"):
        BudgetPolicy(None, {}, None, None, 300.0, None, 30.0)


def test_a_missions_share_of_nothing_is_allowed_and_leaves_the_rest():
    policy = BudgetPolicy(None, {}, None, None, 300.0, 250.0, 0.0)
    assert policy.missions_weekly_usd == 0 and policy.key_cap == 250.0


class Readers:
    """An App whose reader for each repository is given; None can't be read."""

    def __init__(self, **repos):
        self.repos = repos

    def readonly_token(self, inst, repository=None):
        got = self.repos[repository.split("/")[1]]
        if got is None:
            raise AppAuthError("not installed")
        return got


def spent(usd, digest):
    gh = Repo()
    gh.at = NOW - 3600
    j = handover.Journal(gh, 14, digest, LOGIN, SECRET)
    j.write({"action": "start"})
    j.write({"action": "passed", "usd": usd})
    return gh


def rec(repo, digest, stopped_at=None):
    return {"repository": f"acme/{repo}", "tasks": [{"issue": 14, "digest": digest}],
            "stopped": stopped_at is not None, "stopped_at": stopped_at}


def test_the_week_adds_every_repository_and_fails_closed(monkeypatch):
    monkeypatch.setattr(run, "installation_for", lambda app, r: {"id": 7})
    a, b, since = "a" * 64, "b" * 64, NOW - WEEK
    app = Readers(one=spent(2.0, a), two=spent(3.5, b), gone=None)
    both = [rec("one", a), rec("two", b)]
    assert run.layer_week(app, both, LOGIN, SECRET, since) == 5.5
    with pytest.raises(ValueError):
        run.layer_week(app, both + [rec("gone", a)], LOGIN, SECRET, since)
    with pytest.raises(ValueError):                          # stopped this week: it may have spent
        run.layer_week(app, both + [rec("gone", a, stopped_at=NOW - 60)], LOGIN, SECRET, since)
    with pytest.raises(ValueError):       # its last build may have run into this week
        run.layer_week(app, both + [rec("gone", a, stopped_at=since - 60)], LOGIN, SECRET, since)
    assert run.layer_week(app, both + [rec("gone", a, stopped_at=since - 3601)], LOGIN, SECRET, since) == 5.5


def test_a_stop_keeps_its_first_time():
    stop = {"kind": "stopped", "mission": MID, "actor": "op"}
    got = mr.read([as_comment(approved()), as_comment(stop, at=NOW + 5), as_comment(stop, at=NOW + 900)],
                  KEY, {42})[MID]
    assert got["stopped"] and got["stopped_at"] == NOW + 5


# ---- the command ---------------------------------------------------------------

@pytest.fixture
def mission(monkeypatch, tmp_path):
    """``missions --mission`` with GitHub, the App and the pilot replaced."""
    state = {"private": True, "everywhere": 0.0, "earlier": 0.0, "used": []}
    for k, v in {**ENV, **LAYER, "LEDGERSLAB_MISSIONS_ISSUE": "5", "LEDGERSLAB_CONTROL_KEY": "k" * 40,
                 "LEDGERSLAB_CONTROL_TRUSTED_IDS": "42", "LEDGERSLAB_APP_ID": "1",
                 "LEDGERSLAB_APP_PRIVATE_KEY": "pem", "LEDGERSLAB_PAID_CALLS": "enabled",
                 "LEDGERSLAB_PILOT_HANDOVER_KEY": "h" * 40}.items():
        monkeypatch.setenv(k, v)
    for k in ("LEDGERSLAB_STOP", "LEDGERSLAB_CONTROL_ISSUE", "LEDGERSLAB_CONTROL_DB", "LEDGERSLAB_BUDGET",
              "LEDGERSLAB_CONTROL_REQUIRED", "LEDGERSLAB_MISSION_VENDORS", "LEDGERSLAB_MISSION_TIER"):
        monkeypatch.delenv(k, raising=False)

    class GH:
        base = "/repos/acme/app"

        def get(self, path):
            return {"private": state["private"]} if path == self.base else []

        def secret_values(self):
            return []

    class AppStub:
        def app(self):
            return {"slug": "ll-app"}
    record = mr.validate(approved(issued_at=NOW)) | {"stopped": False, "stopped_at": None}
    monkeypatch.setattr(run.MissionConfig, "records", lambda self, reader: {MID: record})
    monkeypatch.setattr(run.MissionConfig, "app", lambda self: AppStub())
    monkeypatch.setattr(run, "record_for", lambda *a: (record, record["tasks"][0]))
    monkeypatch.setattr(run, "project_for", lambda *a: None)
    monkeypatch.setattr(run, "installation_for", lambda *a: {"id": 7})
    monkeypatch.setattr(run, "week_spend", lambda *a: state["earlier"])
    monkeypatch.setattr(run, "layer_week", lambda *a: state["everywhere"])
    monkeypatch.setattr(github_app, "write_client", lambda *a: GH())
    monkeypatch.setattr(pilot_gates, "verify_branch_rules", lambda *a: None)
    monkeypatch.setattr(handover, "approved_issue", lambda *a: None)
    monkeypatch.setattr("runtime.caliber.open_flag", lambda *a: False)
    monkeypatch.setattr(pilot_spend, "pilot_providers",
                        lambda *a, **k: state["used"].append("openrouter") or [])

    def advance(gh, load, *a, reserve, **k):
        state["used"] += [type(p).__name__ for p in load(workforce=False)]
        state["reserve"] = reserve
        state["fits"] = {usd: reserve(usd) for usd in (1.0, 6.0, 1000.0)}
        return {"stage": "done"}
    monkeypatch.setattr(live_pilot, "advance_pilot", advance)

    def go(capsys, **setting):
        monkeypatch.setenv("LEDGERSLAB", json.dumps({"on": True, "weekly_usd": 300, **setting}))
        code = main(["--state", str(tmp_path / "l.db"), "missions", "--mission", MID, "--issue", "14"])
        return code, json.loads(capsys.readouterr().out)
    state["go"] = go
    return state


SHARES = {"agents_weekly_usd": 250, "missions_weekly_usd": 5}


def test_a_private_build_never_touches_openrouter(mission, capsys):
    code, out = mission["go"](capsys, **SHARES)
    assert code == 0, out
    assert mission["used"] == ["AJLayerProvider"] * 3
    assert out["weekly_cap_usd"] == 5 and mission["fits"] == {1.0: True, 6.0: False, 1000.0: False}


def test_a_private_build_without_its_share_spends_nothing(mission, capsys):
    code, out = mission["go"](capsys, agents_weekly_usd=250)
    assert code == 2 and "missions_weekly_usd" in out["error"] and mission["used"] == []


def test_other_repositories_spend_counts_against_the_share(mission, capsys):
    mission["everywhere"] = 5.0
    code, out = mission["go"](capsys, **SHARES)
    assert "weekly budget is spent" in out["error"] and mission["used"] == []


def test_a_private_build_without_the_layer_stops_instead_of_falling_back(mission, capsys, monkeypatch):
    monkeypatch.delenv("AJ_LLM_LAYER_KEY")
    code, out = mission["go"](capsys, **SHARES)
    assert "openrouter" not in mission["used"] and "AJ_LLM_LAYER_KEY" in json.dumps(out)


def test_a_public_build_keeps_its_route_with_the_live_shares(mission, capsys):
    mission["private"] = False
    code, out = mission["go"](capsys, **SHARES)
    assert mission["used"] == ["openrouter"], out


def test_a_public_build_uses_the_layer_once_the_agents_do(mission, capsys, monkeypatch):
    mission["private"] = False
    monkeypatch.setenv("LEDGERSLAB_AGENTS_PROVIDER", "ajllm")
    monkeypatch.setenv("LEDGERSLAB_AGENTS_LAYER_MODELS", "openai/a,x-ai/b,z-ai/c")
    code, out = mission["go"](capsys, **SHARES)
    assert code == 0 and mission["used"] == ["AJLayerProvider"] * 3, out


# ---- what is left for QA -------------------------------------------------------

def test_layer_qa_gets_what_is_left_after_both_shares(monkeypatch):
    from runtime import qa
    b = Budget(Store(":memory:"), BudgetPolicy(None, {}, None, None, 300.0, 250.0, 30.0), prices={})
    monkeypatch.setattr(qa, "weekly_spent", lambda *a, **k: 15.0)
    assert m.qa_carry({}, b, None, LOGIN, SECRET) == 295.0           # 15 spent, 250 and 30 kept
    assert m.qa_layer_week_fits({}, b, None, LOGIN, SECRET) == 15.0
    monkeypatch.setattr(qa, "weekly_spent", lambda *a, **k: 21.0)
    with pytest.raises(ValueError):                                  # only 20 is left beside the shares
        m.qa_layer_week_fits({}, b, None, LOGIN, SECRET)
