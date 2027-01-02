"""The only way to X: two read-only requests, to one fixed host, under a daily limit.

It asks for X's hourly counts and for recent posts. It has no way to post, reply, like
or message, and never follows a redirect. An answer it can't read is an error, never "no
posts". No error holds the key, the search or the reply. docs/x-watch.md has the sources.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from urllib.parse import urlencode

from runtime.providers import Transport, no_redirect_transport

from .store import DAY, HOUR, Post, Store, Topic

HOST = "https://api.x.com"
COUNTS, SEARCH = "/2/tweets/counts/recent", "/2/tweets/search/recent"
LONGEST = 512       # X's limit for a self-serve search. An Enterprise contract may allow more.
TIMEOUT = 20.0


class Unavailable(Exception):
    """X could not answer. Safe to show."""


class LimitReached(Unavailable):
    """The customer's own daily limit."""


def search_for(topic: Topic) -> str:
    """The search for one topic. Reposts and X's adverts-only posts are left out."""
    def term(words: str) -> str:    # Topic has already refused any name that could change the search
        return words if words[0] in "@#" else f'"{words}"'

    def any_of(words):
        return "(" + " OR ".join(map(term, words)) + ")"
    parts = [any_of(topic.names)] + ([any_of(topic.needs)] if topic.needs else [])
    query = " ".join(parts + ["-" + term(w) for w in topic.without] + ["-is:retweet", "-is:nullcast"])
    if len(query) > LONGEST:
        raise ValueError(f"the search for {topic.id} is longer than X allows; use fewer or shorter names")
    return query


def _time(value) -> float:
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        raise Unavailable("X's reply had a time that can't be read") from None
    if at.tzinfo is None:
        raise Unavailable("X's reply had a time without a zone")
    return at.timestamp()


def _stamp(at: float) -> str:
    return datetime.fromtimestamp(int(at), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _off(*request):
    raise Unavailable("the connection to X is off")


class X:
    def __init__(self, key: str, spend: Callable[[int, int], None], transport: Transport = _off):
        """``spend(requests, posts)`` is asked before every request, and raises to refuse it."""
        if not key or any(c.isspace() or not c.isprintable() for c in key):
            raise ValueError("the X key is missing or has a space in it")
        self._key, self._spend, self._send = key, spend, transport

    def _get(self, path: str, settings: dict, posts: int = 0) -> dict:
        self._spend(1, posts)
        try:
            status, raw = self._send("GET", f"{HOST}{path}?{urlencode(settings)}",
                                     {"Authorization": f"Bearer {self._key}", "Accept": "application/json"}, None, TIMEOUT)
        except Unavailable:
            raise
        except Exception as exc:
            raise Unavailable(f"X could not be reached ({type(exc).__name__})") from None
        if status != 200:
            raise Unavailable({401: "X refused the key", 403: "X says this account may not do that",
                               429: "X's own limit is reached"}.get(status, f"X answered with status {status}"))
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        # A 200 can still carry errors, and then what is there may be only a part.
        if not isinstance(data, dict) or data.get("errors") or not isinstance(data.get("meta"), dict):
            raise Unavailable("X's reply can't be read, or is incomplete")
        return data

    def counts(self, topic: Topic) -> dict[int, int]:
        """Posts in each full hour of the last week."""
        out, data = {}, self._get(COUNTS, {"query": search_for(topic), "granularity": "hour"})
        if data["meta"].get("next_token"):
            raise Unavailable("X's reply had only some of the hours")
        for row in self._rows(data):
            start, end = _time(row.get("start")), _time(row.get("end"))
            number = row.get("tweet_count", row.get("post_count"))     # X's own pages use both names
            if type(number) is not int or number < 0:
                raise Unavailable("X's reply had a count that can't be read")
            # The first and last pieces are part of an hour, and would look like a sudden drop.
            if start % HOUR == 0 and end - start == HOUR:
                out[int(start)] = number
        if not out:
            raise Unavailable("X's reply had no full hour in it")
        return out

    def posts(self, topic: Topic, start: float, end: float, most: int = 10) -> list[Post]:
        """The newest posts from one stretch of time. One request, and never more than ``most``."""
        if not 10 <= most <= 100:
            raise ValueError("X returns from 10 to 100 posts at a time")
        data = self._get(SEARCH, {"query": search_for(topic), "max_results": most, "start_time": _stamp(start),
                                  "end_time": _stamp(end), "tweet.fields": "created_at,lang,author_id,paid_partnership"},
                         posts=most)
        rows, number = self._rows({"data": [], **data}), data["meta"].get("result_count")
        if type(number) is not int or number != len(rows) or number > most:
            raise Unavailable("X's reply had a different number of posts from what it said, or from what was asked")
        out = []
        for row in rows:
            if not all(isinstance(row.get(k), str) and row[k] for k in ("id", "text", "author_id")) \
                    or not isinstance(row.get("lang", ""), str) or type(row.get("paid_partnership", False)) is not bool:
                raise Unavailable("X's reply had a post that can't be read")
            out.append(Post(row["id"], row["text"], row.get("lang") or "und", _time(row.get("created_at")), row["author_id"],
                            promoted=row.get("paid_partnership") is True))
        return out

    @staticmethod
    def _rows(data: dict) -> list[dict]:
        rows = data.get("data")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise Unavailable("X's reply can't be read")
        return rows


def daily_limit(store: Store, requests: int, posts: int) -> Callable[[int, int], None]:
    """Counts what is asked for, before it is asked. A failed request still counts, because X may charge for it."""
    def spend(more_requests: int, more_posts: int) -> None:
        if not store.spend(int(store.now() // DAY), more_requests, more_posts, requests, posts):
            raise LimitReached("today's limit for reading X is reached")
    return spend


def collect(store: Store, x: X, most: int = 10) -> dict[str, str]:
    """One pass, meant for every hour: new counts, and a few posts from the last hour, for each topic.

    Returns what went wrong for each topic. One that fails doesn't stop the others, and leaves a gap
    that shows as unknown. Reaching the daily limit stops the pass."""
    now, failed = store.now(), {}
    for topic in store.topics.values():
        try:
            store.set_counts(topic.id, x.counts(topic))
            store.add(x.posts(topic, now - HOUR, now - 30, most))   # X wants the end to be a little in the past
        except LimitReached as exc:
            failed[topic.id] = str(exc)
            break
        except (Unavailable, ValueError) as exc:    # ValueError: a search that is too long
            failed[topic.id] = str(exc)
    return failed


def key_check(env: dict, transport: Transport = no_redirect_transport) -> list[str]:
    """Makes at most two small requests, about X's own developer account, and prints no values from them."""
    if env.get("X_WATCH_LIVE") != "on":
        raise RuntimeError("X_WATCH_LIVE isn't on")
    if not env.get("X_WATCH_KEY"):
        raise RuntimeError("X_WATCH_KEY is missing")
    topic = Topic("test", ("@XDevelopers",))
    store = Store("key check", [topic])
    try:
        x = X(env["X_WATCH_KEY"], daily_limit(store, 2, 10), transport)
        hours = x.counts(topic)
        found = x.posts(topic, store.now() - DAY, store.now() - 30)
    except (Unavailable, ValueError) as exc:
        return [f"The check failed: {exc}."]
    return ["X accepted the key.", f"Counts can be read: {len(hours)} full hours.",
            f"Posts can be read: {len(found)}." if found else "The search worked, but found no posts, so their format isn't checked."]
