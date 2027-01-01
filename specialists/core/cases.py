"""The case file: what an agent found and proposed, and what a person decided.

One store belongs to one operator. Entries are never changed: each holds the hash
of the one before it, and the newest hash is also kept outside the database, so an
edit, a gap or a lost ending shows. An agent can only propose. A signed-in person
with the right role decides, once, before the proposal expires.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from typing import Callable, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS owner (one INTEGER PRIMARY KEY CHECK (one = 1), operator TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries (
  seq INTEGER PRIMARY KEY, subject TEXT NOT NULL, kind TEXT NOT NULL, at REAL NOT NULL,
  body TEXT NOT NULL, previous TEXT NOT NULL, hash TEXT NOT NULL UNIQUE);
CREATE TRIGGER IF NOT EXISTS entries_no_update BEFORE UPDATE ON entries
  BEGIN SELECT RAISE(ABORT, 'case entries are append-only'); END;
CREATE TRIGGER IF NOT EXISTS entries_no_delete BEFORE DELETE ON entries
  BEGIN SELECT RAISE(ABORT, 'case entries are append-only'); END;
"""
APPROVE, REFUSE = "approve", "refuse"


class StoreDamaged(RuntimeError):
    """The database and its outside mark disagree. A person must look before it is used again."""


class NotAllowed(PermissionError):
    """This decision can't be recorded: wrong person, too late, or something has changed."""


@dataclass(frozen=True)
class Person:
    """Someone the host has signed in, with the roles the operator gave them."""
    id: str
    name: str
    roles: frozenset[str]


# Turns the host's own proof of sign-in into the person, or None if it isn't one.
SignIn = Callable[[object], Person | None]
# Looks at a proposal again with fresh facts, and lists what now stands in its way.
Recheck = Callable[[dict], Iterable[str]]


class Mark:
    """The newest entry's number and hash, kept apart from the database."""

    def __init__(self):
        self._value = (0, "")

    def load(self) -> tuple[int, str]:
        return self._value

    def save(self, seq: int, digest: str) -> None:
        self._value = (seq, digest)


class FileMark(Mark):
    """A mark in a file. Keep it where whoever can change the database can't change it."""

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


def _hash(previous: str, subject: str, kind: str, at: float, body: str) -> str:
    return hashlib.sha256(json.dumps([previous, subject, kind, at, body]).encode()).hexdigest()


class Cases:
    def __init__(self, operator: str, path: str = ":memory:", mark: Mark | None = None,
                 sign_in: SignIn = lambda proof: None, clock=time.time):
        if not operator.strip():
            raise ValueError("a case store belongs to one operator")
        self.operator = operator
        self._db, self._clock = sqlite3.connect(path, isolation_level=None), clock
        self._mark, self._sign_in = mark or Mark(), sign_in
        self._db.executescript(SCHEMA)
        self._db.execute("INSERT OR IGNORE INTO owner VALUES (1, ?)", (operator,))
        if self._db.execute("SELECT operator FROM owner").fetchone() != (operator,):
            self._db.close()
            raise NotAllowed("this case store belongs to another operator")

    def _append(self, subject: str, kind: str, body: dict, check=lambda cur: None) -> str:
        text = json.dumps(body, sort_keys=True)
        with closing(self._db.cursor()) as cur:
            cur.execute("BEGIN IMMEDIATE")
            try:
                last = cur.execute("SELECT seq, hash FROM entries ORDER BY seq DESC LIMIT 1").fetchone()
                seq, previous = last or (0, "")
                if tuple(self._mark.load()) != (seq, previous):
                    raise StoreDamaged("the newest case entries don't match the mark")
                check(cur)
                at = float(self._clock())
                digest = _hash(previous, subject, kind, at, text)
                cur.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?)",
                            (seq + 1, subject, kind, at, text, previous, digest))
                # Before the commit: a crash between the two stops the store, and never hides a loss.
                self._mark.save(seq + 1, digest)
                cur.execute("COMMIT")
            except BaseException:
                cur.execute("ROLLBACK")
                raise
        return digest

    def note(self, subject: str, agent: str, body: dict) -> str:
        """Record what an agent found."""
        return self._append(subject, "finding", {"agent": agent, "found": body})

    def log_access(self, subject: str, person: Person) -> str:
        """Record who looked. Its own kind, so that no agent's finding can pass for one."""
        return self._append(subject, "access", {"person_id": person.id})

    def propose(self, subject: str, agent: str, action: str, details: dict, role: str,
                hours: float = 24, not_by: Iterable[str] = ()) -> str:
        """Ask a person with ``role`` to decide. Returns the id that the decision must name.

        ``not_by`` lists the ids of people who may not decide this one, such as whoever made
        the choice that is now in dispute."""
        if not (agent and action and role) or not 0 < hours <= 24 * 30:
            raise ValueError("a proposal needs an agent, an action, a role and a time limit")
        return self._append(subject, "proposal", {
            "agent": agent, "action": action, "details": details, "role": role,
            "not_by": sorted(not_by),
            "expires": float(self._clock()) + hours * 3600})

    def decide(self, proposal: str, proof: object, decision: str, note: str, recheck: Recheck) -> str:
        """Record a person's decision on exactly this proposal. This carries nothing out.

        An approval counts only if ``recheck`` finds nothing in its way now, because
        the facts may have changed since the agent looked."""
        person = self._sign_in(proof)
        if not isinstance(person, Person) or not person.id.strip() or not person.name.strip():
            raise NotAllowed("only a signed-in person can decide")
        if decision not in (APPROVE, REFUSE) or not note.strip():
            raise ValueError("a decision is approve or refuse, with a note")
        row = self._db.execute("SELECT subject, body FROM entries WHERE hash = ? AND kind = 'proposal'",
                               (proposal,)).fetchone()
        if row is None:
            raise NotAllowed("no such proposal")
        subject, asked = row[0], json.loads(row[1])
        if asked["role"] not in person.roles:
            raise NotAllowed(f"this needs the role {asked['role']}")
        if person.id in asked["not_by"]:
            raise NotAllowed("this person took part in what is being decided")

        def check(cur):
            if cur.execute("SELECT 1 FROM entries WHERE subject = ? AND kind = 'decision' "
                           "AND json_extract(body, '$.proposal') = ?", (subject, proposal)).fetchone():
                raise NotAllowed("this proposal is already decided")
            if decision == APPROVE:
                problems = list(recheck({"subject": subject, **asked}))
                if problems:
                    raise NotAllowed("; ".join(problems))
                # Last, so that a slow check can't carry an approval past the limit.
                if float(self._clock()) >= asked["expires"]:
                    raise NotAllowed("this proposal has expired")

        return self._append(subject, "decision", {
            "proposal": proposal, "action": asked["action"], "decision": decision, "note": note.strip(),
            "person": person.name, "person_id": person.id}, check)

    def history(self, subject: str) -> list[tuple[str, float, dict]]:
        return [(kind, at, json.loads(body)) for kind, at, body in self._db.execute(
            "SELECT kind, at, body FROM entries WHERE subject = ? ORDER BY seq", (subject,))]

    def subjects(self) -> list[str]:
        return [s for (s,) in self._db.execute("SELECT DISTINCT subject FROM entries ORDER BY subject")]

    def intact(self) -> bool:
        """True when no entry was changed and none is missing, the newest included."""
        previous, expected = "", 1
        for seq, subject, kind, at, body, before, digest in self._db.execute(
                "SELECT seq, subject, kind, at, body, previous, hash FROM entries ORDER BY seq"):
            if (seq != expected or before != previous
                    or digest != _hash(previous, subject, kind, at, body)):
                return False
            previous, expected = digest, seq + 1
        return tuple(self._mark.load()) == (expected - 1, previous)
