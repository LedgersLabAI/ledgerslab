"""A stop pressed in the Control Centre reaches the hosted runners, or the
Control Centre says why it did not (the repository moved, or its token can't write)."""
import json

import pytest

from runtime.control import (ControlGate, GitHubControlSource, LocalControlStore, PublishRefused,
                             post_record)
from runtime.control_centre import AdminAuth, ControlCentre, Publisher
from runtime.mission_records import MissionPublisher

KEY = b"k" * 32
MOVED = "https://api.github.com/repositories/99/issues/23/comments"


class Api:
    """GitHub's comment endpoint: scripted replies, then the comments posted."""
    def __init__(self, *replies):
        self.replies, self.urls, self.comments = list(replies), [], []

    def __call__(self, method, url, headers, body, timeout):
        self.urls.append(url)
        status, raw = self.replies.pop(0) if self.replies else (201, b"{}")
        if status < 300:
            self.comments.append({"user": {"id": 5}, "body": json.loads(body)["body"]})
        return status, raw

    def get(self, path):
        return self.comments if "/comments" in path else {"locked": True}


def centre(tmp_path, api):
    return ControlCentre(LocalControlStore(tmp_path / "c.db"), None, AdminAuth(None), {},
                         Publisher(api, "old/name", 23, KEY, "tok-secret"))


def test_a_stop_reaches_a_hosted_runner_after_the_repository_moved(tmp_path):
    api = Api((307, json.dumps({"url": MOVED}).encode()))
    done = centre(tmp_path, api).change({"master_stop": True}, "stop", 1)
    assert done["publication"]["status"] == "confirmed" and api.urls[1] == MOVED
    runner = ControlGate(GitHubControlSource(api, "new/name", 23, {5}, KEY), {})
    assert runner.execution_block() == "master kill switch is on"


@pytest.mark.parametrize("url", ["https://evil.example/repositories/99/issues/23/comments",
                                 "https://api.github.com/repositories/99/issues/24/comments", None])
def test_the_token_follows_no_other_address(url):
    api = Api((307, json.dumps({"url": url}).encode()))
    with pytest.raises(PublishRefused, match="HTTP 307"):
        post_record(api, "old/name", 23, "tok-secret", "body", "test")
    assert len(api.urls) == 1


@pytest.mark.parametrize("status,raw,why", [
    (401, b"{}", "expired or is wrong"), (404, b"{}", "can't write"), (403, b"{}", "can't write"),
    (403, b'{"message": "API rate limit exceeded"}', "limit is used up"), (500, None, "refused the record")])
def test_a_refusal_is_named_without_the_token(tmp_path, caplog, status, raw, why):
    c = centre(tmp_path, Api((status, raw)))
    error = c.change({"master_stop": True}, "stop", 1)["publication"]["error"]
    assert why in error and str(status) in error
    assert why in caplog.text and "tok-secret" not in caplog.text + error
    assert c.store.current()[1]["master_stop"]      # applied on this host all the same


def test_allowing_unregistered_models_keeps_every_switch(tmp_path):
    api = Api()
    c = centre(tmp_path, api)
    c.change({"unlisted_models": "allow", "confirm": "RESUME"}, "all models", 1)
    gate = lambda: ControlGate(GitHubControlSource(api, "new/name", 23, {5}, KEY), {})  # noqa: E731
    assert gate().request_block("openrouter", "a/b", "build") is None
    c.change({"llm_stop": True}, "stop", 2)
    assert "disabled" in gate().request_block("openrouter", "a/b", "build")


def test_a_mission_record_follows_the_move_too(monkeypatch):
    monkeypatch.setattr("runtime.mission_records.comment", lambda payload, key: "signed")
    api = Api((307, json.dumps({"url": MOVED}).encode()))
    MissionPublisher(api, "old/name", 23, KEY, "tok-secret").publish({"mission": "m"})
    assert api.urls[1] == MOVED and len(api.comments) == 1
