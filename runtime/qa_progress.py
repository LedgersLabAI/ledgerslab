"""What each QA run is doing now, sent to Quadrahelm while it works.

Operational facts only, in fixed words: no findings, code, prompts, titles or error text. Reporting
never raises into QA, spends nothing and decides nothing. The signed records on GitHub stay the
only source of a verdict (docs/quadrahelm-qa.md).

A **run** is one QA process. Each pull request it works on is a **lane**, so nothing overwrites
anything else. Each part of one that a team reviews (`runtime/qa_team.py`) is a lane too.
Every change of a run or lane is a numbered **step**. One post carries what the server has not yet
acknowledged; a post that fails is sent again, and the server keeps each step once.

A big agent team (``runtime/elastic_cli.py``) reports the same way: each of its jobs is a run whose
id starts with ``team-``, and each part of the task is a lane. Those are never listed among QA's runs.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from collections import deque
from contextlib import closing

BEAT_S = 15.0               # a run says it is alive at least this often
SEND_S = 4.0                # each wait for the server
FINISH_S = 20.0             # how long the end of a run may keep trying to be heard
BATCH = 50                  # steps, and lanes, in one post
KEEP_STEPS = 1000           # not yet acknowledged; older ones are dropped, and counted
KEEP_S = 30 * 86400
MAX_BODY = 128 * 1024
LATEST_STEPS, RUNS, RUN_STEPS = 200, 50, 1000

# How a lane ended. Fixed codes: QA's own status text can quote a service's error.
LANE_OUTCOMES = frozenset({
    "passed", "pass_needs_signoff", "changes", "already_passed", "already_changes", "already_reviewed", "person",
    "fix_pushed", "fix_failed", "ci", "budget", "pass_limit", "time", "no_reviewer", "moved", "controls", "stopped",
    "too_large", "closed", "skipped", "deferred", "not_finished", "error", "other",
    "part_done"})                # one part of a review in parts has its answer: not a verdict on the pull request
# How a process ended. None of them says that a pull request passed.
RUN_OUTCOMES = frozenset({"worked", "nothing_reviewed", "nothing_open", "off", "stopped", "error", "crashed"})
REVIEWED = frozenset({"passed", "pass_needs_signoff", "changes", "fix_pushed", "fix_failed", "person", "too_large", "moved"})
_EXACT = {"approved": "already_passed", "changes requested": "already_changes", "waiting for a person": "person",
          "reviewed once in this round": "already_reviewed", "waiting for the budget": "budget", "too large": "too_large",
          "fix failed": "fix_failed", "fix not pushed": "fix_failed", "fix error": "fix_failed", "error": "error",
          "stopped": "stopped", "deferred: stopped": "stopped", "deferred: this repository's limit for one pass": "pass_limit",
          "deferred: no reviewer reachable now": "no_reviewer"}
_STARTS = (("signed off: qa:pass", "passed"), ("signed off: qa:", "changes"), ("reviewed: qa:changes", "changes"),
           ("a person decides", "person"), ("fix pushed", "fix_pushed"), ("waiting for CI", "ci"),
           ("closed or moved", "closed"), ("draft", "skipped"), ("not a trusted author", "skipped"),
           ("deferred: administrator control", "controls"), ("deferred: budget", "budget"), ("deferred: not sent", "budget"),
           ("deferred: too little of this run", "time"), ("deferred: this run ended", "time"),
           ("deferred: the head", "moved"), ("deferred: the branch moved", "moved"), ("deferred", "deferred"))


def lane_outcome(res: dict | None) -> str:
    """QA's result for one pull request as a code. An unknown one says so; it is never a pass."""
    status = str((res or {}).get("status") or "")
    if status == "reviewed: qa:pass":
        return "pass_needs_signoff" if res.get("signoff") else "passed"
    return _EXACT.get(status) or next((code for start, code in _STARTS if status.startswith(start)), "other")


def run_outcome(report: list, others: dict | None = None) -> str:
    """What a pass that ended without an error did, from its results."""
    codes = [lane_outcome(r) for r in [*(report or []), *(r for rs in (others or {}).values() for r in rs)]]
    if "stopped" in codes:
        return "stopped"
    if not codes:
        return "nothing_open"
    return "worked" if REVIEWED & set(codes) else "nothing_reviewed"


# -- the sender (the QA job) --------------------------------------------------

_active: Reporter | None = None
_lane: contextvars.ContextVar = contextvars.ContextVar("qa_lane", default=None)


def _quietly(fn, *args, **kw) -> None:
    """Reporting never stops, delays or changes a review."""
    try:
        fn(*args, **kw)
    except Exception as exc:  # noqa: BLE001
        print(f"QA progress: {type(exc).__name__}", file=sys.stderr, flush=True)


def update(stage: str, reason: str = "", provider=None, vendor: str | None = None) -> None:
    """The current lane's (or, outside one, the run's) stage. ``provider`` is the model service a
    call is about to go to: its limits are reported with the stage and forgotten with the next.
    Its AI company stays for as long as the stage does; ``vendor`` names one, or none with ""."""
    if _active is not None:
        _quietly(_active.update, _lane.get(), stage, reason, provider, vendor)


class _Lane:
    def __init__(self, key):
        self.key = key

    def result(self, res: dict | None) -> None:
        if _active is not None and res is not None:
            _quietly(_active.end_lane, self.key, lane_outcome(res))

    def end(self, code: str) -> None:
        """For work that has no result of ``step``: ``part_done``, or ``not_finished``."""
        if _active is not None:
            _quietly(_active.end_lane, self.key, code if code in LANE_OUTCOMES else "other")


@contextlib.contextmanager
def lane(repo: str, pr: int, part: str = ""):
    """Everything reported in this thread until the end is about this pull request, or this part
    of it. A new thread starts outside every lane, so each worker opens its own. A lane appears
    with its first ``update``; ``result`` or ``end`` ends it, and a later ``update`` opens it again."""
    key = (str(repo), int(pr), str(part))
    token = _lane.set(key)
    try:
        yield _Lane(key)
    finally:
        _lane.reset(token)


def outcome(code: str) -> None:
    """How this process ended, noted before it returns."""
    if _active is not None:
        _active.outcome = code


@contextlib.contextmanager
def reporting(env, run_timeout: float = 0, transport=None, team: str = ""):
    """Report the QA process run inside. The caller sets ``failed`` on what it is given
    when the process ends with an error status. ``team`` names one job of a big agent team."""
    global _active
    reporter = Reporter(env, run_timeout, transport, team)
    _active = reporter
    _quietly(reporter.start)
    try:
        yield reporter
    except BaseException:
        reporter.failed, reporter.outcome = True, "crashed"
        raise
    finally:
        _active = None
        _quietly(reporter.finish)


class Reporter:
    def __init__(self, env, run_timeout: float = 0, transport=None, team: str = ""):
        from .providers import no_redirect_transport
        self.url = env.get("LEDGERSLAB_TOWER_INGEST_URL", "").strip()
        self.secret = env.get("LEDGERSLAB_TOWER_INGEST_SECRET", "").encode()
        self.on = self.url.startswith("https://") and len(self.secret) >= 32
        self.version = 3
        self.transport = transport or no_redirect_transport      # a private repository's name never follows a redirect
        job = env.get("GITHUB_RUN_ID", "")
        self.run_id = f"{job}-{env.get('GITHUB_RUN_ATTEMPT') or '1'}-{env.get('GITHUB_JOB') or 'qa'}" if job else uuid.uuid4().hex
        if team:
            self.run_id = f"{TEAM}{self.run_id}-{team}"[:80]
        now = time.time()
        self.run = {"started": now, "stage_started": now, "stage": "Starting", "reason": "", "status": "running", "outcome": "",
                    "run_timeout": float(run_timeout or 0), "dropped": 0,
                    "job_repo": env.get("GITHUB_REPOSITORY", "") if job else "", "job_id": job if job.isdigit() else ""}
        self.lanes: dict = {}
        self.dirty: dict = {}                                    # lanes the server may not have, oldest change first
        self.steps: deque = deque()
        self.n = self.seq = 0
        self.outcome, self.failed = "", False
        self.lock, self.wake, self.ending = threading.Lock(), threading.Event(), None
        self.over = threading.Event()                            # the run has ended: a wait after a failure is cut short
        self.thread = threading.Thread(target=self._loop, daemon=True, name="qa-progress")
        self._step(None, self.run)

    # each of these holds the lock
    def _step(self, key, now_is) -> None:
        self.n += 1
        now_is["rev"] = self.n
        repo, pr, part = key or ("", 0, "")
        self.steps.append({"n": self.n, "at": time.time(), "repo": repo, "pr": pr, "part": part, "stage": now_is["stage"],
                           "reason": now_is["reason"], "status": now_is["status"], "outcome": now_is["outcome"],
                           "vendor": now_is.get("vendor", "")})
        while len(self.steps) > KEEP_STEPS:
            self.steps.popleft()
            self.run["dropped"] += 1
        if key is not None:
            self.dirty.pop(key, None)
            self.dirty[key] = True

    def start(self) -> None:
        if self.on:
            self.wake.set()
            self.thread.start()

    def update(self, key, stage, reason, provider, vendor=None) -> None:
        from .providers import MAX_REPLY_S
        wait = float(getattr(provider, "timeout", 0) or 0)
        with self.lock:
            now, new = time.time(), key is not None and key not in self.lanes
            if new:
                repo, pr, part = key
                self.lanes[key] = {"repo": repo, "pr": pr, "part": part, "started": now, "stage": "", "reason": "",
                                   "status": "running", "outcome": "", "stage_started": now, "vendor": "", "vendor_started": now}
            at = self.run if key is None else self.lanes[key]
            if key is None and at["status"] != "running":
                return
            if at["status"] != "running":                        # taken up again: a part another vendor now reviews
                at.update(status="running", outcome="", started=now, stage="", vendor_started=now)
            who = str(getattr(provider, "vendor", "") or "") if provider is not None else vendor
            if who is None:
                who = at.get("vendor", "") if at["stage"] == stage else ""
            if not _VENDOR.fullmatch(who):
                who = ""
            if not new and (at["stage"], at["reason"], at.get("vendor", "")) == (stage, reason, who):
                return
            if at["stage"] != stage:
                at["stage_started"] = now
            if key is not None and (at["stage"] != stage or at["vendor"] != who):
                at["vendor_started"] = now                       # another AI's time on it is its own
            at.update(stage=stage, reason=reason)
            if key is not None:
                at.update(wait_timeout=wait, request_timeout=MAX_REPLY_S if wait else 0.0, vendor=who)
            self._step(key, at)
        self.wake.set()

    def end_lane(self, key, code) -> None:
        with self.lock:
            at = self.lanes.get(key)
            if at is None or at["status"] != "running":
                return
            at.update(status="ended", outcome=code, reason="", wait_timeout=0.0, request_timeout=0.0)
            self._step(key, at)
        self.wake.set()

    def finish(self) -> None:
        with self.lock:
            for key, at in self.lanes.items():
                if at["status"] == "running":
                    at.update(status="ended", outcome="not_finished", reason="", wait_timeout=0.0, request_timeout=0.0)
                    self._step(key, at)
            code = self.outcome or ("error" if self.failed else "worked")
            self.run.update(status="failed" if self.failed else "completed", outcome=code, reason="")
            self._step(None, self.run)
            self.ending = time.monotonic() + FINISH_S
        self.over.set()
        self.wake.set()
        if self.thread.ident is not None:
            self.thread.join(FINISH_S + 1)
            if self.steps:
                print(f"QA progress: {len(self.steps)} step(s) did not reach Quadrahelm", file=sys.stderr, flush=True)

    def _batch(self):
        with self.lock:
            self.seq += 1
            steps, keys = list(self.steps)[:BATCH], list(self.dirty)[:BATCH]
            lanes = [dict(self.lanes[k]) for k in keys]
            data = {"kind": "qa_progress", "v": 3, "run_id": self.run_id, "seq": self.seq, "sent": time.time(),
                    "run": dict(self.run), "lanes": lanes, "steps": steps}
            return keys, data if self.version == 3 else _as_2(data)

    def _sent(self, keys, data, refused=False) -> None:
        """The server has these (or will never take them): only what changed since is still to send."""
        with self.lock:
            last = data["steps"][-1]["n"] if data["steps"] else 0
            while self.steps and self.steps[0]["n"] <= last:
                self.steps.popleft()
                self.run["dropped"] += refused
            for key, was in zip(keys, data["lanes"]):
                if self.lanes[key]["rev"] == was["rev"]:
                    self.dirty.pop(key, None)

    def _post(self) -> bool:
        from .hosting import sign_body
        keys, data = self._batch()

        def send(what):
            body = json.dumps(what, separators=(",", ":")).encode()
            return self.transport("POST", self.url, {"Content-Type": "application/json",
                                  "X-Ledgerslab-Signature": sign_body(self.secret, body)}, body, SEND_S)
        try:
            status, _ = send(data)
        except Exception as exc:  # noqa: BLE001  sent again
            print(f"QA progress not sent: {type(exc).__name__}", file=sys.stderr, flush=True)
            return False
        if status == 400 and data["v"] == 3:                     # perhaps a server from before version 3: the same, as it knows it
            try:
                status, _ = send(_as_2(data))
            except Exception as exc:  # noqa: BLE001  sent again, from version 3
                print(f"QA progress not sent: {type(exc).__name__}", file=sys.stderr, flush=True)
                return False
            if status == 200:
                self.version = 2
            elif status != 400:
                print(f"QA progress not accepted: HTTP {status}", file=sys.stderr, flush=True)
                return False
        if status == 200 or status == 400:                       # 400: malformed, so the same again would be refused for ever
            self._sent(keys, data, refused=status == 400)
        if status != 200:
            print(f"QA progress not accepted: HTTP {status}", file=sys.stderr, flush=True)
        return status == 200

    def _loop(self) -> None:
        pause = 0.0
        while True:
            if pause:                                            # a failure: wait whatever else happens meanwhile
                if self.ending is None:
                    self.over.wait(pause)
                else:
                    time.sleep(min(pause, 1.0, max(self.ending - time.monotonic(), 0)))
            else:
                self.wake.wait(BEAT_S)
            self.wake.clear()
            ending = self.ending is not None
            ok = self._post()
            pause = 0.0 if ok else min(pause * 2 or 1.0, BEAT_S)
            with self.lock:
                left = bool(self.steps or self.dirty)
            if ending and (ok and not left or time.monotonic() >= self.ending):
                return
            if left and ok:
                self.wake.set()


# -- the store (Quadrahelm) ---------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS qa_run (run_id TEXT PRIMARY KEY, seq INTEGER NOT NULL, received REAL NOT NULL, ended INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS qa_lane (run_id TEXT NOT NULL, lane TEXT NOT NULL, rev INTEGER NOT NULL, received REAL NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (run_id, lane));
CREATE TABLE IF NOT EXISTS qa_step (run_id TEXT NOT NULL, n INTEGER NOT NULL, at REAL NOT NULL, received REAL NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (run_id, n));
CREATE INDEX IF NOT EXISTS qa_step_at ON qa_step (at);
"""
TEAM = "team-"               # how the id of a big agent team's run starts
_NEW_IN_3 = ("vendor", "vendor_started")      # which AI has it, and since when


def _as_2(data) -> dict:
    """The same report as a server from before version 3 knows it."""
    old = {name: [{k: v for k, v in r.items() if k not in _NEW_IN_3} for r in data[name]] for name in ("lanes", "steps")}
    return {**data, "v": 2, **old}


_VENDOR = re.compile(r"[A-Za-z0-9_.-]{0,40}")
RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_REPO = re.compile(r"(?:[A-Za-z0-9_.-]{1,60}/[A-Za-z0-9_.-]{1,100})?")
_TEXT = {"stage": 80, "reason": 160, "part": 60}
_RUN = {"started": "time", "stage_started": "time", "stage": "text", "reason": "text", "status": ("running", "completed", "failed"),
        "outcome": RUN_OUTCOMES, "run_timeout": "limit", "dropped": "count", "job_repo": "repo", "job_id": "job", "rev": "count"}
_LANE = {"repo": "repo", "pr": "count", "part": "text", "started": "time", "stage_started": "time", "stage": "text", "reason": "text",
         "status": ("running", "ended"), "outcome": LANE_OUTCOMES, "wait_timeout": "limit", "request_timeout": "limit", "vendor": "vendor", "vendor_started": "time", "rev": "count"}
_STEP = {"n": "count", "at": "time", "repo": "repo", "pr": "count", "part": "text", "stage": "text", "reason": "text",
         "status": ("running", "ended", "completed", "failed"), "outcome": LANE_OUTCOMES | RUN_OUTCOMES, "vendor": "vendor"}


def _checked(row, shape, now) -> dict:
    """Exactly these fields, each of its kind and size: nothing else is ever stored or shown."""
    if not isinstance(row, dict) or set(row) != set(shape):
        raise ValueError("unexpected fields")
    for name, kind in shape.items():
        v = row[name]
        if kind in ("time", "limit"):
            good = type(v) in (int, float) and 0 <= v <= (now + 120 if kind == "time" else 7 * 86400)
        elif kind == "count":
            good = type(v) is int and 0 <= v <= 999_999_999
        elif not isinstance(v, str):
            good = False
        elif kind == "text":
            good = len(v) <= _TEXT[name] and (v.isprintable() or not v)
        elif kind == "repo":
            good = bool(_REPO.fullmatch(v))
        elif kind == "vendor":
            good = bool(_VENDOR.fullmatch(v))
        elif kind == "job":
            good = bool(re.fullmatch(r"[0-9]{0,20}", v))
        elif name == "outcome":                                  # there is one exactly when it has ended
            good = v == "" if row["status"] == "running" else v in kind
        else:
            good = v in kind
        if not good:
            raise ValueError(f"invalid {name}")
    return row


def store(path, data, now=None) -> None:
    """One signed post. Sent twice or late, it changes nothing: a step is kept once, an older
    state never replaces a newer one, and a run that has ended stays ended."""
    now = time.time() if now is None else now
    if not isinstance(data, dict) or set(data) != {"kind", "v", "run_id", "seq", "sent", "run", "lanes", "steps"} or data["v"] not in (2, 3):
        raise ValueError("invalid progress")
    run_id, seq, sent, lanes, steps = (data[k] for k in ("run_id", "seq", "sent", "lanes", "steps"))
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError("invalid run")
    if type(seq) is not int or seq < 1 or type(sent) not in (int, float) or not now - 120 <= sent <= now + 120:
        raise ValueError("invalid sequence or timestamp")
    if any(not isinstance(rows, list) or len(rows) > BATCH for rows in (lanes, steps)):
        raise ValueError("too much at once")
    if data["v"] == 2:                                           # a run that started on the version before: it named no AI
        if any(not isinstance(r, dict) or set(r) & set(_NEW_IN_3) for r in lanes + steps):
            raise ValueError("unexpected fields")
        lanes, steps = [{**r, "vendor": "", "vendor_started": r.get("stage_started")} for r in lanes], [{**r, "vendor": ""} for r in steps]
    run = _checked(data["run"], _RUN, now)
    lanes, steps = [_checked(r, _LANE, now) for r in lanes], [_checked(r, _STEP, now) for r in steps]
    with closing(sqlite3.connect(path, timeout=3)) as db:
        db.executescript(SCHEMA)
        with db:
            for table in ("qa_step", "qa_lane", "qa_run"):
                db.execute(f"DELETE FROM {table} WHERE received < ?", (now - KEEP_S,))
            db.execute("INSERT INTO qa_run VALUES (?,?,?,?,?) ON CONFLICT (run_id) DO UPDATE SET seq=excluded.seq, received=excluded.received, "
                       "ended=excluded.ended, payload=excluded.payload WHERE excluded.seq > seq AND (NOT ended OR excluded.ended)",
                       (run_id, seq, now, run["status"] != "running", json.dumps(run)))
            db.executemany("INSERT INTO qa_lane VALUES (?,?,?,?,?) ON CONFLICT (run_id, lane) DO UPDATE SET rev=excluded.rev, "
                           "received=excluded.received, payload=excluded.payload WHERE excluded.rev > rev",
                           [(run_id, json.dumps([r["repo"].lower(), r["pr"], r["part"]]), r["rev"], now, json.dumps(r)) for r in lanes])
            db.executemany("INSERT OR IGNORE INTO qa_step VALUES (?,?,?,?,?)",
                           [(run_id, r["n"], r["at"], now, json.dumps(r)) for r in steps])


def _read(path, fn) -> dict:
    """``fn``'s answer with status ok, or unavailable: a store that can't be read never looks empty."""
    if not os.path.isfile(path):
        return {"status": "ok", **fn(None)}                      # created by the first post
    try:
        with closing(sqlite3.connect(f"{os.path.abspath(path)}", timeout=3)) as db:
            db.execute("PRAGMA query_only=ON")
            there = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('qa_run','qa_lane','qa_step')")}
            return {"status": "ok", **fn(db if len(there) == 3 else None)}
    except (sqlite3.Error, ValueError, OSError):
        return {"status": "unavailable"}


_QA_ONLY, _TEAMS = f"WHERE run_id NOT LIKE '{TEAM}%'", f"WHERE run_id LIKE '{TEAM}%'"
OPEN_S = 3600        # a run that has not ended and was heard within the hour is always listed


def _runs(db, where, args=()) -> list:
    runs = [{**json.loads(p), "run_id": i, "received": at, "lanes": []} for i, at, p in db.execute(
        f"""SELECT run_id, received, payload FROM qa_run {where} AND (run_id IN (SELECT run_id FROM qa_run {where} ORDER BY received DESC LIMIT {RUNS})
            OR NOT ended AND received >= ?) ORDER BY received DESC""", (*args, *args, time.time() - OPEN_S))]
    for r in runs:
        r["lanes"] = [json.loads(p) for (p,) in db.execute("SELECT payload FROM qa_lane WHERE run_id=? ORDER BY rev DESC LIMIT 200", (r["run_id"],))]
    return runs


def _steps(db, limit, where="", args=()) -> dict:
    rows = db.execute(f"SELECT run_id, payload FROM qa_step {where} ORDER BY at DESC, n DESC LIMIT {limit + 1}", args).fetchall()
    return {"steps": [{"run_id": i, **json.loads(p)} for i, p in rows[:limit]], "truncated": len(rows) > limit}


def recent(path) -> dict:
    """QA's latest runs, each with its lanes."""
    return _read(path, lambda db: {"runs": _runs(db, _QA_ONLY) if db else []})


def recent_steps(path) -> dict:
    """The latest steps of all of QA's runs, newest first."""
    return _read(path, lambda db: _steps(db, LATEST_STEPS, _QA_ONLY) if db else {"steps": [], "truncated": False})


def recent_teams(path) -> dict:
    """The latest jobs of big agent teams, with what each did last."""
    return _read(path, lambda db: {"runs": _runs(db, _TEAMS), **_steps(db, LATEST_STEPS, _TEAMS)} if db else {"runs": [], "steps": [], "truncated": False})


def one_run(path, run_id: str) -> dict:
    """One run with its own steps, however many other runs came after it."""
    def read(db):
        found = _runs(db, "WHERE run_id=?", (run_id,)) if db else []
        return {"run": found[0], **_steps(db, RUN_STEPS, "WHERE run_id=?", (run_id,))} if found else {"run": None, "steps": [], "truncated": False}
    return _read(path, read)
