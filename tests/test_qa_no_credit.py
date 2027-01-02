"""A payment OpenRouter refuses is not a model's failure (31 Dec 2026)."""
from types import SimpleNamespace

import pytest

from runtime import qa
from runtime.providers import ProviderError
from tests.test_qa import CHANGES, GH, HEAD2, LOGIN, PASS, RESOLVED, SECRET, Memory, Model, ctx, pr


def refused(status=402, name="openrouter", billed=None, limit="openrouter_key_limit"):
    error = ProviderError(f"{name} HTTP {status} ({status})")
    error.status, error.possibly_billed, error.billed_usd = status, True, billed
    error.limit = limit
    return error


def last(gh, n=7):
    return qa.records(gh, n, LOGIN, SECRET)[-1]


@pytest.mark.rule("QH-5")
def test_a_review_refused_for_credit_asks_nobody_else_and_blames_nobody():
    gh, spare, memory = GH([pr(), pr(n=8, head=HEAD2)]), Model("x-ai", [PASS, PASS]), Memory()
    c = ctx(gh, [Model("openai", error=refused()), spare], memory=memory)
    c.ranking = ["openai", "x-ai"]
    assert qa.run(c) == [{"pr": 7, "status": f"deferred: {qa.NO_CREDIT}"}]      # the second one is not started
    record = last(gh)
    assert record["kind"] == "release" and record["reason"] == "budget" and record["counted_usd"] > 0
    assert spare.calls == [] and memory.recorded == [] and gh.comments.get(8) is None
    assert qa.misses([qa.records(gh, 7, LOGIN, SECRET)], 1000.0) == {}
    assert "spending limit used up" in gh.all_bodies()[-1] and "raises that limit" in gh.all_bodies()[-1]
    # Not paid for again until the wait is over, then by the same vendor.
    c.providers[0].error, c.providers[0].replies = None, [PASS]
    assert qa.run(c, only=7)[0]["status"] == "waiting for the budget" and spare.calls == []
    c.clock = lambda: 1000.0 + qa.BUDGET_WAIT_S
    assert qa.run(c, only=7)[0] == {"pr": 7, "status": "reviewed: qa:pass", "vendor": "openai"}


def test_a_proven_charge_is_what_a_refused_review_counts():
    gh = GH([pr()])
    qa.run(ctx(gh, [Model("openai", error=refused(billed=0.0))]))
    assert last(gh)["counted_usd"] == 0


def test_a_fix_refused_for_credit_keeps_its_vendor_and_starts_no_other():
    gh = GH([pr(), pr(n=8, head=HEAD2)])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES]), Model("x-ai")],
            fixer_kw={"boom": refused(), "call_first": True})
    qa.run(c, only=7)
    assert [r["status"] for r in qa.run(c)] == [f"deferred: {qa.NO_CREDIT}"]
    cut, first = last(gh), c.made["fixer_vendor"]
    assert cut["kind"] == "fix" and cut["stopped"] and cut["reason"] == "budget" and cut["counted_usd"] > 0
    assert "spending limit" in gh.all_bodies()[-1] and "not sent" not in gh.all_bodies()[-1]
    assert qa.run(c, only=7)[0]["status"] == "waiting for the budget"
    c.clock, c.made["fixer_vendor"] = (lambda: 1000.0 + qa.BUDGET_WAIT_S), None
    c.max_rounds = 1                              # the refused one was no round of fixing
    qa.run(c, only=7)
    assert c.made["fixer_vendor"] == first and last(gh)["round"] == 1


def test_a_sign_off_refused_for_credit_waits_too():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES, RESOLVED]), Model("x-ai", error=refused())])
    qa.run(c)
    qa.run(c)
    gh.prs[7]["head"]["sha"] = HEAD2
    assert qa.run(c)[0].get("signoff")
    assert qa.run(c)[0]["status"] == f"deferred: {qa.NO_CREDIT}"
    assert qa.run(c)[0]["status"] == "waiting for the budget"


@pytest.mark.parametrize("error", [refused(403, limit=""), refused(limit=""), refused(limit="openrouter_credits"), refused(502), refused(name="aj-llm-layer"),
                                   type("Other", (Exception,), {"status": 402})("openrouter HTTP 402")])
def test_any_other_refusal_still_moves_to_the_next_vendor(error):
    error.possibly_billed = True
    c = ctx(GH([pr()]), [Model("openai", error=error), Model("x-ai", [PASS])])
    c.ranking = ["openai", "x-ai"]
    assert qa.run(c)[0] == {"pr": 7, "status": "reviewed: qa:pass", "vendor": "x-ai"}


def test_the_real_refusal_is_recognised(monkeypatch):
    from runtime.pilot_spend import pilot_providers
    from tests.test_qa_no_storage_round import ENV, OpenRouter, budget
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")

    class Refuses(OpenRouter):
        def __call__(self, method, url, *rest):
            return ((402, b'{"error": {"code": 402, "message": "long text",'
                          b' "metadata": {"limit_source": "openrouter_key_limit"}}}') if method == "POST"
                    else super().__call__(method, url, *rest))
    with pytest.raises(ProviderError) as caught:
        pilot_providers(ENV, budget(), Refuses(), qa=True)[0].complete("s", "code")
    assert qa.no_credit(caught.value) and qa.refused_payment(caught.value) and not qa.no_credit(SimpleNamespace(status=402))


@pytest.mark.parametrize("limit", ["openrouter_workspace_budget", "openrouter_guardrail_budget"])
def test_a_budget_named_in_a_403_stops_the_pass_too(limit):
    spare = Model("x-ai", [PASS])
    c = ctx(GH([pr()]), [Model("openai", error=refused(403, limit=limit)), spare])
    c.ranking = ["openai", "x-ai"]
    assert qa.run(c)[0]["status"] == f"deferred: {qa.NO_CREDIT}" and spare.calls == []


DEAR = "openrouter_credits"


def test_a_sign_off_too_dear_for_every_third_vendor_waits_for_no_person():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES, RESOLVED]), Model("x-ai", error=refused(limit=DEAR, billed=0.0))])
    qa.run(c)
    qa.run(c)
    gh.prs[7]["head"]["sha"] = HEAD2
    assert qa.run(c)[0].get("signoff")
    assert qa.run(c)[0]["status"].startswith("deferred")
    assert qa.run(c)[0]["status"] == "waiting for the budget"


def test_a_review_too_dear_goes_to_the_next_vendor_and_is_no_miss():
    gh, memory = GH([pr()]), Memory()
    c = ctx(gh, [Model("openai", error=refused(limit=DEAR)), Model("x-ai", [PASS])], memory=memory)
    c.ranking = ["openai", "x-ai"]
    assert qa.run(c)[0]["vendor"] == "x-ai" and memory.recorded == []
    history = qa.records(gh, 7, LOGIN, SECRET)
    assert [r["reason"] for r in history if r["kind"] == "attempt"] == ["payment"]
    assert qa.misses([history, history], 1000.0) == {}


def test_when_every_vendor_is_refused_payment_the_head_waits_and_is_not_parked():
    gh = GH([pr()])
    models = [Model("openai", error=refused(limit=DEAR)), Model("x-ai", error=refused(limit=DEAR))]
    c = ctx(gh, models)
    assert qa.run(c)[0]["status"].startswith("deferred")
    said = len(gh.all_bodies())
    assert qa.run(c)[0]["status"] == "waiting for the budget" and len(gh.all_bodies()) == said
    for m in c.providers:
        m.error, m.replies = None, [PASS]
    c.clock = lambda: 1000.0 + qa.PAYMENT_WAIT_S
    assert qa.run(c)[0]["status"] == "reviewed: qa:pass"


def test_a_fix_too_dear_goes_to_another_vendor_and_is_no_round():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES]), Model("x-ai"), Model("z-ai")],
            fixer_kw={"boom": refused(limit=DEAR), "call_first": True})
    c.max_rounds = 1
    qa.run(c)
    fixers = []
    for _ in range(3):
        assert qa.run(c)[0]["status"] == "fix error"
        fixers.append(c.made["fixer_vendor"])
        assert last(gh)["reason"] == "payment" and last(gh)["round"] == 1
    assert set(fixers) == {"anthropic", "x-ai", "z-ai"}, fixers      # everyone but the reviewer, once each
    assert qa.run(c)[0]["status"] == "waiting for the budget"       # nobody else is left, and nobody is parked
    c.clock = lambda: 1000.0 + qa.PAYMENT_WAIT_S
    assert qa.run(c)[0]["status"] == "fix error"


def empty_account():
    error = ProviderError("ajllm HTTP 503 (quota)")
    error.status, error.possibly_billed, error.limit = 503, False, "company_credit"
    return error


@pytest.mark.parametrize("call_first", [True, False])
def test_a_fixer_whose_company_is_out_of_credit_hands_over_to_another(call_first):
    """DeepSeek's account ran dry in the middle of a good fix, and QA stopped for six hours (#466)."""
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES]), Model("x-ai"), Model("z-ai")],
            fixer_kw={"boom": empty_account(), "call_first": call_first})
    c.max_rounds = 1
    qa.run(c)
    fixers = []
    for _ in range(3):
        assert qa.run(c)[0]["status"] == "fix error"
        fixers.append(c.made["fixer_vendor"])
        cut = last(gh)
        assert cut["reason"] == "payment" and cut["round"] == 1
        assert (cut["counted_usd"] > 0) is call_first          # what was paid stays; a refusal adds nothing
        assert "its own company refused payment" in gh.all_bodies()[-1]
    assert set(fixers) == {"anthropic", "x-ai", "z-ai"}
    assert qa.run(c)[0]["status"] == "waiting for the budget"       # nobody left, and nobody is parked
    c.clock = lambda: 1000.0 + qa.PAYMENT_WAIT_S
    assert qa.run(c)[0]["status"] == "fix error"


@pytest.mark.parametrize("call_first", [True, False])
def test_a_fixer_refused_payment_may_still_sign_off(call_first):
    """Nothing it wrote was pushed, so it stays independent (Grok on #472, N1)."""
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES, RESOLVED]), Model("x-ai", [PASS]), Model("z-ai")],
            fixer_kw={"boom": empty_account(), "call_first": call_first})
    c.ranking = ["openai", "x-ai", "z-ai", "anthropic"]
    qa.run(c)
    assert qa.run(c)[0]["status"] == "fix error"
    refused_one = last(gh)["fixer_vendor"]
    assert refused_one not in qa.fixed_by(qa.records(gh, 7, LOGIN, SECRET))
    for how in ({"ok": False, "pushed": None}, {"ok": False, "pushed": "a" * 40}, {"ok": True, "pushed": "a" * 40}):
        assert (qa.fixed_by([{"fixer_vendor": "x-ai", "reason": "payment", **how}]) == set()) is (not how["pushed"])


def test_a_free_refusal_gives_back_the_place_in_the_pass():
    gh, seen = GH([pr()]), []
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES])], fixer_kw={"boom": empty_account()})
    c.max_prs = 1
    qa.run(c)
    say = c.say
    c.say = lambda *a, **k: (seen.append(set(c.taken)) if "refused payment" in a[1] else None, say(*a, **k))[1]
    c.taken.clear()
    assert qa.step(c, gh.prs[7])["status"] == "fix error"
    assert seen == [set()]


@pytest.mark.parametrize("signoff", [False, True])
def test_a_reviewer_out_of_credit_is_not_blamed_when_it_may_have_been_billed(signoff):
    gh, memory, error = GH([pr()]), Memory(), empty_account()
    error.possibly_billed = True
    c = ctx(gh, [Model("openai", error=error)], memory=memory)
    spend = qa.Spend(1.0)
    qa._call_failed(c, 7, pr()["head"]["sha"], c.providers[0], error, 0.5, spend, signoff)
    assert last(gh)["reason"] == "payment" and last(gh)["counted_usd"] == 0.5
    assert not c.missed.get("openai") and qa.misses([qa.records(gh, 7, LOGIN, SECRET)] * 2, 1000.0) == {}


def test_a_fixer_that_cannot_start_lets_the_next_company_try():
    def down():
        error = ProviderError("ajllm HTTP 503 (not_configured)")
        error.status, error.possibly_billed = 503, False
        return error
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES]), Model("x-ai")], fixer_kw={"boom": down()})
    qa.run(c)
    fixers = []
    for _ in range(2):
        assert qa.run(c)[0]["status"].startswith("deferred: the fixer could not start")
        fixers.append(c.made["fixer_vendor"])
    assert set(fixers) == {"anthropic", "x-ai"}
    assert qa.run(c)[0]["status"] == "waiting for the budget" and qa.fixer_left(c, gh.prs[7])


def test_the_layers_own_limits_still_stop_every_vendor():
    error = empty_account()
    error.limit = "layer_app_week"
    assert qa.no_credit(error) and not qa.refused_payment(error)


def test_a_run_that_ends_with_an_error_says_why_in_its_log(caplog):
    import inspect

    from runtime import __main__ as m
    m.qa_ended_badly("GitHubError: " + "x" * 500)
    assert "QA ended with an error: GitHubError: xxx" in caplog.text and len(caplog.messages[-1]) < 250
    assert inspect.getsource(m.cmd_qa).count("qa_ended_badly(") == 2
