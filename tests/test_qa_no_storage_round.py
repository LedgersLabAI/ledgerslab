"""One review round of a private repository on hosts that keep nothing (AJ, 28 Dec 2026).

The Layer-only rule for private code stands. The single exception names one
repository and a last day, reviews each pull request once, and every request in
it is held to no-storage hosts.
"""
import json
from datetime import datetime, timezone

import pytest

from runtime import preflight, qa, qa_repos
from runtime.budget import Budget, BudgetPolicy
from runtime.pilot_spend import pilot_providers
from runtime.providers import ProviderError
from runtime.store import Store
from tests.test_live_pilot import SAFE_KEY, pilot_env
from tests.test_qa import AJ, CHANGES, GH, HEAD2, LOGIN, PASS, RESOLVED, SECRET, WS, Fixer, Model, pr
from tests.test_qa_ajllm import API, App, Layer

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc).timestamp()
REPO = "AJ78607860/Caliber"
MODELS = "openai/m,z-ai/glm,moonshotai/kimi"
ENV = {**pilot_env(), "LEDGERSLAB_QA_MODELS": MODELS, "LEDGERSLAB_QA_REPOS": REPO,
       "LEDGERSLAB_QA_NO_STORAGE_ROUND": f"{REPO}:2026-12-30"}


class OpenRouter:
    def __init__(self, quiet=MODELS, priced=MODELS, tag="fireworks"):
        self.sent, self.quiet, self.priced, self.tag = [], quiet, priced, tag

    def __call__(self, method, url, headers, body, timeout):
        if url.endswith("/key"):
            return 200, json.dumps({"data": SAFE_KEY}).encode()
        if url.endswith("/endpoints/zdr"):
            return 200, json.dumps({"data": [{"model_id": m, "tag": self.tag} for m in self.quiet.split(",") if m]}).encode()
        if url.endswith("/models"):
            return 200, json.dumps({"data": [{"id": m, "pricing": {"prompt": "0.000001", "completion": "0.000002"}}
                                             for m in self.priced.split(",")]}).encode()
        req = json.loads(body)
        self.sent.append(req)
        return 200, json.dumps({"model": req["model"], "choices": [{"message": {"content": PASS}}],
                                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.01}}).encode()


def budget():
    return Budget(Store(), BudgetPolicy(weekly_usd=250.0), enabled=True, prices={}, env={})


def targets(env=ENV):
    return qa_repos.parse_targets(env["LEDGERSLAB_QA_REPOS"], "LedgersLabAI/ledgerslab")


def quiet(vendor, replies=(PASS, PASS)):
    m = Model(vendor, list(replies))
    m.no_storage = True
    return m


def round_ctx(gh, providers, **kw):
    return qa.Context(gh, LOGIN, SECRET, providers, {AJ}, private=True, once="2026-12-30", **kw)


def run(env, now=NOW, app=None, **kw):
    app = app or App(transport=API())
    return qa_repos.run_others(env, budget=budget(), trusted={AJ}, secret=SECRET, per_pr_usd=3.0, ends=None, stopped=None,
                               gate=None, app=app, installation=app.installation(), now=now,
                               **{"clock": lambda: now, **kw})


# ------------------------------------------------------------ the setting ---

def test_the_round_names_one_listed_repository_and_a_last_day():
    r = qa_repos.parse_round(ENV, targets(), NOW)
    assert (r.repo, r.until) == (REPO.lower(), "2026-12-30")
    assert qa_repos.parse_round({**ENV, "LEDGERSLAB_QA_NO_STORAGE_ROUND": " "}, targets(), NOW) is None


@pytest.mark.parametrize("value", [
    REPO, f"{REPO}:", f"{REPO}:soon", f"{REPO}:20261230",
    f"{REPO}:2026-13-01", "other/repo:2026-12-30", "2026-12-30",
    f"{REPO}:2027-01-12", f"{REPO}:2026-12-30,other/repo:2026-12-30",
    f"{REPO}:2026-12-30:x"])
def test_an_unclear_or_open_ended_round_is_refused(value):
    with pytest.raises(ValueError):
        qa_repos.parse_round({**ENV, "LEDGERSLAB_QA_NO_STORAGE_ROUND": value}, targets(), NOW)


def test_a_round_spends_only_from_the_agents_key():
    with pytest.raises(ValueError):
        qa_repos.parse_round({**ENV, "LEDGERSLAB_QA_PROVIDER": "ajllm", "AJ_LLM_LAYER_URL": "https://l",
                              "AJ_LLM_LAYER_KEY": "k"}, targets(), NOW)


# ------------------------------------------------------------ the request ---

def test_every_request_in_a_round_is_held_to_hosts_that_keep_nothing(monkeypatch):
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    t = OpenRouter()
    for p in pilot_providers(ENV, budget(), t, qa=True, no_storage=True):
        p.complete("s", "code")
    assert [r["model"] for r in t.sent] == MODELS.split(",")
    assert all(r["provider"] == {"allow_fallbacks": False, "zdr": True, "data_collection": "deny",
                                 "ignore": ["google-vertex"]} for r in t.sent)
    for p in pilot_providers(ENV, budget(), t, qa=True):      # Ledger's Lab, which is public: as before
        p.complete("s", "code")
    assert all(r["provider"] == {"allow_fallbacks": False} for r in t.sent[3:])


# ---------------------------------------------------------- the exception ---

def test_a_round_refuses_a_model_that_may_store_the_code():
    gh = GH([pr()])
    plain = Model("z-ai", [PASS])
    with pytest.raises(qa.QAError):
        qa.run(round_ctx(gh, [quiet("openai"), plain]))
    with pytest.raises(qa.QAError):
        qa.run(round_ctx(gh, []))
    assert gh.comments == {} and plain.calls == []


def test_no_storage_alone_does_not_open_the_layer_rule():
    with pytest.raises(qa.QAError):
        qa.run(qa.Context(GH([pr()]), LOGIN, SECRET, [quiet("openai")], {AJ}, private=True))


@pytest.mark.parametrize("extra", [{"make_ws": lambda b: None}, {"check_ws": lambda b: None}, {"memory": object()},
                                   {"make_agent": lambda p, w: None}, {"private_fixes": True}])
def test_a_round_only_reviews_and_comments(extra):
    with pytest.raises(qa.QAError):
        qa.run(round_ctx(GH([pr()]), [quiet("openai")], **extra))


# ------------------------------------------- a round that fixes too (AJ's setting) ---

def fixing(gh, providers, **kw):
    """The same round once LEDGERSLAB_QA_FIXES names the repository."""
    made = {"ws": []}

    def make_ws(branch):
        made["ws"].append(WS(gh, 7))
        return made["ws"][-1]
    c = qa.Context(gh, LOGIN, SECRET, providers, {AJ}, private=True, no_storage=True, private_fixes=True,
                   make_ws=make_ws, make_agent=lambda provider, ws: Fixer(provider, ws), **kw)
    return c, made


def test_a_pull_request_reviewed_once_is_fixed_when_the_setting_is_added():
    gh, reviewer = GH([pr(branch="claude/x")]), quiet("openai", [CHANGES])
    assert qa.run(round_ctx(gh, [reviewer]))[0]["status"] == "reviewed: qa:changes"
    c, made = fixing(gh, [reviewer, quiet("z-ai", [RESOLVED])])
    assert qa.run(c)[0]["status"] == "fix pushed" and made["ws"][0].pushed
    gh.prs[7]["head"]["sha"] = HEAD2                       # and the fix is checked again
    assert qa.run(c)[0]["status"] == "reviewed: qa:pass"


@pytest.mark.parametrize("kw", [{"private_fixes": False}, {"memory": object()}])
def test_a_round_that_fixes_shares_no_memory_and_needs_the_setting(kw):
    gh = GH([pr(branch="claude/x")])
    c, made = fixing(gh, [quiet("openai", [CHANGES])])
    for name, value in kw.items():
        setattr(c, name, value)
    with pytest.raises(qa.QAError):
        qa.run(c)
    c, made = fixing(gh, [quiet("openai"), Model("z-ai", [PASS])])      # nor any host that may keep the code
    with pytest.raises(qa.QAError):
        qa.run(c)
    assert gh.comments == {} and made["ws"] == []


def test_the_setting_turns_the_round_into_one_that_fixes_until_the_same_day(monkeypatch):
    seen = {}
    monkeypatch.setattr(qa, "run", lambda ctx, base: seen.update(ctx=ctx) or [])
    writer = {"metadata": "read", "contents": "write", "pull_requests": "write", "issues": "write", "checks": "read"}
    env = {**ENV, "LEDGERSLAB_QA_FIXES": json.dumps({REPO: {"suite": "ci"}}), "LEDGERSLAB_TEST_IMAGE": "sha256:" + "a" * 64}
    late = datetime(2026, 12, 31, 0, 1, tzinfo=timezone.utc).timestamp()
    run(env, app=App(perms=writer, transport=API()), transport=OpenRouter(), round_budget=budget())
    c = seen.pop("ctx")
    assert c.no_storage and c.once == "" and c.make_ws and c.private_fixes and c.suite_in_ci
    assert all(p.no_storage for p in c.providers)
    out = run(env, now=late, app=App(perms=writer, transport=API()), transport=OpenRouter(), round_budget=budget())
    assert out == {REPO: [{"status": "the no-storage round is over"}]} and seen == {}


def test_a_fix_begun_before_midnight_is_not_pushed_after_it(monkeypatch):
    writer = {"metadata": "read", "contents": "write", "pull_requests": "write", "issues": "write", "checks": "read"}
    env = {**ENV, "LEDGERSLAB_QA_FIXES": json.dumps({REPO: {"suite": "ci"}}), "LEDGERSLAB_TEST_IMAGE": "sha256:" + "a" * 64}
    clock = [datetime(2026, 12, 30, 23, 50, tzinfo=timezone.utc).timestamp()]
    gh, out = GH([pr(branch="claude/x")]), {}

    def one_pass(ctx, base):
        c, made = fixing(gh, [quiet("openai", [CHANGES]), quiet("z-ai")], stopped=ctx.stopped)

        class Slow(Fixer):
            def run(self, *args):
                clock[0] += 1200                             # the tests end after midnight
                return super().run(*args)
        c.make_agent = Slow
        assert qa.run(c)[0]["status"] == "reviewed: qa:changes"
        out.update(last=qa.run(c)[0]["status"], pushed=[w for w in made["ws"] if w.pushed], ws=made["ws"])
        return []
    real = qa.run
    calls = []

    def dispatch(ctx, *args, **kw):
        if calls:
            return real(ctx, *args, **kw)
        calls.append(1)
        return one_pass(ctx, kw.get("base"))
    monkeypatch.setattr(qa, "run", dispatch)
    done = run(env, now=clock[0], clock=lambda: clock[0], app=App(perms=writer, transport=API()),
               transport=OpenRouter(), round_budget=budget())
    assert done == {REPO: []} and len(out["ws"]) == 1 and out["pushed"] == []
    assert out["last"] == "deferred: stopped"


def test_each_pull_request_is_reviewed_once_even_after_a_new_push():
    gh = GH([pr(branch="claude/x")])
    ps = [quiet("openai"), quiet("z-ai")]
    assert qa.run(round_ctx(gh, ps))[0]["status"] == "reviewed: qa:pass"
    gh.prs[7]["head"]["sha"] = HEAD2
    assert qa.run(round_ctx(gh, ps))[0]["status"] == "reviewed once in this round"
    later = round_ctx(gh, ps)
    later.once = "2027-01-05"                    # the administrator moved the last day
    assert qa.run(later)[0]["status"] == "reviewed once in this round"
    assert sum(len(p.calls) for p in ps) == 1
    record = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review"][0]
    assert record["once"] == "2026-12-30" and record["seconds"] >= 0 and record["cost_usd"] == 0.2


def test_a_review_nobody_could_read_is_not_sent_again_after_a_push():
    gh = GH([pr(branch="claude/x")])
    ps = [quiet("openai", ["not a review"] * 9), quiet("z-ai", ["nor this"] * 9)]
    first = qa.run(round_ctx(gh, ps))[0]["status"]
    sent = sum(len(p.calls) for p in ps)
    assert "a person decides" in first and sent
    gh.prs[7]["head"]["sha"] = HEAD2
    assert qa.run(round_ctx(gh, ps))[0]["status"] == "reviewed once in this round"
    assert sum(len(p.calls) for p in ps) == sent


@pytest.mark.parametrize("asked", [False, True])
def test_only_an_attempt_that_sent_nothing_can_be_made_again(asked):
    gh, ps = GH([pr(branch="claude/x")]), [quiet("openai"), quiet("z-ai")]
    ctx = round_ctx(gh, ps)
    base = {"repo": gh.repo.lower(), "pr": 7, "head": "f" * 40}
    kinds = ["reserve", *(["attempt"] if asked else []), "release"]
    for kind in kinds:
        link = {"nonce": "n1", "once": "2026-12-30"} if kind == "reserve" else {"reserve": "n1"}
        ctx.say(7, qa.note_comment(kind, "", SECRET, {**base, "kind": kind, "counted_usd": 0.0, **link}))
    status = qa.run(ctx)[0]["status"]
    assert status == ("reviewed once in this round" if asked else "reviewed: qa:pass")


def test_the_first_reviewer_rotates_and_is_never_the_author():
    first = {}
    for n in (6, 7, 8):
        ps = [quiet("z-ai"), quiet("moonshotai"), quiet("anthropic")]
        out = qa.run(round_ctx(GH([pr(n, branch="claude/x")]), ps))
        first[n] = out[0]["vendor"]
    assert set(first.values()) == {"z-ai", "moonshotai"}


def test_work_by_glm_is_not_reviewed_by_glm():
    out = qa.run(round_ctx(GH([pr(branch="glm/x")]), [quiet("z-ai"), quiet("openai")]))
    assert out[0]["vendor"] == "openai"


# --------------------------------------------------------------- the pass ---

def test_the_pass_uses_no_layer_and_the_openrouter_budget(monkeypatch):
    seen = {}
    monkeypatch.setattr(qa, "run", lambda ctx, base: seen.update(ctx=ctx, base=base) or [])
    ledger = budget()
    assert run(ENV, transport=OpenRouter(), round_budget=ledger) == {REPO: []}
    ctx = seen["ctx"]
    assert ctx.once == "2026-12-30" and ctx.private and ctx.make_ws is None and ctx.chain == 0
    assert {p.vendor for p in ctx.providers} == {"openai", "z-ai", "moonshotai"}
    assert all(p.no_storage and p.budget is ledger for p in ctx.providers)


def test_a_model_on_no_quiet_host_is_left_out_and_named(monkeypatch):
    seen = {}
    monkeypatch.setattr(qa, "run", lambda ctx, base: seen.update(ctx=ctx) or [])
    out = run(ENV, transport=OpenRouter("z-ai/glm,moonshotai/kimi"), round_budget=budget())
    assert {p.vendor for p in seen["ctx"].providers} == {"z-ai", "moonshotai"}
    assert out[REPO] == [{"status": "left out: no host that keeps nothing", "models": ["openai/m"]}]


@pytest.mark.parametrize("listed", ["z-ai/glm", ""])
def test_a_round_needs_two_companies_on_quiet_hosts(listed):
    t = OpenRouter(listed)
    out = run(ENV, transport=t, round_budget=budget())
    assert out[REPO][0]["status"] == "error" and "fewer than two" in out[REPO][0]["detail"] and t.sent == []
    assert out[REPO][1]["models"] == [m for m in MODELS.split(",") if m != listed]     # named here too


@pytest.mark.parametrize("data", [None, {}, "x", [None], [{"id": "openai/m", "tag": "x"}],
                                  [{"model_id": "", "tag": "x"}], [{"model_id": "openai/m"}],
                                  [{"model_id": "openai/m", "tag": ""}]])
def test_a_list_that_cannot_be_read_is_an_error_and_blames_no_model(data):
    t = OpenRouter()

    def odd(method, url, headers, body, timeout):
        if url.endswith("/endpoints/zdr"):
            return 200, json.dumps({"data": data}).encode()
        return t(method, url, headers, body, timeout)
    out = run(ENV, transport=odd, round_budget=budget())
    assert len(out[REPO]) == 1 and "could not be read" in out[REPO][0]["detail"] and t.sent == []


def test_a_model_left_out_needs_no_price(monkeypatch):
    monkeypatch.setattr(qa, "run", lambda ctx, base: [])
    two = "z-ai/glm,moonshotai/kimi"
    out = run(ENV, transport=OpenRouter(two, priced=two), round_budget=budget())
    assert out[REPO] == [{"status": "left out: no host that keeps nothing", "models": ["openai/m"]}]
    # One that stays must have one: its cost could not be limited.
    out = run(ENV, transport=OpenRouter(MODELS, priced=two), round_budget=budget())
    assert out[REPO][0]["status"] == "error" and "pricing" in out[REPO][0]["detail"]


@pytest.mark.parametrize("tag", ["google-vertex", "google-vertex/us-east5", " Google-Vertex/us-east5"])
def test_a_host_that_keeps_prompts_to_look_into_abuse_does_not_count(tag):
    t = OpenRouter(tag=tag)
    out = run(ENV, transport=t, round_budget=budget())
    assert "fewer than two" in out[REPO][0]["detail"] and t.sent == []


def test_nothing_is_sent_after_midnight_by_a_pass_that_began_before_it(monkeypatch):
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    clock = [datetime(2026, 12, 30, 23, 59, tzinfo=timezone.utc).timestamp()]
    t, seen = OpenRouter(), []

    def review(ctx, base):
        first, second, _ = ctx.providers
        first.complete("s", "code")
        clock[0] += 120
        for provider in (first, second):
            with pytest.raises(ProviderError, match="round is over") as caught:
                provider.complete("s", "code")
            seen.append(caught.value.possibly_billed)
        return []
    monkeypatch.setattr(qa, "run", review)
    ledger = budget()
    out = run(ENV, now=clock[0], clock=lambda: clock[0], transport=t, round_budget=ledger)
    assert out == {REPO: []} and len(t.sent) == 1 and seen == [False, False]
    assert ledger.spent() == pytest.approx(0.01)              # what was refused holds no money


def test_a_retry_after_midnight_is_not_sent():
    clock = [datetime(2026, 12, 30, 23, 59, tzinfo=timezone.utc).timestamp()]
    sent = []

    def busy(method, url, headers, body, timeout):
        sent.append(url)
        clock[0] += 120
        return 429, b"{}"
    send = qa_repos.until_the_deadline(qa_repos.Round(REPO.lower(), "2026-12-30"), busy, lambda: clock[0])
    assert send("POST", "u", {}, b"", 1)[0] == 429
    with pytest.raises(ProviderError):
        send("POST", "u", {}, b"", 1)
    assert len(sent) == 1


def test_after_the_last_day_nothing_is_sent_and_nothing_falls_back_to_the_layer():
    t, api = OpenRouter(), API()
    late = datetime(2026, 12, 31, 0, 1, tzinfo=timezone.utc).timestamp()
    out = run(ENV, now=late, app=App(transport=api), transport=t, round_budget=budget())
    assert out == {REPO: [{"status": "the no-storage round is over"}]}
    assert t.sent == [] and api.paths == []


def test_a_round_without_its_budget_is_an_error_not_a_free_pass():
    assert run(ENV, transport=OpenRouter())[REPO][0]["status"] == "error"


def test_other_repositories_still_need_the_layer():
    env = {**ENV, "LEDGERSLAB_QA_REPOS": f"{REPO},AJ78607860/other"}
    app = App(repos=(REPO, "AJ78607860/other"), transport=API())
    with pytest.raises(ValueError, match="AJ LLM Layer"):
        run(env, app=app, transport=OpenRouter(), round_budget=budget())


def test_other_repositories_are_reviewed_on_the_layer_beside_a_round(monkeypatch):
    seen = {}
    monkeypatch.setattr(qa, "run", lambda ctx, base: seen.setdefault(ctx.gh.repo, ctx) and [])
    monkeypatch.setattr("runtime.pilot_spend.pilot_providers", lambda *a, **kw: [quiet("openai")])
    env = {**ENV, "LEDGERSLAB_QA_REPOS": f"{REPO},AJ78607860/other", "AJ_LLM_LAYER_URL": "https://l.example",
           "AJ_LLM_LAYER_KEY": "k" * 40}

    def api(method, url, headers, body, timeout):
        return 200, json.dumps({"default_branch": "main"}).encode()
    run(env, app=App(repos=(REPO, "AJ78607860/other"), transport=api), transport=Layer(), round_budget=budget())
    assert seen[REPO].once and not seen["AJ78607860/other"].once
    assert {p.name for p in seen["AJ78607860/other"].providers} == {"ajllm"}


def test_the_command_gives_the_round_the_openrouter_ledger(tmp_path, monkeypatch):
    import runtime.__main__ as m
    seen = {}
    monkeypatch.setattr(qa_repos, "run_others", lambda env, **kw: seen.update(kw) or {})
    monkeypatch.setattr(m, "private_qa_budget", lambda *a: pytest.fail("no Layer ledger is needed"))
    monkeypatch.setattr(qa_repos.time, "time", lambda: NOW)
    primary = budget()
    m.sweep_others(ENV, str(tmp_path / "qa.db"), None, None, LOGIN, budget=primary, secret=SECRET)
    assert seen["round_budget"] is primary and seen["budget"] is primary


# ------------------------------------------------------------- preflight ---

def test_preflight_asks_for_the_layer_only_when_a_repository_uses_it(monkeypatch):
    monkeypatch.setattr(qa_repos.time, "time", lambda: NOW)
    assert preflight._others_use_layer(ENV) is False
    assert preflight._others_use_layer({**ENV, "LEDGERSLAB_QA_NO_STORAGE_ROUND": ""}) is True
    assert preflight._others_use_layer({**ENV, "LEDGERSLAB_QA_NO_STORAGE_ROUND": "nonsense"}) is True
    assert preflight._others_use_layer({}) is False
    assert "ajllm/standard" not in preflight._configured_models(ENV, [])


def test_preflight_says_a_round_needs_the_openrouter_key():
    said = "openrouter: a no-storage round needs LEDGERSLAB_PILOT_OPENROUTER_KEY, which is not set"
    env = {k: v for k, v in ENV.items() if k != "LEDGERSLAB_PILOT_OPENROUTER_KEY"}
    assert said in preflight.problems(env)
    assert said not in preflight.problems({**env, "LEDGERSLAB_QA_NO_STORAGE_ROUND": ""})
    assert said not in preflight.problems({**env, "LEDGERSLAB_QA_REPOS": ""})


def test_preflight_reports_a_bad_round():
    out = []
    preflight._qa_app({**ENV, "LEDGERSLAB_QA_NO_STORAGE_ROUND": "nonsense"}, out)
    assert any("LEDGERSLAB_QA_NO_STORAGE_ROUND" in p for p in out)


@pytest.mark.parametrize("wf", ["ledgerslab", "preflight"])
def test_the_workflows_pass_the_setting(wf):
    with open(f".github/workflows/{wf}.yml") as f:
        assert "LEDGERSLAB_QA_NO_STORAGE_ROUND: ${{ vars.LEDGERSLAB_QA_NO_STORAGE_ROUND }}" in f.read()
