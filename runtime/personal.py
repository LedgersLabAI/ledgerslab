"""What Quadrahelm remembers about each person who signs in: theirs alone.

A memory is filed under the sign-in, not the device: the verified email address
for Google, the account id for GitHub. Only a hash of either is stored. People
who sign in with the administrator password have no email, so they share one
memory, and the page says so. It holds what to call them, how that sounds, the
colour they chose and short facts they asked to have remembered. It is separate
from the agents' collective memory, never goes to GitHub, and nobody else's can
be read through the dashboard. The facts are given to the model that answers
that person, as information and never as instructions.
"""
from __future__ import annotations

import hashlib
import json
import re

from .jarvis import _safe
from .jarvis_brain import a_name

MAX_FACTS, MAX_FACT = 60, 140
KEEP_SECONDS = 365 * 86400                      # a memory nobody has used for a year is deleted
EMPTY = {"name": "", "sound": "", "look": "", "facts": []}
SECRET = re.compile(r"\b(?:pass(?:word|code|phrase)|pin(?: number| code)?|api key|secret key|private key|seed phrase|"
                    r"cvv|card number|sort code)\b.*\b(?:is|are)\b|\b(?:\d[ -]?){13,19}\b|\b(?=\w*\d)(?=\w*[a-z])(?=\w*[A-Z])\w{24,}\b", re.I)


class Refused(ValueError):
    """Something that is not kept; the message can be shown to the person."""


def key_of(person) -> tuple[str, str]:
    """(storage key, kind of sign-in) for a signed-in person, or for the shared password when None."""
    if not person:
        return "password", "password"
    if person.get("via") == "google":
        from .team import invite_key
        who = "email:" + invite_key(str(person["login"]))
    else:
        who = f"{person.get('via')}:{person['id']}"
    return hashlib.sha256(who.encode()).hexdigest(), str(person.get("via"))


def clean_fact(text) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip().strip(".!,;: ")
    if not text:
        raise Refused("There was nothing to remember.")
    if len(text) > MAX_FACT:
        raise Refused("That's too long to keep. One short sentence, please.")
    if SECRET.search(text) or _safe(text, MAX_FACT * 2) != text:
        raise Refused("That looks like a password or a private number, so I haven't kept it.")
    return text[0].upper() + text[1:]


class People:
    """One small record a person, in the dashboard's own database."""

    def __init__(self, events):
        self.db, self._lock, self.clock = events.db, events._lock, events.clock
        with self._lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS jarvis_people"
                            " (k TEXT PRIMARY KEY, v TEXT NOT NULL, ts REAL NOT NULL)")

    def _read(self, key) -> dict | None:
        row = self.db.execute("SELECT v FROM jarvis_people WHERE k=?", (key,)).fetchone()
        return {**EMPTY, **json.loads(row["v"])} if row else None

    def get(self, key) -> dict:
        """Their memory; ``known`` is False when there is none yet."""
        with self._lock:
            found = self._read(key)
        return {**(found or EMPTY), "known": found is not None}

    def change(self, key, asked: dict) -> dict:
        """Apply the parts asked for, all or none, and return the memory as it now is."""
        with self._lock:
            mine = self._read(key) or {**EMPTY, "facts": []}
            facts = list(mine["facts"])
            for field in ("name", "sound"):
                if field in asked:
                    value = str(asked[field] or "").strip()
                    if value and not a_name(value):
                        raise Refused("That doesn't look like a name.")
                    mine[field] = value
            if "look" in asked:
                value = str(asked["look"] or "").lower()
                if value and not re.fullmatch(r"#[0-9a-f]{6}", value):
                    raise Refused("I don't know that colour.")
                mine["look"] = value
            if asked.get("forget") == "everything":
                facts = []
            elif "forget" in asked:
                gone = str(asked["forget"]).lower()
                facts = [f for f in facts if f.lower() != gone]
            if "remember" in asked:
                fact = clean_fact(asked["remember"])
                facts = [f for f in facts if f.lower() != fact.lower()]
                if len(facts) >= MAX_FACTS:
                    raise Refused(f"I keep {MAX_FACTS} things about you at most. Ask me to forget one first.")
                facts.insert(0, fact)
            mine["facts"], now = facts, self.clock()
            self.db.execute("DELETE FROM jarvis_people WHERE ts<?", (now - KEEP_SECONDS,))
            self.db.execute("INSERT INTO jarvis_people(k,v,ts) VALUES (?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, ts=excluded.ts",
                            (key, json.dumps(mine, ensure_ascii=False), now))
        return {**mine, "known": True}
