"""Ledger's Lab's agents on the AJ LLM Layer: a stand-in Layer, nothing on the network."""
import http.client
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace

import pytest

from runtime import agent_layer, elastic_cli, preflight
from runtime.budget import Budget, BudgetPolicy
from runtime.providers import ProviderError
from runtime.store import Store
from tests.test_qa_ajllm import KEY, URL
from tests.test_qa_layer import SALE, Layer

FOUR = "openai/gpt-6.2-sol,x-ai/grok-4.7,moonshotai/kimi-k3.1-pro,z-ai/glm-5.4"
ENV = {"LEDGERSLAB_AGENTS_PROVIDER": "ajllm", "LEDGERSLAB_AGENTS_LAYER_MODELS": FOUR,
       "AJ_LLM_LAYER_URL": URL, "AJ_LLM_LAYER_KEY": KEY}
ON_SALE = {**SALE, ("openrouter", "z-ai/glm-5.4"): (1.4, 4.4)}


class Week(Layer):
    """The Layer with its weekly count."""
    spent, held = 30.0, 5.0

    def __call__(self, method, url, headers, body, timeout):
        if url.endswith("/v1/limit") and not self.down:
            self.free.append("/v1/limit")
            week = {"weekly_limit_usd": self.limit}
            if self.limit is not None:
                week.update(spent_usd=self.spent, held_usd=self.held,
                            left_usd=max(0.0, self.limit - self.spent - self.held))
            return 200, json.dumps(week).encode()
        return super().__call__(method, url, headers, body, timeout)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)


@pytest.fixture
def openrouter(monkeypatch):
    used = []
    monkeypatch.setattr("runtime.pilot_spend.pilot_providers",
                        lambda env, b, workforce=False: used.append(workforce) or ["openrouter models"])
    return used


def budget(weekly=300.0, agents=50.0):
    return Budget(Store(), BudgetPolicy(weekly_usd=weekly, agents_weekly_usd=agents), enabled=True, env={}, prices={})


def test_off_means_openrouter_exactly_as_before(openrouter):
    layer = Week()
    for env in ({}, {**ENV, "LEDGERSLAB_AGENTS_PROVIDER": ""}, {"LEDGERSLAB_AGENTS_LAYER_MODELS": FOUR}):
        assert agent_layer.agent_providers(env, budget(), layer, workforce=True) == ["openrouter models"]
    assert openrouter == [True] * 3 and not layer.free


@pytest.mark.parametrize("env", [{"LEDGERSLAB_AGENTS_PROVIDER": "layer"}, {"LEDGERSLAB_AGENTS_PROVIDER": "ajllm"}])
def test_a_setting_that_is_wrong_or_half_made_is_refused(env):
    with pytest.raises(ValueError, match="LEDGERSLAB_AGENTS"):
        agent_layer.agent_providers(env, budget(), Week())


def test_builders_get_every_model_and_the_core_team_three():
    layer, b = Week(ON_SALE), budget()
    team = agent_layer.agent_providers(ENV, b, layer, workforce=True)
    assert [p.vendor for p in team] == ["openai", "x-ai", "moonshotai", "z-ai"]
    assert [p.model for p in team] == FOUR.split(",")
    assert len(agent_layer.agent_providers(ENV, b, layer)) == 3
    assert team[3].complete("s", "+ DROP TABLE x").text
    sent = layer.paid[0]                       # the stand-in reads only an encoded body
    assert sent["purpose"] == "quadrahelm_build" and sent["data_class"] == "non_personal" and "effort" not in sent


def test_fewer_than_three_models_on_sale_stops_the_agents():
    with pytest.raises(ValueError, match="LEDGERSLAB_AGENTS_LAYER_MODELS"):
        agent_layer.agent_providers(ENV, budget(), Week({("xai", "grok-4.7"): (2.0, 6.0),
                                                         ("openai", "gpt-6.2-sol"): (2.0, 10.0)}))


def test_the_layers_week_and_openrouters_share_never_pass_the_weekly_budget():
    assert agent_layer.agent_providers(ENV, budget(), Week(ON_SALE, limit=250.0))
    with pytest.raises(ValueError, match="weekly limit"):
        agent_layer.agent_providers(ENV, budget(), Week(ON_SALE, limit=250.01))
    with pytest.raises(ValueError, match="agents_weekly_usd"):
        agent_layer.agent_providers(ENV, budget(agents=None), Week(ON_SALE))


def test_what_is_left_is_the_layers_own_count_over_every_run():
    layer = Week(ON_SALE)
    p = agent_layer.agent_providers(ENV, budget(), layer)[0]
    assert p.verify_cap() == 215.0 and agent_layer.week_used(p) == 30.0
    layer.spent = 245.0
    with pytest.raises(ProviderError, match="used up"):
        p.verify_cap()


@pytest.mark.parametrize("change", [{"limit": None}, {"limit": 260.0}, {"down": True}])
def test_a_week_that_cannot_be_verified_starts_no_work(change):
    layer = Week(ON_SALE)
    p = agent_layer.agent_providers(ENV, budget(), layer)[0]
    vars(layer).update(change)
    with pytest.raises(ProviderError, match="could not be verified"):
        p.verify_cap()


def test_while_the_layer_is_down_the_agents_wait_and_ask_nothing_else(openrouter):
    with pytest.raises(ProviderError, match="not answering.*nothing was spent"):
        agent_layer.agent_providers(ENV, budget(), Week(down=True), workforce=True)
    assert openrouter == []


def test_with_nothing_set_aside_for_openrouter_the_layer_may_hold_the_whole_week():
    assert agent_layer.agent_providers(ENV, budget(agents=0.0), Week(ON_SALE, limit=300.0))
    with pytest.raises(ValueError, match="weekly limit"):
        agent_layer.agent_providers(ENV, budget(agents=0.0), Week(ON_SALE, limit=300.01))


def test_big_teams_plan_and_claim_against_the_layers_week(monkeypatch):
    layer = Week(ON_SALE)
    monkeypatch.setattr("runtime.providers.no_redirect_transport", layer)
    ctx = SimpleNamespace(policy=BudgetPolicy(weekly_usd=300.0, agents_weekly_usd=50.0))
    store, env = Store(), {**ENV, "LEDGERSLAB_PAID_CALLS": "enabled"}
    make, team, left, *_ = elastic_cli._providers(ctx, store, 2.0, env)
    assert [v for v, _ in team] == ["openai", "x-ai", "moonshotai", "z-ai"] and left == 215.0
    assert make("x-ai", "x-ai/grok-4.7", "t", 1.0).complete("s", "hi").vendor == "x-ai"
    gate = elastic_cli._weekly_gate(ctx, store, env, live=lambda now: None)
    assert gate(SimpleNamespace(reserve_usd=215.0)) and not gate(SimpleNamespace(reserve_usd=215.5))


def test_the_towers_overall_budget_counts_what_the_layer_has_spent():
    budget_ = SimpleNamespace(control=SimpleNamespace(state=lambda: (None, {"budgets": {"overall": {"week": 100}}})))
    ctx = SimpleNamespace(policy=BudgetPolicy(weekly_usd=300.0, agents_weekly_usd=50.0))
    assert elastic_cli._tower_room(ctx, budget_, 215.0, lambda: 30.0) == 70.0
    assert elastic_cli._tower_room(ctx, budget_, 20.0) == 20.0         # an OpenRouter key: $30 of its $50 used


def test_preflight_checks_the_agents_route_for_free(monkeypatch):
    layer = Week({k: v for k, v in ON_SALE.items() if k[0] != "openai"})
    monkeypatch.setattr("runtime.providers.no_redirect_transport", layer)
    out, warnings, policy = [], [], BudgetPolicy(weekly_usd=300.0, agents_weekly_usd=50.0)
    preflight._agents(ENV, out, policy, warnings)
    assert out == [] and "openai/gpt-6.2-sol" in warnings[0] and not layer.paid
    layer.down = True
    preflight._agents(ENV, out, policy, warnings)
    assert "not answering" in out[0]
    assert "ajllm/z-ai/glm-5.4" in preflight._configured_models(ENV, [])


@pytest.mark.parametrize("name,times", [("ledgerslab", 1), ("elastic", 3), ("self-improve", 1), ("preflight", 1)])
def test_every_paid_agent_workflow_passes_the_settings(name, times):
    with open(f".github/workflows/{name}.yml") as f:
        text = f.read()
    for var in ("LEDGERSLAB_AGENTS_PROVIDER", "LEDGERSLAB_AGENTS_LAYER_MODELS"):
        assert text.count(f"{var}: ${{{{ vars.{var} }}}}") == times
    assert text.count("AJ_LLM_LAYER_KEY: ${{ secrets.AJ_LLM_LAYER_KEY }}") >= times


# ------------------------------------------------------------- the benchmark ---

@pytest.fixture
def bench(monkeypatch):
    real = agent_layer.layer_team

    def go(layer, qa=False, **env):
        monkeypatch.setattr(agent_layer, "layer_team", lambda e, b, **kw: real(e, b, layer, sleep=lambda s: None, **kw))
        setting = json.dumps({"on": True, "weekly_usd": 300, "agents_weekly_usd": 50})
        return agent_layer.bench_providers({**ENV, "LEDGERSLAB": setting, **env}, budget(5.0, None), qa=qa)
    return go


def test_the_benchmark_measures_the_models_the_agents_use(bench):
    layer = Week(ON_SALE)
    models = bench(layer)
    assert [p.model for p in models] == FOUR.split(",")
    models[0].complete("s", "hi")
    assert layer.paid[0]["purpose"] == "quadrahelm_bench" and models[0].verify_cap() == 215.0


def test_a_benchmark_thinks_as_hard_as_the_work_it_measures(bench, monkeypatch):
    assert {p.effort for p in bench(Week(ON_SALE))} == {None}                     # as the agents do
    assert {p.effort for p in bench(Week(ON_SALE), qa=True)} <= {"medium", "low"}  # as QA asks its reviewers to
    seen = []
    monkeypatch.setattr("runtime.pilot_spend.pilot_providers", lambda env, b, **kw: seen.append(kw) or [])
    agent_layer.bench_providers({}, budget())
    agent_layer.bench_providers({}, budget(), qa=True)
    assert seen == [{"bench": True}, {"bench": True, "qa": True}]


def test_a_benchmark_never_measures_by_another_route(bench, openrouter):
    with pytest.raises(ProviderError, match="not answering"):
        bench(Week(ON_SALE, down=True))
    with pytest.raises(ProviderError, match="can't sell these now: z-ai/glm-5.4"):
        bench(Week(SALE))
    assert not openrouter


def test_the_benchmark_keeps_openrouter_while_the_agents_do(monkeypatch):
    monkeypatch.setattr("runtime.pilot_spend.pilot_providers", lambda env, b, bench=False: ["openrouter", bench])
    assert agent_layer.bench_providers({}, budget()) == ["openrouter", True]


def test_no_workflow_hands_an_agent_a_model_companys_own_key():
    """Everything goes through the AJ LLM Layer; the OpenRouter key stays for outages."""
    from pathlib import Path
    flows = Path(__file__).resolve().parents[1] / ".github/workflows"
    for path in flows.glob("*.yml"):
        text = path.read_text()
        assert "secrets.OPENAI_API_KEY" not in text and "secrets.ANTHROPIC_API_KEY" not in text, path.name
        if "secrets.LEDGERSLAB_PILOT_OPENROUTER_KEY" in text:
            assert "secrets.AJ_LLM_LAYER_KEY" in text and "vars.LEDGERSLAB_AGENTS_PROVIDER" in text, path.name


@pytest.mark.parametrize("command", ["fanout", "lane"])
@pytest.mark.parametrize("answer, reason", [((503, b"private"), "HTTP 503"),
                                            (http.client.IncompleteRead(b"private"), "IncompleteRead"),
                                            (KeyError("a bug"), None)])
def test_big_teams_say_why_when_the_layer_is_down(tmp_path, command, answer, reason):
    """As the elastic workflow runs them: with stdout hidden, the reason must still be in the log."""
    asked = []

    def layer(method, *_):
        asked.append(method)
        if isinstance(answer, Exception):
            raise answer
        return answer
    job = {"job": "j", "sids": "s1", "usd": 5.0}
    signed = SimpleNamespace(plan=SimpleNamespace(nodes=[], budget_usd=5.0), jobs=[job], attempt=1, number=1, digest="d")
    args = SimpleNamespace(elastic_cmd=command, issue=1, out=str(tmp_path / "out"), plan="plan.json", job="j",
                           sids="s1", state=":memory:")
    log = io.StringIO()
    with pytest.MonkeyPatch.context() as m, redirect_stdout(io.StringIO()), redirect_stderr(log):
        for name, value in {**ENV, "LEDGERSLAB_PAID_CALLS": "enabled"}.items():
            m.setenv(name, value)
        m.setattr("runtime.providers.no_redirect_transport", layer)
        m.setattr(elastic_cli, "setup", lambda env, **kw: SimpleNamespace(
            policy=BudgetPolicy(weekly_usd=300.0, agents_weekly_usd=50.0)))
        for name, value in {"_dispatch": ("run", 1), "_issue": {"number": 1}, "_signed_plan": signed,
                            "_live": None, "_reserve": 1.0}.items():
            m.setattr(elastic_cli, name, lambda *a, value=value: value)
        if reason is None:              # a bug is not an outage: it must not pass for one
            with pytest.raises(KeyError):
                elastic_cli.cli(args)
            return
        assert elastic_cli.cli(args) == 2
    assert list(json.loads(log.getvalue())) == ["error"]
    assert f"not answering ({reason})" in log.getvalue() and "private" not in log.getvalue()
    assert set(asked) == {"GET"} and not (tmp_path / "out").exists()
