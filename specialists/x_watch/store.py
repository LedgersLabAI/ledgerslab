"""One customer's list of topics, and what was read about them. It never keeps a post's text.

For each post it holds X's id, the reading and the words used, for as long as X shows
the post, and never longer than KEEP. An author is a scrambled tag that only serves to
count each person once. Nothing here can look a person up or list what they posted.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass

from .reader import Reading, plain, read

HOUR, DAY = 3600, 86400
KEEP = 7 * DAY      # nothing about a single post is kept longer than this
CONFIRM = DAY       # nor longer than this without X showing that the post is still there

SCHEMA = """
PRAGMA secure_delete = ON;
CREATE TABLE IF NOT EXISTS owner (one INTEGER PRIMARY KEY CHECK (one = 1), operator TEXT NOT NULL, key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS posts (
  id TEXT NOT NULL, topic TEXT NOT NULL, at REAL NOT NULL, confirmed REAL NOT NULL, author TEXT NOT NULL,
  copy TEXT NOT NULL, official INTEGER NOT NULL, reading TEXT NOT NULL, words TEXT NOT NULL, PRIMARY KEY (id, topic));
CREATE TABLE IF NOT EXISTS counts (topic TEXT, hour INTEGER, posts INTEGER NOT NULL, PRIMARY KEY (topic, hour));
CREATE TABLE IF NOT EXISTS word_days (day INTEGER, word TEXT, voices INTEGER NOT NULL, PRIMARY KEY (day, word));
CREATE TABLE IF NOT EXISTS spent (day INTEGER PRIMARY KEY, requests INTEGER NOT NULL, posts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS alerted (topic TEXT, kind TEXT, at REAL NOT NULL, size INTEGER NOT NULL, PRIMARY KEY (topic, kind));
"""


@dataclass(frozen=True)
class Topic:
    """A company or subject that the customer follows. Never a person."""
    id: str
    names: tuple[str, ...]              # "Lucky Comet", "@luckycomet"
    company: bool = True
    needs: tuple[str, ...] = ()         # for a name that is also a common word: one of these must be there too
    without: tuple[str, ...] = ()       # and none of these
    accounts: tuple[str, ...] = ()      # X's numbers for the company's own accounts, never a person's

    def __post_init__(self):
        if not self.id.strip() or not self.names or not all(
                plain(w) for w in (*self.names, *self.needs, *self.without)):
            raise ValueError("a topic needs an id and at least one name, and no blank words")

    def matches(self, text: str) -> bool:
        def has(words):
            return any(re.search(rf"(?<!\w){re.escape(plain(w))}(?!\w)", text) for w in words)
        return has(self.names) and (not self.needs or has(self.needs)) and not has(self.without)


@dataclass(frozen=True)
class Post:
    """What the connection to X hands over for one post."""
    id: str
    text: str
    lang: str
    at: float
    author: str
    official: str = ""      # the topic id, when the company's own account wrote it
    promoted: bool = False  # X marks it as an advert


@dataclass(frozen=True)
class Seen:
    at: float
    author: str
    copy: str
    official: bool
    reading: Reading
    words: frozenset[str]


def _words(text: str) -> list[str]:
    """Words and hashtags. Handles, links, emails and anything with a digit, such as a wallet, are left out."""
    text = re.sub(r"\S*(?:@|://|\d)\S*", " ", text)
    return sorted({w for w in re.findall(r"#?[^\W\d_]{4,24}", text)})


class Store:
    def __init__(self, operator: str, topics: Iterable[Topic], path: str = ":memory:", clock=time.time,
                 reader: Callable[[str, str], Reading] = read):
        self.topics, self._clock, self._read = {t.id: t for t in topics}, clock, reader
        if not operator.strip() or not self.topics:
            raise ValueError("a store belongs to one operator and needs a topic")
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.executescript(SCHEMA)
        self._db.execute("INSERT OR IGNORE INTO owner VALUES (1, ?, ?)", (operator, secrets.token_hex(32)))
        owner, key = self._db.execute("SELECT operator, key FROM owner").fetchone()
        if owner != operator:
            self._db.close()
            raise PermissionError("this store belongs to another operator")
        self._key = bytes.fromhex(key)

    def now(self) -> float:
        return float(self._clock())

    def _tag(self, value: str) -> str:
        return hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()

    def purge(self) -> None:
        now = self.now()
        self._db.execute("DELETE FROM posts WHERE at <= ? OR confirmed <= ?", (now - KEEP, now - CONFIRM))

    def add(self, posts: Iterable[Post]) -> int:
        """Read each post now and keep only the reading. Returns how many were about a topic."""
        self.purge()
        now, kept = self.now(), 0
        for post in posts:
            # An edited post may no longer be about the topic, so the old reading always goes first.
            self.forget([post.id])
            if not now - KEEP < post.at <= now + 60:
                continue
            text = plain(post.text)
            reading = self._read(post.text, post.lang)
            if post.promoted:
                reading = Reading(**{**asdict(reading), "paid": True})
            body = re.sub(r"https?://\S+|@\w+|[^\w\s]|\d", " ", text).split()
            # "My withdrawal is stuck" is what many real people write. Only a longer text counts as a copy.
            copy = self._tag("copy:" + " ".join(body)) if len(body) >= 8 else ""
            found = [t.id for t in self.topics.values() if t.matches(text) or post.official == t.id]
            for topic in found:
                self._db.execute("INSERT INTO posts VALUES (?,?,?,?,?,?,?,?,?)", (
                    post.id, topic, post.at, now, self._tag("author:" + post.author), copy,
                    post.official == topic, json.dumps(asdict(reading)), json.dumps(_words(text))))
            kept += bool(found)
        return kept

    def forget(self, ids: Iterable[str]) -> None:
        """X no longer shows these: deleted, made private, suspended or edited."""
        self._db.executemany("DELETE FROM posts WHERE id = ?", ((i,) for i in ids))

    def confirm(self, ids: Iterable[str]) -> None:
        """X still shows these, unchanged."""
        self.purge()    # so that a late answer can't bring back what has already run out
        self._db.executemany("UPDATE posts SET confirmed = ? WHERE id = ?", ((self.now(), i) for i in ids))

    def to_confirm(self) -> list[str]:
        """The ids to ask X about, oldest check first."""
        self.purge()
        return [i for (i,) in self._db.execute("SELECT id FROM posts GROUP BY id ORDER BY MIN(confirmed), id")]

    def seen(self, topic: str | None, start: float, end: float) -> list[Seen]:
        """Readings from ``start`` up to ``end``, newest first. With no topic, each post comes once."""
        self.purge()
        rows = self._db.execute(
            "SELECT at, author, copy, official, reading, words FROM posts WHERE at >= ? AND at < ? "
            + ("AND topic = ? " if topic else "GROUP BY id ") + "ORDER BY at DESC, id",
            (start, end, topic) if topic else (start, end)).fetchall()
        out = []
        for at, author, copy, official, reading, words in rows:
            r = json.loads(reading)
            r["problems"], r["activity"] = tuple(r["problems"]), tuple(r["activity"])
            out.append(Seen(at, author, copy, bool(official), Reading(**r), frozenset(json.loads(words))))
        return out

    def set_counts(self, topic: str, hours: dict[int, int]) -> None:
        """X's own count of posts for each full hour, named by the hour's start."""
        if topic not in self.topics or any(h % HOUR or n < 0 for h, n in hours.items()):
            raise ValueError("counts need a known topic, full hours and no negative number")
        self._db.executemany("INSERT OR REPLACE INTO counts VALUES (?,?,?)",
                             ((topic, h, n) for h, n in hours.items()))

    def counts(self, topic: str, start: float, end: float) -> dict[int, int]:
        return dict(self._db.execute("SELECT hour, posts FROM counts WHERE topic = ? AND hour >= ? AND hour < ?",
                                     (topic, start, end)))

    def close_words(self, day: int, words: dict[str, int]) -> None:
        self._db.execute("DELETE FROM word_days WHERE day = ?", (day,))
        # The blank word marks a day that was looked at, even if nothing was common enough to keep.
        self._db.executemany("INSERT INTO word_days VALUES (?,?,?)", ((day, w, n) for w, n in {"": 0, **words}.items()))

    def word_days(self, before: int, days: int = 7) -> list[dict[str, int]]:
        found: dict[int, dict[str, int]] = {}
        for day, word, n in self._db.execute("SELECT day, word, voices FROM word_days WHERE day < ? AND day >= ?",
                                             (before, before - days)):
            found.setdefault(day, {})[word] = n
        return list(found.values())

    def spend(self, day: int, requests: int, posts: int, most_requests: int, most_posts: int) -> bool:
        """Add to the day's use, unless that would pass either limit. One step, so two runs can't both fit."""
        self._db.execute("INSERT OR IGNORE INTO spent VALUES (?, 0, 0)", (day,))
        return self._db.execute(
            "UPDATE spent SET requests = requests + ?, posts = posts + ? WHERE day = ? AND requests + ? <= ? AND posts + ? <= ?",
            (requests, posts, day, requests, most_requests, posts, most_posts)).rowcount == 1

    def last_alert(self, topic: str, kind: str) -> tuple[float, int] | None:
        return self._db.execute("SELECT at, size FROM alerted WHERE topic = ? AND kind = ?", (topic, kind)).fetchone()

    def set_alerted(self, topic: str, kind: str, size: int) -> None:
        self._db.execute("INSERT OR REPLACE INTO alerted VALUES (?,?,?,?)", (topic, kind, self.now(), size))
