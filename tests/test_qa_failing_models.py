"""What #358 taught (31 Dec 2026): ten review requests over two heads, no review, and
$2.61 counted where $0.36 was known. A vendor that keeps failing is asked last, and a
refused request counts what the key shows, not its worst case."""
import json

import pytest

from runtime import qa
from runtime.pilot_spend import pilot_providers
from runtime.providers import ProviderError, ReplyTimeout
from tests.test_qa import GH, LOGIN, PASS, SECRET, Model, ctx, pr
from tests.test_qa_no_storage_round import ENV, OpenRouter, budget


def failed(kind=ProviderError, text="openrouter HTTP 502 (upstream)"):
    error = kind(text)
    error.possibly_billed = True
    return error


def asked(gh, vendor):
    """The pull requests on which this vendor was asked and gave nothing."""
    return [n for n in sorted(gh.prs) for r in qa.records(gh, n, LOGIN, SECRET)
            if r["kind"] == "attempt" and r["vendor"] == vendor]



# ------------------------------------------------- who is asked first ---

def test_what_happened_on_358_is_not_repeated_on_the_next_version():
    gpt, grok = Model("openai", error=failed()), Model("x-ai", error=failed(ReplyTimeout, "no answer"))
    kimi = Model("moonshotai", [PASS, PASS, PASS])
    gh = GH([pr(7), pr(8), pr(9)])
    c = ctx(gh, [Model("anthropic"), gpt, grok, kimi])
    out = qa.run(c)
    assert [o["status"] for o in out] == ["reviewed: qa:pass"] * 3
    assert asked(gh, "openai") == asked(gh, "x-ai") == [7, 8]          # the third went straight to the one that answers


def test_a_later_pass_remembers_from_the_signed_records():
    gpt, kimi = Model("openai", error=failed()), Model("moonshotai", [PASS] * 3)
    gh = GH([pr(7), pr(8)])
    qa.run(ctx(gh, [Model("anthropic"), gpt, kimi]))
    gh.prs[9] = pr(9)
    out = qa.run(ctx(gh, [Model("anthropic"), gpt, kimi]))            # a new pass, nothing in memory
    assert out[-1]["status"] == "reviewed: qa:pass" and asked(gh, "openai") == [7, 8]


def test_a_failing_vendor_is_still_asked_when_nobody_else_is_left():
    gpt = Model("openai", [PASS])
    c = ctx(GH([pr()]), [Model("anthropic"), gpt])
    c.missed["openai"] = 9
    assert qa.run(c)[0]["status"] == "reviewed: qa:pass" and len(gpt.calls) == 1
    assert "openai" not in c.missed                                   # one answer, and its place is back


def test_a_failing_reviewer_does_not_keep_the_right_to_check_the_fix():
    models = [Model("openai"), Model("x-ai"), Model("z-ai")]
    assert [m.vendor for m in qa.failing_last(models, {"openai": 2, "x-ai": 1})] == ["x-ai", "z-ai", "openai"]


def rec(kind, vendor, at):
    return {"kind": kind, "vendor" if kind == "attempt" else "qa_vendor": vendor, "at": at}


def test_misses_count_back_to_the_last_answer_and_expire():
    now = 1e6
    a = [rec("attempt", "openai", now - 30), rec("review", "x-ai", now - 20), rec("attempt", "x-ai", now - 40)]
    b = [rec("attempt", "openai", now - 10), rec("attempt", "z-ai", now - qa.MISS_WINDOW_S - 1),
         {"kind": "attempt", "vendor": "deepseek"}, {"kind": "attempt", "vendor": "deepseek", "at": True}]
    assert qa.misses([a, b], now) == {"openai": 2}
    assert qa.misses([[rec("review", "openai", now - 50), *a]], now) == {"openai": 1}


def test_a_request_that_was_never_sent_is_not_a_miss():
    unsent = failed()
    unsent.possibly_billed = False
    c = ctx(GH([pr()]), [Model("anthropic"), Model("openai", error=unsent), Model("x-ai", [PASS])])
    qa.run(c)
    assert c.missed == {}


# ------------------------------------------------- what a refusal costs ---

class Key(OpenRouter):
    """Refuses every paid call; the key's weekly usage moves by ``rise`` meanwhile."""

    def __init__(self, status=403, rise=0.0, broken=False):
        super().__init__()
        self.status, self.rise, self.broken, self.refused = status, rise, broken, False

    def __call__(self, method, url, *rest):
        if method == "POST":
            self.refused = True
            return self.status, b'{"error": {"code": "blocked"}}'
        status, body = super().__call__(method, url, *rest)
        if self.refused and url.endswith("/key"):
            if self.broken:
                return 500, b""
            data = json.loads(body)
            data["data"]["usage_weekly"] += self.rise
            return status, json.dumps(data).encode()
        return status, body


def refused(monkeypatch, transport):
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    ledger = budget()
    gpt = pilot_providers(ENV, ledger, transport, qa=True)[0]
    gpt.sleep = lambda s: None
    with pytest.raises(ProviderError) as caught:
        gpt.complete("s", "code")
    return caught.value, ledger, gpt


def test_a_refusal_the_key_was_not_charged_for_costs_nothing(monkeypatch):
    error, ledger, gpt = refused(monkeypatch, Key())
    assert error.billed_usd == 0 and ledger.spent() == 0 and gpt.in_flight.held() == 0
    assert error.possibly_billed is True                              # it was sent, so it is still recorded


def test_a_refusal_counts_what_the_key_shows_and_never_more_than_its_worst_case(monkeypatch):
    error, ledger, _ = refused(monkeypatch, Key(rise=1e-6))
    assert error.billed_usd == pytest.approx(1e-6) and ledger.spent() == pytest.approx(1e-6)
    much, full, _ = refused(monkeypatch, Key(rise=5.0))               # another agent's spending at the same moment
    assert 0 < much.billed_usd < 5.0 and full.spent() == pytest.approx(much.billed_usd)


@pytest.mark.parametrize("transport", [Key(status=502), Key(status=408), Key(broken=True), Key(rise=-0.5)])
def test_anything_less_certain_still_counts_in_full(monkeypatch, transport):
    """The call may have run, the key can't be read, or a new week began: unknown, never $0."""
    error, ledger, gpt = refused(monkeypatch, transport)
    assert getattr(error, "billed_usd", None) is None and ledger.spent() > 0 and gpt.in_flight.held() > 0


def test_a_free_refusal_leaves_the_pull_request_its_whole_allowance():
    error = failed(text="openrouter HTTP 403 (blocked)")
    error.billed_usd = 0.0
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", error=error), Model("x-ai", [PASS])])
    assert qa.run(c)[0]["status"] == "reviewed: qa:pass"
    record = next(r for r in qa.records(gh, 7, c.login, c.secret) if r["kind"] == "attempt")
    assert record["cost_usd"] == 0 and record["counted_usd"] == 0


def test_an_hourly_pass_keeps_time_for_the_other_repositories():
    """They are reviewed after Ledger's Lab, so its own part ends early enough for one of theirs to start."""
    import inspect
    from argparse import Namespace
    import runtime.__main__ as m
    env = {"LEDGERSLAB_QA_REPOS": "owner/other"}
    assert m.own_ends(Namespace(others=True, pr=None), env, 5000.0) == 5000.0 - qa.OTHERS_S
    for args, e in ((Namespace(others=False, pr=None), env), (Namespace(others=True, pr=7), env),
                    (Namespace(others=True, pr=None), {})):
        assert m.own_ends(args, e, 5000.0) == 5000.0           # nothing follows: the whole pass is its own
    assert qa.STEP_S["review"] < qa.OTHERS_S and qa.STEP_S["fix"] < qa.PASS_S - qa.OTHERS_S
    src = inspect.getsource(m.cmd_qa)
    own, theirs = src.split("sweep_others(")
    assert "ends=own_ends(args, os.environ, ends)" in own and "ends=ends)" in theirs
