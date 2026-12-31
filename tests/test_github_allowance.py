"""On 31 Dec 2026 the live site couldn't read GitHub for part of every hour, and
two restarts in that time left it without its registered model: the controls were
read from GitHub once, at the start, and never again."""
import json

import runtime.__main__ as cli
import runtime.providers as providers
from runtime.control import LocalControlStore, control_comment, default_state
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.jarvis import Jarvis, PublicReader, TokenReader

KEY = b"k" * 32
MODEL = {"enabled": True, "fallbacks": [], "functions": ["build"], "note": ""}


def signed():
    state = default_state()
    state["models"]["ajllm/standard"] = MODEL
    return state


class GitHub:
    """The control issue, with a switch for GitHub refusing every read."""

    def __init__(self, state):
        self.refuse, self.posts = True, []
        self.comments = [{"user": {"id": 7}, "body": control_comment(state, 4, KEY, "set")}]

    def __call__(self, method, url, headers, body, timeout):
        if method == "POST":
            self.posts.append(url)
            return 201, b"{}"
        if self.refuse:
            return 403, b"{}"
        return 200, json.dumps(self.comments if "/comments" in url else {"locked": True}).encode()


class Published:
    def __init__(self):
        self.states = []

    def publish(self, state, version, reason):
        self.states.append(state)


def restorer(monkeypatch, store, github):
    monkeypatch.setenv("LEDGERSLAB_CONTROL_TRUSTED_IDS", "7")
    monkeypatch.setattr(providers, "urllib_transport", github)
    return lambda: cli._restore_controls(store, "o/r", 23, KEY, "secret-token")


def test_a_refused_restore_is_tried_again_until_the_model_is_back(monkeypatch, caplog):
    store, github = LocalControlStore(":memory:"), GitHub(signed())
    restore = restorer(monkeypatch, store, github)
    assert restore() is False and store.current()[1]["models"] == {}
    assert "HTTP 403" in caplog.text and "secret-token" not in caplog.text
    waits = []

    def wait(seconds):
        waits.append(seconds)
        github.refuse = len(waits) < 3
    cli._keep_restoring(restore, wait)
    assert waits == [60, 60, 60] and store.current()[1]["models"]["ajllm/standard"]["enabled"]


def test_a_restore_never_replaces_what_an_administrator_changed():
    store = LocalControlStore(":memory:")
    store.update({"master_stop": True}, "aj", "stop", 1)
    assert store.restore(signed(), "restore", "late", only_fresh=True) == 2
    assert store.current()[1]["master_stop"] is True


def test_looking_at_a_fresh_store_never_publishes_its_defaults():
    out = Published()
    centre = ControlCentre(LocalControlStore(":memory:"), None, AdminAuth(None), {}, publisher=out)
    centre.view()
    assert out.states == []


def test_a_change_before_the_restore_keeps_the_signed_controls(monkeypatch):
    store, github, out = LocalControlStore(":memory:"), GitHub(signed()), Published()
    centre = ControlCentre(store, None, AdminAuth(None), {}, publisher=out,
                           restore=restorer(monkeypatch, store, github))
    github.refuse = False
    centre.change({"master_stop": True}, "stop", None)
    assert out.states[-1]["master_stop"] and "ajllm/standard" in out.states[-1]["models"]
    # GitHub refusing the read never blocks a stop.
    late = LocalControlStore(":memory:")
    github.refuse = True
    ControlCentre(late, None, AdminAuth(None), {}, restore=restorer(monkeypatch, late, github)).change(
        {"master_stop": True}, "stop", None)
    assert late.current()[1]["master_stop"]


def test_the_token_reader_asks_conditionally_and_signed_in():
    seen = []

    def opener(url, headers):
        seen.append((url, headers["Authorization"], headers.get("If-None-Match")))
        if headers.get("If-None-Match"):
            return 304, {"X-RateLimit-Remaining": "4999"}, b""
        return 200, {"ETag": '"v1"', "X-RateLimit-Remaining": "4999",
                     "X-Final-Url": "https://api.github.com/repositories/9/issues"}, b"[1]"
    reader = TokenReader("secret-token", opener)
    assert reader.get("/repos/a/b/issues") == reader.get("/repos/a/b/issues") == [1]
    assert seen == [("https://api.github.com/repos/a/b/issues", "token secret-token", None),
                    ("https://api.github.com/repositories/9/issues", "token secret-token", '"v1"')]
    assert "secret-token" not in repr(reader)


def test_a_used_up_allowance_says_when_github_answers_again():
    reader = PublicReader(lambda url, headers: (403, {"X-RateLimit-Remaining": "0",
                                                      "X-RateLimit-Reset": "1800"}, b"{}"), clock=lambda: 1000)
    assert reader.limited() is None
    try:
        reader.get("/repos/a/b/issues")
    except LookupError:
        pass
    assert reader.limited() == 1800

    class Host:
        key = centre = writer = assistant = None
    host = Host()
    host.reader = reader
    assert "00:30 UTC" in Jarvis._source_reasons(host, {})["github"]
