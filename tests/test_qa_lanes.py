"""QA works on several pull requests at once, inside one set of limits, and its fixes get further."""
import re
import threading
from types import SimpleNamespace

import pytest

from runtime import qa
from runtime.pilot_spend import InFlight
from runtime.providers import ProviderError
from tests.test_qa import BUG, CHANGES, GH, LOGIN, PASS, SECRET, WS, Fixer, Model, answer, ctx, paid, pr


class Together(Model):
    """Answers only once ``parties`` requests are under way at the same moment."""

    def __init__(self, parties, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.barrier = threading.Barrier(parties)

    def chat(self, *args):
        self.barrier.wait(5)
        return super().chat(*args)


def test_as_many_pull_requests_as_lanes_are_reviewed_at_the_same_time():
    gh = GH([pr(n) for n in (7, 8, 9, 10)])
    m = Together(4, "openai", [PASS] * 4)                   # one at a time would never get past the barrier
    c = ctx(gh, [Model("anthropic"), m])
    c.lanes = 4
    out = qa.run(c)
    assert [(o["pr"], o["status"]) for o in out] == [(n, "reviewed: qa:pass") for n in (7, 8, 9, 10)]
    for n in (7, 8, 9, 10):                                 # each has its own record
        assert paid(gh, n) == ["review"]


def test_one_broken_pull_request_does_not_stop_the_other_lanes():
    class Broken(GH):
        def get(self, url):
            if "/pulls/8/files" in url:
                raise OSError("gone")
            return super().get(url)
    gh = Broken([pr(n) for n in (7, 8, 9)])
    c = ctx(gh, [Model("anthropic"), Model("openai", [PASS] * 3)])
    c.lanes = 3
    assert [o["status"] for o in qa.run(c)] == ["reviewed: qa:pass", "error", "reviewed: qa:pass"]


def test_a_stop_starts_nothing_more():
    gh, m = GH([pr(n) for n in range(7, 13)]), Model("openai", [PASS] * 6)
    c = ctx(gh, [Model("anthropic"), m])
    c.lanes, c.stopped = 2, lambda: len(m.calls) >= 1
    out = qa.run(c)
    assert len(m.calls) <= 2 and len(out) < 6 and any(o["status"] == "deferred: stopped" for o in out)


def test_a_pass_limit_in_dollars_holds_across_lanes():
    """Each lane holds the full $3 while it works, and gives back what it did not spend."""
    gh = GH([pr(n) for n in range(7, 13)])
    c = ctx(gh, [Model("anthropic"), Model("openai", [PASS] * 6, cost=0.2)])
    c.pass_usd = 4.0
    assert all(o["status"] == "reviewed: qa:pass" for o in qa.run(c))       # 6 × $0.20, one at a time
    assert c.pot["spent"] == pytest.approx(1.2) and c.taken == set()
    gh = GH([pr(n) for n in range(7, 11)])
    c = ctx(gh, [Model("anthropic"), Model("openai", [PASS] * 4, cost=0.6)])
    c.pass_usd = 4.0
    out = qa.run(c)                                         # after two, $1.20 + $3 no longer fits
    assert [o["status"].startswith("reviewed") for o in out] == [True, True, False, False]
    assert out[2]["status"] == "deferred: this repository's limit for one pass"
    gh, m = GH([pr(n) for n in (7, 8)]), Together(1, "openai", [PASS] * 2)
    c = ctx(gh, [Model("anthropic"), m])
    c.pass_usd, c.lanes = 2.9, 2
    assert all("limit for one pass" in o["status"] for o in qa.run(c)) and m.calls == []


def test_requests_under_way_count_against_the_remaining_credit():
    flight = InFlight()
    with flight.hold(6.0, lambda: 10.0):
        with pytest.raises(ProviderError, match="does not cover"), flight.hold(6.0, lambda: 10.0):
            pass
        with flight.hold(4.0, lambda: 10.0):
            pass
    assert flight.usd == 0.0
    unsent = ProviderError("refused")
    unsent.possibly_billed = False
    with pytest.raises(ProviderError, match="refused"), flight.hold(6.0, lambda: 10.0):
        raise unsent
    with flight.hold(10.0, lambda: 10.0):                   # a request never sent gave its share back
        pass
    with pytest.raises(ProviderError), flight.hold(None, lambda: 10.0):
        pass


def test_the_models_of_one_key_share_what_is_under_way(monkeypatch):
    from runtime.pilot_spend import pilot_providers
    from tests.test_qa_no_storage_round import ENV, OpenRouter, budget
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    t = OpenRouter()
    ps = pilot_providers(ENV, budget(), t, qa=True)
    assert len(ps) >= 3 and len({id(p.in_flight) for p in ps}) == 1
    ps[0].in_flight.usd = 1e9                               # others at work hold everything
    with pytest.raises(ProviderError, match="does not cover"):
        ps[1].complete("s", "code")
    assert t.sent == []


# ------------------------------------------------------------ fixes that finish ---

def protected(path="runtime/bench.py"):
    return {**BUG, "file": path}


def test_a_checklist_only_a_person_may_work_on_costs_nothing():
    gh = GH([pr()])
    fixer = Model("openai", [answer("changes", [protected()])])
    c = ctx(gh, [Model("anthropic"), fixer])
    qa.run(c)
    assert qa.run(c)[0]["status"] == "a person decides (protected files)"
    assert "runtime/bench.py" in gh.bodies()[-1] and c.made["ws"] == [] and paid(gh) == ["review", "stop"]


def test_a_mixed_checklist_is_fixed_except_for_what_a_person_must_do():
    items = [{**BUG, "id": "R1-F1"}, {**protected(), "id": "R1-F2"}]
    text = qa.fix_brief(pr(), items, "", files=["runtime/x.py"])
    assert "R1-F1 [blocker]" in text and "R1-F2 [blocker]" not in text
    assert "Left to a person, not to you: R1-F2" in text and "runtime/x.py" in text


def test_why_a_fixer_stopped_is_kept_and_reaches_the_next_one():
    class GivesUp(Fixer):
        def run(self, mode, brief):
            self.briefs.append(brief)
            return SimpleNamespace(status="abandoned", tests_passed=False, cost_usd=0.1, failure=None, steps=4,
                                   summary="The helper it needs is <b>missing</b> @someone")
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES]), Model("x-ai")])
    made = []
    c.make_agent = lambda p, ws: made.append(GivesUp(p, ws)) or made[-1]
    qa.run(c)
    qa.run(c)
    first = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "fix"][0]
    assert first["ended"] == "abandoned" and first["steps"] == 4 and "helper it needs" in first["why"]
    assert "<b>" not in gh.bodies()[-1] and "helper it needs" in gh.bodies()[-1]
    qa.run(c)
    assert "EARLIER FIXERS STOPPED" not in made[0].briefs[0]
    assert "helper it needs" in made[1].briefs[0]


def test_a_reason_that_names_something_withheld_is_left_out():
    ws = SimpleNamespace(hidden_text=lambda text: "secret-task" in text)
    assert qa.why_not(ws, SimpleNamespace(summary="see secret-task")) == ""
    assert qa.why_not(ws, SimpleNamespace(summary="see the parser")) == "see the parser"


def test_the_fixer_is_shown_the_code_at_each_finding(tmp_path):
    from runtime.workspace import Workspace
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime/x.py").write_text("\n".join(f"line_{i} = {i}" for i in range(1, 400)))
    ws = Workspace(tmp_path)
    items = [{**BUG, "line": 200}, {**BUG, "line": 205}, {**BUG, "file": "gone.py", "line": 3}, {**BUG, "line": None}]
    text = qa.excerpts(ws, items)
    assert "line_200 = 200" in text and "line_100 = 100" not in text and text.count("--- runtime/x.py") == 1
    ws.hidden = lambda path: True                           # a withheld file stays withheld
    assert qa.excerpts(ws, items) == ""


def test_only_plain_pytest_is_narrowed_to_the_tests_beside_the_change(tmp_path):
    (tmp_path / "tests").mkdir()
    for name in ("test_x.py", "test_other.py"):
        (tmp_path / "tests" / name).write_text("")
    ws = SimpleNamespace(root=tmp_path)
    narrow = qa.focused_tests("python -m pytest -q", ws, ["runtime/x.py", "tests/test_gone.py"], [])
    assert narrow == "python -m pytest -q tests/test_x.py"
    setup = "python -m pip install -q pytest && python -m pytest -q"
    assert qa.focused_tests(setup, ws, ["runtime/x.py"], []) == setup + " tests/test_x.py"
    for command in ("make test", "python -m pytest -q; true", "python -m pytest -q tests/unit"):
        assert qa.focused_tests(command, ws, ["runtime/x.py"], []) == command
    assert qa.focused_tests("python -m pytest -q", ws, ["docs/a.md"], []) == "python -m pytest -q"


@pytest.mark.parametrize("second,pushed", [(0, True), (1, False)])
def test_the_whole_suite_decides_the_push_and_a_failure_goes_back_to_the_fixer(tmp_path, second, pushed):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_x.py").write_text("")
    gh = GH([pr()])
    ran = []

    class Suite(WS):
        root = tmp_path

        def run(self, command):
            ran.append(command)
            return (0, "") if len(ran) == 1 else (1, "FAILED tests/test_far_away.py")     # first, before any change

    class Agent(Fixer):
        test_command = "python -m pytest -q"
        seen = []

        def run(self, mode, brief):
            self.seen.append((self.test_command, brief))
            ok = len(self.seen) == 1 or second == 0
            return SimpleNamespace(status="finished" if ok else "failed", tests_passed=ok, cost_usd=0.1,
                                   failure=None if ok else "step limit reached", summary="", steps=1)
    Agent.seen = []
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES])])
    c.make_ws = lambda branch: Suite(gh, 7)
    c.make_agent = Agent
    qa.run(c)
    out = qa.run(c)
    assert ran == ["python -m pytest -q"] * 2
    assert [command for command, _ in Agent.seen] == ["python -m pytest -q tests/test_x.py", "python -m pytest -q"]
    assert "test_far_away" in Agent.seen[1][1]
    assert (out[0]["status"] == "fix pushed") is pushed


def test_a_waiting_pass_is_never_replaced_by_a_newer_one():
    """GitHub's default cancels the pass already waiting. A pull request's CI pass
    doesn't cover the other repositories, so it silently dropped the pass that did."""
    from pathlib import Path
    text = (Path(__file__).parents[1] / ".github/workflows/ledgerslab.yml").read_text()
    block = text.split("group: ledgerslab-qa\n", 1)[1].split("    steps:", 1)[0]
    assert "\n      queue: max\n" in block
    assert "cancel-in-progress: false" in block      # GitHub refuses queue: max with true


def test_a_pass_that_waited_uses_the_code_main_has_when_its_turn_comes():
    """A run queued before a release kept the old code when its turn came an hour later (#453)."""
    from pathlib import Path
    text = (Path(__file__).parents[1] / ".github/workflows/ledgerslab.yml").read_text()
    job = text.split("\n  qa:\n", 1)[1]
    gate, rest = job.split("    steps:\n", 1)
    steps = re.split(r"\n  [a-z-]+:\n", rest)[0]                 # this job's only
    rule = gate.split("if: >-\n", 1)[1].split("    runs-on:", 1)[0].strip()
    assert rule.startswith("github.ref == 'refs/heads/main' && ")      # never another branch's code
    alone = re.sub(r"\([^()]*\)", "", re.sub(r"\([^()]*\)", "", rule))
    assert "||" not in alone                                     # and nothing goes round it
    first, *others = [s for s in re.split(r"\n(?=      - )", "\n" + steps) if "actions/checkout@" in s]
    assert not others and "repository:" not in first
    assert re.search(r"\n          ref: (refs/heads/)?main\n", first)
    assert "\n          persist-credentials: false\n" in first
    assert steps.index("git rev-parse HEAD") > steps.index("actions/checkout@")      # the log names what runs


def test_a_model_that_would_think_its_reply_away_is_asked_for_less(monkeypatch):
    """Kimi and GLM default to thinking for about 95% of a reply, DeepSeek for 80%:
    bigger reviews came back cut off or empty. Through the real client's requests."""
    import json

    from runtime.pilot_spend import calmer_effort, pilot_providers
    from tests.test_qa_no_storage_round import ENV, MODELS, OpenRouter, budget
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    thinking = [{"default_effort": "max", "supported_efforts": ["max", "high", "low"], "mandatory": True},
                {"default_effort": "high", "supported_efforts": ["high", "medium", "low"]},
                {"default_effort": "medium", "supported_efforts": ["high", "medium", "low"]}]

    class Listed(OpenRouter):
        def __call__(self, method, url, headers, body, timeout):
            status, raw = super().__call__(method, url, headers, body, timeout)
            if url.endswith("/api/v1/models"):
                data = json.loads(raw)
                for entry, how in zip(data["data"], thinking, strict=False):
                    entry["reasoning"] = how
                raw = json.dumps(data).encode()
            return status, raw

    t = Listed()
    for p in pilot_providers(ENV, budget(), t, qa=True):
        p.complete("s", "code")
    assert [r.get("reasoning") for r in t.sent] == [{"effort": "low"}, {"effort": "medium"}, None]
    # The agents' own calls are as they were; nothing is guessed for a model the list says little about.
    assert all(p.effort is None for p in pilot_providers({**ENV, "LEDGERSLAB_PILOT_MODELS": MODELS}, budget(), t))
    for entry in (None, {}, {"reasoning": None}, {"reasoning": {"default_effort": "max"}},
                  {"reasoning": {"default_effort": "max", "supported_efforts": ["max", "none"]}}):
        assert calmer_effort(entry) is None


# ---------------------------------------------- QA round 1 on #348 (R1-F3, F4, F6) ---

def test_a_fixer_has_one_allowance_of_turns_for_both_runs(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_x.py").write_text("")
    gh, allowed = GH([pr()]), []

    class Suite(WS):
        root = tmp_path

        def run(self, command):
            return (1, "FAILED tests/test_far_away.py") if allowed else (0, "")      # it passes before the fix

    class Agent(Fixer):
        test_command, max_steps = "python -m pytest -q", 40

        def run(self, mode, brief):
            allowed.append(self.max_steps)
            return SimpleNamespace(status="finished", tests_passed=True, cost_usd=0.1, failure=None, summary="", steps=33)
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES])])
    c.make_ws, c.make_agent = (lambda branch: Suite(gh, 7)), Agent
    qa.run(c)
    qa.run(c)
    assert allowed == [40, 7]


def test_an_agent_with_no_turns_left_makes_no_call(tmp_path):
    from runtime.agent import Agent
    asked = []
    provider = SimpleNamespace(vendor="openai", name="openrouter", model="m", chat=lambda *a, **k: asked.append(a))
    ws = SimpleNamespace(root=tmp_path, shown=str)
    try:
        assert Agent(provider, ws, "true", max_steps=0, task_key="t").run("build", "b").status != "finished"
    except AttributeError:
        pytest.fail("the agent worked on with no turns left")
    assert asked == []


def test_pull_requests_kept_out_by_others_get_their_turn_in_the_same_pass():
    """$6 for the pass and $3 held for each: two at a time. Each review costs $0.20."""
    class FirstTwo(Together):                               # under way together; the rest as they come
        def chat(self, *args):
            return super().chat(*args) if len(self.calls) < 2 else Model.chat(self, *args)
    gh = GH([pr(n) for n in range(7, 13)])
    m = FirstTwo(2, "openai", [PASS] * 6)
    c = ctx(gh, [Model("anthropic"), m])
    c.pass_usd, c.lanes = 6.0, 4
    out = qa.run(c)
    assert [(o["pr"], o["status"]) for o in out] == [(n, "reviewed: qa:pass") for n in range(7, 13)]
    assert c.pot["spent"] == pytest.approx(1.2) and c.taken == set() and len(m.calls) == 6


def test_what_no_longer_fits_the_pass_is_left_for_the_next_one():
    gh = GH([pr(n) for n in range(7, 11)])
    c = ctx(gh, [Model("anthropic"), Model("openai", [PASS] * 4, cost=2.0)])
    c.pass_usd, c.lanes = 6.0, 4
    out = qa.run(c)
    assert sorted(o["status"] for o in out) == ["deferred: this repository's limit for one pass"] * 2 + ["reviewed: qa:pass"] * 2
    assert not any("busy" in o for o in out)


def test_a_waiting_pull_request_is_read_again_before_its_turn():
    gh = GH([pr(n) for n in (7, 8)])
    release = threading.Event()

    class First(Model):
        def chat(self, *args):
            if not self.calls:
                assert release.wait(5)
            return super().chat(*args)
    m = First("openai", [PASS] * 2)
    c = ctx(gh, [Model("anthropic"), m])
    c.pass_usd, c.lanes, seen = 3.0, 2, []
    real = qa._afresh

    def closes(ctx_, pr_):
        gh.prs[pr_["number"]]["draft"] = True
        seen.append(pr_["number"])
        return real(ctx_, pr_)
    threading.Timer(0.3, release.set).start()
    from unittest import mock
    with mock.patch.object(qa, "_afresh", closes):
        out = qa.run(c)
    assert len(seen) == 1 and len(m.calls) == 1
    assert sorted(o["status"] for o in out) == ["draft: not reviewed", "reviewed: qa:pass"]


def test_a_request_that_may_have_been_billed_keeps_its_share_of_the_credit():
    from runtime.providers import ReplyTimeout
    now = [0.0]
    flight = InFlight(clock=lambda: now[0])
    with pytest.raises(ReplyTimeout), flight.hold(6.0, lambda: 10.0):
        raise ReplyTimeout("no answer")
    with pytest.raises(ProviderError, match="does not cover"), flight.hold(6.0, lambda: 10.0):
        pass                                                # the credit reading hasn't caught up
    unsent = ProviderError("refused")
    unsent.possibly_billed = False
    with pytest.raises(ProviderError, match="refused"), flight.hold(4.0, lambda: 10.0):
        raise unsent
    with flight.hold(4.0, lambda: 10.0):                    # nothing was sent: nothing is kept for it
        pass
    now[0] = 3601.0
    with flight.hold(10.0, lambda: 10.0):
        pass


# ------------------------------------------- why a model refused (29 Dec 2026) ---

@pytest.mark.parametrize("status", [402, 403, 404, 502])
def test_a_refusal_says_why_without_quoting_the_service(monkeypatch, caplog, status):
    """GPT was refused within two seconds for an hour, and nothing said why."""
    from runtime.pilot_spend import pilot_providers
    from tests.test_qa_no_storage_round import ENV, OpenRouter, budget
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")

    class Refuses(OpenRouter):
        def __call__(self, method, url, *rest):
            if method == "POST":
                return status, b'{"error": {"code": "blocked_by_rules", "message": "a long text with sk-or-secret"}}'
            return super().__call__(method, url, *rest)
    ledger = budget()
    gpt = pilot_providers(ENV, ledger, Refuses(), qa=True)[0]
    with pytest.raises(ProviderError) as caught:
        gpt.complete("s", "code")
    assert getattr(caught.value, "possibly_billed", True) and ledger.spent() > 0     # still counted in full
    assert qa.failure_reason(caught.value) == f"ProviderError, openrouter HTTP {status} (blocked_by_rules)"
    assert f"HTTP {status} (blocked_by_rules)" in caplog.text and "sk-or-secret" not in caplog.text


def test_a_failed_review_says_the_reason_on_the_pull_request():
    failed = ProviderError("openrouter HTTP 502 (upstream)")
    failed.possibly_billed = True
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", error=failed), Model("x-ai", [PASS])])
    c.ranking = ["openai", "x-ai"]
    qa.run(c)
    said = [b["body"] for b in gh.comments[7] if "failed after" in b["body"]]
    assert len(said) == 1 and "openrouter HTTP 502 (upstream)" in said[0]
    assert qa.failure_reason(OSError("a path or a token")) == "OSError"


# --------------------------- the outside review of #348 (30 Dec 2026) ---

def test_a_request_the_key_cannot_cover_is_not_sent_and_costs_nothing(monkeypatch):
    """It was counted as possibly billed, and its company left out of the review."""
    from runtime.pilot_spend import pilot_providers
    from tests.test_qa_no_storage_round import ENV, OpenRouter, budget
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    ledger, t = budget(), OpenRouter()
    gpt = pilot_providers(ENV, ledger, t, qa=True)[0]
    gpt.in_flight.usd = 1e9
    with pytest.raises(ProviderError, match="does not cover") as caught:
        gpt.complete("s", "code")
    assert caught.value.possibly_billed is False and ledger.spent() == 0 and t.sent == []
    gpt.in_flight.usd = 0.0
    monkeypatch.setattr(gpt, "metadata", lambda path: None)          # the key can't be looked at
    with pytest.raises(ProviderError) as caught:
        gpt.complete("s", "code")
    assert caught.value.possibly_billed is False and ledger.spent() == 0 and gpt.credit_left() is None


def test_a_company_the_key_could_not_cover_is_neither_charged_nor_ruled_out():
    refused = ProviderError("remaining provider credit does not cover the requested token bound")
    refused.possibly_billed = False
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", error=refused), Model("x-ai", [PASS])])
    c.ranking = ["openai", "x-ai"]
    assert qa.run(c)[0]["status"] == "reviewed: qa:pass"
    assert paid(gh) == ["review"] and any("does not cover" in e.get("why", "") for e in c.events)


def test_a_reply_is_sized_to_the_credit_left_on_the_key(monkeypatch):
    from runtime.pilot_spend import pilot_providers
    from tests.test_qa_no_storage_round import ENV, OpenRouter, budget
    gpt = pilot_providers(ENV, budget(), OpenRouter(), qa=True)[0]
    whole = gpt.credit_left()
    assert whole > 0 and qa.allowance(gpt, "x", 3.0) == qa.REVIEW_TOKENS
    fits = qa.worst_case(gpt, "x", 9_000)
    gpt.in_flight.usd = whole - fits                                  # the others hold the rest
    assert gpt.credit_left() == pytest.approx(fits) and qa.allowance(gpt, "x", 3.0) in (8_000, 9_000)


@pytest.mark.parametrize("error,kind", [
    ({"code": 402, "message": "secret text"}, "402"), ({"type": "the prompt was: secret text"}, "error"),
    ("secret text", "error"), ({"code": "x" * 61}, "error")])
def test_only_a_short_code_of_a_refusal_is_repeated(monkeypatch, caplog, error, kind):
    import json

    from runtime.pilot_spend import pilot_providers
    from tests.test_qa_no_storage_round import ENV, OpenRouter, budget
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")

    class Refuses(OpenRouter):
        def __call__(self, method, url, *rest):
            return (400, json.dumps({"error": error}).encode()) if method == "POST" else super().__call__(method, url, *rest)
    with pytest.raises(ProviderError) as caught:
        pilot_providers(ENV, budget(), Refuses(), qa=True)[0].complete("s", "code")
    assert str(caught.value).endswith(f"HTTP 400 ({kind})") and "secret" not in caplog.text


@pytest.mark.parametrize("change", [{"state": "closed"}, {"base": {"ref": "main"}}])
def test_a_pull_request_closed_or_moved_while_it_waited_is_left_alone(monkeypatch, change):
    first, second = pr(7), pr(8)
    monkeypatch.setattr(qa, "_afresh", lambda c, p: {**p, **change})
    asked = []

    def one(p):
        asked.append(p["number"])
        return {"pr": p["number"], "status": "x", **({"busy": True} if p["number"] == 8 else {})}
    out = qa._in_lanes(None, [first, second], one, 2)
    assert asked.count(8) == 1 and out[1]["status"] == "closed or moved to another base while it waited"


def test_one_that_ends_lets_one_that_waits_try_again(monkeypatch):
    """Every waiting one was read and tried again each time any other ended."""
    monkeypatch.setattr(qa, "_afresh", lambda c, p: p)
    lock, tries, state = threading.Lock(), [], {"held": 0}

    def one(p):
        with lock:
            tries.append(p["number"])
            if state["held"]:
                return {"pr": p["number"], "status": "busy", "busy": True}
            state["held"] = 1
        threading.Event().wait(0.02)
        with lock:
            state["held"] = 0
        return {"pr": p["number"], "status": "done"}
    out = qa._in_lanes(None, [pr(n) for n in range(1, 13)], one, 4)
    assert [o["status"] for o in out] == ["done"] * 12 and len(tries) <= 30


def test_taking_one_of_the_passs_slots_holds_the_lock():
    from dataclasses import replace
    c = ctx(GH([pr()]), [Model("openai")])
    c.pass_usd, entered = 9.0, []

    class Lock:
        def __enter__(self):
            entered.append(1)

        def __exit__(self, *exc):
            entered.append(-1)

    class Taken(set):
        def add(self, n):
            assert sum(entered) == 1                         # nobody else can look between the check and this
            super().add(n)
    c.lock, c.taken = Lock(), Taken()
    qa._take_slot(replace(c), 7, qa.Spend(1.0))
    assert c.taken == {7}


# -- what the lanes report while they work (runtime/qa_progress.py) ------------

def _reporting(monkeypatch, c):
    from runtime import qa_progress
    r = qa_progress.Reporter({}, qa.PASS_S)                  # it has nowhere to send to
    monkeypatch.setattr(qa_progress, "_active", r)
    out = qa.run(c)
    monkeypatch.setattr(qa_progress, "_active", None)
    return out, r


def _said(r, n):
    return [(s["stage"], s["reason"], s["outcome"]) for s in r.steps if s["pr"] == n]


def test_each_lane_reports_its_own_pull_request_and_qa_does_exactly_the_same(monkeypatch):
    def work():
        gh = GH([pr(n) for n in (7, 8)] + [pr(9, draft=True)])
        c = ctx(gh, [Model("anthropic"), Together(2, "openai", [PASS] * 2)])
        c.lanes = 2
        return gh, c
    quiet, c = work()
    expected = qa.run(c)
    gh, c = work()
    out, r = _reporting(monkeypatch, c)
    def text(g):                                             # a reservation's nonce is random, and so is what is signed over it
        return {n: [b.split("<!--")[0] for b in g.all_bodies(n)] for n in (7, 8, 9)}
    assert out == expected and text(gh) == text(quiet) and paid(gh, 7) == paid(quiet, 7) == ["review"]
    for n in (7, 8):
        assert _said(r, n) == [("Checking", "Reading the pull request, its tests and QA’s history", ""), ("Review", "Waiting for a model’s reply", ""),
                               ("Review", "Recording the result", ""), ("Review", "", "passed")]
    assert _said(r, 9) == []                                 # a draft is not QA's work


def test_a_vendor_that_fails_then_a_fix_are_reported_with_the_limits_of_each_call(monkeypatch):
    gh = GH([pr(7)])
    class Once(Model):
        def chat(self, *args):
            if self.error:
                error, self.error = self.error, None
                raise error
            return super().chat(*args)
    broken = Once("openai", error=ProviderError("secret-host.example refused"))
    works = Model("google", [CHANGES])
    works.timeout = 90
    c = ctx(gh, [broken, works, Model("x-ai")], qa_fixes=True, fixer_kw={"call_first": True})
    c.chain = 1
    seen = []
    from runtime import qa_progress
    real = qa_progress.Reporter.update
    monkeypatch.setattr(qa_progress.Reporter, "update", lambda self, *a: (real(self, *a), seen.append(dict(self.lanes.get(a[0]) or {})))[0])
    out, r = _reporting(monkeypatch, c)
    assert out[0]["status"] == "fix pushed"
    said = _said(r, 7)
    assert ("Review", "No reply; the next model is asked", "") in said and ("Fix", "A model is writing and testing the fix", "") in said
    assert said[-1] == ("Fix", "", "fix_pushed")
    assert [x["wait_timeout"] for x in seen if x.get("reason") == "Waiting for a model’s reply"] == [0, 90]
    assert "secret-host" not in str(r.steps) + str(r.lanes)


def test_one_that_waits_for_the_others_money_stays_open_until_it_has_its_turn(monkeypatch):
    gh = GH([pr(n) for n in range(7, 10)])
    c = ctx(gh, [Model("anthropic"), Together(1, "openai", [PASS] * 3, cost=0.2)])
    c.pass_usd, c.lanes = 4.0, 3
    out, r = _reporting(monkeypatch, c)
    assert [o["status"] for o in out] == ["reviewed: qa:pass"] * 3
    assert all(x["status"] == "ended" and x["outcome"] == "passed" for x in r.lanes.values())
    assert all(sum(o != "" for *_, o in _said(r, n)) == 1 for n in (7, 8, 9))


def test_one_closed_while_it_waited_does_not_stay_open(monkeypatch):
    monkeypatch.setattr(qa, "_afresh", lambda c, p: {**p, "state": "closed"})
    c = ctx(GH([pr(7), pr(8)]), [Model("anthropic"), Model("openai", [PASS] * 2, cost=0.2)])
    c.pass_usd, c.lanes = 3.0, 2
    slow = threading.Event()
    real = qa._one
    def one(lane, p):                                        # 8 looks for room while 7 holds it
        if p["number"] == 8:
            slow.wait(5)
            return {"pr": 8, "status": "deferred: this repository's limit for one pass", "busy": True}
        qa.qa_progress.update("Checking")
        slow.set()
        return real(lane, p)
    monkeypatch.setattr(qa, "_one", one)
    _, r = _reporting(monkeypatch, c)
    assert _said(r, 8)[0][0] == "Waiting" and _said(r, 8)[-1][2] == "closed"


def test_the_command_says_how_it_ended_and_the_free_status_pass_says_nothing(monkeypatch, capsys):
    from runtime import __main__ as m
    from runtime import qa_progress
    made, real = [], qa_progress.Reporter
    monkeypatch.setattr(qa_progress, "Reporter", lambda *a: made.append(real(*a)) or made[-1])
    for name in ("LEDGERSLAB_QA", "LEDGERSLAB_PAID_CALLS", "LEDGERSLAB_STOP", "LEDGERSLAB_TOWER_INGEST_URL"):
        monkeypatch.delenv(name, raising=False)
    args = SimpleNamespace(pending_only=False)
    assert m.cmd_qa_reported(args) == 0 and (made[0].run["status"], made[0].run["outcome"]) == ("completed", "off")
    monkeypatch.setenv("LEDGERSLAB_QA", "on")
    assert m.cmd_qa_reported(args) == 2 and (made[1].run["status"], made[1].run["outcome"]) == ("failed", "error")
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    monkeypatch.setenv("LEDGERSLAB_STOP", "1")
    assert m.cmd_qa_reported(args) == 0 and made[2].run["outcome"] == "stopped" and made[2].run["run_timeout"] == qa.PASS_S
    m.cmd_qa_reported(SimpleNamespace(pending_only=True))
    assert len(made) == 3
