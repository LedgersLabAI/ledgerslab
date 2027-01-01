"""On 31 Dec 2026 the live site couldn't read GitHub for part of every hour, and
two restarts in that time left it without its registered model: the controls were
read from GitHub once, at the start, and never again."""
import json

import pytest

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


def centre_for(monkeypatch, github):
    monkeypatch.setenv("LEDGERSLAB_CONTROL_TRUSTED_IDS", "7")
    monkeypatch.setattr(providers, "urllib_transport", github)
    store, out = LocalControlStore(":memory:"), Published()
    return ControlCentre(store, None, AdminAuth(None), {}, publisher=out,
                         restore=lambda: cli._restore_controls(store, "o/r", 23, KEY, "secret-token")), out


def test_a_refused_restore_is_tried_again_until_the_model_is_back(monkeypatch, caplog):
    github = GitHub(signed())
    centre, out = centre_for(monkeypatch, github)
    assert centre.unrestored and centre.store.current()[1]["models"] == {}
    assert "HTTP 403" in caplog.text and "secret-token" not in caplog.text
    real, tries = centre._restore, []

    def restore():
        tries.append(1)
        github.refuse = len(tries) < 3
        return real()
    centre._restore = restore
    centre.keep_restoring(every=0.001)
    assert len(tries) == 3 and not centre.unrestored
    assert centre.store.current()[1]["models"]["ajllm/standard"]["enabled"]
    assert out.states == [signed()]


def test_an_unrestored_host_never_publishes_its_defaults(monkeypatch):
    centre, out = centre_for(monkeypatch, GitHub(signed()))
    centre.view()
    fresh = Published()
    ControlCentre(LocalControlStore(":memory:"), None, AdminAuth(None), {}, publisher=fresh).view()
    assert out.states == fresh.states == []


def test_a_stop_before_the_restore_applies_at_once_and_keeps_the_record(monkeypatch):
    github = GitHub(signed())
    centre, out = centre_for(monkeypatch, github)
    centre._restore, real = lambda: pytest.fail("a stop must not wait for GitHub"), centre._restore
    done = centre.change({"master_stop": True}, "stop", 1)
    centre.view()
    assert centre.store.current()[1]["master_stop"] and done["publication"]["status"] == "waiting"
    assert out.states == [] and centre._kick.is_set()      # the retry is woken, not waited for
    centre._restore, github.refuse = real, False
    centre.keep_restoring()
    state = centre.store.current()[1]
    assert state["master_stop"] and state["models"]["ajllm/standard"]["enabled"]
    assert out.states == [state] and centre.publication["status"] == "confirmed"


def test_a_confirmed_resume_before_the_restore_still_counts(monkeypatch):
    stopped = signed()
    stopped["llm_stop"] = True
    github = GitHub(stopped)
    centre, _ = centre_for(monkeypatch, github)
    centre.change({"llm_stop": True}, "stop", None)
    centre.change({"llm_stop": False, "confirm": "RESUME"}, "resume", None)
    github.refuse = False
    centre.keep_restoring()
    assert centre.store.current()[1]["llm_stop"] is False


def test_a_restart_before_the_restore_still_publishes_nothing(monkeypatch, tmp_path):
    record = signed()
    record["master_stop"] = True
    github = GitHub(record)
    monkeypatch.setattr(providers, "urllib_transport", github)
    for name, value in {"DB": str(tmp_path / "c.db"), "ISSUE": "23", "KEY": KEY.decode(), "TRUSTED_IDS": "7",
                        "PUBLISH_TOKEN": "secret-token", "REPOSITORY": "o/r"}.items():
        monkeypatch.setenv("LEDGERSLAB_CONTROL_" + name, value)
    started = []
    monkeypatch.setattr(cli.threading.Thread, "start", lambda thread: started.append(thread._target))
    cli._control_centre(None).change({"llm_stop": True}, "stop", 1)
    centre = cli._control_centre(None)      # the same store, GitHub still refusing
    centre.view()
    assert centre.unrestored and github.posts == [] and started[-1] == centre.keep_restoring
    github.refuse = False
    centre.keep_restoring()
    state = centre.store.current()[1]
    assert state["master_stop"] and state["llm_stop"] and state["models"]["ajllm/standard"]["enabled"]
    assert len(github.posts) == 1
    centre.change({"llm_stop": False, "confirm": "RESUME"}, "resume", None)
    again = cli._control_centre(None)       # adopted: an older record never comes back
    assert not again.unrestored and len(started) == 2 and again.store.current()[1]["llm_stop"] is False


def test_an_unconfirmed_resume_never_lifts_a_stop_in_the_record(monkeypatch):
    record = signed()
    record["projects"]["caliber"] = {"paused": True}
    github = GitHub(record)
    centre, _ = centre_for(monkeypatch, github)
    centre.change({"project": "caliber", "paused": False}, "typo", None)
    centre.change({"llm_stop": True}, "stop", None)
    github.refuse = False
    centre.keep_restoring()
    state = centre.store.current()[1]
    assert state["projects"]["caliber"]["paused"] and state["llm_stop"]
    assert "change v2 not applied" in centre.store.history()[0]["reason"]


def test_an_issue_without_a_record_is_settled_and_changes_are_published(monkeypatch):
    github = GitHub(signed())
    github.refuse, github.comments = False, []
    centre, out = centre_for(monkeypatch, github)
    assert not centre.unrestored and centre.store.adopted()
    centre.change({"master_stop": True}, "stop", None)
    assert out.states[-1]["master_stop"]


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


def test_a_redirect_takes_the_token_only_to_github():
    import urllib.request
    from runtime.jarvis import _GitHubOnly
    request = urllib.request.Request("https://api.github.com/repos/a/b", headers={"Authorization": "token t"})
    follow = lambda url: _GitHubOnly().redirect_request(request, None, 301, "", {}, url)  # noqa: E731
    assert follow("https://api.github.com/repositories/9").full_url == "https://api.github.com/repositories/9"
    assert follow("https://api.github.com.evil.example/x") is follow("https://evil.example/") is None


def test_the_token_reader_keeps_no_reserve():
    reader = TokenReader("t", lambda url, headers: (200, {"X-RateLimit-Remaining": "50",
                                                          "X-RateLimit-Reset": "1800"}, b"[]"), clock=lambda: 1000)
    reader.get("/repos/a/b/issues")
    assert reader.limited() is None and reader.get("/repos/a/b/pulls") == []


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
