"""Backups of everything a hosted Quadrahelm keeps on its disk, each proved by a practice restore.

A backup is one ``.tar.gz``: a manifest, then a copy of every database and settings file in
the ledger's folder. Databases are copied with SQLite's own backup, so one that is being
written to still gives a whole copy. Each database is whole, but they are copied one after
another, not at one shared instant.

A backup counts only after it has been **practised**: unpacked into an empty folder, every
file compared with the manifest, and every database checked and its rows counted again.

Backups are kept in ``backups`` beside the ledger. That guards against a bad change or a
damaged file, not against losing the disk. With the ``LEDGERSLAB_BACKUP_S3_*`` settings each
one is also encrypted here and sent to storage elsewhere, then fetched back and practised
from there. Nothing here deletes a copy held elsewhere. See docs/backups.md.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import struct
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("ledgerslab.backup")

FOLDER = "backups"
NAME = re.compile(r"quadrahelm-(\d{8}T\d{6}Z)\.tar\.gz")
REQUEST = "restore-at-next-start.json"
SIDECARS = ("-wal", "-shm", "-journal")
SQLITE = b"SQLite format 3\0"
EVERY = 24 * 3600
RETRY = 3600
LATE = 36 * 3600                 # a daily backup, and half a day to put a failure right
KEEP_DAYS, KEEP_WEEKS = 7, 4
# A backup still holds what a person has deleted since, so none is kept for good. Checked once a
# day, so one is gone by its 28th day, and by its 35th from the host's own 7-day disk snapshots.
# The page that lets people delete conversations quotes the 35: see docs/backups.md.
KEEP_FOR = 27 * 24 * 3600
CHUNK = 1024 * 1024
MAX_MANIFEST = 4 * CHUNK


class BackupError(Exception):
    """A backup or restore that did not work. The message is for a person and holds no secret."""


# ------------------------------------------------------------- what is kept ---

def folder_of(state_path) -> Path:
    return Path(state_path).resolve().parent


def _contents(home: Path) -> tuple[list[Path], list[str]]:
    """The files to keep, and the names of those left out. A folder that can't be read stops
    the backup: a part that is missing must never look like a whole."""
    keep, left = [], []

    def refuse(exc):
        if Path(exc.filename).name != "lost+found":       # the disk's own folder, root's only
            raise BackupError(f"the folder {Path(exc.filename).name} can't be read")

    for root, dirs, files in os.walk(home, onerror=refuse):
        at = Path(root)
        dirs[:] = sorted(d for d in dirs if not (at == home and d == FOLDER) and not (at / d).is_symlink())
        for name in sorted(files):
            path, rel = at / name, (at / name).relative_to(home).as_posix()
            if path.is_symlink() or not path.is_file():
                left.append(rel)
            elif name.endswith(SIDECARS) and (at / name.rsplit("-", 1)[0]).exists():
                continue                                  # part of its database, which is copied whole
            elif name.endswith(".json") or _is_database(path):
                keep.append(path)
            else:
                left.append(rel)
    return keep, left


def _is_database(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == SQLITE
    except OSError as exc:
        raise BackupError(f"{path.name} can't be read ({type(exc).__name__})") from None


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _rows(path: Path) -> dict[str, int]:
    """How many rows each table holds, after SQLite has checked the whole file."""
    with closing(sqlite3.connect(path, timeout=30)) as db:
        verdict = db.execute("PRAGMA integrity_check").fetchone()[0]
        if verdict != "ok":
            raise BackupError(f"{path.name} is damaged: {str(verdict)[:120]}")
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {n: db.execute('SELECT COUNT(*) FROM "%s"' % n.replace('"', '""')).fetchone()[0] for n in names}


# ------------------------------------------------------------------ making ---

def make(state_path, now: float | None = None) -> Path:
    """One new backup of the ledger's folder. It is not practised yet."""
    home, now = folder_of(state_path), time.time() if now is None else now
    store = home / FOLDER
    store.mkdir(mode=0o700, exist_ok=True)
    keep, left = _contents(home)
    if not keep:
        raise BackupError("there is nothing to back up in the ledger's folder")
    size = sum(p.stat().st_size for p in keep)
    # Room for the copies, the archive and the practice restore, and some to spare for the app.
    if shutil.disk_usage(store).free < 4 * size + 64 * CHUNK:
        raise BackupError("the disk doesn't have enough free space for a backup")
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final = store / f"quadrahelm-{stamp}.tar.gz"
    work, part = store / f"{stamp}.work", store / f"{final.name}.part"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(mode=0o700)
    try:
        files = []
        for i, path in enumerate(keep):
            copy, database = work / str(i), _is_database(path)
            try:
                if database:
                    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)) as src, \
                            closing(sqlite3.connect(copy)) as dst:
                        src.backup(dst)
                else:
                    shutil.copyfile(path, copy)
                rows = _rows(copy) if database else None
            except (OSError, sqlite3.Error) as exc:
                raise BackupError(f"{path.name} can't be copied ({type(exc).__name__})") from None
            files.append({"name": path.relative_to(home).as_posix(), "size": copy.stat().st_size,
                          "sha256": _sha256(copy), "rows": rows})
        manifest = json.dumps({"version": 1, "made_at": now, "files": files, "left_out": left}).encode()
        with open(part, "wb", opener=lambda p, flags: os.open(p, flags, 0o600)) as raw:
            with tarfile.open(fileobj=raw, mode="w:gz") as tar:
                head = tarfile.TarInfo("manifest.json")
                head.size = len(manifest)
                tar.addfile(head, io.BytesIO(manifest))
                for i, entry in enumerate(files):
                    member = tarfile.TarInfo("files/" + entry["name"])
                    member.size, member.mode = entry["size"], 0o600
                    with open(work / str(i), "rb") as f:
                        tar.addfile(member, f)
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(part, final)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        part.unlink(missing_ok=True)
    return final


# --------------------------------------------------------------- restoring ---

def _safe(name) -> bool:
    return (isinstance(name, str) and bool(name) and "\\" not in name and "\0" not in name
            and not name.startswith("/") and all(p not in ("", ".", "..") for p in name.split("/"))
            and name.split("/")[0] != FOLDER)


def unpack(archive, into) -> dict:
    """Restore a backup into a new or empty folder and check all of it. Nothing already there
    is ever replaced. Returns the manifest."""
    into = Path(into)
    into.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(into.iterdir()):
        raise BackupError("the folder to restore into is not empty")
    try:
        with tarfile.open(archive, "r:gz") as tar:
            head = tar.next()
            if head is None or head.name != "manifest.json" or not head.isreg() or head.size > MAX_MANIFEST:
                raise BackupError("this is not a Quadrahelm backup")
            manifest = json.loads(tar.extractfile(head).read())
            if manifest.get("version") != 1:
                raise BackupError("this backup was made by a version this one can't read")
            wanted = {"files/" + f["name"]: f for f in manifest["files"] if _safe(f["name"])}
            if not wanted or len(wanted) != len(manifest["files"]):
                raise BackupError("the backup's list of files is not valid")
            while (member := tar.next()) is not None:
                entry = wanted.pop(member.name, None)
                if entry is None or not member.isreg() or member.size != entry["size"]:
                    raise BackupError("the backup doesn't match its own list of files")
                target = into / entry["name"]
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tar.extractfile(member) as src, open(
                        target, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
            if wanted:
                raise BackupError(f"the backup is missing {len(wanted)} of its files")
        for entry in manifest["files"]:
            path = into / entry["name"]
            if _sha256(path) != entry["sha256"]:
                raise BackupError(f"{entry['name']} changed after it was backed up")
            if entry["rows"] is not None and _rows(path) != entry["rows"]:
                raise BackupError(f"{entry['name']} doesn't hold the rows it was backed up with")
    except BackupError:
        raise
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, tarfile.TarError, sqlite3.Error) as exc:
        raise BackupError(f"the backup can't be read ({type(exc).__name__})") from None
    return manifest


def practise(archive, folder) -> dict:
    """A practice restore: a real one, into a folder that is then thrown away."""
    trial = Path(folder) / f"{Path(archive).name}.practice"
    shutil.rmtree(trial, ignore_errors=True)
    try:
        manifest = unpack(archive, trial)
    finally:
        shutil.rmtree(trial, ignore_errors=True)
    databases = [f for f in manifest["files"] if f["rows"] is not None]
    return {"files": len(manifest["files"]), "databases": len(databases),
            "rows": sum(sum(f["rows"].values()) for f in databases), "left_out": manifest["left_out"]}


def request_restore(state_path, name: str) -> Path:
    """Ask for a backup to be put in place when Quadrahelm next starts, before it opens anything."""
    store = folder_of(state_path) / FOLDER
    if not NAME.fullmatch(name) or not (store / name).is_file():
        raise BackupError("there is no backup of that name here")
    practise(store / name, store)
    path = store / REQUEST
    path.write_text(json.dumps({"backup": name, "asked_at": time.time()}))
    return path


def restore_if_asked(state_path, controls=None, adopt=False) -> str | None:
    """Carry out a requested restore. Runs before any database is open.

    ``controls`` is the control store's path. Old controls are never put back over newer ones:
    that could undo a kill switch, here and for every runner that follows the published record.
    The ones from the backup are kept beside the rest to look at. They are used only if this disk
    has none, and not even then with ``adopt``: the signed record on GitHub is newer.

    The backup is unpacked and checked first, so one that fails changes nothing. What it
    replaces is moved to ``before-restore-<time>``, and kept as long as a backup is. A restart part-way
    through does it again and ends the same."""
    home = folder_of(state_path)
    store = home / FOLDER
    asked = store / REQUEST
    if not asked.is_file():
        return None
    try:
        want = json.loads(asked.read_text())
        name, when = want["backup"], int(want["asked_at"])
        if not NAME.fullmatch(name):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        os.replace(asked, store / "restore-refused.json")
        raise BackupError("the request to restore can't be read, so nothing was changed") from None
    fresh, aside = store / f"restore-{when}.work", store / f"before-restore-{when}"
    shutil.rmtree(fresh, ignore_errors=True)
    try:
        manifest = unpack(store / name, fresh)
        keep, _ = _contents(home)
    except BackupError:
        shutil.rmtree(fresh, ignore_errors=True)
        os.replace(asked, store / "restore-refused.json")
        raise
    restored = [f["name"] for f in manifest["files"]]
    names = {p.relative_to(home).as_posix() for p in keep} | set(restored)
    for item in sorted(n for n in names if controls and home / n == Path(controls).resolve()):
        if (home / item).exists() or adopt:
            names.discard(item)
            if item in restored:
                restored.remove(item)
                os.replace(fresh / item, store / f"controls-in-backup-{when}.db")
    # A database's unfinished writes go with it: left behind, they would be replayed into the restored one.
    for item in sorted(n + tail for n in names for tail in ("", *SIDECARS)):
        if (home / item).exists() and not (aside / item).exists():
            (aside / item).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.replace(home / item, aside / item)
    for item in restored:
        target = home / item
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.replace(fresh / item, target)
    os.replace(asked, store / "restore-done.json")
    shutil.rmtree(fresh, ignore_errors=True)
    return name


# -------------------------------------------------------------- encryption ---
# The file is sealed in 1 MiB pieces, so it never has to fit in memory. Each file has its own
# key, and each piece is bound to its place and to whether it is the last: a piece changed,
# moved or missing is refused.

MAGIC = b"QHBACKUP1\n"


def _cipher(key: bytes, salt: bytes):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return AESGCM(HKDF(hashes.SHA256(), 32, salt, b"quadrahelm backup v1").derive(key))


def seal(source, target, key: bytes) -> None:
    salt = os.urandom(32)
    cipher = _cipher(key, salt)
    with open(source, "rb") as src, open(target, "wb") as dst:
        dst.write(MAGIC + salt)
        piece, n = src.read(CHUNK), 0
        while True:
            following = src.read(CHUNK)
            dst.write(cipher.encrypt(struct.pack(">IQ", 0, n), piece, b"more" if following else b"last"))
            if not following:
                return
            piece, n = following, n + 1


def unseal(source, target, key: bytes) -> None:
    from cryptography.exceptions import InvalidTag
    try:
        with open(source, "rb") as src, open(target, "wb") as dst:
            head = src.read(len(MAGIC) + 32)
            if len(head) != len(MAGIC) + 32 or not head.startswith(MAGIC):
                raise BackupError("this is not an encrypted Quadrahelm backup")
            cipher = _cipher(key, head[len(MAGIC):])
            piece, n = src.read(CHUNK + 16), 0
            while True:
                following = src.read(CHUNK + 16)
                dst.write(cipher.decrypt(struct.pack(">IQ", 0, n), piece, b"more" if following else b"last"))
                if not following:
                    return
                piece, n = following, n + 1
    except InvalidTag:
        Path(target).unlink(missing_ok=True)
        raise BackupError("the copy can't be opened: the backup key is different, or the copy was changed") from None


# ------------------------------------------------------- storage elsewhere ---

SETTINGS = ("LEDGERSLAB_BACKUP_S3_ENDPOINT", "LEDGERSLAB_BACKUP_S3_BUCKET", "LEDGERSLAB_BACKUP_S3_KEY_ID",
            "LEDGERSLAB_BACKUP_S3_SECRET", "LEDGERSLAB_BACKUP_KEY")
EMPTY = hashlib.sha256(b"").hexdigest()


def sign_v4(method, host, path, query, headers, payload_hash, key_id, secret, region, now) -> str:
    """The Authorization header of AWS Signature Version 4, which every S3-compatible store
    accepts. ``path`` and ``query`` are already encoded."""
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    signed = {k.lower(): str(v).strip() for k, v in headers.items()} | {
        "host": host, "x-amz-date": stamp, "x-amz-content-sha256": payload_hash}
    names = ";".join(sorted(signed))
    request = "\n".join([method, path, query, *(f"{k}:{signed[k]}" for k in sorted(signed)), "", names, payload_hash])
    scope = f"{stamp[:8]}/{region}/s3/aws4_request"
    text = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(request.encode()).hexdigest()])
    key = ("AWS4" + secret).encode()
    for part in (stamp[:8], region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={names}, Signature={signature}"


class Elsewhere:
    """Encrypted copies in any S3-compatible bucket. It writes, lists and reads; it never
    deletes, so its key needs no such permission and the bucket's own rules expire old copies."""

    def __init__(self, endpoint, bucket, key_id, secret, key: bytes, region="auto", opener=None, clock=time.time):
        url = urllib.parse.urlsplit(endpoint)
        local = url.scheme == "http" and url.hostname == "127.0.0.1"
        if not (url.scheme == "https" or local) or not url.netloc or url.path.strip("/") or url.query or "@" in url.netloc:
            raise BackupError("LEDGERSLAB_BACKUP_S3_ENDPOINT must be an https:// address with no path")
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
            raise BackupError("LEDGERSLAB_BACKUP_S3_BUCKET is not a bucket name")
        if len(key) < 32:
            raise BackupError("LEDGERSLAB_BACKUP_KEY must be at least 32 characters")
        self.base, self.host, self.bucket = f"{url.scheme}://{url.netloc}", url.netloc, bucket
        self._id, self._secret, self._key, self.region, self.clock = key_id, secret, key, region, clock
        from .providers import _NoRedirect
        self._opener = opener or urllib.request.build_opener(_NoRedirect)

    def __repr__(self):
        return "Elsewhere(<redacted>)"

    @classmethod
    def from_env(cls, env=os.environ) -> "Elsewhere | None":
        """None when nothing is set. Half a set-up is an error, so a typing mistake is reported."""
        values = {n: (env.get(n) or "").strip() for n in SETTINGS}
        if not any(values.values()):
            return None
        missing = [n for n, v in values.items() if not v]
        if missing:
            raise BackupError("storage elsewhere is half set up; missing " + ", ".join(missing))
        return cls(*(values[n] for n in SETTINGS[:4]), values[SETTINGS[4]].encode(),
                   region=(env.get("LEDGERSLAB_BACKUP_S3_REGION") or "auto").strip())

    def _call(self, method, name="", query="", body=None, size=0, digest=EMPTY):
        path = f"/{self.bucket}" + (f"/{urllib.parse.quote(name)}" if name else "")
        now = self.clock()
        headers = {"x-amz-date": datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                   "x-amz-content-sha256": digest,
                   "Authorization": sign_v4(method, self.host, path, query, {}, digest, self._id, self._secret,
                                            self.region, now)}
        if body is not None:
            headers |= {"Content-Length": str(size), "Content-Type": "application/octet-stream"}
        request = urllib.request.Request(self.base + path + (f"?{query}" if query else ""), data=body,
                                         headers=headers, method=method)
        try:
            return self._opener.open(request, timeout=300)
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise BackupError(f"the storage elsewhere answered HTTP {code}") from None
        except (OSError, ValueError) as exc:
            raise BackupError(f"the storage elsewhere can't be reached ({type(exc).__name__})") from None

    def send(self, archive: Path) -> str:
        sealed = archive.with_name(archive.name + ".enc")
        try:
            seal(archive, sealed, self._key)
            with open(sealed, "rb") as body:
                self._call("PUT", sealed.name, body=body, size=sealed.stat().st_size, digest=_sha256(sealed)).close()
        finally:
            sealed.unlink(missing_ok=True)
        return sealed.name

    def fetch(self, name: str, target: Path) -> None:
        """Bring a copy back and decrypt it. ``target`` is never a file that exists already."""
        if target.exists():
            raise BackupError(f"{target.name} is already here")
        sealed, part = (target.with_name(target.name + tail) for tail in (".enc", ".part"))
        try:
            with self._call("GET", name) as reply, open(sealed, "wb") as f:
                shutil.copyfileobj(reply, f, CHUNK)
            unseal(sealed, part, self._key)
            os.replace(part, target)
        except OSError as exc:
            raise BackupError(f"the copy elsewhere can't be fetched ({type(exc).__name__})") from None
        finally:
            sealed.unlink(missing_ok=True)
            part.unlink(missing_ok=True)

    def names(self) -> list[str]:
        """Every copy held there, newest first."""
        found, token = [], ""
        for _ in range(100):
            query = {"list-type": "2", "prefix": "quadrahelm-"} | ({"continuation-token": token} if token else {})
            with self._call("GET", query="&".join(f"{k}={urllib.parse.quote(query[k], safe='-_.~')}"
                                                  for k in sorted(query))) as reply:
                try:
                    tree = ET.fromstring(reply.read(8 * CHUNK))
                except (ET.ParseError, OSError):
                    raise BackupError("the storage elsewhere sent a list that can't be read") from None
            found += [e.text or "" for e in tree.iter() if e.tag.rpartition("}")[2] == "Key"]
            token = next((e.text for e in tree.iter() if e.tag.rpartition("}")[2] == "NextContinuationToken"), None)
            if not token:
                break
        return sorted((n for n in found if n.endswith(".enc") and NAME.fullmatch(n[:-4])), reverse=True)


# ------------------------------------------------------------ the schedule ---

def held(store: Path) -> list[Path]:
    """The backups on this disk, newest first."""
    return sorted((p for p in store.glob("quadrahelm-*.tar.gz") if NAME.fullmatch(p.name)), reverse=True)


def prune(store: Path, now: float) -> None:
    """Keep the newest backup of each of the last 7 days and 4 weeks that have one, and nothing
    older than ``KEEP_FOR``, except that the newest backup of all always stays: when backups
    have stopped working, it is the only one. What a restore set aside ages in the same way."""
    for path in [*store.glob("before-restore-*"), *store.glob("controls-in-backup-*.db")]:
        made = re.search(r"-(\d+)(?:\.db)?$", path.name)
        if made and now - int(made[1]) > KEEP_FOR:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    days, weeks, keep = set(), set(), set()
    for path in held(store):
        at = datetime.strptime(NAME.fullmatch(path.name)[1], "%Y%m%dT%H%M%SZ")
        day, week = at.date(), at.isocalendar()[:2]
        if keep and now - at.replace(tzinfo=timezone.utc).timestamp() > KEEP_FOR:
            continue
        if day not in days and len(days) < KEEP_DAYS:
            days.add(day)
            keep.add(path)
        if week not in weeks and len(weeks) < KEEP_WEEKS:
            weeks.add(week)
            keep.add(path)
    for path in held(store):
        if path not in keep:
            path.unlink(missing_ok=True)


class Backups:
    """One backup a day while Quadrahelm runs, and what became of the last one. The record is
    kept on the disk, so a release neither repeats a backup nor forgets a failure."""

    def __init__(self, state_path, env=os.environ, clock=time.time, outside=()):
        self.state_path, self.env, self.clock = state_path, env, clock
        self.store = folder_of(state_path) / FOLDER
        self.outside = list(outside)          # settings whose files are not in the ledger's folder
        self._lock = threading.Lock()

    def status(self) -> dict:
        try:
            found = json.loads((self.store / "status.json").read_text())
            return found if isinstance(found, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, status: dict) -> None:
        self.store.mkdir(mode=0o700, exist_ok=True)
        part = self.store / "status.json.part"
        part.write_text(json.dumps(status))
        os.replace(part, self.store / "status.json")

    def run(self) -> dict:
        """Back up, practise, send elsewhere and practise that copy. A failure is recorded, not raised."""
        with self._lock:
            now, status = self.clock(), self.status()
            status |= {"tried_at": now, "error": None}
            try:
                archive = make(self.state_path, now)
                try:
                    proof = practise(archive, self.store)
                except BackupError:
                    archive.unlink(missing_ok=True)      # one that can't be restored is not a backup
                    raise
                status |= {"at": now, "name": archive.name, "size": archive.stat().st_size, **proof}
            except Exception as exc:
                status["error"] = str(exc) if isinstance(exc, BackupError) else type(exc).__name__
                log.warning("backup failed: %s", status["error"])
            else:
                status["elsewhere"] = self._elsewhere(archive, now, status.get("elsewhere"))
            self._save(status)
            prune(self.store, now)                       # after a failure too: old ones still go in time
            return status

    def _elsewhere(self, archive, now, before) -> dict:
        last = (before or {}).get("at")
        back = self.store / f"{archive.name}.returned"
        try:
            there = Elsewhere.from_env(self.env)
            if there is None:
                return {"state": "off", "at": last, "error": None}
            name = there.send(archive)
            back.unlink(missing_ok=True)
            there.fetch(name, back)
            practise(back, self.store)
            return {"state": "ok", "at": now, "error": None}
        except Exception as exc:
            error = str(exc) if isinstance(exc, BackupError) else type(exc).__name__
            log.warning("backup not kept elsewhere: %s", error)
            return {"state": "failed", "at": last, "error": error}
        finally:
            back.unlink(missing_ok=True)

    def _wait(self) -> float:
        """Seconds until the next backup is due."""
        s, now = self.status(), self.clock()
        failed = s.get("error") or (s.get("elsewhere") or {}).get("state") == "failed"
        last = s.get("tried_at")
        return 0 if not isinstance(last, (int, float)) or last > now else last + (RETRY if failed else EVERY) - now

    def keep_going(self, stop: threading.Event, settle: float = 300) -> None:
        stop.wait(settle)                     # let the app finish starting first
        while not stop.is_set():
            try:
                due = self._wait()
                if due <= 0:
                    self.run()
                    due = max(self._wait(), 60)
            except Exception as exc:          # a full disk, say: tried again, never the end of backups
                log.warning("backup not recorded: %s", type(exc).__name__)
                due = RETRY
            stop.wait(min(due, RETRY))

    def start(self) -> threading.Event:
        for left in [*self.store.glob("*.part"), *self.store.glob("*.enc"), *self.store.glob("*.returned")]:
            left.unlink(missing_ok=True)      # from a backup that a restart cut short
        for left in [*self.store.glob("*.work"), *self.store.glob("*.practice")]:
            shutil.rmtree(left, ignore_errors=True)
        stop = threading.Event()
        threading.Thread(target=self.keep_going, args=(stop,), name="backups", daemon=True).start()
        return stop

    def view(self) -> dict:
        """For the administrator: the record, plus one level and one sentence."""
        s, now = self.status(), self.clock()
        at, there = s.get("at"), s.get("elsewhere") or {}
        if at is None:
            level, text = ("critical", f"No backup yet. The last try failed: {s['error']}.") if s.get("error") else (
                "warning", "No backup yet. The first is made a few minutes after a release.")
        elif now - at > LATE:
            level, text = "critical", f"The last good backup is {int((now - at) // 3600)} hours old" + (
                f": {s['error']}." if s.get("error") else ".")
        elif s.get("error"):
            level, text = "warning", f"The last try failed: {s['error']}. It is tried again every hour."
        elif self.outside:
            level, text = "warning", "Not everything is backed up. These point outside the ledger's folder: " + (
                ", ".join(self.outside) + ".")
        elif there.get("state") == "failed":
            level, text = "warning", f"Backed up on this disk only. The copy elsewhere failed: {there.get('error')}."
        elif there.get("state") == "ok":
            level, text = "good", "Backed up here and elsewhere, and both copies passed a practice restore."
        else:
            level, text = "warning", ("Backed up and passed a practice restore, but only on this disk. Losing the "
                                      "disk would lose the backups too.")
        return {**s, "level": level, "text": text, "held": len(held(self.store))}

    def public(self) -> dict:
        """For the watchdog, without sign-in: times and states only, never a name or a reason."""
        s = self.status()
        there = s.get("elsewhere") or {}
        return {"at": s.get("at"), "elsewhere": there.get("state") or "off", "elsewhere_at": there.get("at")}
