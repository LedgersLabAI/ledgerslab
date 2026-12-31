"""The case store: every screening and every person's decision, never changed.

Each entry holds the hash of the one before it, so an edit or a gap shows. The
newest hash is also kept outside the database, so losing the newest entries
shows too. The bot writes screenings. Only a signed-in reviewer closes a case.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from typing import Callable

from .policy import Link

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
  seq INTEGER PRIMARY KEY, payout TEXT NOT NULL, kind TEXT NOT NULL, at REAL NOT NULL,
  body TEXT NOT NULL, previous TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wallets (
  customer TEXT NOT NULL, how TEXT NOT NULL, key TEXT NOT NULL, payout TEXT NOT NULL,
  UNIQUE (customer, how, key, payout));
CREATE INDEX IF NOT EXISTS wallets_key ON wallets (key);
CREATE TRIGGER IF NOT EXISTS entries_no_update BEFORE UPDATE ON entries
  BEGIN SELECT RAISE(ABORT, 'case entries are append-only'); END;
CREATE TRIGGER IF NOT EXISTS entries_no_delete BEFORE DELETE ON entries
  BEGIN SELECT RAISE(ABORT, 'case entries are append-only'); END;
CREATE TRIGGER IF NOT EXISTS wallets_no_update BEFORE UPDATE ON wallets
  BEGIN SELECT RAISE(ABORT, 'the wallet index is append-only'); END;
CREATE TRIGGER IF NOT EXISTS wallets_no_delete BEFORE DELETE ON wallets
  BEGIN SELECT RAISE(ABORT, 'the wallet index is append-only'); END;
"""
DECISIONS = ("release", "refuse", "report")


def _hash(previous: str, payout: str, kind: str, at: float, body: str) -> str:
    return hashlib.sha256(json.dumps([previous, payout, kind, at, body]).encode()).hexdigest()


class StoreDamaged(RuntimeError):
    """The database and its outside mark disagree. A person must look before it is used again."""


@dataclass(frozen=True)
class Reviewer:
    """A person the host has signed in and allows to decide cases."""
    id: str
    name: str


# Turns the host's own proof of sign-in into the reviewer, or None if it isn't one.
SignIn = Callable[[object], Reviewer | None]


class Mark:
    """The newest entry's number and hash, kept apart from the database."""

    def __init__(self):
        self._value = (0, "")

    def load(self) -> tuple[int, str]:
        return self._value

    def save(self, seq: int, digest: str) -> None:
        self._value = (seq, digest)


class FileMark(Mark):
    """A mark in a file. Keep it somewhere that whoever can change the database can't change."""

    def __init__(self, path: str):
        self._path = path

    def load(self):
        try:
            with open(self._path, encoding="utf-8") as file:
                seq, digest = json.load(file)
        except FileNotFoundError:
            return 0, ""
        except (ValueError, TypeError):
            raise StoreDamaged("the mark can't be read") from None
        return seq, digest

    def save(self, seq, digest):
        with open(self._path + ".new", "w", encoding="utf-8") as file:
            json.dump([seq, digest], file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(self._path + ".new", self._path)


class Cases:
    def __init__(self, path: str = ":memory:", mark: Mark | None = None,
                 sign_in: SignIn = lambda proof: None, clock=time.time):
        self._db, self._clock = sqlite3.connect(path, isolation_level=None), clock
        self._mark, self._sign_in = mark or Mark(), sign_in
        self._db.executescript(SCHEMA)

    def _append(self, payout: str, kind: str, body: dict, wallets=()) -> None:
        text, at = json.dumps(body, sort_keys=True), float(self._clock())
        with closing(self._db.cursor()) as cur:
            cur.execute("BEGIN IMMEDIATE")
            try:
                last = cur.execute("SELECT seq, hash FROM entries ORDER BY seq DESC LIMIT 1").fetchone()
                seq, previous = last or (0, "")
                if self._mark.load() != (seq, previous):
                    raise StoreDamaged("the newest case entries don't match the mark")
                digest = _hash(previous, payout, kind, at, text)
                cur.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?)",
                            (seq + 1, payout, kind, at, text, previous, digest))
                cur.executemany("INSERT OR IGNORE INTO wallets VALUES (?,?,?,?)", wallets)
                # Before the commit: a crash between the two stops the store, and never hides a loss.
                self._mark.save(seq + 1, digest)
                cur.execute("COMMIT")
            except BaseException:
                cur.execute("ROLLBACK")
                raise

    def add_screening(self, payout: str, customer: str, body: dict, wallets) -> None:
        """``wallets`` are (how, key) pairs. They go in the entry too, so the index can be checked."""
        self._append(payout, "screening", {**body, "customer": customer, "wallets": sorted(wallets)},
                     [(customer, how, key, payout) for how, key in sorted(wallets)])

    def add_decision(self, payout: str, proof: object, decision: str, note: str) -> None:
        """Record what a signed-in reviewer decided. This tells no payment system anything.

        ``proof`` is whatever the host's sign-in accepts. The name in the record
        comes from that sign-in, never from the caller."""
        person = self._sign_in(proof)
        if not isinstance(person, Reviewer) or not person.id.strip() or not person.name.strip():
            raise PermissionError("only a signed-in reviewer can decide a case")
        if decision not in DECISIONS or not note.strip():
            raise ValueError("a decision needs a known outcome and a note")
        if not any(kind == "screening" for kind, _, _ in self.history(payout)):
            raise ValueError("no screening to decide on")
        self._append(payout, "decision", {"person": person.name, "person_id": person.id, "decision": decision,
                                          "note": note.strip()})

    def history(self, payout: str) -> list[tuple[str, float, dict]]:
        return [(kind, at, json.loads(body)) for kind, at, body in self._db.execute(
            "SELECT kind, at, body FROM entries WHERE payout = ? ORDER BY seq", (payout,))]

    def links(self, customer: str, keys: set[str]) -> list[Link]:
        """Other customers seen with any of these wallets or owner groups."""
        found = set()
        for key in keys:
            found |= {(c, how) for c, how in self._db.execute(
                "SELECT customer, how FROM wallets WHERE key = ? AND customer != ?",
                (key, customer))}
        return [Link(c, how) for c, how in sorted(found)]

    def earlier_payouts(self, key: str, payout: str) -> list[str]:
        """Withdrawals screened before to the same wallet, for any customer."""
        return [p for (p,) in self._db.execute(
            "SELECT DISTINCT payout FROM wallets WHERE key = ? AND how = 'payout wallet' "
            "AND payout != ? ORDER BY payout", (key, payout))]

    def intact(self) -> bool:
        """True when no entry was changed, none is missing, the newest included, and the
        wallet index that finds linked customers holds exactly what the entries say."""
        previous, expected, indexed = "", 1, set()
        for seq, payout, kind, at, body, before, digest in self._db.execute(
                "SELECT seq, payout, kind, at, body, previous, hash FROM entries ORDER BY seq"):
            if (seq != expected or before != previous
                    or digest != _hash(previous, payout, kind, at, body)):
                return False
            previous, expected = digest, seq + 1
            if kind == "screening":
                record = json.loads(body)
                indexed |= {(record["customer"], how, key, payout) for how, key in record["wallets"]}
        if set(self._db.execute("SELECT customer, how, key, payout FROM wallets")) != indexed:
            return False
        try:
            return self._mark.load() == (expected - 1, previous)
        except StoreDamaged:
            return False
