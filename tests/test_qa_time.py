"""Nothing paid may start too late in a run, inside a step as well as at its start."""
from types import SimpleNamespace

import pytest

from runtime import qa
from tests.test_qa import (CHANGES, GH, LOGIN, PASS, SECRET, WS, Calls, Model, ctx, paid, pr)
from tests.test_qa_no_storage_round import quiet, round_ctx

START = 1000.0


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now


class Slow(Model):
    """Takes ``takes`` seconds of the run for each reply."""

    def __init__(self, clock, takes, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.clock, self.takes = clock, takes

    def chat(self, *args):
        self.clock.now += self.takes
        return super().chat(*args)


def timed(gh, clock, providers, left, **kw):
    c = ctx(gh, providers, **kw)
    c.clock, c.ends = clock, clock.now + left
    return c


def test_no_further_vendor_is_asked_once_too_little_time_is_left():
    gh, clock = GH([pr()]), Clock()
    first = Slow(clock, 600, "openai", ["unreadable"])
    second = Model("x-ai", [PASS])
    c = timed(gh, clock, [Model("anthropic"), first, second], qa.STEP_S["review"])
    assert qa.run(c)[0]["status"] == "deferred: too little of this run is left to ask another vendor"
    assert len(first.calls) == 1 and second.calls == []
    # What was paid counts, and only that: the rest of the reservation is given back.
    assert paid(gh) == ["attempt"] and qa._counted(qa.records(gh, 7, LOGIN, SECRET)) == 0.2
    c.ends = clock.now + qa.PASS_S                      # the next run goes on with the other vendor
    assert qa.run(c)[0]["status"].startswith("reviewed")
    assert len(first.calls) == 1 and len(second.calls) == 1


@pytest.mark.parametrize("where", ["say", "check"])
def test_the_first_vendor_is_not_asked_once_getting_ready_used_up_the_time(monkeypatch, where):
    gh, clock = GH([pr()]), Clock()
    model = Model("openai", [PASS])
    c = timed(gh, clock, [Model("anthropic"), model], qa.STEP_S["review"])
    real = getattr(qa.Context, where)

    def slow(*args, **kwargs):
        clock.now += 30
        return real(*args, **kwargs)
    monkeypatch.setattr(qa.Context, where, slow)
    assert qa.run(c)[0]["status"] == "deferred: too little of this run is left to ask a vendor"
    assert model.calls == [] and qa._counted(qa.records(gh, 7, LOGIN, SECRET)) == 0
    monkeypatch.setattr(qa.Context, where, real)
    c.ends = clock.now + qa.PASS_S
    assert qa.run(c)[0]["status"].startswith("reviewed") and len(model.calls) == 1


def test_a_one_off_round_cut_off_between_vendors_finishes_that_head_only():
    def cut_off():
        gh, clock = GH([pr()]), Clock()
        ps = [Slow(clock, 600, v, ["unreadable"]) for v in ("openai", "x-ai", "deepseek")]
        for p in ps:
            p.no_storage = True
        c = round_ctx(gh, ps, clock=clock)
        c.ends = clock.now + qa.STEP_S["review"]
        assert qa.run(c)[0]["status"].startswith("deferred: too little")
        assert sum(len(p.calls) for p in ps) == 1
        for p in ps:
            p.replies = [PASS]
        return gh, clock, ps
    gh, clock, ps = cut_off()
    assert qa.run(round_ctx(gh, ps, clock=clock))[0]["status"].startswith("reviewed")
    assert sorted(len(p.calls) for p in ps) == [0, 1, 1]           # nobody was sent the code twice
    assert qa.run(round_ctx(gh, ps, clock=clock))[0]["status"] == "reviewed once in this round"
    gh, clock, ps = cut_off()
    gh.prs[7]["head"]["sha"] = "d" * 40                              # a new push is not sent out again
    assert qa.run(round_ctx(gh, ps, clock=clock))[0]["status"] == "reviewed once in this round"
    assert sum(len(p.calls) for p in ps) == 1


def test_a_one_off_round_with_no_time_left_is_not_used_up():
    gh, clock = GH([pr()]), Clock()
    ps = [quiet(v) for v in ("openai", "x-ai", "deepseek")]
    c = round_ctx(gh, ps, clock=clock)
    c.ends = clock.now + 60
    assert qa.run(c)[0]["status"].startswith("deferred") and gh.all_bodies() == []
    c.ends = clock.now + qa.PASS_S
    assert qa.run(c)[0]["status"].startswith("reviewed")


def test_a_fix_starts_only_with_time_and_its_calls_stop_near_the_end():
    gh, clock = GH([pr()]), Clock()
    fixer = Slow(clock, 600, "anthropic")
    c = timed(gh, clock, [fixer, Model("openai", [CHANGES])], qa.PASS_S)
    c.make_agent = lambda provider, ws: Calls(provider, ws)
    Calls_n, Calls.n = Calls.n, 5
    try:
        qa.run(c)
        c.ends = clock.now + qa.STEP_S["fix"] - 1
        before = len(gh.all_bodies())
        assert qa.run(c)[0]["status"] == "deferred: too little of this run is left for a fix"
        assert len(gh.all_bodies()) == before and fixer.calls == []
        c.ends += 1
        assert qa.run(c)[0]["status"] == "deferred: too little of this run is left for another model call"
    finally:
        Calls.n = Calls_n
    assert len(fixer.calls) == 2                          # at 25 and 15 minutes; none with 5 left
    fix = qa.records(gh, 7, LOGIN, SECRET)[-1]
    assert fix["kind"] == "fix" and fix["stopped"] is True and fix["pushed"] is None and fix["cost_usd"] == 0.4
    assert c.made["ws"][-1].pushed is None and c.made["ws"][-1].time_left() == 300


def test_a_sign_off_with_no_time_left_waits():
    gh, clock = GH([pr()]), Clock()
    third = Model("x-ai", [PASS])
    c = timed(gh, clock, [third], qa.STEP_S["sign-off"] - 1)
    with pytest.raises(qa.Deferred, match="for a sign-off"):
        qa._reserve(c, 7, "a" * 40, "sign-off", qa.Spend(1.0), [])
    assert gh.all_bodies() == [] and third.calls == []


@pytest.mark.parametrize("left", [10, 40])
def test_a_mutation_check_with_no_time_left_did_not_run(left):
    gh, clock = GH([pr()]), Clock()
    ws = WS(gh, 7)
    real = ws.run
    ws.run = lambda command: (setattr(clock, "now", clock.now + 20), real(command))[1]
    m = {"files": [{"filename": "tests/test_x.py", "status": "added"},
                   {"filename": "runtime/x.py", "status": "added"}]}
    out = qa.mutation(lambda branch: ws, pr(), m, lambda: START + left - clock.now)
    assert out["caught"] is None and "too little time" in out["error"] and ws.removed is (left == 40)
    assert len(ws.ran) == (0 if left == 10 else 1)


def test_a_mutation_check_too_late_makes_no_checkout_and_its_git_ends_with_the_pass(tmp_path, monkeypatch):
    from runtime import workspace
    made, given = [], []
    m = {"files": [{"filename": "tests/test_x.py", "status": "added"},
                   {"filename": "runtime/x.py", "status": "added"}]}
    out = qa.mutation(made.append, pr(), m, lambda: qa.TESTS_S - 1)
    assert made == [] and out["caught"] is None and "too little time" in out["error"]
    monkeypatch.setattr(workspace.subprocess, "run", lambda *a, timeout, **k: given.append(timeout) or (
        SimpleNamespace(stdout="", stderr="", returncode=0)))

    def checkout(branch):
        ws = workspace.Workspace(tmp_path)
        ws._git("status")
        return ws
    qa.mutation(checkout, pr(), m, lambda: 45)
    assert given and set(given) == {45}
    given.clear()
    workspace.Workspace(tmp_path)._git("status")                   # other work keeps its own limit
    assert given == [600]


def test_git_starts_nothing_with_no_time_left(tmp_path):
    from runtime import workspace
    token = workspace.GIT_LEFT.set(lambda: 0)
    try:
        with pytest.raises(workspace.WorkspaceError, match="no time is left"):
            workspace.Workspace(tmp_path)._git("init")
    finally:
        workspace.GIT_LEFT.reset(token)
    assert not (tmp_path / ".git").exists()


def test_a_checkout_near_the_end_cuts_its_test_run_short(tmp_path):
    from runtime.workspace import Workspace
    ws = Workspace(tmp_path)
    ws.time_left = lambda: 1.0
    assert ws.run("sleep 5") == (124, "test command timed out")


@pytest.mark.parametrize("left", [0.9, 0, -5])
def test_a_checkout_with_no_time_left_starts_no_command(tmp_path, left):
    from runtime.workspace import Workspace
    ws = Workspace(tmp_path)
    ws.time_left = lambda: left
    assert ws.run("touch started") == (124, "not run: no time is left in this pass")
    assert not (tmp_path / "started").exists()


def test_a_command_never_gets_more_than_the_time_left(tmp_path, monkeypatch):
    from runtime import workspace
    given = []
    monkeypatch.setattr(workspace.subprocess, "run", lambda *a, timeout, **k: given.append(timeout) or (
        __import__("subprocess").CompletedProcess(a, 0, "", "")))
    ws = workspace.Workspace(tmp_path)
    ws.time_left = lambda: 1.9
    ws.run("true")
    assert given == [1]


@pytest.mark.parametrize("scheme", ["https", "http"])
def test_the_time_limit_covers_connecting_too(monkeypatch, scheme):
    """A peer that takes the connection and never finishes the TLS handshake (https),
    or an address that never resolves (http)."""
    import socket
    import threading
    import time
    from runtime import providers
    monkeypatch.setattr(providers, "MAX_REPLY_S", 0.4)
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    sent, release = [], threading.Event()
    server = socket.create_server(("127.0.0.1", 0))
    port, resolve = server.getsockname()[1], socket.getaddrinfo
    if scheme == "http":
        monkeypatch.setattr(socket, "getaddrinfo",
                            lambda *a, **k: (release.wait(5), resolve("127.0.0.1", port, type=socket.SOCK_STREAM))[1])

        def serve():
            conn, _ = server.accept()
            conn.settimeout(2)
            sent.append(conn.recv(100))
        listener = threading.Thread(target=serve, daemon=True)
        listener.start()
    try:
        began = time.monotonic()
        with pytest.raises(TimeoutError, match="took more than"):
            providers.urllib_transport("POST", f"{scheme}://127.0.0.1:{port}/", {}, b"{}", 5)
        assert time.monotonic() - began < 2
        release.set()
        if scheme == "http":                      # it connects late, and still sends nothing
            listener.join(4)
            assert sent == [b""]
    finally:
        release.set()
        server.close()


class Wall:
    """``time.monotonic`` for one module, moved by the test."""

    def __init__(self, monkeypatch, module):
        import time
        from types import SimpleNamespace
        self.now = 0.0
        monkeypatch.setattr(module, "time", SimpleNamespace(**{**vars(time), "monotonic": lambda: self.now}))


@pytest.mark.parametrize("slow,sent", [(1, None), (560, 2), (599.5, 1)])
def test_one_call_has_one_time_limit_whatever_is_retried(monkeypatch, slow, sent):
    from runtime import providers
    from tests.test_provider_failover import provider
    wall, given = Wall(monkeypatch, providers), []

    def busy(*args):
        given.append(providers._CALL_ENDS.get() - wall.now)
        wall.now += slow if len(given) == 1 else 38
        return 503, b"{}"
    p, _ = provider(providers.AnthropicProvider, busy, "claude-x")
    p.sleep = lambda s: setattr(wall, "now", wall.now + s)
    with pytest.raises(providers.ProviderError, match="503"):
        p._post("/v1/messages", {}, {})
    assert len(given) == (sent or len(providers.RETRY_DELAYS) + 1)
    assert given[0] == providers.MAX_REPLY_S and given == sorted(given, reverse=True) and given[-1] > 0
    assert providers._CALL_ENDS.get() is None


def test_a_wait_that_overshoots_the_limit_sends_nothing_more(monkeypatch):
    from runtime import providers
    from tests.test_provider_failover import provider
    wall, sent = Wall(monkeypatch, providers), []
    p, _ = provider(providers.AnthropicProvider, lambda *a: sent.append(1) or (503, b"{}"), "claude-x")
    p.sleep = lambda s: setattr(wall, "now", wall.now + providers.MAX_REPLY_S)
    with pytest.raises(providers.ProviderError, match="503"):
        p._post("/v1/messages", {}, {})
    assert sent == [1]


def test_a_connection_ready_after_the_limit_sends_nothing(monkeypatch):
    import http.client
    from runtime import providers
    closed = []

    class Kind(http.client.HTTPConnection):
        def connect(self):
            self.sock = SimpleNamespace(close=lambda: closed.append(1))
    wall = Wall(monkeypatch, providers)
    limit = providers._Limit(5.0)
    limit.connection(Kind)("example.invalid").connect()
    wall.now = 5.0
    with pytest.raises(TimeoutError):
        limit.connection(Kind)("example.invalid").connect()
    assert closed == [1]


def test_a_reply_that_finished_just_after_the_limit_is_late(monkeypatch):
    import http.server
    import threading
    from runtime import providers

    class Hello(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    server = http.server.HTTPServer(("127.0.0.1", 0), Hello)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    join = threading.Thread.join
    # The caller's wait runs out, and the reply finishes before the caller looks.
    monkeypatch.setattr(threading.Thread, "join", lambda self, timeout=None: join(self))
    try:
        assert providers.urllib_transport("POST", url, {}, b"{}", 5) == (200, b"{}")
        monkeypatch.setattr(providers, "MAX_REPLY_S", 0.0)
        with pytest.raises(TimeoutError):
            providers.urllib_transport("POST", url, {}, b"{}", 5)
    finally:
        server.shutdown()
        server.server_close()


def test_a_fixer_whose_preparation_used_up_the_time_is_never_started(monkeypatch):
    gh, clock = GH([pr()]), Clock()
    fixer = Slow(clock, 1, "anthropic")
    c = timed(gh, clock, [fixer, Model("openai", [CHANGES])], qa.PASS_S)
    c.chain = 0
    c.make_agent = lambda provider, ws: setattr(clock, "now", clock.now + 60) or Calls(provider, ws)
    qa.run(c)
    before = qa._counted(qa.records(gh, 7, LOGIN, SECRET))
    c.ends = clock.now + qa.STEP_S["fix"] + 30
    assert qa.run(c)[0]["status"] == "deferred: too little of this run is left for a fix"
    assert fixer.calls == [] and qa._counted(qa.records(gh, 7, LOGIN, SECRET)) == before


def test_the_longest_affordable_reply_is_asked_for():
    from types import SimpleNamespace
    dear, other, unpriced = (SimpleNamespace(price=x) for x in (1e-4, 1e-4, None))

    def worst(provider, text, tokens):
        return provider.price and tokens * provider.price
    real, qa.worst_case = qa.worst_case, worst
    try:
        assert qa.allowance(dear, "", 3.0) == qa.REVIEW_TOKENS
        assert qa.allowance(dear, "", 1.5) == 15_000               # nobody else to ask: all that is left
        assert qa.allowance(dear, "", 1.5, [unpriced]) == 15_000
        assert qa.allowance(dear, "", 1.5, [other]) == 9_000       # another vendor's shortest reply still fits
        assert qa.allowance(dear, "", 1.1, [other]) == 11_000      # two never fit: all of it is for this one
        assert qa.allowance(dear, "", 0.3, [other]) == qa.LEAST_TOKENS
    finally:
        qa.worst_case = real


@pytest.mark.parametrize("error,reason,again", [(qa.DiffTooLong("long"), "too large", True),
                                                (qa.QAError("too many files"), "not whole", False)])
def test_only_a_length_stop_is_reopened_when_the_limit_grows(monkeypatch, error, reason, again):
    gh, clock = GH([pr()]), Clock()
    c = timed(gh, clock, [Model("x-ai", [PASS])], qa.PASS_S)

    def refuse(*args):
        raise error
    monkeypatch.setattr(qa, "material", refuse)
    qa._signoff(c, pr(), {"authors": ["anthropic"]}, [])
    stop = qa.records(gh, 7, LOGIN, SECRET)[-1]
    assert stop["reason"] == reason and not qa._outgrown(stop)
    monkeypatch.setattr(qa, "MAX_PATCH_CHARS", qa.MAX_PATCH_CHARS + 1)
    assert qa._outgrown(stop) is again


def test_an_old_sign_off_stop_is_looked_at_once_more():
    """Before limits were recorded, a sign-off stop said only "too large"."""
    gh, clock = GH([pr()]), Clock()
    third = Model("x-ai", [PASS])
    c = timed(gh, clock, [Model("anthropic"), Model("openai"), third], qa.PASS_S)
    head = pr()["head"]["sha"]
    rec = {"repo": gh.repo.lower(), "pr": 7, "head": head}
    c.say(7, qa.note_comment("review", "passed", SECRET, {**rec, "kind": "review", "verdict": "pass", "round": 1,
                                                        "qa_vendor": "openai", "authors": ["anthropic"],
                                                        "authors_known": True, "needs_signoff": True, "cost_usd": 0.1}))
    c.say(7, qa.note_comment("sign-off by a person", "too long", SECRET,
                             {**rec, "kind": "stop", "reason": "too large"}))
    assert qa.run(c)[0]["status"].startswith("sign") and len(third.calls) == 1
    # Still too large today: said once, with the limit, and left to a person from then on.
    stop = {**rec, "kind": "stop", "reason": "too large"}
    assert qa._outgrown(stop) and not qa._outgrown({**stop, "patch_limit": qa.MAX_PATCH_CHARS})


def test_a_sign_off_too_long_for_an_old_limit_is_looked_at_again():
    stop = {"kind": "stop", "reason": "too large", "patch_limit": 120_000}
    assert qa._outgrown(stop) and not qa._outgrown({**stop, "patch_limit": qa.MAX_PATCH_CHARS})
    assert not qa._outgrown({"kind": "stop", "reason": "rounds"})


def test_a_skip_signed_before_limits_were_recorded_is_reviewed_through_a_whole_step():
    gh, m = GH([pr()]), Model("openai", [PASS])
    c = ctx(gh, [Model("anthropic"), m])
    c.say(7, qa.note_comment("not reviewed", "too long", SECRET, {
        "repo": gh.repo.lower(), "pr": 7, "head": pr()["head"]["sha"], "kind": "skip",
        "reason": "the diff is 200,000 characters; the limit is 120,000"}))
    assert qa.run(c)[0]["status"].startswith("reviewed") and len(m.calls) == 1


def test_every_live_pass_is_given_its_end():
    """Leaving ``ends`` out would switch every check above off, silently."""
    import ast
    from pathlib import Path
    root, found = Path(qa.__file__).parent, {}
    for name in ("__main__.py", "qa_repos.py"):
        for node in ast.walk(ast.parse((root / name).read_text())):
            if (isinstance(node, ast.Call) and ast.unparse(node.func) in ("qa.Context", "sweep_others", "qa_repos.run_others")
                    and "[]" not in map(ast.unparse, node.args)):      # with no models it spends nothing
                key = (name, ast.unparse(node.func))
                found[key] = found.get(key, True) and any(k.arg in ("ends", None) for k in node.keywords)
    assert len(found) == 4 and all(found.values()), found


# ---- the smaller points of the independent review of #339 --------------------------

def test_a_retry_through_the_real_transport_keeps_the_calls_one_deadline(monkeypatch):
    import http.server
    import threading
    import time
    from runtime import providers
    from tests.test_provider_failover import provider

    class Busy(http.server.BaseHTTPRequestHandler):
        got = 0

        def do_POST(self):
            Busy.got += 1
            time.sleep(0.5)
            self.send_response(503)
            self.end_headers()

        def log_message(self, *args):
            pass
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Busy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    monkeypatch.setattr(providers, "MAX_REPLY_S", 0.8)
    monkeypatch.setattr(providers.random, "uniform", lambda a, b: 0)
    monkeypatch.setattr(providers, "RETRY_DELAYS", (0.01, 0.01, 0.01))
    p, _ = provider(providers.AnthropicProvider,
                    lambda m, u, h, b, t: providers.urllib_transport(m, url, {}, b, t), "claude-x")
    p.sleep = time.sleep
    try:
        started = time.monotonic()
        with pytest.raises(providers.ReplyTimeout):            # the second attempt had 0.3 s, not 0.8 s
            p._post("/v1/messages", {}, {})
        assert time.monotonic() - started < 1.2 and Busy.got == 2
    finally:
        server.shutdown()
        server.server_close()


def test_a_step_gives_its_mutation_check_the_time_that_is_left(monkeypatch):
    gh, clock = GH([pr()]), Clock()
    c = timed(gh, clock, [Model("anthropic"), Slow(clock, 700, "openai", [PASS])], qa.STEP_S["review"])
    given = []
    monkeypatch.setattr(qa, "mutation", lambda make, pr_, m, left, command: given.append(left()))
    qa.run(c)
    assert given == [qa.STEP_S["review"] - 700]


def test_a_test_run_that_ended_too_late_proves_nothing():
    gh, clock = GH([pr()]), Clock()
    ws = WS(gh, 7)
    real = ws.run
    ws.run = lambda command: (setattr(clock, "now", clock.now + 30), real(command))[1]
    m = {"files": [{"filename": "tests/test_x.py", "status": "added"},
                   {"filename": "runtime/x.py", "status": "added"}]}
    out = qa.mutation(lambda branch: ws, pr(), m, lambda: START + 80 - clock.now)
    assert len(ws.ran) == 2 and out["caught"] is None and "too little time" in out["error"]


def test_a_sign_off_is_not_asked_when_its_checks_used_up_the_time(monkeypatch):
    monkeypatch.setattr(qa, "prompt", lambda *a: "")
    gh, clock = GH([pr()]), Clock()
    third = Model("x-ai", [PASS])
    c = timed(gh, clock, [third], qa.STEP_S["sign-off"] - 1)
    with pytest.raises(qa.Deferred, match="to ask a vendor"):
        qa._ask(c, pr(), {}, "passed", str, True, [], set(), None,
                "a" * 40, 0.0, qa.Spend(1.0), signoff=True)
    assert third.calls == []


def test_other_repositories_must_be_told_when_the_pass_ends():
    import inspect
    from runtime import qa_repos
    assert inspect.signature(qa_repos.run_others).parameters["ends"].default is inspect.Parameter.empty


def test_a_fix_whose_tests_the_end_of_the_pass_cut_short_is_no_failure_of_its_vendor():
    gh, clock = GH([pr()]), Clock()
    c = timed(gh, clock, [Slow(clock, 1, "anthropic"), Model("openai", [CHANGES])], qa.PASS_S)
    c.chain = 0

    class LateTests(Calls):
        n = 1

        def run(self, mode, brief):
            super().run(mode, brief)
            clock.now = c.ends - 5                         # its last test run was cut off here
            return SimpleNamespace(status="failed", tests_passed=False, cost_usd=0.5, failure="step limit reached")
    c.make_agent = lambda provider, ws: LateTests(provider, ws)
    qa.run(c)
    began = clock.now
    assert "ended while the fixer was testing" in qa.run(c)[0]["status"]
    fix = qa.records(gh, 7, LOGIN, SECRET)[-1]
    assert fix["kind"] == "fix" and fix["stopped"] is True and not fix.get("dropped") and fix["cost_usd"] == 0.2
    assert fix["at"] == c.ends - 5 > began                 # dated when it ended


def test_a_reply_is_sized_to_what_the_week_still_allows(monkeypatch):
    monkeypatch.setattr(qa, "worst_case", lambda provider, text, tokens: tokens * 1e-4)
    short = SimpleNamespace(budget=SimpleNamespace(week_left=lambda: 0.8))
    assert qa.allowance(short, "", 3.0) == 8_000
    assert qa.allowance(SimpleNamespace(budget=SimpleNamespace(week_left=lambda: None)), "", 3.0) == qa.REVIEW_TOKENS


def test_the_week_left_counts_only_the_last_seven_days(tmp_path):
    from runtime.budget import Budget, BudgetPolicy
    from runtime.store import Store
    store = Store(str(tmp_path / "x.db"))
    assert Budget(store).week_left() is None
    budget = Budget(store, BudgetPolicy(weekly_usd=10.0))
    budget.carry(4.0, "earlier")
    assert budget.week_left() == pytest.approx(6.0)
    now = store.clock()
    store.clock = lambda: now + 8 * 86400
    assert budget.week_left() == pytest.approx(10.0)


def test_looking_at_the_key_has_a_time_limit_of_its_own(monkeypatch):
    from runtime import pilot_spend, providers
    wall, given = Wall(monkeypatch, pilot_spend), []

    def transport(*args):
        given.append(providers._CALL_ENDS.get() - wall.now)
        raise TimeoutError
    p = pilot_spend.PilotOpenRouter("openai/x", None, "key", "label", 1.0, transport)
    with pytest.raises(providers.ProviderError) as said:
        p.verify_cap()
    assert given == [pilot_spend.METADATA_S] and providers._CALL_ENDS.get() is None
    assert not getattr(said.value, "possibly_billed", False)   # nothing was asked of a model


def test_fetching_a_test_image_ends_with_the_pass():
    from runtime import qa_repos, workspace
    given = []

    def run(cmd, timeout, **kw):
        given.append(timeout)
        return SimpleNamespace(returncode=0)
    qa_repos.ready_image("python@sha256:" + "a" * 64, run)
    token = workspace.GIT_LEFT.set(lambda: 45)
    try:
        qa_repos.ready_image("python@sha256:" + "a" * 64, run)
    finally:
        workspace.GIT_LEFT.reset(token)
    assert given == [600, 45]


def test_building_a_test_image_ends_with_the_pass_too(tmp_path):
    from runtime import qa_repos, workspace
    left, given = [100.0], []

    def docker(cmd, timeout, **kw):
        given.append((cmd[1], timeout))
        left[0] -= pull if cmd[1] == "pull" else 0
        if cmd[1] == "build":
            open(cmd[cmd.index("--iidfile") + 1], "w").write("sha256:" + "a" * 64)
        return SimpleNamespace(returncode=0)
    image = "python@sha256:" + "a" * 64
    token = workspace.GIT_LEFT.set(lambda: left[0])
    try:
        pull = 40
        qa_repos.build_image(image, "x", tmp_path, docker)
        with pytest.raises(ValueError, match="too little"):     # the second fetch leaves 20 seconds
            qa_repos.build_image(image, "x", tmp_path, docker)
    finally:
        workspace.GIT_LEFT.reset(token)
    qa_repos.build_image(image, "x", tmp_path, docker)
    assert given == [("pull", 100.0), ("build", 60.0), ("pull", 60.0), ("pull", 600), ("build", 900)]


def test_a_fixers_checkout_ends_with_the_pass_and_its_push_does_not_inherit_it():
    from runtime.workspace import GIT_LEFT
    clock, seen = Clock(), []
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES])])
    c.clock, c.ends = clock, clock() + 3600
    real = c.make_ws

    def make_ws(branch):
        seen.append(GIT_LEFT.get()())
        return real(branch)
    c.make_ws = make_ws
    qa.run(c)
    qa.run(c)
    assert seen and 0 < seen[-1] <= 3600 and GIT_LEFT.get() is None


def test_each_other_repositorys_pass_gets_the_limits_of_this_one(monkeypatch):
    from runtime import qa_repos
    from tests.test_qa_ajllm import API, App, ENV, Layer, budget
    seen = []
    monkeypatch.setattr(qa, "run", lambda ctx, base=None: seen.append(ctx) or [])
    app = App(transport=API())
    qa_repos.run_others({**ENV, "LEDGERSLAB_QA_REPOS": "AJ78607860/Caliber", "LEDGERSLAB_QA_REPO_USD": "12"}, budget=budget(), trusted=set(), secret=b"s" * 32,
                        per_pr_usd=3.0, stopped=None, gate=None, app=app, installation=app.installation(),
                        transport=Layer(), ends=1234.5)
    assert seen and all((c.pass_usd, c.lanes, c.ends) == (12.0, qa.LANES, 1234.5) for c in seen)
