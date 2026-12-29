"""Nothing paid may start too late in a run, inside a step as well as at its start."""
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
    assert out["caught"] is None and "too little time" in out["error"] and ws.removed
    assert len(ws.ran) == (0 if left == 10 else 1)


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
