"""Repeating jobs: "do this every Monday" (#486). This is the engine; nothing switches it on yet.

Three parts, none of which calls a model or spends money itself:

* ``parse`` reads what someone said into a rule and a request. Something unclear
  raises ``Unclear`` with a question to ask back: it never guesses a day.
* ``next_after`` says when a rule is next due, by the clock on the wall where the
  person lives, so nine o'clock stays nine o'clock when the clocks change.
* ``Schedules`` keeps them and starts what is due, through the one ``start``
  function its host gives it.

A due time starts at most one job. It is claimed in the database before anything
is started, so a restart or a second copy of the host can't start it again. If
the host stops between the two, the record says that nobody knows whether it
started, and it is left for a person: a repeat could do the work, and spend,
twice.

What may repeat is a short list (``KINDS``). A schedule is a standing permission,
so paying, merging, deploying and changing settings are not on it, and anything
that spends money has a limit for each run.
"""
from __future__ import annotations

import json
import logging
import math
import re
import secrets
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

from .jarvis import _safe
from .jarvis_commands import LEAD
from .personal import SECRET

log = logging.getLogger("ledgerslab.schedules")

# What may repeat, and whether each run needs its own spending limit. "ask" puts a question to
# Quadrahelm and keeps the answer: it can only read, and the assistant's own daily controls apply.
# "task" opens an agent task. "job" is a browser job for the job list (runtime/jobs.py), which
# calls no model and still stops for a yes before it sends or submits anything.
KINDS = {"ask": False, "task": True, "job": False}
JOB_KINDS = ("read", "watch", "steps")
MAX_SPEC, MAX_ANSWER = 10_000, 4000
GRACE = 6 * 3600            # how late a job may still start, when the host was down at its time
LOST_AFTER = 15 * 60        # a start with no outcome after this long: nobody knows whether it happened
MAX_FAILURES = 3            # in a row, and the schedule pauses itself
MAX_EACH = 50               # schedules one person may have
MAX_REQUEST, MAX_LIMIT_USD = 2000, 1000
KEEP_SECONDS = 365 * 86400
DEFAULT_AT = "09:00"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
NTH = {1: "first", 2: "second", 3: "third", 4: "fourth", -1: "last"}


class Refused(ValueError):
    """Something that isn't kept. The message can be shown to the person."""


class Unclear(ValueError):
    """It was about repeating something, but a part is missing. The message is the question to ask."""


class NotStarted(RuntimeError):
    """``start`` raises this when it is certain that nothing began. Its message is shown to the person."""


class MayHaveStarted(RuntimeError):
    """``start`` raises this when something may have begun. Its message is shown to the person."""


class Asked(NamedTuple):
    rule: dict
    request: str            # the words left once the "when" is taken out
    assumed_time: bool      # no time was given, so DEFAULT_AT was used: say so when asking for the yes
    refers_back: bool       # "do this": the request is whatever was being talked about


# --------------------------------------------------------------------------
# When
# --------------------------------------------------------------------------

def _zone(name) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, TypeError, OSError):
        raise Refused("I don't know that time zone.") from None


def clean_rule(rule) -> dict:
    """The rule in its one stored form, or ``Refused``. Two forms: days of the week, every ``every``
    weeks counted from the week of ``since``; or once a month, on day ``day`` (-1 is the last), or on
    the ``nth`` weekday ``days[0]``."""
    bad = Refused("I couldn't make sense of when that should happen.")
    if not isinstance(rule, dict):
        raise bad
    whole = lambda v, low, high: type(v) is int and low <= v <= high
    at, zone = rule.get("at"), rule.get("tz")
    if not isinstance(at, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at):
        raise bad
    _zone(zone)
    out = {"freq": rule.get("freq"), "at": at, "tz": zone}
    days = rule.get("days")
    if days is not None:
        if not isinstance(days, (list, tuple)) or not days or not all(whole(d, 0, 6) for d in days):
            raise bad
        days = sorted(set(days))
    if out["freq"] == "week" and days and whole(rule.get("every", 1), 1, 12):
        out.update(days=days, every=rule.get("every", 1))
        if out["every"] > 1 and rule.get("since") is not None:
            try:
                out["since"] = date.fromisoformat(rule["since"]).isoformat()
            except (TypeError, ValueError):
                raise bad from None
        return out
    if out["freq"] == "month":
        if days and len(days) == 1 and type(rule.get("nth")) is int and rule["nth"] in NTH:
            return {**out, "days": days, "nth": rule["nth"]}
        if days is None and (whole(rule.get("day"), 1, 31) or rule.get("day") == -1 and type(rule["day"]) is int):
            return {**out, "day": rule["day"]}
    raise bad


def _falls_on(rule, d: date) -> bool:
    if rule["freq"] == "week":
        if d.weekday() not in rule["days"]:
            return False
        if rule["every"] == 1 or not rule.get("since"):
            return True
        first = date.fromisoformat(rule["since"])
        weeks = ((d - timedelta(d.weekday())) - (first - timedelta(first.weekday()))).days // 7
        return weeks >= 0 and weeks % rule["every"] == 0
    last = ((d.replace(day=1) + timedelta(32)).replace(day=1) - timedelta(1)).day
    if "day" in rule:                       # the 31st is the last day of a shorter month
        return d.day == (last if rule["day"] == -1 else min(rule["day"], last))
    if d.weekday() != rule["days"][0]:
        return False
    return d.day + 7 > last if rule["nth"] == -1 else (d.day - 1) // 7 + 1 == rule["nth"]


def next_after(rule, ts: float) -> float:
    """The first due time later than ``ts``. A time the clocks skip happens at the same moment it would
    have without the change, and a time that comes twice happens the first time."""
    zone, at = _zone(rule["tz"]), clock_time.fromisoformat(rule["at"])
    d = datetime.fromtimestamp(ts, zone).date()
    for _ in range(7 * 12 + 62):            # longer than the longest gap a rule can have
        if _falls_on(rule, d):
            due = datetime.combine(d, at, zone).timestamp()
            if due > ts:
                return due
        d += timedelta(1)
    raise Refused("I couldn't work out when that is next due.")


def _listed(words) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _ordinal(n) -> str:
    return f"{n}{'th' if 10 < n < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def describe(rule) -> str:
    """The rule in words, such as "every Monday at 09:00 (Europe/London)"."""
    days = rule.get("days")
    if rule["freq"] == "week":
        names = _listed([DAYS[d] for d in days])
        if rule["every"] == 1:
            when = ("every day" if len(days) == 7 else "every weekday" if days == [0, 1, 2, 3, 4] else f"every {names}")
        else:
            when = f"every {'other week' if rule['every'] == 2 else str(rule['every']) + ' weeks'} on {names}"
    elif "nth" in rule:
        when = f"on the {NTH[rule['nth']]} {DAYS[days[0]]} of every month"
    elif rule["day"] == -1:
        when = "on the last day of every month"
    else:
        when = f"on the {_ordinal(rule['day'])} of every month"
        if rule["day"] > 28:
            when += ", or the last day of a shorter one,"
    return f"{when} at {rule['at']} ({rule['tz']})"


# --------------------------------------------------------------------------
# What was said
# --------------------------------------------------------------------------

_DAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?s?\b"
_PLURAL = r"(?:mon|tues|wednes|thurs|fri|satur|sun)days\b"
_AND = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*)(?:(?:every|each|on)\s+)?"
_DAYS = rf"(?:{_DAY})(?:{_AND}(?:{_DAY}))*"
_EACH = r"(?:every|each)"
_PART = r"(?:\s+(?P<part>morning|afternoon|evening|night)s?\b)?"
_NUMBERS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_NUMBER = r"(?:\d{1,2}|" + "|".join(_NUMBERS) + ")"
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1}
_ORD = r"(?P<ord>\d{1,2}(?:st|nd|rd|th)?|" + "|".join(_ORDINALS) + r")\b(?:\s+(?P<ordday>day\b|" + _DAY + "))?"
PART_AT = {"morning": "09:00", "afternoon": "14:00", "evening": "18:00", "night": "21:00"}

# Tried in this order, at the start of what was said and then at its end.
_WHEN = [(name, re.compile(pattern, re.I)) for name, pattern in (
    ("month", rf"(?:on\s+)?(?:the\s+)?{_ORD}\s+of\s+{_EACH}\s+month\b"),
    ("month", rf"(?:on\s+)?{_EACH}\s+{_ORD}\s+of\s+the\s+month\b"),
    ("month", rf"(?:{_EACH}\s+month|monthly)\b(?:\s+on\s+(?:the\s+)?{_ORD})?"),
    ("either", rf"{_EACH}\s+second\s+(?P<days>{_DAY})"),
    ("weeks", rf"(?:{_EACH}\s+(?P<n>{_NUMBER})\s+weeks|(?P<two>{_EACH}\s+(?:other|second)\s+week|{_EACH}\s+fortnight|fortnightly)"
              rf"|{_EACH}\s+week|weekly)\b(?:\s+on\s+(?:an?\s+)?(?P<days>{_DAYS}){_PART})?"),
    ("weeks", rf"(?:on\s+)?{_EACH}\s+(?P<two>other|alternate)\s+(?P<days>{_DAYS}){_PART}"),
    ("weeks", rf"(?:on\s+)?{_EACH}\s+(?P<days>{_DAYS}){_PART}"),
    ("weeks", rf"on\s+(?P<days>{_PLURAL}(?:{_AND}{_PLURAL})*)"),
    ("weekdays", rf"(?:{_EACH}\s+(?:weekday|working\s+day|business\s+day)|on\s+weekdays)\b{_PART}"),
    ("daily", rf"(?:{_EACH}\s+(?:single\s+)?day|daily)\b|{_EACH}\s+(?P<part>morning|afternoon|evening|night)\b"),
    ("weekend", rf"(?:{_EACH}\s+weekend|at\s+weekends)\b"),
    ("often", rf"(?:{_EACH}\s+(?:{_NUMBER}\s+|few\s+|half\s+)?(?:an?\s+)?(?:second|minute|hour)s?|hourly)\b"),
    ("rare", rf"(?:{_EACH}\s+(?:{_NUMBER}\s+|other\s+|second\s+|few\s+)?(?:day|month|quarter|year)s?|quarterly|yearly|annually)\b"),
)]
_TIME = re.compile(
    rf"(?:at\s+(?:(?P<named>noon|midday|midnight)\b|(?:(?P<past>half\s+past|quarter\s+past|quarter\s+to)\s+)?"
    rf"(?P<h>{_NUMBER})(?:(?:[:.]|\s(?=\d\d\b))(?P<m>[0-5]\d))?(?![\d:])(?:\s*(?P<half>a\.?m\b\.?|p\.?m\b\.?))?(?:\s*o['’]?clock\b)?)"
    rf"(?:\s+(?:in\s+the|at)\s+(?P<part>morning|afternoon|evening|night)\b)?"
    rf"|in\s+the\s+(?P<only>morning|afternoon|evening)\b)", re.I)
_NOT_NEW = re.compile(r"(?:what|when|which|who|why|how|where|do you|did|does|is|are|was|were|has|have|stop|don['’]?t|do not|"
                      r"never|cancel|remove|delete|pause|resume|unpause|skip)\b", re.I)
_BOUNDS = re.compile(r"\b(?:until|till|starting|beginning|except|apart\s+from|but\s+not|for\s+the\s+next)\b(?:\s+\S+){0,3}?\s+"
                     r"(?:" + _DAY + r"|(?:jan|febr)uary|march|april|may|june|july|august|(?:septem|octo|novem|decem)ber|"
                     r"christmas|easter|(?:bank\s+)?holidays?|tomorrow|(?:day|week|month|year)s?|\d{1,2}(?:st|nd|rd|th))\b", re.I)
_BACK = re.compile(r"(?:(?:do|run|repeat|start)\s+)?(?:this|that|it|the\s+same(?:\s+thing)?)(?:\s+again)?(?:\s+for\s+me)?", re.I)
_ME = re.compile(r"(?:remind|tell|ask|email|message|show|give)\s+me\s+", re.I)
_EDGE = " \t\n,;:.!?-–"


def _number(word) -> int:
    return _NUMBERS.get(word.lower()) or int(word)


def _time(m) -> str:
    """"HH:MM" from a matched time."""
    if m["only"]:
        return PART_AT[m["only"].lower()]
    if m["named"]:
        return "00:00" if m["named"].lower() == "midnight" else "12:00"
    hour, minute = _number(m["h"]), int(m["m"] or 0)
    half = (m["half"] or "").lower()[:1]
    part = (m["part"] or "").lower()
    said = m.group(0).strip()
    if m["past"]:
        if m["m"] or not 1 <= hour <= 12:
            raise Unclear("What time should that be?")
        past = m["past"].lower()
        minute = 30 if past.startswith("half") else 15 if past.endswith("past") else 45
        early = past.endswith("to")
    else:
        early = False
    if hour > 23 or half and not 1 <= hour <= 12:
        raise Unclear("What time should that be?")
    if 1 <= hour <= 12 and not (len(m["h"]) == 2 and m["h"][0] == "0"):
        if part == "night":
            half = half or ("p" if 6 <= hour <= 11 else "a")
        half = half or {"morning": "a", "afternoon": "p", "evening": "p"}.get(part, "")
        if not half:
            if hour < 7:
                raise Unclear(f"Is “{said}” in the morning or the afternoon?")
            half = "p" if hour == 12 else "a"
        hour = hour % 12 + (12 if half == "p" else 0)
    if early:                               # "quarter to nine" is 08:45
        hour = (hour - 1) % 24
    return f"{hour:02d}:{minute:02d}"


def _edge(text, pattern, at_end):
    """A match at the start or the end of ``text``, and what is left without it."""
    if at_end:
        m = next((m for m in pattern.finditer(text) if m.end() == len(text) and (not m.start() or text[m.start() - 1] in " ,;")), None)
        return (m, text[:m.start()].strip(_EDGE)) if m else (None, text)
    m = pattern.match(text)
    return (m, text[m.end():].strip(_EDGE)) if m else (None, text)


def _days(text) -> list[int]:
    return sorted({next(i for i, d in enumerate(DAYS) if d.lower().startswith(w[:3].lower()))
                   for w in re.findall(_DAY, text, re.I)})


def _rule(name, m) -> dict:
    """The day part of a rule, from the pattern that matched."""
    said, g = m.group(0).strip(), m.groupdict()
    if name == "often":
        raise Unclear("I can repeat something once a day at most. Which days, and at what time?")
    if name == "rare":
        raise Unclear(f"I can't repeat something “{said.lower()}” yet. I can do days of the week, every few weeks, or once a month. "
                      "Which would suit?")
    if name == "weekend":
        raise Unclear("Saturday, Sunday or both?")
    if name == "either":
        day = DAYS[_days(g["days"])[0]]
        raise Unclear(f"Every other {day}, or the second {day} of each month?")
    if name == "daily":
        return {"freq": "week", "days": list(range(7)), "every": 1}
    if name == "weekdays":
        return {"freq": "week", "days": list(range(5)), "every": 1}
    if name == "weeks":
        if not g.get("days"):
            raise Unclear("On which day of the week?")
        every = _number(g["n"]) if g.get("n") else 2 if g.get("two") else 1
        if not 1 <= every <= 12:
            raise Unclear("I can repeat something every 1 to 12 weeks. How many weeks apart?")
        return {"freq": "week", "days": _days(g["days"]), "every": every}
    if not g["ord"]:
        raise Unclear("On which day of the month?")
    word = g["ord"].lower()
    nth = _ORDINALS.get(word) or int(re.match(r"\d+", word)[0])
    if g["ordday"] and g["ordday"].lower() != "day":
        if nth not in NTH:
            raise Unclear("Not every month has one of those. Which should I use: the first to the fourth, or the last?")
        return {"freq": "month", "days": _days(g["ordday"]), "nth": nth}
    if nth != -1 and not 1 <= nth <= 31:
        raise Unclear("On which day of the month?")
    return {"freq": "month", "day": nth}


def parse(text, tz) -> Asked | None:
    """What should repeat, and when. None when this isn't a request to repeat something."""
    left = re.sub(r"\s+", " ", str(text or "")).strip(_EDGE)
    left = left[re.match(LEAD, left, re.I).end():]
    if _NOT_NEW.match(left):
        return None
    opening = _ME.match(left)               # "remind me every Monday at nine to ...": the when is in the middle
    opening = opening.group(0) if opening and any(p.match(left, opening.end()) for _, p in [*_WHEN, ("", _TIME)]) else ""
    left = left[len(opening):]
    found = at = part = None
    for at_end in (False, True, False):     # "at 9, do it every Monday" has its time in front of a day found at the end
        for _ in range(2):                  # a day and a time, in either order
            if at is None:
                m, rest = _edge(left, _TIME, at_end)
                if m:
                    at, left = m, rest
            if found is None:
                for name, pattern in _WHEN:
                    m, rest = _edge(left, pattern, at_end)
                    if m:
                        found, left, part = (name, m), rest, m.groupdict().get("part")
                        break
    if found is None:
        return None
    if re.match(rf"(?:and|or)\s+(?:on\s+)?{_DAY}", left, re.I):
        raise Unclear("Which days, and at what time?")
    if any(re.search(r"(?:\band|[,;])\s+(?:" + re.sub(r"\?P<\w+>", "?:", p.pattern) + ")", left, re.I) for _, p in _WHEN):
        raise Unclear("That sounds like more than one schedule. Which should I set up first?")
    if _BOUNDS.search(left):
        raise Unclear("I can't set a start, an end or an exception yet. Shall I repeat it until you stop it?")
    rule = _rule(*found)
    if at is not None:
        if part and not (at["half"] or at["part"] or at["only"]) and at["h"]:
            at = _TIME.fullmatch(at.group(0).strip() + (" at night" if part.lower() == "night" else f" in the {part}"))
        rule["at"] = _time(at)
        if rule["at"] < "06:00" and rule.get("days") != list(range(7)) and (at["named"] or (at["part"] or "").lower() == "night"):
            raise Unclear("Is that the night before that day, or the night after it?")
    else:
        rule["at"] = PART_AT[part.lower()] if part else DEFAULT_AT
    rule = clean_rule({**rule, "tz": tz})
    left = opening + left if opening and left else re.sub(r"^(?:to|then|and)\s+", "", left, flags=re.I)
    if not left:
        raise Unclear(f"What should I do {describe(rule)}?")
    return Asked(rule, left, at is None and not part, bool(_BACK.fullmatch(left)))


# --------------------------------------------------------------------------
# Keeping them, and starting what is due
# --------------------------------------------------------------------------

class Schedules:
    """``start(kind=, request=, spec=, owner=, limit_usd=, key=)`` begins one job and returns {"job": id}, or
    {"answer": text} for a question. ``key`` is the same for the same schedule and due time. It raises
    ``NotStarted`` when it is certain nothing began; any other error counts as "may have started". ``stopped()`` says whether the master stop is on, or None when
    that can't be read. ``owner`` is the person's own storage key (``personal.key_of``), never an address."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS schedules (
      id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, request TEXT NOT NULL, spec TEXT, rule TEXT NOT NULL,
      limit_usd REAL, state TEXT NOT NULL, why TEXT, next_at REAL NOT NULL, failures INTEGER NOT NULL DEFAULT 0,
      created_at REAL NOT NULL, changed_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS schedule_runs (
      schedule TEXT NOT NULL, due_at REAL NOT NULL, state TEXT NOT NULL, at REAL NOT NULL, job TEXT, answer TEXT, why TEXT,
      PRIMARY KEY (schedule, due_at));
    """

    def __init__(self, path=":memory:", *, start, stopped, clock=time.time):
        self._start, self._stopped, self.clock = start, stopped, clock
        self._lock = threading.RLock()
        self._thread = None
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(self.SCHEMA)

    # -- what people do with them ------------------------------------------
    def add(self, owner, kind, request, rule, limit_usd=None, spec=None) -> dict:
        """Keep a schedule. Call it only once the person has said yes to what it will do. ``spec`` is a
        browser job's own kind and details: {"kind": "read", "spec": {"url": ...}}."""
        request = re.sub(r"\s+", " ", str(request or "")).strip()
        if not owner:
            raise Refused("I need to know who is asking before I can repeat something.")
        if kind not in KINDS:
            raise Refused("I can't repeat that kind of thing by itself. You'd have to ask for it each time.")
        if not request or _BACK.fullmatch(request):
            raise Refused("What should I do each time? Say it in one sentence.")
        if len(request) > MAX_REQUEST:
            raise Refused(f"That's too long to repeat: {MAX_REQUEST:,} characters at most.")
        if SECRET.search(request) or _safe(request, MAX_REQUEST * 2) != request:
            raise Refused("That looks like it holds a password or a private number, so I haven't kept it.")
        if KINDS[kind]:
            if type(limit_usd) not in (int, float) or not math.isfinite(limit_usd) or not 0.01 <= limit_usd <= MAX_LIMIT_USD:
                raise Refused(f"How much may it spend each time? It can be from $0.01 to ${MAX_LIMIT_USD}.")
        elif limit_usd is not None:
            raise Refused("That kind has no spending limit of its own.")
        spec = _clean_spec(spec) if kind == "job" else None
        rule, now = clean_rule(rule), self.clock()
        due = next_after({k: v for k, v in rule.items() if k != "since"}, now)
        if rule.get("every", 1) > 1:        # every other week counts from the first one
            rule["since"] = datetime.fromtimestamp(due, _zone(rule["tz"])).date().isoformat()
        same = lambda r: {k: v for k, v in r.items() if k != "since"}
        with self._lock, self._write():
            mine = self._mine(owner)
            if any(s["request"].lower() == request.lower() and s["kind"] == kind and same(s["rule"]) == same(rule) for s in mine):
                raise Refused("You already have that one.")
            if len(mine) >= MAX_EACH:
                raise Refused(f"You have {MAX_EACH} schedules, which is the most I keep. Remove one first.")
            sid = secrets.token_hex(8)
            self.db.execute("INSERT INTO schedules(id,owner,kind,request,spec,rule,limit_usd,state,next_at,created_at,changed_at)"
                            " VALUES (?,?,?,?,?,?,?,'active',?,?,?)",
                            (sid, owner, kind, request, spec and json.dumps(spec), json.dumps(rule), limit_usd, due, now, now))
        return self.get(owner, sid)

    def list(self, owner) -> list[dict]:
        """This person's schedules, the next one due first."""
        with self._lock:
            return [self._shown(s) for s in self._mine(owner)]

    def get(self, owner, sid) -> dict:
        with self._lock:
            return self._shown(self._found(owner, sid))

    def runs(self, owner, sid, limit=20) -> list[dict]:
        """What happened each time, newest first."""
        with self._lock:
            self._found(owner, sid)
            return [self._run(r) for r in self.db.execute(
                "SELECT * FROM schedule_runs WHERE schedule=? ORDER BY due_at DESC LIMIT ?", (sid, int(limit)))]

    def pause(self, owner, sid) -> dict:
        return self._set(owner, sid, "paused", "You paused it.")

    def resume(self, owner, sid) -> dict:
        """Carry on from now: nothing that came due while it was paused is started."""
        return self._set(owner, sid, "active", None)

    def remove(self, owner, sid) -> None:
        self._set(owner, sid, "removed", None)

    def needs_you(self, owner) -> list[dict]:
        """Schedules whose last run went wrong, or that paused themselves, with the reason in words."""
        out = []
        for s in self.list(owner):
            last = s["last"]
            if s["state"] == "paused" and s["failures"] < MAX_FAILURES:
                continue                    # the person paused it, so they know
            if s["state"] == "paused" or last and last["state"] in ("failed", "unknown", "missed"):
                out.append({"id": s["id"], "request": s["request"], "when": s["when"], "state": s["state"],
                            "since": last and last["due_at"], "why": " ".join(w for w in (last and last["why"], s["why"]) if w)})
        return out

    # -- starting what is due ------------------------------------------------
    def watch(self, seconds=20) -> None:
        """Keep checking, in the background."""
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, args=(seconds,), name="schedules", daemon=True)
                self._thread.start()

    def _loop(self, seconds):
        while True:
            try:
                self.tick()
            except Exception as exc:        # keep checking; the type only, because a message may hold a request
                log.warning("schedules check failed: %s", type(exc).__name__)
            time.sleep(seconds)

    def tick(self) -> int:
        """Start everything that is due now, each at most once. Returns how many were started."""
        now = self.clock()
        with self._lock, self._write():
            self.db.execute("UPDATE schedule_runs SET state='unknown', why=? WHERE state='starting' AND at<?",
                            ("The dashboard stopped while starting it, so it may or may not have run. "
                             "Check before you run it again.", now - LOST_AFTER))
            self.db.execute("DELETE FROM schedule_runs WHERE at<? AND state!='starting'", (now - KEEP_SECONDS,))
            self.db.execute("DELETE FROM schedules WHERE state='removed' AND changed_at<?", (now - KEEP_SECONDS,))
            due = self.db.execute("SELECT * FROM schedules WHERE state='active' AND next_at<=? ORDER BY next_at", (now,)).fetchall()
        started = 0
        for s in due:
            try:
                started += self._one(s, json.loads(s["rule"]))
            except Exception as exc:        # one schedule's trouble never holds up the others
                log.warning("schedule %s failed: %s", s["id"], type(exc).__name__)
        return started

    def _one(self, s, rule) -> bool:
        now, due, passed = self.clock(), s["next_at"], 0
        while (later := next_after(rule, due)) <= now:
            due, passed = later, passed + 1
        late = now - due > GRACE
        stop = None if late else self._read_stop()
        if late:
            state, why = "missed", "It was due while the dashboard was off or couldn't check that work is allowed, so it didn't run."
        elif stop is None:
            return False                    # it stays due, and is tried again until it is too late
        elif stop:
            state, why = "skipped", "The emergency stop was on, so it didn't run."
        else:
            state, why = "starting", None
        with self._lock, self._write():
            # The claim: whoever moves the due time on has it, and nobody else can.
            if self.db.execute("UPDATE schedules SET next_at=? WHERE id=? AND state='active' AND next_at=?",
                               (later, s["id"], s["next_at"])).rowcount != 1:
                return False
            if passed:
                self.db.execute("INSERT OR IGNORE INTO schedule_runs(schedule,due_at,state,at,why) VALUES (?,?,'missed',?,?)",
                                (s["id"], s["next_at"], now, "It was due while the dashboard was off, so it didn't run."
                                 if passed == 1 else f"It was due {passed} times while the dashboard was off, and didn't run."))
            if self.db.execute("INSERT OR IGNORE INTO schedule_runs(schedule,due_at,state,at,why) VALUES (?,?,?,?,?)",
                               (s["id"], due, state, now, why)).rowcount != 1:
                return False                # this due time already has a record
        if state != "starting":
            return False
        try:
            got = self._start(kind=s["kind"], request=s["request"], spec=s["spec"] and json.loads(s["spec"]),
                              owner=s["owner"], limit_usd=s["limit_usd"], key=f"{s['id']}:{int(due)}") or {}
        except NotStarted as exc:
            self._finish(s["id"], due, "failed", why=_safe(exc) or "It couldn't be started.")
            return False
        except MayHaveStarted as exc:
            self._finish(s["id"], due, "unknown", why=_safe(exc))
            return False
        except Exception as exc:
            log.warning("schedule %s: start raised %s", s["id"], type(exc).__name__)
            self._finish(s["id"], due, "unknown", why="Starting it went wrong, so it may or may not have run. "
                                                      f"Check before you run it again ({type(exc).__name__}).")
            return False
        self._finish(s["id"], due, "started", job=got.get("job") and str(got["job"])[:200],
                     answer=got.get("answer") and _safe(got["answer"], MAX_ANSWER))
        return True

    def _read_stop(self):
        try:
            stop = self._stopped()
        except Exception:
            return None
        return stop if isinstance(stop, bool) else None

    def _finish(self, sid, due, state, job=None, answer=None, why=None):
        with self._lock, self._write():
            self.db.execute("UPDATE schedule_runs SET state=?, job=?, answer=?, why=? WHERE schedule=? AND due_at=?",
                            (state, job, answer, why, sid, due))
            if state == "started":
                self.db.execute("UPDATE schedules SET failures=0 WHERE id=?", (sid,))
                return
            self.db.execute("UPDATE schedules SET failures=failures+1 WHERE id=?", (sid,))
            self.db.execute("UPDATE schedules SET state='paused', changed_at=?, why=? WHERE id=? AND state='active' AND failures>=?",
                            (self.clock(), f"It failed {MAX_FAILURES} times in a row, so I paused it.", sid, MAX_FAILURES))

    # -- the database ----------------------------------------------------------
    def _write(self):
        return _Write(self.db)

    def _mine(self, owner) -> list[dict]:
        return [{**dict(r), "rule": json.loads(r["rule"])} for r in self.db.execute(
            "SELECT * FROM schedules WHERE owner=? AND state!='removed' ORDER BY state, next_at", (owner,))]

    def _found(self, owner, sid) -> dict:
        found = next((s for s in self._mine(owner) if s["id"] == sid), None)
        if found is None:                   # the same answer for somebody else's
            raise Refused("I can't find that schedule.")
        return found

    def _set(self, owner, sid, state, why):
        now = self.clock()
        with self._lock, self._write():
            s = self._found(owner, sid)
            if s["state"] != state:
                self.db.execute("UPDATE schedules SET state=?, why=?, failures=0, next_at=?, changed_at=? WHERE id=?",
                                (state, why, next_after(s["rule"], now) if state == "active" else s["next_at"], now, sid))
        return None if state == "removed" else self.get(owner, sid)

    def _shown(self, s) -> dict:
        last = self.db.execute("SELECT * FROM schedule_runs WHERE schedule=? ORDER BY due_at DESC LIMIT 1", (s["id"],)).fetchone()
        return {"id": s["id"], "kind": s["kind"], "request": s["request"], "when": describe(s["rule"]), "rule": s["rule"],
                "limit_usd": s["limit_usd"], "state": s["state"], "why": s["why"], "failures": s["failures"],
                "next_at": s["next_at"] if s["state"] == "active" else None, "last": self._run(last) if last else None}

    @staticmethod
    def _run(r) -> dict:
        return {k: r[k] for k in ("due_at", "state", "at", "job", "answer", "why")}


def _clean_spec(spec) -> dict:
    """A browser job's kind and details. The job list checks the details themselves when it starts one."""
    if not isinstance(spec, dict) or spec.get("kind") not in JOB_KINDS or not isinstance(spec.get("spec"), dict):
        raise Refused("I don't know what to do on the website each time.")
    steps = spec["spec"].get("steps")
    for step in steps if isinstance(steps, list) else ():
        if isinstance(step, dict) and SECRET.search(f"{step.get('label')} is {step.get('value')}"):
            raise Refused("That types in a password or a private number, so I haven't kept it.")
    try:
        kept = json.dumps({"kind": spec["kind"], "spec": spec["spec"]})
    except (TypeError, ValueError):
        raise Refused("I don't know what to do on the website each time.") from None
    if len(kept) > MAX_SPEC:
        raise Refused("That's too much to repeat in one go.")
    return json.loads(kept)


class _Write:
    """One transaction that takes the write lock first, so two copies of the host can't both claim a due time."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, kind, exc, tb):
        self.db.execute("COMMIT" if kind is None else "ROLLBACK")


def schedules_path(state_path) -> str:
    """The file the host keeps them in, beside the ledger."""
    base = Path(state_path)
    return str(base.with_name(base.stem + "-schedules.db")) if str(state_path) != ":memory:" else ":memory:"


# --------------------------------------------------------------------------
# What starts them: what Quadrahelm can already do, and nothing more
# --------------------------------------------------------------------------

def starter(jarvis):
    """The ``start`` function for a host's Quadrahelm. A task takes the same path as one asked for in the
    conversation, with the same checks; the yes was given when the schedule was made."""

    def ask(request, **_):
        from .jarvis_commands import respond
        said = respond(jarvis, request, can_write=False)        # so it can read and answer, and do nothing else
        if said.get("assistant_failed") or said.get("assistant_refused") or not said.get("reply"):
            raise NotStarted(said.get("reply") or "There was no answer.")
        return {"answer": said["reply"]}

    def task(request, owner, limit_usd, **_):
        from .jarvis import GitHubRefused
        from .jarvis_commands import respond
        said = respond(jarvis, f"create a task: {request} with a limit of ${limit_usd:.2f}", can_write=True,
                       owner=owner, _brain=False)
        if (said.get("proposal") or {}).get("kind") != "create_task":
            raise NotStarted(said.get("reply") or "I couldn't turn that into a task.")
        try:
            done = jarvis.execute(said["proposal"]["token"], owner=owner)
        except PermissionError as exc:
            raise NotStarted(str(exc)) from None
        except GitHubRefused as exc:
            if exc.status < 500:            # GitHub's own failure can come after the task was made
                raise NotStarted(exc.words()) from None
            raise
        if not done.get("ok"):
            raise MayHaveStarted(done.get("message") or "The task may or may not have been created.")
        return {"job": f"#{done['number']}"}

    def job(request, spec, key, **_):
        jobs = getattr(jarvis, "jobs", None)
        if jobs is None:
            raise NotStarted("Browser jobs are switched off on this host.")
        try:
            return {"job": jobs.start(spec["kind"], spec["spec"], title=request[:120], key=key)["id"]}
        except ValueError as exc:           # JobError: its words are written to be shown
            raise NotStarted(str(exc)) from None

    def start(*, kind, **given):
        return {"ask": ask, "task": task, "job": job}[kind](**given)

    return start


def schedules_from_env(state_path, jarvis) -> Schedules | None:
    """The host's schedules, or None when their file can't be opened: the dashboard must start without them."""
    try:
        return Schedules(schedules_path(state_path), start=starter(jarvis), stopped=lambda: jarvis.stop_switch()["on"])
    except (sqlite3.Error, OSError):
        return None
