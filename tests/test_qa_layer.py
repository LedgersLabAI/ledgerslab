"""QA on exact models of the AJ LLM Layer: a stand-in Layer, nothing on the network."""
import base64
import json
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

import runtime.__main__ as m
from runtime import preflight, qa, qa_layer
from runtime.budget import Budget, BudgetPolicy
from runtime.providers import AJLayerProvider, ProviderError
from runtime.store import Store
from tests.test_qa import CHANGES, WS
from tests.test_qa_ajllm import AJ, GH, KEY, LOGIN, PASS, SECRET, URL, pr

MODELS = "openai/gpt-6.2-sol,x-ai/grok-4.7,moonshotai/kimi-k3.1-pro"
ENV = {"LEDGERSLAB_QA_PROVIDER": "ajllm", "AJ_LLM_LAYER_URL": URL, "AJ_LLM_LAYER_KEY": KEY,
       "LEDGERSLAB_QA_LAYER_MODELS": MODELS}
SALE = {("openai", "gpt-6.2-sol"): (2.0, 10.0), ("xai", "grok-4.7"): (2.0, 6.0),
        ("openrouter", "moonshotai/kimi-k3.1-pro"): (0.3, 8.0)}


class Layer:
    """The Layer's free endpoints and /v1/complete. ``replies``: one entry per paid
    call, a dict merged into the answer, or (status, body)."""

    def __init__(self, sale=SALE, limit=250.0, replies=(), down=False):
        self.sale, self.limit, self.replies, self.down = dict(sale), limit, list(replies), down
        self.paid, self.free = [], []

    def __call__(self, method, url, headers, body, timeout):
        path = urlsplit(url).path
        if method == "GET":
            self.free.append(path)
            if self.down:
                raise urllib.error.URLError("refused")
            if path == "/v1/limit":
                return 200, json.dumps({"week": "w", "weekly_limit_usd": self.limit}).encode()
            if path == "/v1/supermarket":
                q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
                rows = [{"provider": c, "model": n, "ready": True, "input_per_m": p[0], "output_per_m": p[1]}
                        for (c, n), p in self.sale.items() if c == q["provider"] and q["search"] in n]
                return 200, json.dumps({"models": rows}).encode()
            return 200, b'{"status": "ok"}'
        req = json.loads(base64.b64decode(body))
        self.paid.append(req)
        reply = self.replies.pop(0) if self.replies else {}
        if callable(reply):
            reply = reply(self)
        if isinstance(reply, tuple):
            return reply
        return 200, json.dumps({"text": PASS, "provider": req["providers"][0], "model": req["model"],
                                "finish_reason": "end", "usage": {"input_tokens": 100, "output_tokens": 50},
                                "cost_usd": 0.001, **reply}).encode()


def refusal(status, kind, *outcomes):
    return status, json.dumps({"error": kind, "message": "", "attempts": [{"outcome": o} for o in outcomes]}).encode()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)


def budget(weekly=300.0):
    return Budget(Store(), BudgetPolicy(total_usd=50.0, weekly_usd=weekly), enabled=True, env={}, prices={})


def team(layer, b=None, **env):
    return qa_layer.layer_team({**ENV, **env}, b or budget(), layer, sleep=lambda s: None)


def review(layer, providers=None, **kw):
    gh = GH([pr()])
    ctx = qa.Context(gh, LOGIN, SECRET, providers or team(layer).providers, {AJ}, **kw)
    return qa.run(ctx)[0], gh, ctx


# ------------------------------------------------------------------ off ---

def test_off_unless_both_settings_are_there():
    assert qa_layer.uses_exact_models(ENV)
    assert not qa_layer.uses_exact_models({**ENV, "LEDGERSLAB_QA_LAYER_MODELS": ""})
    assert not qa_layer.uses_exact_models({**ENV, "LEDGERSLAB_QA_PROVIDER": ""})


@pytest.mark.parametrize("bad", ["openai/a,x-ai/b", "openai/a,openai/b,x-ai/c", "openai/a,x-ai/b,unknown/c",
                                 "openai/a,x-ai/b,deepseek", "openai/a,x-ai/b,deepseek/", "openai/a,x-ai/b,z-ai/c d"])
def test_a_list_that_cannot_give_independent_reviewers_is_refused(bad):
    with pytest.raises(ValueError, match="LEDGERSLAB_QA_LAYER_MODELS"):
        qa_layer.parse_models(bad)


# ---------------------------------------------------------------- the team ---

def test_each_reviewer_is_one_exact_model_and_the_maker_counts_whoever_sells_it():
    layer, b = Layer(), budget()
    t = team(layer, b)
    assert [p.vendor for p in t.providers] == ["openai", "x-ai", "moonshotai"] and not t.left_out
    done = [p.complete("s", "hi") for p in t.providers]
    assert [(r["providers"], r["model"], r["data_class"], r["tier"]) for r in layer.paid] == [
        (["openai"], "gpt-6.2-sol", "non_personal", "standard"), (["xai"], "grok-4.7", "non_personal", "standard"),
        (["openrouter"], "moonshotai/kimi-k3.1-pro", "non_personal", "standard")]
    assert {r["effort"] for r in layer.paid} == {"medium"}     # or hidden thinking uses up the reply
    assert [d.vendor for d in done] == ["openai", "x-ai", "moonshotai"]


def test_a_resold_model_is_refused_when_the_reply_names_another():
    p = team(Layer(replies=[{"model": "moonshotai/kimi-k3"}])).providers[2]
    with pytest.raises(ProviderError):
        p.complete("s", "hi")


def test_the_reservation_covers_both_tries_at_that_models_price():
    b = budget()
    team(Layer(), b)
    assert b.price("ajllm", "x-ai/grok-4.7") == (4.0, 36.0)       # xAI bills its thinking on top
    assert b.price("ajllm", "moonshotai/kimi-k3.1-pro") == (0.6, 16.0)


def test_the_maker_is_replaced_by_openrouter_inside_the_layer_and_a_missing_model_is_named():
    sale = {k: v for k, v in SALE.items() if k[0] != "openai"}
    sale["openrouter", "openai/gpt-6.2-sol"] = (2.0, 10.0)
    t = team(Layer(sale))
    assert t.providers[0].vendor == "openai" and t.providers[0].reseller == "openrouter"
    t = team(Layer({k: v for k, v in SALE.items() if k[0] != "openai"}))
    assert t.left_out == ["openai/gpt-6.2-sol"] and len(t.providers) == 2
    with pytest.raises(ValueError, match="too few"):
        team(Layer({("xai", "grok-4.7"): (2.0, 6.0)}))


def test_a_maker_without_a_medium_effort_is_asked_for_low():
    layer = Layer({**SALE, ("deepseek", "deepseek-v4-pro"): (1.32, 3.96)})
    for p in team(layer, LEDGERSLAB_QA_LAYER_MODELS=MODELS + ",deepseek/deepseek-v4-pro").providers:
        p.complete("s", "hi")
    assert [r["effort"] for r in layer.paid] == ["medium", "medium", "medium", "low"]


def test_a_fixer_thinks_less_on_each_turn_and_reviewers_as_before():
    layer = Layer()
    gh = GH([pr()])
    providers = team(layer).providers
    seen = []

    class Stop(Exception):
        pass

    def make_agent(provider, ws):
        seen.append(provider)
        provider.chat("s", [{"role": "user", "content": "fix"}], 100)
        raise Stop
    ctx = qa.Context(gh, LOGIN, SECRET, providers, {AJ}, qa_fixes=True, make_agent=make_agent,
                     make_ws=lambda branch: WS(gh, 7))
    layer.replies = [{"text": CHANGES}]
    qa.run(ctx)
    qa.run(ctx)
    assert seen and [r["effort"] for r in layer.paid][:2] == ["medium", "low"]
    assert all(p.effort == "medium" for p in providers)          # a copy: the next review is unchanged
    low = qa_layer.for_turns(providers[0])
    assert all(getattr(low, k) is getattr(providers[0], k) for k in ("budget", "watch", "_last"))
    same = providers[0]
    same.effort = None
    assert qa_layer.for_turns(same) is same                      # the maker's own default is left alone


def test_a_model_without_a_price_is_left_out():
    assert team(Layer({**SALE, ("xai", "grok-4.7"): (None, 6.0)})).left_out == ["x-ai/grok-4.7"]


@pytest.mark.parametrize("limit", [None, 0, True, 301.0])
def test_nothing_starts_without_a_weekly_limit_the_layer_enforces(limit):
    with pytest.raises(ValueError, match="weekly limit"):
        team(Layer(limit=limit))


# --------------------------------------------------------- another steps in ---

def test_a_cut_off_reply_brings_in_another_companys_model():
    layer = Layer(replies=[{"text": '{"verdict": "pa', "finish_reason": "max_tokens"}])
    out, gh, _ = review(layer)
    assert out["status"] == "reviewed: qa:pass"
    assert len({r["model"] for r in layer.paid}) == 2


def test_a_failed_model_brings_in_another_companys_model():
    layer = Layer(replies=[refusal(502, "unavailable", "unavailable", "unavailable")])
    out, *_ = review(layer)
    assert out["status"] == "reviewed: qa:pass" and len(layer.paid) == 2


@pytest.mark.parametrize("kind,outcomes,free", [
    ("quota", ["quota"], True), ("not_configured", ["skipped:not_configured"], True), ("app_limit", [], True),
    ("quota", ["timeout", "quota"], False), ("timeout", ["timeout", "timeout"], False),
    ("unavailable", ["unavailable"], False)])
def test_only_a_refusal_no_model_answered_is_free(kind, outcomes, free):
    b = budget()
    with pytest.raises(ProviderError) as e:
        team(Layer(replies=[refusal(502, kind, *outcomes)]), b).providers[0].complete("s", "hi")
    assert e.value.possibly_billed is not free and (b.spent() == 0) is free
    assert qa.refused_payment(e.value) is (kind == "quota")          # that company's account alone is empty


# ------------------------------------------ a maker whose account can't pay ---

BOTH = [("openai", "gpt-6.2-sol"), ("openrouter", "openai/gpt-6.2-sol")]


def both():
    layer = Layer()
    layer.sale = {**layer.sale, BOTH[0]: (1.0, 10.0), BOTH[1]: (2.0, 5.0)}
    return layer


def asked(layer):
    return [(r["providers"][0], r["model"]) for r in layer.paid]


@pytest.mark.parametrize("kind", ["quota", "auth", "not_configured"])
def test_the_same_model_is_bought_through_openrouter_when_its_makers_account_cannot_pay(monkeypatch, kind):
    """The Layer lists a model as ready while its maker is out of credit, so a build of #356 asked
    DeepSeek three times over 30 minutes, and OpenRouter, inside the Layer, was never asked."""
    layer, b = both(), budget()
    gpt = team(layer, b).providers[0]
    assert b.prices[("ajllm", "openai/gpt-6.2-sol")] == (4.0, 20.0)             # the dearer of the two, twice
    layer.replies = [refusal(402, kind, f"skipped:cooling_down:{kind}")]
    done = gpt.complete("s", "hi")
    assert asked(layer) == BOTH and done.vendor == gpt.vendor == "openai"     # still judged as its maker's
    rows = b.store.db.execute("SELECT status, actual_usd FROM spend").fetchall()
    assert [tuple(r) for r in rows] == [("settled", 0.001)]                    # one call, one charge
    gpt.complete("s", "hi")
    assert asked(layer)[2:] == BOTH[1:]                                        # the maker rests meanwhile
    clock = qa_layer.time.monotonic() + 601
    monkeypatch.setattr("runtime.providers.time.monotonic", lambda: clock)
    gpt.complete("s", "hi")
    assert asked(layer)[3:] == BOTH[:1]


@pytest.mark.parametrize("reply", [refusal(402, "quota", "timeout", "quota"), refusal(402, "app_limit"),
                                   refusal(400, "too_costly", "too_costly"), refusal(504, "timeout", "timeout")])
def test_nothing_else_moves_a_call_to_openrouter(reply):
    """A try that may have been billed, and the Layer's own limits, are not the maker's empty account."""
    layer = both()
    gpt = team(layer).providers[0]
    layer.replies = [reply] * 4
    with pytest.raises(ProviderError):
        gpt.complete("s", "hi")
    assert set(asked(layer)) == {BOTH[0]}


def test_when_openrouter_cannot_pay_either_the_call_fails_and_costs_nothing():
    layer, b = both(), budget()
    gpt = team(layer, b).providers[0]
    layer.replies = [refusal(402, "quota", "quota")] * 2
    with pytest.raises(ProviderError) as e:
        gpt.complete("s", "hi")
    assert asked(layer) == BOTH and e.value.possibly_billed is False
    assert qa.refused_payment(e.value) and qa.payer(e.value) == "OpenRouter"        # the last one asked
    assert b.spent() == 0


def test_a_fixers_turns_stay_calm_on_either_route():
    layer = both()
    layer.replies = [refusal(402, "quota", "quota")]
    qa_layer.for_turns(team(layer).providers[0]).complete("s", "hi")
    assert [r["effort"] for r in layer.paid] == ["low", "low"]


# ------------------------------------------------- one route, and no other ---

@pytest.mark.parametrize("down", [Layer(down=True), lambda *a: (503, b"")])
def test_while_the_layer_is_down_qa_waits_and_asks_nothing_else(monkeypatch, down):
    monkeypatch.setattr("runtime.pilot_spend.pilot_providers", pytest.fail)
    with pytest.raises(ProviderError, match="not answering.*nothing was spent.*later run"):
        m.qa_providers({**ENV, "LEDGERSLAB_PILOT_OPENROUTER_KEY": "k"}, budget(), transport=down)
    assert len(m.qa_providers(ENV, budget(), transport=Layer())) == 3


def test_a_refused_key_is_for_a_person_to_settle():
    with pytest.raises(ValueError, match="refused AJ_LLM_LAYER_KEY"):
        m.qa_providers(ENV, budget(), transport=lambda *a: (401, b"{}"))


def test_once_the_agents_use_the_layer_too_the_openrouter_key_is_never_read():
    """A revoked or exhausted key left in the settings must not stop QA; its share stays set aside."""
    env = {**ENV, "LEDGERSLAB_AGENTS_PROVIDER": "ajllm", "LEDGERSLAB_AGENTS_LAYER_MODELS": MODELS,
           "LEDGERSLAB_PILOT_OPENROUTER_KEY": "sk-or-v1-revoked"}
    b = Budget(Store(), BudgetPolicy(weekly_usd=300.0, agents_weekly_usd=50.0), enabled=True, env={}, prices={})
    assert m.qa_carry(env, b, GH([]), LOGIN, SECRET, transport=pytest.fail) == 50.0
    with pytest.raises(ValueError, match="label"):       # while the agents still use it, it is checked
        m.qa_carry({**env, "LEDGERSLAB_AGENTS_PROVIDER": ""}, b, GH([]), LOGIN, SECRET, transport=pytest.fail)


@pytest.mark.parametrize("key", ["", "sk-or-v1-revoked"])
def test_preflight_needs_no_openrouter_key_once_nothing_uses_it(monkeypatch, key):
    monkeypatch.setattr("runtime.pilot_spend.urllib_transport", pytest.fail)
    env = {**ENV, "LEDGERSLAB_AGENTS_PROVIDER": "ajllm", "LEDGERSLAB_AGENTS_LAYER_MODELS": MODELS,
           "LEDGERSLAB_PILOT_OPENROUTER_KEY": key}
    out, warnings = [], []
    preflight._openrouter_key(env, out, 50.0, warnings=warnings, weekly=300.0)
    assert out == [] and any("can be 0" in w for w in warnings)
    assert any("can be deleted" in w for w in warnings) is bool(key)
    assert not any(m_.startswith("openrouter/") for m_ in preflight._configured_models(env, ["openai/x"]))
    for off in ("LEDGERSLAB_AGENTS_PROVIDER", "LEDGERSLAB_QA_PROVIDER"):     # either one still on OpenRouter needs it
        assert preflight._uses_openrouter({**env, off: ""})
        assert "openrouter/openai/x" in preflight._configured_models({**env, off: ""}, ["openai/x"])


def test_the_layer_gets_time_to_wake():
    layer, waits = Layer(down=True), []

    def wake(seconds):
        waits.append(seconds)
        layer.down = len(waits) < 2
    assert len(qa_layer.layer_team(ENV, budget(), layer, sleep=wake).providers) == 3


def test_a_layer_that_stops_midway_is_not_asked_again_in_this_pass():
    def goes(layer):
        layer.down = True
        return refusal(502, "unavailable")
    layer = Layer(replies=[goes])
    out, *_ = review(layer)
    assert "deferred" in out["status"] and len(layer.paid) == 1


# ------------------------------------------------------- private code, checks ---

def test_private_repositories_ignore_this_list():
    from runtime import qa_repos
    ps = qa_repos.layer_providers(ENV, budget(), "code", Layer())
    assert [p.pin for p in ps] == list(qa_repos.PRIVATE_VENDORS)
    assert all(p.model_pin is None and p.reseller is None and p.data_class == "code" for p in ps)


def test_a_reseller_must_sell_the_pinned_vendors_model():
    with pytest.raises(ValueError):
        AJLayerProvider(URL, budget(), pin="openai", model_pin="x-ai/grok-4.7", reseller="openrouter", api_key=KEY)
    with pytest.raises(ValueError):
        AJLayerProvider(URL, budget(), pin="openai", listed_as="openai/x", api_key=KEY)


def test_preflight_checks_the_list_for_free_and_names_what_is_missing(monkeypatch):
    layer = Layer({k: v for k, v in SALE.items() if k[0] != "openai"})
    monkeypatch.setattr("runtime.providers.no_redirect_transport", layer)
    monkeypatch.setattr("runtime.pilot_spend.urllib_transport", layer)
    out, warnings = [], []
    preflight._layer(ENV, out, 300.0, warnings)
    assert out == [] and "openai/gpt-6.2-sol" in warnings[0] and not layer.paid
    layer.limit = None
    preflight._layer(ENV, out, 300.0, warnings)
    assert "weekly limit" in out[0]
    assert "ajllm/x-ai/grok-4.7" in preflight._configured_models(ENV, [])


def test_both_workflows_pass_the_setting():
    for name in ("ledgerslab", "preflight"):
        with open(f".github/workflows/{name}.yml") as f:
            assert "LEDGERSLAB_QA_LAYER_MODELS: ${{ vars.LEDGERSLAB_QA_LAYER_MODELS }}" in f.read()


@pytest.mark.rule("QH-5")
def test_the_apps_own_weekly_limit_ends_the_pass_and_blames_no_model():
    layer = Layer(replies=[refusal(402, "app_limit")])
    out, gh, ctx = review(layer)
    assert out["status"] == f"deferred: {qa.LAYER_WEEK}" and len(layer.paid) == 1
    assert qa.misses([qa.records(gh, 7, LOGIN, SECRET)], 1000.0) == {}
    assert "qa:needs-human" not in json.dumps(out)


def test_one_companys_empty_account_is_not_the_apps_limit():
    layer = Layer(replies=[refusal(402, "quota", "quota")])
    out, gh, ctx = review(layer)
    assert out["status"] == "reviewed: qa:pass" and len(layer.paid) == 2


def test_grok_is_reserved_with_the_room_its_seller_can_bill_for_hidden_thinking():
    for seller in (("xai", "grok-4.7"), ("openrouter", "x-ai/grok-4.7")):
        sale = {k: v for k, v in SALE.items() if "grok" not in k[1]} | {seller: (2.0, 6.0)}
        b = budget()
        team(Layer(sale), b)
        assert b.prices[("ajllm", "x-ai/grok-4.7")] == (4.0, 36.0)
        assert 36.0 * 16_000 > qa_layer.PINNED_ATTEMPTS * 6.0 * 31_202     # the most one reply was billed for
        assert b.prices[("ajllm", "openai/gpt-6.2-sol")] == (4.0, 20.0)


def test_the_apps_limit_starts_no_other_pull_request_and_says_where_to_raise_it():
    layer = Layer(replies=[refusal(402, "app_limit", "timeout")])      # a try may have been billed: a note is left
    gh = GH([pr(), pr(n=8, head="b" * 40)])
    out = qa.run(qa.Context(gh, LOGIN, SECRET, team(layer).providers, {AJ}))
    assert [r["pr"] for r in out] == [7] and len(layer.paid) == 1
    said = " ".join(gh.bodies())
    assert "raises that limit on the AJ LLM Layer" in said and "in OpenRouter" not in said
