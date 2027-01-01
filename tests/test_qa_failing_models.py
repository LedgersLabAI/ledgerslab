"""What #358 taught (31 Dec 2026): ten review requests over two heads, no review, and
$2.61 counted where $0.36 was known. A vendor that keeps failing is asked last, and a
refused request counts its worst case unless the service's own record of it says otherwise."""
import json

import pytest

from runtime import qa
from runtime.pilot_spend import pilot_providers
from runtime.providers import ProviderError, ReplyTimeout, generation_id
from tests.test_qa import CHANGES, GH, HEAD2, LOGIN, PASS, SECRET, Model, ctx, pr
from tests.test_qa_no_storage_round import ENV, OpenRouter, budget, quiet, round_ctx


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


def test_a_run_for_one_pull_request_also_knows_what_failed_on_the_others():
    gh = GH([pr(7), pr(8), pr(9)])
    for n in (7, 8):
        qa.run(ctx(gh, [Model("anthropic"), Model("openai", error=failed()), Model("moonshotai", [PASS])]), only=n)
    out = qa.run(ctx(gh, [Model("anthropic"), Model("openai", error=failed()), Model("moonshotai", [PASS])]), only=9)
    assert [o["pr"] for o in out] == [9] and asked(gh, "openai") == [7, 8]


@pytest.mark.parametrize("missed,checks", [(qa.MISSES_LAST - 1, "x-ai"), (qa.MISSES_LAST, "openai")])
def test_the_reviewer_checks_the_next_version_unless_it_keeps_failing(missed, checks):
    gh = GH([pr()])
    qa.run(ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES])]))
    gh.prs[7]["head"]["sha"] = HEAD2
    later = ctx(gh, [Model("anthropic"), Model("openai", [PASS]), Model("x-ai", [PASS])])
    gh.comments[8] = []
    gh.prs[8] = pr(8)
    for i in range(missed):                                 # x-ai gave no review elsewhere, after its answer here
        gh.comments[8].append({"user": {"login": LOGIN}, "body": qa.seal(SECRET, {"repo": later.gh.repo.lower(), "pr": 8, "head": "f" * 40, "kind": "attempt",
                                      "vendor": "x-ai", "at": later.clock() + 1 + i, "cost_usd": None, "counted_usd": 0.1})})
    gh.prs[8]["draft"] = True
    qa.run(later)
    judge = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review" and r["head"] == HEAD2]
    assert [r["qa_vendor"] for r in judge] == [checks]


def test_a_failing_vendor_goes_last_in_a_review_once_round_too():
    models = [quiet("openai"), quiet("z-ai")]
    first = sorted(models, key=lambda m: m.vendor)[7 % 2].vendor       # whose turn it is on #7
    for missed, expect in (({}, first), ({first: qa.MISSES_LAST}, ({"openai", "z-ai"} - {first}).pop())):
        gh = GH([pr(branch="claude/x")])
        c = round_ctx(gh, [quiet("openai"), quiet("z-ai")])
        c.missed.update(missed)
        qa.run(c)
        [review] = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review"]
        assert review["qa_vendor"] == expect


def rec(kind, vendor, at):
    return {"kind": kind, "vendor" if kind == "attempt" else "qa_vendor": vendor, "at": at}


def test_misses_count_back_to_the_last_answer_and_expire():
    now = 1e6
    a = [rec("attempt", "openai", now - 30), rec("review", "x-ai", now - 20), rec("attempt", "x-ai", now - 40)]
    b = [rec("attempt", "openai", now - 10), rec("attempt", "z-ai", now - qa.MISS_WINDOW_S - 1),
         {"kind": "attempt", "vendor": "deepseek"}, {"kind": "attempt", "vendor": "deepseek", "at": True}]
    assert qa.misses([a, b], now) == {"openai": 2}
    assert qa.misses([[rec("review", "openai", now - 50), *a]], now) == {"openai": 1}
    assert qa.misses([[rec("signoff", "openai", now - 5), *a, *b]], now) == {}      # a sign-off is an answer too


def test_a_request_that_was_never_sent_is_not_a_miss():
    unsent = failed()
    unsent.possibly_billed = False
    c = ctx(GH([pr()]), [Model("anthropic"), Model("openai", error=unsent), Model("x-ai", [PASS])])
    qa.run(c)
    assert c.missed == {}


# ------------------------------------------------- what a refusal costs ---

GEN = "gen-1794947361-xGTFZYnUpZTVSMDbfHvy"
FREE = {"id": GEN, "is_byok": False, "total_cost": 0, "usage": 0, "native_tokens_completion": 0}


class Key(OpenRouter):
    """Refuses every paid call. ``record``: the service's record of the refused call, or a list
    of what each look finds (None: not there). ``usage``: what the key shows, look by look."""

    def __init__(self, status=403, record=None, gen=GEN, usage=()):
        super().__init__()
        self.status, self.gen, self.usage, self.looks = status, gen, list(usage), 0
        self.records = record if isinstance(record, list) else [record] * 9

    def __call__(self, method, url, *rest):
        if method == "POST":
            return self.status, json.dumps({"id": self.gen, "error": {"code": "blocked"}}).encode()
        if "/generation?" in url:
            assert url.endswith(f"?id={GEN}")
            self.looks += 1
            found = self.records.pop(0)
            return (200, json.dumps({"data": found}).encode()) if found else (404, b"")
        status, body = super().__call__(method, url, *rest)
        if url.endswith("/key") and self.usage:
            data = json.loads(body)
            data["data"]["usage_weekly"] = self.usage.pop(0) if len(self.usage) > 1 else self.usage[0]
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


def in_full(error, ledger, gpt):
    return getattr(error, "billed_usd", None) is None and ledger.spent() > 0 and gpt.in_flight.held() > 0


def test_a_refusal_the_service_records_as_free_costs_nothing(monkeypatch):
    error, ledger, gpt = refused(monkeypatch, Key(record=FREE))
    assert error.billed_usd == 0 and ledger.spent() == 0 and gpt.in_flight.held() == 0
    assert error.possibly_billed is True                              # it was sent, so it is still recorded


def test_a_charge_posted_late_is_never_taken_for_none(monkeypatch):
    """The key shows no rise when it is read, and the charge comes afterwards."""
    late = Key(usage=[1.0, 1.0, 1.0, 1.0, 1.4])
    assert in_full(*refused(monkeypatch, late)) and late.looks == 2
    # A record that says $0 while reply tokens are still unknown isn't settled either.
    for tokens in (None, 12):
        assert in_full(*refused(monkeypatch, Key(record={**FREE, "native_tokens_completion": tokens})))


def test_a_record_that_comes_a_little_later_is_used(monkeypatch):
    slow = Key(record=[None, {**FREE, "total_cost": 0.02, "usage": 0.02, "native_tokens_completion": 9}])
    error, ledger, _ = refused(monkeypatch, slow)
    assert error.billed_usd == 0.02 and ledger.spent() == pytest.approx(0.02)


def test_other_calls_on_the_key_change_nothing(monkeypatch):
    """The usage rises with somebody else's spending: this call's own record decides, or the worst case."""
    error, ledger, _ = refused(monkeypatch, Key(record=FREE, usage=[1.0, 1.0, 6.0]))
    assert error.billed_usd == 0 and ledger.spent() == 0
    assert in_full(*refused(monkeypatch, Key(usage=[1.0, 1.0, 6.0])))


def test_two_refusals_at_once_each_keep_their_own_cost(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    both, ids = Barrier(2, timeout=10), {"one": "gen-aaaaaa-1", "two": "gen-bbbbbb-2"}

    class Two(OpenRouter):
        def __call__(self, method, url, headers, body, timeout):
            if method == "POST":
                both.wait()                                 # both are under way at the same moment
                return 403, json.dumps({"id": ids[json.loads(body)["messages"][-1]["content"]], "error": {}}).encode()
            if "/generation?" in url:
                return (200, json.dumps({"data": {**FREE, "id": ids["one"]}}).encode()) if ids["one"] in url else (404, b"")
            return super().__call__(method, url, headers, body, timeout)
    ledger = budget()
    gpt = pilot_providers(ENV, ledger, Two(), qa=True)[0]
    gpt.sleep = lambda s: None

    def ask(text):
        with pytest.raises(ProviderError) as caught:
            gpt.complete("s", text)
        return caught.value.billed_usd
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(ask, ids)) == [0, None]        # one is proven free, the other keeps its worst case
    assert ledger.spent() > 0 and gpt.in_flight.held() > 0


@pytest.mark.parametrize("transport", [
    Key(status=502, record=FREE), Key(status=408, record=FREE),       # it may still have run
    Key(), Key(gen=None), Key(gen="gen-x&id=1"),                      # no record, no id, not an id
    Key(record={**FREE, "id": "gen-somebody-else"}), Key(record={**FREE, "is_byok": True}),
    Key(record={**FREE, "is_byok": None}), Key(record={**FREE, "total_cost": None}),
    Key(record={**FREE, "total_cost": -1}), Key(record={**FREE, "usage": True}), Key(record=["not a record"]),
    Key(status=429, record=FREE)])                                    # sent three times: the record covers one
def test_anything_less_certain_still_counts_in_full(monkeypatch, transport):
    assert in_full(*refused(monkeypatch, transport))


def test_a_cost_the_service_records_is_never_cut_to_our_estimate(monkeypatch):
    error, ledger, _ = refused(monkeypatch, Key(record={**FREE, "total_cost": 5.0, "native_tokens_completion": 9}))
    assert error.billed_usd == 5.0 and ledger.spent() == 5.0


def test_the_larger_of_the_two_recorded_amounts_counts(monkeypatch):
    for cost, usage in ((0.01, 0.03), (0.03, 0.01), (0, 0.03)):
        error, _, _ = refused(monkeypatch, Key(record={**FREE, "total_cost": cost, "usage": usage}))
        assert error.billed_usd == 0.03


def test_no_reply_tokens_must_be_the_number_nought(monkeypatch):
    for tokens in (False, 0.0, "0"):
        assert in_full(*refused(monkeypatch, Key(record={**FREE, "native_tokens_completion": tokens})))


def test_a_reply_that_names_two_calls_proves_neither():
    two = {"id": "gen-aaaaaa-1", "request_id": "gen-bbbbbb-2"}
    assert generation_id(json.dumps(two).encode()) is None
    assert generation_id(json.dumps({**two, "request_id": two["id"]}).encode()) == two["id"]


def test_an_unproven_refusal_keeps_its_worst_case_on_the_pull_request_in_later_runs():
    gh, error = GH([pr()]), failed(text="openrouter HTTP 403 (blocked)")
    gpt = Model("openai", error=error)
    qa.run(ctx(gh, [Model("anthropic"), gpt]))
    [record] = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "attempt"]
    assert record["cost_usd"] is None and record["counted_usd"] > 0
    before = qa._counted(qa.records(gh, 7, LOGIN, SECRET))
    qa.run(ctx(gh, [Model("anthropic"), Model("x-ai", [PASS])]))      # a new run knows only the signed records
    assert qa._counted(qa.records(gh, 7, LOGIN, SECRET)) >= before >= record["counted_usd"]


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
