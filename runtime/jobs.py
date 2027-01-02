"""Long jobs: the list the Tower keeps, and the door the job worker knocks on (docs/long-jobs.md).

A job is work that outlasts a page visit: watching a web page for hours, or going through
steps in Quadrahelm's own browser. The Tower keeps the list beside its ledger and never
runs a job itself. The worker (``runtime/job_worker.py``) is a separate server that holds
none of Quadrahelm's keys: it asks here for the next job, reports every few seconds, and
stops as soon as it is told to.

Every message from the worker is signed (HMAC-SHA256) with ``LEDGERSLAB_JOBS_SECRET``. A
job is lent to one worker at a time under a lease: if the worker goes quiet, the job goes
back on the list with its last saved place, and a late report under the old lease is refused.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("ledgerslab.jobs")

SECRET_ENV = "LEDGERSLAB_JOBS_SECRET"
LEASE_S = 120
MAX_SKEW_S = 300
MAX_BODY = 600_000
MAX_PICTURE = 400_000
MAX_ATTEMPTS = 5                # times a job may lose its worker before a person has to look
MAX_OPEN = 20                   # jobs waiting or running at once
MAX_STEPS = 60
MAX_TEXT = 4000
HOURS = {"watch": (6, 168), "read": (1, 1), "steps": (2, 24)}     # usual and most, in hours
EVERY_M = (5, 1440)
# Data the browser may use in a calendar month (UTC), which bounds what it can add to the hosting bill.
MONTH_BYTES = 50 * 10**9
JOB_BYTES = 2 * 10**9
KEEP_DAYS = 30
OPEN = ("queued", "running", "waiting")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL, spec TEXT NOT NULL,
  state TEXT NOT NULL, created REAL NOT NULL, started REAL, ended REAL, hours REAL NOT NULL,
  lease TEXT, lease_until REAL, attempts INTEGER NOT NULL DEFAULT 0, place TEXT NOT NULL DEFAULT '{}',
  note TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '', question TEXT, answer TEXT,
  stop INTEGER NOT NULL DEFAULT 0, picture BLOB, picture_at REAL, bytes INTEGER NOT NULL DEFAULT 0,
  key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS job_bytes (month TEXT PRIMARY KEY, bytes INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS job_worker (id INTEGER PRIMARY KEY CHECK (id = 1), seen REAL NOT NULL, about TEXT NOT NULL);
"""


class JobError(ValueError):
    """A job that can't be taken on. The words are ours and safe to show."""


def _words(value, most, what):
    text = " ".join(str(value if value is not None else "").split())
    if not text or len(text) > most:
        raise JobError(f"{what} is missing or longer than {most} characters")
    return text


def web_address(value) -> str:
    """An ordinary public web address, or a refusal. What it leads to is checked again, by
    number, each time the browser connects (``browser.Gate``)."""
    text = str(value or "").strip()
    if not re.match(r"[a-z][a-z0-9+.-]*://", text, re.I):
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host, port = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        raise JobError("That isn't a web address") from None
    if parts.scheme.lower() not in ("http", "https") or len(text) > 2000 or re.search(r"[\s\\]", text):
        raise JobError("That isn't a web address")
    if parts.username is not None or parts.password is not None:
        raise JobError("A web address with a name or password in it can't be used")
    if port not in (None, 80, 443) or "." not in host or not re.search(r"[a-z]", host.rpartition(".")[2], re.I):
        raise JobError("Only public websites can be opened")
    return text


def checked(kind, spec) -> dict:
    """The job's own words, each checked. Anything unknown is refused, not ignored."""
    if kind not in HOURS or not isinstance(spec, dict):
        raise JobError("I don't know that kind of job")
    known = {"watch": {"url", "until", "every"}, "read": {"url"}, "steps": {"url", "steps"}}[kind]
    if set(spec) - known:
        raise JobError("That job has a part I don't know")
    out = {"url": web_address(spec.get("url"))}
    if kind == "watch":
        out["until"] = _words(spec["until"], 200, "What to watch for") if spec.get("until") else None
        every = spec.get("every", 10)
        if isinstance(every, bool) or not isinstance(every, (int, float)) or not EVERY_M[0] <= every <= EVERY_M[1]:
            raise JobError(f"It can look every {EVERY_M[0]} minutes at most, and once a day at least")
        out["every"] = every
    if kind == "steps":
        from .browser import refused_press, secret_box
        steps = spec.get("steps")
        if not isinstance(steps, list) or not 0 < len(steps) <= MAX_STEPS:
            raise JobError(f"A job needs from 1 to {MAX_STEPS} steps")
        out["steps"] = []
        for step in steps:
            do = step.get("do") if isinstance(step, dict) else None
            if do == "press":
                clean = {"do": do, "label": _words(step.get("label"), 200, "A button's name")}
                if why := refused_press(clean["label"]):
                    raise JobError(why)
            elif do == "fill":
                clean = {"do": do, "label": _words(step.get("label"), 200, "A box's name"),
                         "value": str(step.get("value") if step.get("value") is not None else "")[:MAX_TEXT + 1]}
                if secret_box(clean["label"]):
                    raise JobError("I don't type passwords or card details")
                if not clean["value"] or len(clean["value"]) > MAX_TEXT:
                    raise JobError(f"What to type is missing or longer than {MAX_TEXT} characters")
            elif do == "open":
                clean = {"do": do, "url": web_address(step.get("url"))}
            else:
                raise JobError("A step can open a page, press a button or fill a box")
            out["steps"].append(clean)
    return out


class Jobs:
    def __init__(self, path, secret: bytes = b"", clock=time.time, stopped=lambda: False, tell=lambda job: None):
        """``stopped`` is the master kill switch: while it is on, nothing is lent out and what is
        running ends. ``tell`` hears each job that ends or needs an answer."""
        self.secret, self.clock, self.stopped, self.tell = secret, clock, stopped, tell
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    @property
    def ready(self) -> bool:
        return len(self.secret) >= 32

    # -- for the person ------------------------------------------------------
    def start(self, kind, spec, hours=None, title=None, key=None) -> dict:
        """Put a job on the list. Asked again with the same ``key``, it returns the job that key already began."""
        spec = checked(kind, spec)
        usual, most = HOURS[kind]
        hours = usual if hours is None else hours
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= most:
            raise JobError(f"That kind of job can take up to {most} hour{'' if most == 1 else 's'}")
        title = _words(title, 200, "The job's name") if title else f"{kind} {urlsplit(spec['url']).hostname}"
        with self._lock:
            now = self.clock()
            self.db.execute("DELETE FROM jobs WHERE ended IS NOT NULL AND ended < ?", (now - KEEP_DAYS * 86400,))
            if key is not None and (row := self.db.execute("SELECT id FROM jobs WHERE key=?", (str(key),)).fetchone()):
                return self.job(row["id"])
            n, = self.db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running','waiting')").fetchone()
            if n >= MAX_OPEN:
                raise JobError(f"There are already {MAX_OPEN} jobs open. Stop one first")
            cur = self.db.execute("INSERT INTO jobs(kind,title,spec,state,created,hours,key) VALUES (?,?,?,?,?,?,?)",
                                  (kind, title, json.dumps(spec), "queued", now, hours, None if key is None else str(key)))
            return self.job(cur.lastrowid)

    def job(self, number) -> dict | None:
        with self._lock:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (number,)).fetchone()
        return self._shown(row) if row else None

    def jobs(self, most=30) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT * FROM jobs ORDER BY ended IS NOT NULL, id DESC LIMIT ?", (most,)).fetchall()
        return [self._shown(r) for r in rows]

    def picture(self, number) -> bytes | None:
        with self._lock:
            row = self.db.execute("SELECT picture FROM jobs WHERE id=?", (number,)).fetchone()
        return row["picture"] if row else None

    def stop(self, number) -> bool:
        """False when there was nothing left to stop. A running job ends at its worker's next report."""
        with self._lock:
            job = self.job(number)
            if job is None or job["state"] not in OPEN:
                return False
            if job["state"] == "queued":
                self._end(number, "stopped", "You stopped it before it began.")
            else:
                self.db.execute("UPDATE jobs SET stop=1 WHERE id=?", (number,))
            return True

    def answer(self, number, question, yes: bool) -> bool:
        """The answer to one question. False when that question is no longer the one being asked."""
        with self._lock:
            job = self.job(number)
            if job is None or job["state"] != "waiting" or not job["question"] or job["question"]["id"] != question:
                return False
            self.db.execute("UPDATE jobs SET answer=?, state='running' WHERE id=?",
                            (json.dumps({"id": question, "yes": bool(yes)}), number))
            return True

    def worker(self) -> dict:
        """Whether a worker has reported lately. Unknown is never 'yes'."""
        with self._lock:
            row = self.db.execute("SELECT * FROM job_worker").fetchone()
        seen = row["seen"] if row else None
        return {"seen": seen, "here": bool(seen and self.clock() - seen < LEASE_S + 60),
                "about": json.loads(row["about"]) if row else {}}

    def month_bytes(self) -> int:
        with self._lock:
            row = self.db.execute("SELECT bytes FROM job_bytes WHERE month=?", (self._month(),)).fetchone()
        return row["bytes"] if row else 0

    def _month(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m")

    @staticmethod
    def _shown(row) -> dict:
        out = {k: row[k] for k in ("id", "kind", "title", "state", "created", "started", "ended", "hours", "attempts",
                                   "note", "result", "picture_at", "bytes")}
        return {**out, "spec": json.loads(row["spec"]), "stopping": bool(row["stop"]) and row["ended"] is None,
                "question": json.loads(row["question"]) if row["question"] and row["state"] == "waiting" else None}

    def _end(self, number, state, result):
        self.db.execute("UPDATE jobs SET state=?, result=?, ended=?, lease=NULL, lease_until=NULL, question=NULL, answer=NULL"
                        " WHERE id=?", (state, str(result)[:MAX_TEXT], self.clock(), number))
        self._tell(number)

    def _tell(self, number):
        try:
            self.tell(self.job(number))
        except Exception as exc:  # noqa: BLE001  telling never undoes what happened
            log.warning("could not tell about job %s: %s", number, type(exc).__name__)

    # -- for the worker ------------------------------------------------------
    def hear(self, body: bytes, signature) -> tuple[int, dict]:
        """One signed message from the worker: (HTTP status, answer)."""
        from .hosting import verify_body
        if not self.ready:
            return 503, {"error": "long jobs are not switched on"}
        if not verify_body(self.secret, body, signature):
            return 401, {"error": "signature"}
        try:
            said = json.loads(body)
            if abs(self.clock() - float(said["at"])) > MAX_SKEW_S:
                return 401, {"error": "too old"}
            act = {"claim": self._claim, "beat": self._beat, "finish": self._finish, "release": self._release}[said["do"]]
            with self._lock:
                return 200, act(said)
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError, binascii.Error):
            return 400, {"error": "malformed message"}

    def _claim(self, said):
        now = self.clock()
        self.db.execute("INSERT INTO job_worker(id,seen,about) VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen,"
                        " about=excluded.about", (now, json.dumps({"sandbox": said.get("sandbox") is True})))
        for row in self.db.execute("SELECT id, attempts FROM jobs WHERE state IN ('running','waiting') AND lease_until < ?", (now,)).fetchall():
            if row["attempts"] >= MAX_ATTEMPTS:
                self._end(row["id"], "failed", f"Its server stopped {row['attempts']} times while doing this, so I gave up.")
            else:
                self._requeue(row["id"])
        if self.stopped() or self.month_bytes() >= MONTH_BYTES:
            return {"job": None}
        for row in self.db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY id").fetchall():
            if row["stop"]:
                self._end(row["id"], "stopped", "You stopped it.")
                continue
            lease, started = secrets.token_hex(16), row["started"] or now
            self.db.execute("UPDATE jobs SET state='running', lease=?, lease_until=?, started=?, attempts=attempts+1 WHERE id=?",
                            (lease, now + LEASE_S, started, row["id"]))
            return {"job": {"id": row["id"], "lease": lease, "kind": row["kind"], "spec": json.loads(row["spec"]),
                            "place": json.loads(row["place"]), "left": max(0, started + row["hours"] * 3600 - now),
                            "bytes": max(0, JOB_BYTES - row["bytes"])}}
        return {"job": None}

    def _requeue(self, number):
        # A question dies with the browser that asked it: an old yes never counts for a new page.
        self.db.execute("UPDATE jobs SET state='queued', lease=NULL, lease_until=NULL, question=NULL, answer=NULL WHERE id=?", (number,))

    def _held(self, said):
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (int(said["id"]),)).fetchone()
        lease = said.get("lease")
        if row is None or not row["lease"] or not isinstance(lease, str) or not secrets.compare_digest(
                row["lease"].encode(), lease.encode()):
            return None
        used = said.get("bytes", 0)
        if isinstance(used, bool) or not isinstance(used, int) or used < 0:
            raise ValueError("bytes")
        if used:                       # since the last report
            self.db.execute("UPDATE jobs SET bytes=bytes+? WHERE id=?", (used, row["id"]))
            self.db.execute("INSERT INTO job_bytes VALUES (?,?) ON CONFLICT(month) DO UPDATE SET bytes=bytes+excluded.bytes",
                            (self._month(), used))
        return row

    def _beat(self, said):
        row = self._held(said)
        if row is None:
            return {"go": False, "why": "lost"}
        now, number = self.clock(), row["id"]
        self.db.execute("UPDATE job_worker SET seen=?", (now,))
        self.db.execute("UPDATE jobs SET lease_until=? WHERE id=?", (now + LEASE_S, number))
        if isinstance(said.get("place"), dict):
            place = json.dumps(said["place"])
            if len(place) > 20_000:
                raise ValueError("place")
            self.db.execute("UPDATE jobs SET place=? WHERE id=?", (place, number))
        if said.get("note"):
            self.db.execute("UPDATE jobs SET note=? WHERE id=?", (str(said["note"])[:500], number))
        if said.get("picture"):
            picture = base64.b64decode(said["picture"], validate=True)
            if picture.startswith(b"\xff\xd8\xff") and len(picture) <= MAX_PICTURE:
                self.db.execute("UPDATE jobs SET picture=?, picture_at=? WHERE id=?", (picture, now, number))
        if row["stop"]:
            return {"go": False, "why": "stopped"}
        if self.stopped():
            return {"go": False, "why": "kill switch"}
        if self.month_bytes() >= MONTH_BYTES:
            return {"go": False, "why": "data"}
        asked = said.get("ask")
        if isinstance(asked, dict):
            question = {"id": _words(asked.get("id"), 64, "id"), "text": _words(asked.get("text"), 600, "text")}
            answer = json.loads(row["answer"]) if row["answer"] else None
            if answer and answer["id"] == question["id"]:
                return {"go": True, "answer": answer["yes"]}
            if row["state"] != "waiting" or json.loads(row["question"] or "{}").get("id") != question["id"]:
                self.db.execute("UPDATE jobs SET state='waiting', question=?, answer=NULL WHERE id=?", (json.dumps(question), number))
                self._tell(number)
        elif row["state"] == "waiting":
            self.db.execute("UPDATE jobs SET state='running', question=NULL WHERE id=?", (number,))
        return {"go": True}

    def _finish(self, said):
        row = self._held(said)
        if row is None:
            return {"ok": False}
        state = "stopped" if row["stop"] else "done" if said.get("ok") is True else "failed"
        self._end(row["id"], state, said.get("result") or "It gave no result.")
        return {"ok": True}

    def _release(self, said):
        """The worker is being restarted, such as for a new release. That isn't the job's fault, so it isn't counted."""
        row = self._held(said)
        if row is None:
            return {"ok": False}
        self._requeue(row["id"])
        self.db.execute("UPDATE jobs SET attempts=MAX(0, attempts-1) WHERE id=?", (row["id"],))
        return {"ok": True}


def jobs_path(state_path) -> str:
    base = Path(state_path)
    return ":memory:" if str(state_path) == ":memory:" else str(base.with_name(base.stem + "-jobs.db"))


def from_env(state_path, stopped, tell, env=os.environ) -> Jobs | None:
    """None when long jobs are off: they are on only with a secret of 32 characters or more."""
    secret = (env.get(SECRET_ENV) or "").strip().encode()
    if not secret:
        return None
    if len(secret) < 32:
        raise ValueError(f"{SECRET_ENV} must be at least 32 characters")
    return Jobs(jobs_path(state_path), secret, stopped=stopped, tell=tell)
