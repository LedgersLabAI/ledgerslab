"""Quadrahelm's own bug list (#360): step 1 of the design AJ approved on 31 December 2026.

It catches faults, counts repeats as one, and lists them for administrators.
It never calls a model, starts an agent or spends money.

What a record may hold is fixed here, because a bug may later become a task on
a public repository and be read by agents. Every field is one of our own words
(``SOURCES``, ``KINDS``, ``VIEWS``), an error's type, one of our own file and
function names, a line number, a count or a time. What a person typed or said,
an error's message, a name, an address and a query never reach ``BugLog``.
People are counted through a keyed hash whose key stays in the same database;
the list gives the number and never the hashes.

A fault is the same fault when its source, kind and place are the same. A page
error's place is the text of the script line it came from, so it stays one bug
when a release moves that line.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent
SOURCES = ("server", "page", "assistant")
ASSISTANT_KINDS = {"no_answer": "The assistant couldn't answer",
                   "misunderstood": "Someone said the assistant misunderstood them"}
# The types a script's own mistake throws. A plain Error is our code saying
# something on purpose (offline, a refusal), so it is not a bug.
PAGE_KINDS = ("TypeError", "ReferenceError", "RangeError", "SyntaxError", "EvalError", "URIError")
# Mistakes in our code. Raised inside a handler that turned them into an error
# answer, these are still bugs; anything else there (a provider being down, a
# refusal) is not.
CODE_FAULTS = (ArithmeticError, AssertionError, AttributeError, LookupError, NameError, RecursionError,
               TypeError, sqlite3.Error)
VIEWS = frozenset({
    "admin",
    "dashboard", "deploy", "needs-you", "agents", "tasks", "prs", "qa", "runs", "learning", "journal",
    "ledger", "controls", "guide", "live", "missions", "connect-github", "projects", "map", "replay", "performance",
    "memory", "settings", "command",
    "behind", "calls", "log", "merge", "more", "newtask", "record", "tour", "you"})
STATUSES = ("open", "fixed", "ignored")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,59}")
MAX_BUGS = 500              # different faults kept; one person's page faults make room first, then the oldest
MAX_PEOPLE = 1000           # people counted for one fault
KEEP_SECONDS = 90 * 86400
REPORTS_PER_HOUR = 60       # page errors taken from one person

MISUNDERSTOOD = re.compile(
    r"\b(?:that(?:'|’)?s not what i (?:meant|asked|said|wanted)|that is not what i (?:meant|asked|said|wanted)|"
    r"not what i (?:meant|asked for)|i didn(?:'|’)?t (?:mean|ask for|say) that|"
    r"you(?:(?:'|’)ve| have)? (?:misunderstood|misheard)(?: me)?)\b", re.I)


def misunderstood(text) -> bool:
    """Whether someone is telling the assistant that it got them wrong."""
    return bool(MISUNDERSTOOD.search(str(text or "")[:2000]))


def server_place(exc) -> tuple[str, int | None]:
    """The function of ours an exception came from: its innermost frame in this package."""
    place, line, tb = "server", None, exc.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        path = Path(code.co_filename).resolve()
        if RUNTIME in path.parents and NAME.fullmatch(code.co_name):
            place, line = f"{path.name} {code.co_name}", tb.tb_lineno
        tb = tb.tb_next
    return place, line


class BugLog:
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS bugs (
      id TEXT PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL, place TEXT NOT NULL, line INTEGER,
      view TEXT, version TEXT, first_at REAL NOT NULL, last_at REAL NOT NULL, times INTEGER NOT NULL,
      status TEXT NOT NULL DEFAULT 'open', status_at REAL, people_then INTEGER, reopened INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS bug_people (bug TEXT NOT NULL, person TEXT NOT NULL, PRIMARY KEY (bug, person));
    CREATE TABLE IF NOT EXISTS bug_key (id INTEGER PRIMARY KEY CHECK (id=1), k BLOB NOT NULL);
    """

    def __init__(self, path=":memory:", clock=time.time, version=None, assets=RUNTIME / "tower_assets"):
        self.clock, self.assets = clock, Path(assets)
        self.version = version if re.fullmatch(r"[0-9a-f]{7,40}", version or "") else None
        self._lock = threading.Lock()
        self._recent: dict[str, list] = {}
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=2)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(self.SCHEMA)
        self.db.execute("INSERT OR IGNORE INTO bug_key(id,k) VALUES (1,?)", (secrets.token_bytes(32),))
        self._key = self.db.execute("SELECT k FROM bug_key").fetchone()[0]
        self.db.execute("PRAGMA busy_timeout=250")   # from here on a request may be waiting

    # -- recording: never raises, so it can't break what it watches -----------
    def server_error(self, exc, person=None) -> bool:
        try:
            place, line = server_place(exc)
            return self._record("server", type(exc).__name__, place, person, line=line)
        except Exception:
            return False

    def assistant(self, kind, person=None) -> bool:
        try:
            return kind in ASSISTANT_KINDS and self._record("assistant", kind, "assistant", person)
        except Exception:
            return False

    def page_error(self, report, person=None) -> bool:
        """A script error an administrator's page reported. Only a known error
        type at a real line of one of our scripts is kept; the rest of the
        report is dropped."""
        try:
            if not isinstance(report, dict) or report.get("kind") not in PAGE_KINDS or not self._allowed(person):
                return False
            file, line = report.get("file"), report.get("line")
            if file not in {p.name for p in self.assets.glob("*.js")} or type(line) is not int or line < 1:
                return False
            lines = (self.assets / file).read_text(encoding="utf-8").splitlines()
            if line > len(lines):
                return False
            code = lines[line - 1].strip()
            nth = sum(x.strip() == code for x in lines[:line])   # identical lines are different places
            text = hashlib.sha256(f"{nth} {code}".encode()).hexdigest()[:12]
            view = report.get("view") if report.get("view") in VIEWS else None
            return self._record("page", report["kind"], file, person, line=line, view=view, same=text)
        except Exception:
            return False

    def _allowed(self, person) -> bool:
        now, who = self.clock(), self._person(person)
        with self._lock:
            self._recent = {k: kept for k, v in self._recent.items() if (kept := [t for t in v if t > now - 3600])}
            seen = self._recent.setdefault(who, [])
            if len(seen) >= REPORTS_PER_HOUR:
                return False
            seen.append(now)
            return True

    def _person(self, person) -> str:
        return hmac.new(self._key, str(person or "unknown").encode(), hashlib.sha256).hexdigest()[:24]

    def _record(self, source, kind, place, person, *, line=None, view=None, same="") -> bool:
        if source not in SOURCES or not NAME.fullmatch(kind):
            return False
        bug = hashlib.sha256("\n".join((source, kind, place, same)).encode()).hexdigest()[:16]
        now, who = self.clock(), self._person(person)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._make_room(bug, now)
                self.db.execute(
                    "INSERT INTO bugs(id,source,kind,place,line,view,version,first_at,last_at,times)"
                    " VALUES (?,?,?,?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET times=times+1,"
                    " last_at=excluded.last_at, line=excluded.line, view=COALESCE(excluded.view, view),"
                    " version=excluded.version", (bug, source, kind, place, line, view, self.version, now, now))
                if self._people(bug) < MAX_PEOPLE:
                    self.db.execute("INSERT OR IGNORE INTO bug_people(bug,person) VALUES (?,?)", (bug, who))
                self.db.execute(
                    "UPDATE bugs SET status='open', status_at=?, reopened=reopened+(status='fixed') WHERE id=? AND"
                    " (status='fixed' OR (status='ignored' AND ?>people_then))", (now, bug, self._people(bug)))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return True

    def _people(self, bug) -> int:
        return self.db.execute("SELECT COUNT(*) FROM bug_people WHERE bug=?", (bug,)).fetchone()[0]

    def _make_room(self, bug, now):
        self.db.execute("DELETE FROM bugs WHERE last_at<?", (now - KEEP_SECONDS,))
        if not self.db.execute("SELECT 1 FROM bugs WHERE id=?", (bug,)).fetchone():
            # Page faults only one person has hit go first, so no one person can push out the rest.
            self.db.execute(
                "DELETE FROM bugs WHERE id IN (SELECT id FROM bugs ORDER BY source='page' AND"
                " (SELECT COUNT(*) FROM bug_people WHERE bug=bugs.id)<2, last_at DESC LIMIT -1 OFFSET ?)",
                (MAX_BUGS - 1,))
        self.db.execute("DELETE FROM bug_people WHERE bug NOT IN (SELECT id FROM bugs)")

    # -- for administrators ---------------------------------------------------
    def list(self) -> list[dict]:
        """Every kept bug, open ones first, then the newest. People are a number only."""
        with self._lock:
            rows = self.db.execute(
                "SELECT b.*, (SELECT COUNT(*) FROM bug_people p WHERE p.bug=b.id) AS people FROM bugs b"
                " ORDER BY b.status<>'open', b.last_at DESC").fetchall()
        return [{**{k: r[k] for k in ("id", "source", "kind", "place", "line", "view", "version", "first_at",
                                      "last_at", "times", "people", "status", "status_at", "reopened")},
                 "title": self._title(r)} for r in rows]

    def signals(self, limit=20) -> list[dict]:
        """Open bugs in the shape of Quadrahelm's signals, for the list Needs you already has."""
        try:
            found = [b for b in self.list() if b["status"] == "open"][:limit]
        except sqlite3.Error:
            return []
        out = []
        for b in found:
            times = "once" if b["times"] == 1 else f"{b['times']} times"
            people = "1 person" if b["people"] == 1 else f"{b['people']} people"
            where = b["place"] + (f", line {b['line']}" if b["line"] else "")
            out.append({"id": f"bug:{b['id']}", "kind": "bug", "level": "warning", "task": None, "number": None, "project": None,
                        "text": f"{b['title']}: {times}, affecting {people}" + (". It came back after a fix." if b["reopened"] else "."),
                        "evidence": [] if b["source"] == "assistant" else [b["kind"], where]})
        return out

    @staticmethod
    def _title(r) -> str:
        if r["source"] == "assistant":
            return ASSISTANT_KINDS[r["kind"]]
        return "A page stopped working properly" if r["source"] == "page" else "Quadrahelm failed to answer a request"

    def mark(self, bug, status) -> bool:
        """An administrator's own decision: fixed, ignored (not a bug) or open again."""
        if status not in STATUSES:
            raise ValueError("status must be open, fixed or ignored")
        with self._lock:
            return self.db.execute("UPDATE bugs SET status=?, status_at=?, people_then=? WHERE id=?",
                                   (status, self.clock(), self._people(str(bug)), str(bug))).rowcount == 1


def bug_log_from_env(state_path, env=os.environ) -> BugLog | None:
    """The bug list beside the ledger, or None when it can't be opened: the Tower
    must start without it."""
    base = Path(state_path)
    path = str(base.with_name(base.stem + "-bugs.db")) if str(state_path) != ":memory:" else ":memory:"
    try:
        return BugLog(path, version=env.get("RENDER_GIT_COMMIT"))
    except (sqlite3.Error, OSError):
        return None
