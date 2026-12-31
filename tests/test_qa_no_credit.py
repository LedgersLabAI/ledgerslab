"""An account out of credit (OpenRouter's HTTP 402) is not a model's failure (31 Dec 2026)."""
from types import SimpleNamespace

import pytest

from runtime import qa
from runtime.providers import ProviderError
from tests.test_qa import CHANGES, GH, HEAD2, LOGIN, PASS, RESOLVED, SECRET, Memory, Model, ctx, pr


def refused(status=402, name="openrouter", billed=None):
    error = ProviderError(f"{name} HTTP {status} ({status})")
    error.status, error.possibly_billed, error.billed_usd = status, True, billed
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
    assert "no credit" in gh.all_bodies()[-1] and "Top up the account" in gh.all_bodies()[-1]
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
    assert "HTTP 402" in gh.all_bodies()[-1] and "not sent" not in gh.all_bodies()[-1]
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


@pytest.mark.parametrize("error", [refused(403), refused(502), refused(name="aj-llm-layer"),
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
            return ((402, b'{"error": {"code": 402, "message": "long text"}}') if method == "POST"
                    else super().__call__(method, url, *rest))
    with pytest.raises(ProviderError) as caught:
        pilot_providers(ENV, budget(), Refuses(), qa=True)[0].complete("s", "code")
    assert qa.no_credit(caught.value) and not qa.no_credit(SimpleNamespace(status=402))
