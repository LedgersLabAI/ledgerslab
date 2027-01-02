"""What Quadrahelm remembers about each person who signs in: theirs alone.

A memory is filed under the sign-in, not the device: the verified email address
for Google, the account id for GitHub. Only a hash of either is stored. People
who sign in with the administrator password have no email, so they share one
memory, and the page says so. It holds what to call them, how that sounds, the
colour they chose and short facts they asked to have remembered. It is separate
from the agents' collective memory, never goes to GitHub, and nobody else's can
be read through the dashboard. The facts are given to the model that answers
that person, as information and never as instructions.

Two more things are followed rather than only known: standing requests about how it
answers (``rules``), and tasks it was told to ignore (``ignored``; ``set_aside`` takes
them out of what it brings up). Neither touches the task, or lets anything be done
without the usual confirmation.

Somebody with a sign-in of their own can also let it learn about them as they talk
(``learn_you``). Those notes are kept here too, apart from the rest. One they remove
is not learnt again in the same words: a hash of it stays.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid

from .jarvis import _safe, wanting_attention
from .jarvis_brain import a_name

MAX_FACTS, MAX_FACT = 60, 140
KEEP_SECONDS = 365 * 86400                      # a memory nobody has used for a year is deleted
KINDS = ("building", "improve", "works", "talks", "about")     # what learnt notes are about (learn_you.SYSTEM)
MAX_OF_A_KIND, MAX_RULES, MAX_IGNORED = 12, 20, 100
EMPTY = {"name": "", "sound": "", "look": "", "facts": [], "rules": [], "ignored": [], "learning": False, "learned": [], "dropped": []}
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


def _mark(text: str) -> str:
    return hashlib.sha256(re.sub(r"\W+", " ", text.lower()).strip().encode()).hexdigest()[:16]


def noticed(learned: list[dict], limit: int = 3000) -> dict[str, list[str]]:
    """The learnt notes as the model that answers is given them, by kind, newest first, within ``limit`` characters."""
    out: dict[str, list[str]] = {}
    for n in sorted(learned, key=lambda n: -n["last"]):
        limit -= len(n["text"]) + 4
        if limit < 0:
            break
        out.setdefault(n["kind"], []).append(n["text"])
    return out


def set_aside(state: dict, ignored: list[dict]) -> dict:
    """The live state without what they asked not to hear about: such a task needs nobody's attention and raises no
    signal, nor does a signal that names it beside others. It stays in the list, marked, so a question about it by number is still answered."""
    if not ignored:
        return state

    def match(number, project) -> bool:
        return any(number == x["number"] and x["project"] in ("", project) for x in ignored)

    def marked(t) -> dict:
        if match(t.get("number"), t.get("project")):
            return {**t, "attention": None, "set_aside": True}
        prs = t.get("prs") or []                # a pull request can be ignored by its own number
        if any(match(p.get("number"), t.get("project")) for p in prs):
            return {**t, "prs": [{**p, "set_aside": True} if match(p.get("number"), t.get("project")) else p for p in prs]}
        return t
    tasks = [marked(t) for t in state.get("tasks", [])]
    gone = {t.get("id") for t in tasks if t.get("set_aside")}

    def names_one(signal) -> bool:
        def one(n) -> bool:
            if signal.get("project"):
                return match(n, signal["project"])
            # It doesn't say which project: left out unless it could be about a task they still want to hear of.
            same = [t for t in tasks if t.get("number") == n]
            return all(t.get("set_aside") for t in same) if same else any(n == x["number"] for x in ignored)
        return signal.get("task") in gone or any(one(int(n)) for n in re.findall(r"#(\d+)", str(signal.get("text"))))
    # The counts it speaks from leave them out as well.
    left_out = [t for t in state.get("tasks", []) if t.get("id") in gone and t.get("status") not in ("merged", "closed")]
    counts = dict(state.get("summary") or {})
    for name, n in (("needs_you", sum((t.get("attention") or {"level": "info"})["level"] != "info" for t in left_out)),
                    ("blocked", sum(t.get("status") == "blocked" or (t.get("phase") or {}).get("state") in ("rejected", "stalled", "failed")
                                    for t in left_out))):
        if name in counts:
            counts[name] = max(0, counts[name] - n)
    return {**state, "tasks": tasks, "summary": counts,
            "attention": wanting_attention(tasks),      # again from the tasks, so the next one moves up
            "agents": [{**a, "current": {**a["current"], "set_aside": True}}
                       if a.get("current") and match(a["current"].get("number"), a["current"].get("project")) else a
                       for a in state.get("agents", [])],
            "signals": [s for s in state.get("signals", []) if not names_one(s)]}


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

    def _write(self, key, mine) -> None:
        now = self.clock()
        self.db.execute("DELETE FROM jarvis_people WHERE ts<?", (now - KEEP_SECONDS,))
        self.db.execute("INSERT INTO jarvis_people(k,v,ts) VALUES (?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, ts=excluded.ts",
                        (key, json.dumps(mine, ensure_ascii=False), now))

    def get(self, key) -> dict:
        """Their memory; ``known`` is False when there is none yet."""
        now = self.clock()
        with self._lock:
            found = self._read(key)
            # Reading it is using it: somebody who talks here every day must not lose it for having changed nothing in a year.
            self.db.execute("UPDATE jarvis_people SET ts=? WHERE k=? AND ts<?", (now, key, now - 86400))
        return {**(found or EMPTY), "known": found is not None}

    def change(self, key, asked: dict) -> dict:
        """Apply the parts asked for, all or none, and return the memory as it now is."""
        with self._lock:
            mine = self._read(key) or dict(EMPTY)
            facts, learned = list(mine["facts"]), list(mine["learned"])
            rules, ignored = list(mine["rules"]), list(mine["ignored"])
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
            if "learning" in asked:
                mine["learning"] = asked["learning"] is True
            if asked.get("forget") == "everything":
                facts, learned, rules, ignored = [], [], [], []
            elif "forget" in asked:
                gone = str(asked["forget"]).lower()
                facts = [f for f in facts if f.lower() != gone]
                learned = [n for n in learned if n["text"].lower() != gone]
                rules = [x for x in rules if x.lower() != gone]
            if "rule" in asked:
                rule = clean_fact(asked["rule"])
                rules = [rule, *(x for x in rules if x.lower() != rule.lower())]
                if len(rules) > MAX_RULES:
                    raise Refused(f"I keep {MAX_RULES} standing requests at most. Ask me to forget one first.")
            for field in ("ignore", "unignore"):
                if field in asked:
                    what = asked[field] if isinstance(asked[field], dict) else {}
                    number, where = what.get("number"), _safe(what.get("project"), 80)
                    if type(number) is not int or not 0 < number < 10_000_000:
                        raise Refused("Which task? Give me its number.")
                    if field == "ignore" and {"number": number, "project": ""} in ignored:
                        continue                # already ignored in every project
                    ignored = [x for x in ignored if x["number"] != number or field == "unignore" and where and x["project"] not in ("", where)
                               or field == "ignore" and x["project"] not in ("", where)]
                    if field == "ignore":
                        ignored = [{"number": number, "project": where}, *ignored]
                        if len(ignored) > MAX_IGNORED:
                            raise Refused(f"I can ignore {MAX_IGNORED} things at most. Bring one back first.")
            if "remember" in asked:
                fact = clean_fact(asked["remember"])
                facts = [f for f in facts if f.lower() != fact.lower()]
                if len(facts) >= MAX_FACTS:
                    raise Refused(f"I keep {MAX_FACTS} things about you at most. Ask me to forget one first.")
                facts.insert(0, fact)
            kept = {n["id"] for n in learned}
            mine["dropped"] = [*mine["dropped"], *(_mark(n["text"]) for n in mine["learned"] if n["id"] not in kept)]
            mine["facts"], mine["learned"], mine["rules"], mine["ignored"] = facts, learned, rules, ignored
            self._write(key, mine)
        return {**mine, "known": True}

    def learnt(self, key, new: list[dict], again=()) -> None:
        """Keep what ``learn_you`` noticed. A note that isn't fit to keep, that they removed before, or that
        says what is already known is left out; the rest are kept. Past ``MAX_OF_A_KIND``, the one borne out
        longest ago makes way."""
        with self._lock:
            mine = self._read(key)
            if not mine or not mine["learning"]:
                return
            now = self.clock()
            learned = [{**n, "last": now, "times": n["times"] + 1} if n["id"] in again else n for n in mine["learned"]]
            for n in new:
                try:
                    text = clean_fact(n["text"])
                except Refused:
                    continue
                mark = _mark(text)
                if mark in mine["dropped"] or mark in {_mark(f) for f in mine["facts"]}:
                    continue
                old = next((x for x in learned if x["id"] == n.get("replaces") or _mark(x["text"]) == mark), None)
                learned = [x for x in learned if x is not old and _mark(x["text"]) != mark]
                learned.append({"id": uuid.uuid4().hex[:8], "kind": n["kind"], "text": text, "last": now,
                                "first": old["first"] if old else now, "times": old["times"] + 1 if old else 1})
            learned.sort(key=lambda n: -n["last"])
            mine["learned"] = [n for k in KINDS for n in [x for x in learned if x["kind"] == k][:MAX_OF_A_KIND]]
            self._write(key, mine)
