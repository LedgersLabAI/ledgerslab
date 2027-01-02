"""Finding songs (runtime/songs.py): what is sent, what comes back, and what each failure says."""
import json
import urllib.parse

import pytest

from runtime.jarvis_brain import changes
from runtime.songs import KEEP_S, SongError, Songs

ENV = {"JARVIS_YOUTUBE_KEY": "made-up-key"}


def item(video, title="A &amp; B", by="Someone"):
    return {"id": {"videoId": video}, "snippet": {"title": title, "channelTitle": by}}


def songs(answer=None, status=200, env=ENV):
    calls, now = [], [1000.0]

    def transport(method, url, headers, body, timeout):
        calls.append((method, url, headers, body))
        if isinstance(answer, Exception):
            raise answer
        return status, answer if isinstance(answer, bytes) else json.dumps(answer or {}).encode()
    s = Songs(transport, env=env, clock=lambda: now[0])
    return s, calls, now


def test_only_playable_music_is_asked_for_and_the_key_is_never_in_the_address():
    s, calls, _ = songs({"items": [item("abcdefghijk"), item("bad id"), {"id": {"playlistId": "x"}}, item("ABCDEFGHIJ_")]})
    assert s.find("  Nina   Simone ") == [{"id": "abcdefghijk", "title": "A & B", "by": "Someone"}, {"id": "ABCDEFGHIJ_", "title": "A & B", "by": "Someone"}]
    method, url, headers, body = calls[0]
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert url.startswith("https://www.googleapis.com/youtube/v3/search?") and (method, body) == ("GET", None)
    assert (query["q"], query["videoEmbeddable"], query["videoSyndicated"]) == ("Nina Simone", "true", "true")
    assert "made-up-key" not in url and headers["X-Goog-Api-Key"] == "made-up-key"


def test_the_same_song_is_searched_for_once_a_day():
    s, calls, now = songs({"items": [item("abcdefghijk")]})
    s.find("Nina Simone"), s.find("nina simone")
    assert len(calls) == 1
    now[0] += KEEP_S + 1
    s.find("Nina Simone")
    assert len(calls) == 2


@pytest.mark.parametrize("answer, status, code, words", [
    ({"error": {"errors": [{"reason": "quotaExceeded"}]}}, 403, 429, "used up"),
    ({"error": {"errors": [{"reason": "forbidden"}]}}, 403, 502, "JARVIS_YOUTUBE_KEY"),
    ({"error": "odd"}, 400, 502, "JARVIS_YOUTUBE_KEY"), ({}, 500, 502, "didn't answer"),
    (b"<html>", 200, 502, "didn't answer"), (OSError("made-up-key"), 0, 502, "didn't answer")])
def test_each_failure_says_what_happened_and_is_not_kept(answer, status, code, words):
    s, calls, _ = songs(answer, status)
    for _ in range(2):
        with pytest.raises(SongError) as e:
            s.find("x")
        assert e.value.status == code and words in str(e.value) and "made-up-key" not in str(e.value)
    assert len(calls) == 2


def test_without_a_key_or_a_song_nothing_is_sent():
    for s, calls, _, asked in ((*songs(env={}), "x"), (*songs(), " "), (*songs(), "x" * 201)):
        with pytest.raises(SongError):
            s.find(asked)
        assert calls == []


def test_the_model_can_ask_for_a_song():
    assert changes([{"act": "play", "to": "Nina Simone"}, {"act": "play", "to": ""}]) == [{"do": "song", "find": "Nina Simone"}]
