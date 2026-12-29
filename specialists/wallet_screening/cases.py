"""The case store: every screening and every person's decision, never changed.

Each entry holds the hash of the one before it, so an edit or a gap shows. The
bot writes screenings. Only a named person's decision closes a case.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing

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
"""
DECISIONS = ("release", "refuse", "report")


def _hash(previous: str, payout: str, kind: str, at: float, body: str) -> str:
    return hashlib.sha256(json.dumps([previous, payout, kind, at, body]).encode()).hexdigest()


class Cases:
    def __init__(self, path: str = ":memory:", clock=time.time):
        self._db, self._clock = sqlite3.connect(path, isolation_level=None), clock
        self._db.executescript(SCHEMA)

    def _append(self, payout: str, kind: str, body: dict, wallets=()) -> None:
        text, at = json.dumps(body, sort_keys=True), float(self._clock())
        with closing(self._db.cursor()) as cur:
            cur.execute("BEGIN IMMEDIATE")
            try:
                last = cur.execute("SELECT hash FROM entries ORDER BY seq DESC LIMIT 1").fetchone()
                previous = last[0] if last else ""
                cur.execute("INSERT INTO entries (payout, kind, at, body, previous, hash) "
                            "VALUES (?,?,?,?,?,?)",
                            (payout, kind, at, text, previous,
                             _hash(previous, payout, kind, at, text)))
                cur.executemany("INSERT OR IGNORE INTO wallets VALUES (?,?,?,?)", wallets)
                cur.execute("COMMIT")
            except BaseException:
                cur.execute("ROLLBACK")
                raise

    def add_screening(self, payout: str, body: dict, wallets) -> None:
        self._append(payout, "screening", body, wallets)

    def add_decision(self, payout: str, person: str, decision: str, note: str) -> None:
        """Record what a person decided. This tells no payment system anything."""
        if decision not in DECISIONS or not person.strip() or not note.strip():
            raise ValueError("a decision needs a person, a known decision and a note")
        if not any(kind == "screening" for kind, _, _ in self.history(payout)):
            raise ValueError("no screening to decide on")
        self._append(payout, "decision", {"person": person.strip(), "decision": decision,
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
        previous, expected = "", 1
        for seq, payout, kind, at, body, before, digest in self._db.execute(
                "SELECT seq, payout, kind, at, body, previous, hash FROM entries ORDER BY seq"):
            if (seq != expected or before != previous
                    or digest != _hash(previous, payout, kind, at, body)):
                return False
            previous, expected = digest, seq + 1
        return True
