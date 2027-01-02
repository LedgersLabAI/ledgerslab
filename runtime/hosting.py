"""Hosting support for the Control Tower: login sessions, signed telemetry
ingest from GitHub Actions runs, and ledger export.

Hosted mode (``tower --hosted``) serves every page only to a signed-in
administrator. GitHub Actions runs keep their runtime ledger in a temporary
directory; at the end of each run ``ledger-push`` sends its rows to the
dashboard, signed with a shared secret, so the dashboard shows real agent
activity and spend. Imports are idempotent: a row already received is never
counted twice (cumulative ledgers restored from cache are safe to resend).
No prompts, model output or credentials are stored in the ledger.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

from .store import Store

log = logging.getLogger("ledgerslab.hosting")


def tenant_root(state_path, env=os.environ) -> str:
    """Where a hosted Tower keeps GitHub connections and missions: the setting, else
    beside the ledger, so they last as long as the ledger does."""
    return env.get("LEDGERSLAB_TENANT_ROOT") or str(Path(state_path).resolve().parent / "tenants")


def _disk(path):
    """The disk a path is on, or would be: a folder not made yet is on its parent's.
    None when it can't be looked at."""
    try:
        path = Path(path).resolve()
        while not path.exists():
            path = path.parent
        return path.stat().st_dev
    except OSError:
        return None


def not_on_ledger_disk(state_path, places: dict) -> list[str]:
    """The settings in ``places`` (name: path) whose files are on a different disk from
    the ledger. On a host with one permanent disk, a release deletes those files."""
    home = _disk(Path(state_path).resolve().parent)
    return [name for name, path in places.items() if path and None not in (home, _disk(path)) and _disk(path) != home]


def in_temporary_folder(state_path) -> bool:
    """Whether the ledger, and everything kept beside it, is in a temporary folder."""
    home = Path(state_path).resolve().parent
    return any(place == home or place in home.parents for place in (
        Path(name).resolve() for name in (tempfile.gettempdir(), "/tmp", "/var/tmp", "/dev/shm")))


def _holds_connections(folder):
    """Whether a folder's tenants.db lists any GitHub connection. None when it can't be read."""
    path = Path(folder) / "tenants.db"
    try:
        if not path.is_file():
            return False
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            return db.execute("SELECT 1 FROM tenants LIMIT 1").fetchone() is not None
    except (OSError, sqlite3.Error):
        return None


def left_behind(state_path, env=os.environ, old=".ledgerslab") -> str | None:
    """The folder that kept connections and missions before they moved beside the ledger,
    while it holds some, or can't be read, and the new folder holds none. Nothing is moved
    by itself, and a check that fails never stops the host."""
    if env.get("LEDGERSLAB_TENANT_ROOT") or _holds_connections(tenant_root(state_path, env)):
        return None
    return None if _holds_connections(old) is False else str(Path(old).absolute())


SESSION_COOKIE = "ll_session"
SESSION_TTL = 12 * 3600
MAX_INGEST_BYTES = 8 * 1024 * 1024
# Tables exported from a run's ledger, with the column that identifies a row
# within that ledger (remapped on import) where other rows refer to it.
EXPORT_TABLES = ("tasks", "touches", "ci", "audit", "spend", "worker_runs", "invocations",
                 "spend_attribution")


SESSION_SECRET_ENV = "LEDGERSLAB_SESSION_SECRET"


def session_secret_from_env(env) -> bytes | None:
    """The administrator-session signing key, derived from
    LEDGERSLAB_SESSION_SECRET when it is set, so sign-ins survive a deploy or
    restart. None when unset: then each process makes its own key and every
    restart signs everyone out, as before. A set but short value is refused
    rather than quietly weakening sessions. The admin password is part of the
    derivation, so changing either value signs everyone out: a password change
    must end sessions issued under the old password (QA on #226)."""
    raw = (env.get(SESSION_SECRET_ENV) or "").strip()
    if not raw:
        return None
    if len(raw) < 32:
        raise ValueError(f"{SESSION_SECRET_ENV} must be at least 32 characters")
    # A key of its own, so neither secret is ever used directly for anything
    # else, bound to the current admin password however it is supplied:
    # rotating LEDGERSLAB_ADMIN_TOKEN_SHA256 must end sessions too (QA on #235).
    salt = (admin_secret_digest(env) or "").strip().lower()
    return hmac.new(raw.encode(), f"ledgerslab admin session v1 {salt}".encode(), hashlib.sha256).digest()


class SessionAuth:
    """Short-lived signed session cookies issued after an administrator logs
    in. With LEDGERSLAB_SESSION_SECRET set, the signing key survives restarts
    and deploys; without it, the key lives only in this process and a restart
    signs everyone out. Signing out ends the session itself, not only the
    browser's cookie. With ``path``, that is kept on disk (as a hash, until the
    session would have expired), so it also survives a restart."""

    def __init__(self, clock=time.time, secret: bytes | None = None, path: str | None = None):
        self.clock = clock
        self._secret = secret or secrets.token_bytes(32)
        self._path, self._lock = path, threading.Lock()
        self._ended: dict[str, int] = {}   # hash of a session that was signed out -> when it would have expired
        if path:
            try:
                with closing(sqlite3.connect(path, timeout=10)) as db, db:
                    db.execute("CREATE TABLE IF NOT EXISTS ended_sessions (hash TEXT PRIMARY KEY, expires INTEGER NOT NULL)")
                    self._ended = dict(db.execute("SELECT hash, expires FROM ended_sessions"))
            except sqlite3.Error as exc:
                # Without the list, an ended session could work again: a new key ends them all instead.
                log.warning("the list of signed-out sessions can't be read (%s), so everyone is signed out", type(exc).__name__)
                self._secret, self._path = secrets.token_bytes(32), None

    def _mac(self, payload: str) -> str:
        return hmac.new(self._secret, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self) -> str:
        # The random part makes two sign-ins in the same second two sessions.
        payload = f"{int(self.clock()) + SESSION_TTL}.{secrets.token_hex(12)}"
        return f"{payload}.{self._mac(payload)}"

    def _read(self, cookie_header: str | None) -> tuple[str, int] | None:
        """The live session a cookie names, as (hash, expiry)."""
        value = None
        for part in (cookie_header or "").split(";"):
            name, _, val = part.strip().partition("=")
            if name == SESSION_COOKIE:
                value = val
        # A session from before the random part is "expiry.mac"; it still works until it expires.
        if not value or not value.isascii() or value.count(".") not in (1, 2):   # a crafted cookie must fail, not raise
            return None
        payload, mac = value.rsplit(".", 1)
        expiry = payload.split(".", 1)[0]
        if not hmac.compare_digest(mac, self._mac(payload)) or not expiry.isdigit() or int(expiry) <= self.clock():
            return None
        return hashlib.sha256(payload.encode()).hexdigest(), int(expiry)

    def valid(self, cookie_header: str | None) -> bool:
        found = self._read(cookie_header)
        if found is None:
            return False
        with self._lock:
            return found[0] not in self._ended

    def end(self, cookie_header: str | None) -> None:
        """Sign this session out everywhere. Only a real, live session is ever recorded."""
        found = self._read(cookie_header)
        if found is None:
            return
        now = int(self.clock())
        with self._lock:
            self._ended = {k: v for k, v in self._ended.items() if v > now}
            self._ended[found[0]] = found[1]
            if self._path:
                try:
                    with closing(sqlite3.connect(self._path, timeout=10)) as db, db:
                        db.execute("DELETE FROM ended_sessions WHERE expires <= ?", (now,))
                        db.execute("INSERT OR REPLACE INTO ended_sessions VALUES (?,?)", found)
                except sqlite3.Error as exc:   # it is ended here all the same, until a restart
                    log.warning("a sign-out was not kept on disk: %s", type(exc).__name__)


def sign_body(secret: bytes, body: bytes) -> str:
    return "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()


def verify_body(secret: bytes, body: bytes, header: str | None) -> bool:
    return bool(secret) and len(secret) >= 32 and bool(header) and header.isascii() and hmac.compare_digest(
        sign_body(secret, body), header)


ADMIT_SECONDS = 600


def _admit_mac(secret: bytes, ts: str, length: int, signature: str) -> str:
    return hmac.new(secret, f"admit\n{ts}\n{length}\n{signature}".encode(), hashlib.sha256).hexdigest()


def signed_headers(secret: bytes, body: bytes, clock=time.time) -> dict:
    """What a sender puts on an upload: the body's signature, and a second one over the
    time, the length and the first, so the host knows the sender before it reads the body."""
    signature, ts = sign_body(secret, body), str(int(clock()))
    return {"X-Ledgerslab-Signature": signature,
            "X-Ledgerslab-Admit": f"{ts}.{_admit_mac(secret, ts, len(body), signature)}"}


def admitted(secret: bytes, length: int, signature: str | None, header: str | None, clock=time.time) -> bool:
    """Whether the headers alone show that a holder of the secret sent this upload, just now."""
    ts, _, mac = (header or "").partition(".")
    if not secret or len(secret) < 32 or not signature or not (header or "").isascii() or not re.fullmatch(r"[0-9]{1,12}", ts):
        return False
    return abs(clock() - int(ts)) <= ADMIT_SECONDS and hmac.compare_digest(mac, _admit_mac(secret, ts, length, signature))


# ------------------------------------------------------------------ export ---

def export_ledger(path: str) -> dict:
    """All rows of the exported tables from a run's ledger (read-only)."""
    out: dict = {"version": 1, "tables": {}}
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in EXPORT_TABLES:
            if table in names:
                out["tables"][table] = [dict(r) for r in db.execute(f"SELECT * FROM {table}")]
    finally:
        db.close()
    return out


# ------------------------------------------------------------------ import ---

IMPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ingested_rows (
  tbl TEXT NOT NULL, hash TEXT NOT NULL, new_id INTEGER, PRIMARY KEY (tbl, hash)
);
CREATE TABLE IF NOT EXISTS ingest_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, source TEXT, rows_new INTEGER,
  rows_seen INTEGER
);
CREATE TABLE IF NOT EXISTS spend_attribution (
  spend_id INTEGER PRIMARY KEY, agent TEXT, function TEXT
);
"""
_IDENT = {"spend": "id", "worker_runs": "id", "audit": "seq"}


def _hash(table: str, row: dict, drop=("id", "seq")) -> str:
    body = {k: v for k, v in row.items() if k not in drop}
    return hashlib.sha256((table + json.dumps(body, sort_keys=True, default=str)).encode()
                          ).hexdigest()


class LedgerImporter:
    """Merge exported run ledgers into the dashboard's ledger, idempotently."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        store = Store(path)  # creates the runtime schema
        store.db.executescript(IMPORT_SCHEMA)
        store.db.close()

    def import_export(self, data: dict, source: str = "") -> dict:
        tables = (data or {}).get("tables")
        if not isinstance(tables, dict):
            raise ValueError("malformed ledger export")
        with self._lock:
            db = sqlite3.connect(self.path, isolation_level=None, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                db.execute("BEGIN IMMEDIATE")
                cols = {t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")]
                        for t in EXPORT_TABLES}
                new = seen = 0
                maps: dict[str, dict] = {"spend": {}, "worker_runs": {}}
                # Parents first so dependants can be remapped.
                for table in ("spend", "worker_runs", "audit", "touches", "ci", "tasks",
                              "invocations", "spend_attribution"):
                    for row in tables.get(table) or []:
                        if not isinstance(row, dict):
                            raise ValueError("malformed row")
                        row = {k: v for k, v in row.items() if k in cols[table]}
                        old_id = row.get(_IDENT.get(table, ""), None)
                        if table == "invocations":
                            row["spend_id"] = maps["spend"].get(row.get("spend_id"))
                            row["worker_run_id"] = maps["worker_runs"].get(row.get("worker_run_id"))
                            if row["spend_id"] is None:
                                continue
                        if table == "spend_attribution":
                            row["spend_id"] = maps["spend"].get(row.get("spend_id"))
                            if row["spend_id"] is None:
                                continue
                        seen += 1
                        key = _hash(table, row)
                        known = db.execute("SELECT new_id FROM ingested_rows WHERE tbl=? AND hash=?",
                                           (table, key)).fetchone()
                        if known is not None:
                            if table in maps and old_id is not None:
                                maps[table][old_id] = known[0]
                            continue
                        if table == "tasks":
                            current = db.execute("SELECT updated_at FROM tasks WHERE key=?",
                                                 (row.get("key"),)).fetchone()
                            if current is not None and current[0] > (row.get("updated_at") or 0):
                                db.execute("INSERT INTO ingested_rows VALUES (?,?,NULL)", (table, key))
                                continue
                            verb = "INSERT OR REPLACE"
                        elif table in ("touches", "ci", "invocations", "spend_attribution"):
                            verb = "INSERT OR IGNORE"
                        else:
                            verb = "INSERT"
                            row.pop(_IDENT[table], None)
                        names = list(row)
                        cur = db.execute(f"{verb} INTO {table} ({','.join(names)}) VALUES "
                                         f"({','.join('?' * len(names))})",
                                         [row[n] for n in names])
                        new_id = cur.lastrowid if table in _IDENT else None
                        if table in maps and old_id is not None:
                            maps[table][old_id] = new_id
                        db.execute("INSERT INTO ingested_rows VALUES (?,?,?)", (table, key, new_id))
                        new += 1
                db.execute("INSERT INTO ingest_log(ts,source,rows_new,rows_seen) VALUES (?,?,?,?)",
                           (time.time(), source[:200], new, seen))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
            finally:
                db.close()
        return {"rows_new": new, "rows_seen": seen}


# -------------------------------------------------------------------- push ---

def push_ledger(path: str, url: str, secret: bytes, source: str, transport) -> dict:
    """Send a run's ledger to the dashboard (signed). Raises on failure."""
    if not url.startswith("https://") and not url.startswith("http://127.0.0.1"):
        raise ValueError("ingest URL must be https")
    if len(secret) < 32:
        raise ValueError("ingest secret must be at least 32 bytes")
    body = json.dumps({**export_ledger(path), "source": source}).encode()
    if len(body) > MAX_INGEST_BYTES:
        raise ValueError("ledger export too large")
    status, raw = transport("POST", url, {"Content-Type": "application/json",
                                          **signed_headers(secret, body),
                                          "User-Agent": "ledgerslab-runtime"}, body, 60.0)
    if status >= 300:
        raise RuntimeError(f"dashboard ingest returned HTTP {status}")
    return json.loads(raw or b"{}")


def admin_secret_digest(env=os.environ) -> str | None:
    """SHA-256 of the administrator token: LEDGERSLAB_ADMIN_TOKEN_SHA256, or
    computed from LEDGERSLAB_ADMIN_TOKEN (a password set in the host's secret
    environment)."""
    digest = env.get("LEDGERSLAB_ADMIN_TOKEN_SHA256", "").strip()
    if digest:
        return digest
    token = env.get("LEDGERSLAB_ADMIN_TOKEN", "")
    if len(token) >= 12:
        return hashlib.sha256(token.encode()).hexdigest()
    return None


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode()
