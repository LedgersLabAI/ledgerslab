"""Backups and restores, with synthetic data only."""
import io
import json
import re
import sqlite3
import tarfile
import threading
import urllib.parse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from runtime import __main__ as cli
from runtime import backup as bk
from runtime.store import Store

NOW = 1_798_000_000.0
DAY = 86400
KEY = "a synthetic backup key of 32+ characters"


@pytest.fixture
def state(tmp_path):
    """A ledger's folder with a ledger still open and being written, another tenant's database,
    a settings file, and something that is neither."""
    home = tmp_path / "data"
    (home / "tenants" / "tenants" / "7").mkdir(parents=True)
    store = Store(str(home / "ledger.db"))
    for i in range(5):
        store.upsert_task(f"repo#{i}")
    with closing(sqlite3.connect(home / "tenants" / "tenants.db")) as db, db:
        db.execute("CREATE TABLE tenants(id INTEGER)")
        db.execute("INSERT INTO tenants VALUES (7)")
    (home / "tenants" / "tenants" / "7" / "profile.json").write_text('{"a": 1}')
    (home / "notes.txt").write_text("not ours")
    yield str(home / "ledger.db")
    store.db.close()


def rows(path, table="tasks"):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def ask(state, when=NOW):
    archive = bk.make(state, when)
    bk.request_restore(state, archive.name)
    return archive


# ---------------------------------------------------------------- making ---

def test_a_backup_holds_every_database_and_says_what_it_left_out(state, tmp_path):
    archive = bk.make(state, NOW)
    manifest = bk.unpack(archive, tmp_path / "new")
    assert [f["name"] for f in manifest["files"]] == [
        "ledger.db", "tenants/tenants.db", "tenants/tenants/7/profile.json"]
    assert manifest["left_out"] == ["notes.txt"]
    assert rows(tmp_path / "new" / "ledger.db") == 5           # still in the -wal file when it was copied
    assert archive.stat().st_mode & 0o077 == 0
    assert [p.name for p in archive.parent.iterdir()] == [archive.name]


def test_a_restored_ledger_is_one_the_runtime_can_go_on_using(state, tmp_path):
    bk.unpack(bk.make(state, NOW), tmp_path / "new")
    again = Store(str(tmp_path / "new" / "ledger.db"))
    again.upsert_task("repo#new")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        again.db.execute("DELETE FROM audit")
    again.db.close()


def test_a_damaged_database_stops_the_backup(state):
    other = Path(state).with_name("other.db")
    with closing(sqlite3.connect(other)) as db, db:
        db.execute("CREATE TABLE t(x)")
        db.executemany("INSERT INTO t VALUES (?)", [("x" * 500,)] * 200)
    data = bytearray(other.read_bytes())
    data[4096:8192] = b"\xff" * 4096
    other.write_bytes(data)
    done = bk.Backups(state, {}, lambda: NOW).run()
    assert "other.db" in done["error"] and "at" not in done
    assert bk.held(Path(state).parent / "backups") == []


def test_a_folder_that_cannot_be_read_stops_the_backup_but_the_disks_own_does_not(state, monkeypatch):
    def walk(home, onerror):
        onerror(PermissionError(13, "no", str(home / folder)))
        return iter(())
    monkeypatch.setattr(bk.os, "walk", walk)
    folder = "lost+found"
    assert bk._contents(Path(state).parent) == ([], [])
    folder = "tenants"
    with pytest.raises(bk.BackupError, match="tenants"):
        bk._contents(Path(state).parent)


def test_a_nearly_full_disk_is_left_alone(state, monkeypatch):
    monkeypatch.setattr(bk.shutil, "disk_usage", lambda p: type("U", (), {"free": 10 * bk.CHUNK}))
    with pytest.raises(bk.BackupError, match="free space"):
        bk.make(state, NOW)


# ------------------------------------------------------- practice restore ---

def rebuilt(archive, change):
    """The same backup with its members changed, as a fault or a person might."""
    with tarfile.open(archive) as tar:
        members = [[m.name, tar.extractfile(m).read()] for m in tar]
    change(members)
    with tarfile.open(archive, "w:gz") as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def renamed(members, name):
    manifest = json.loads(members[0][1])
    manifest["files"][2]["name"] = name
    members[0][1], members[3][0] = json.dumps(manifest).encode(), "files/" + name


def miscounted(members):
    manifest = json.loads(members[0][1])
    manifest["files"][0]["rows"]["tasks"] = 6
    members[0][1] = json.dumps(manifest).encode()


@pytest.mark.parametrize("change, why", [
    (lambda m: m.pop(), "missing 1"),
    (lambda m: m[3].__setitem__(1, b'{"a": 2}'), "changed after"),
    (miscounted, "rows"),
    (lambda m: m.append(["files/extra.json", b"{}"]), "doesn't match"),
    (lambda m: m.pop(0), "not a Quadrahelm backup"),
    (lambda m: renamed(m, "../outside.json"), "not valid"),
    (lambda m: renamed(m, "/outside.json"), "not valid"),
    (lambda m: renamed(m, "backups/status.json"), "not valid"),
])
def test_a_backup_that_is_not_whole_fails_its_practice(state, tmp_path, change, why):
    archive = bk.make(state, NOW)
    assert bk.practise(archive, tmp_path)["databases"] == 2
    rebuilt(archive, change)
    with pytest.raises(bk.BackupError, match=why):
        bk.practise(archive, tmp_path)
    assert not (tmp_path / "outside.json").exists()
    assert not list(tmp_path.glob("*.practice"))


def test_a_cut_short_backup_fails_its_practice(state, tmp_path):
    archive = bk.make(state, NOW)
    archive.write_bytes(archive.read_bytes()[:-200])
    with pytest.raises(bk.BackupError):
        bk.practise(archive, tmp_path)


def test_nothing_is_restored_over_files_that_are_there(state):
    with pytest.raises(bk.BackupError, match="not empty"):
        bk.unpack(bk.make(state, NOW), Path(state).parent)


# --------------------------------------------------------------- restore ---

def test_a_restore_puts_everything_back_and_keeps_what_it_replaced(state):
    home = Path(state).parent
    ask(state)
    late = Store(state)
    late.upsert_task("repo#late")                              # both after the backup
    (home / "later.json").write_text("{}")
    assert (home / "ledger.db-wal").stat().st_size             # unfinished writes that must not be replayed
    bk.restore_if_asked(state)
    assert rows(state) == 5 and not (home / "later.json").exists()
    aside, = (home / "backups").glob("before-restore-*")
    assert rows(aside / "ledger.db") == 6 and (aside / "later.json").exists()
    assert (home / "notes.txt").exists()
    assert bk.restore_if_asked(state) is None                  # once only
    late.db.close()


@pytest.mark.parametrize("stop_at", range(1, 8))
def test_a_restore_cut_short_is_finished_at_the_next_start(state, monkeypatch, stop_at):
    home = Path(state).parent
    ask(state)
    late = Store(state)
    late.upsert_task("repo#late")
    real, calls = bk.os.replace, []

    def replace(a, b):
        calls.append(a)
        if len(calls) == stop_at:
            raise OSError("power cut")
        real(a, b)
    monkeypatch.setattr(bk.os, "replace", replace)
    with pytest.raises(OSError):
        bk.restore_if_asked(state)
    monkeypatch.setattr(bk.os, "replace", real)
    bk.restore_if_asked(state)
    assert rows(state) == 5 and rows(home / "tenants" / "tenants.db", "tenants") == 1
    aside, = (home / "backups").glob("before-restore-*")
    assert rows(aside / "ledger.db") == 6
    late.db.close()


def test_a_damaged_backup_changes_nothing_and_is_not_tried_again(state):
    archive = ask(state)
    archive.write_bytes(archive.read_bytes()[:-200])
    with pytest.raises(bk.BackupError):
        bk.restore_if_asked(state)
    assert rows(state) == 5 and not list(archive.parent.glob("before-restore-*"))
    assert bk.restore_if_asked(state) is None


@pytest.mark.parametrize("present, adopt, live", [(True, False, "now"), (True, True, "now"),
                                                  (False, True, None), (False, False, "then")])
def test_a_restore_never_puts_old_controls_over_newer_ones(state, present, adopt, live):
    """A kill switch switched on since the backup must stay on."""
    controls = Path(state).with_name("control.db")

    def write(value):
        with closing(sqlite3.connect(controls)) as db, db:
            db.executescript(f"DROP TABLE IF EXISTS c; CREATE TABLE c(v); INSERT INTO c VALUES ('{value}')")
    write("then")
    ask(state)
    write("now") if present else controls.unlink()
    bk.restore_if_asked(state, str(controls), adopt)
    if live is None:
        assert not controls.exists()
    else:
        with closing(sqlite3.connect(controls)) as db:
            assert db.execute("SELECT v FROM c").fetchone()[0] == live
    assert len(list(controls.parent.glob("backups/controls-in-backup-*.db"))) == (live != "then")


@pytest.mark.parametrize("name", ["../ledger.db", "quadrahelm-20270101T000000Z.tar.gz", ""])
def test_only_a_backup_held_here_can_be_asked_for(state, name):
    with pytest.raises(bk.BackupError, match="no backup of that name"):
        bk.request_restore(state, name)


# ------------------------------------------------------------ encryption ---

@pytest.mark.parametrize("size", [0, 1, bk.CHUNK, bk.CHUNK + 1, 2 * bk.CHUNK])
def test_sealed_files_open_only_whole_and_with_the_same_key(tmp_path, size):
    plain, sealed, back = (tmp_path / n for n in ("plain", "sealed", "back"))
    plain.write_bytes(b"q" * size)
    bk.seal(plain, sealed, KEY.encode())
    bk.unseal(sealed, back, KEY.encode())
    assert back.read_bytes() == plain.read_bytes() and b"qqqqqqqq" not in sealed.read_bytes()
    whole, head, step = sealed.read_bytes(), len(bk.MAGIC) + 32, bk.CHUNK + 16
    broken = [whole[:-1], whole[:-1] + bytes([whole[-1] ^ 1])]
    if size > bk.CHUNK:
        broken += [whole[:head + step], whole[:head] + whole[head + step:]]     # last piece gone; first piece gone
    for data in broken:
        sealed.write_bytes(data)
        with pytest.raises(bk.BackupError):
            bk.unseal(sealed, back, KEY.encode())
    sealed.write_bytes(whole)
    with pytest.raises(bk.BackupError, match="key is different"):
        bk.unseal(sealed, back, KEY.encode()[::-1])


# ----------------------------------------------------- storage elsewhere ---

def test_requests_are_signed_as_amazon_documents():
    """The worked example in Amazon's Signature Version 4 documentation (GET Object)."""
    got = bk.sign_v4("GET", "examplebucket.s3.amazonaws.com", "/test.txt", "", {"Range": "bytes=0-9"}, bk.EMPTY,
                     "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1", 1369353600)
    assert got.endswith("Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")


@pytest.fixture
def bucket():
    """A small S3-compatible store, one name to a page, that checks every signature."""
    held, seen, fault = {}, [], {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, status, body=b""):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def handle_any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            url, method = urllib.parse.urlsplit(self.path), self.command
            seen.append((method, self.path))
            digest = self.headers["x-amz-content-sha256"]
            when = bk.datetime.strptime(self.headers["x-amz-date"] + "+0000", "%Y%m%dT%H%M%SZ%z").timestamp()
            if (bk.hashlib.sha256(body).hexdigest() != digest or self.headers["Authorization"] != bk.sign_v4(
                    method, self.headers["Host"], url.path, url.query, {}, digest, "id", "secret", "auto", when)):
                return self.answer(403)
            if fault.get(method):
                return self.answer(fault[method], b"<Error>secret</Error>")
            name = url.path.removeprefix("/qh-backups").lstrip("/")
            if method == "PUT":
                held[name] = body
                return self.answer(200)
            if name:
                return self.answer(200, held[name]) if name in held else self.answer(404)
            after = urllib.parse.parse_qs(url.query).get("continuation-token", [""])[0]
            left = [n for n in sorted(held) if n > after]
            more = f"<NextContinuationToken>{left[0]}</NextContinuationToken>" if len(left) > 1 else ""
            keys = "".join(f"<Contents><Key>{n}</Key></Contents>" for n in left[:1])
            self.answer(200, f'<L xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{keys}{more}</L>'.encode())
        do_GET = do_PUT = do_DELETE = handle_any

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(zip(bk.SETTINGS, (f"http://127.0.0.1:{server.server_port}", "qh-backups", "id", "secret", KEY)))
    yield type("Bucket", (), {"held": held, "seen": seen, "fault": fault, "env": env})
    server.shutdown()
    server.server_close()


def test_a_copy_elsewhere_is_encrypted_fetched_back_and_practised(state, bucket):
    done = bk.Backups(state, bucket.env, lambda: NOW).run()
    assert done["elsewhere"] == {"state": "ok", "at": NOW, "error": None}
    (name, data), = bucket.held.items()
    assert name == done["name"] + ".enc" and data.startswith(bk.MAGIC) and b"SQLite" not in data
    assert [m for m, _ in bucket.seen] == ["PUT", "GET"]       # nothing elsewhere is ever deleted
    assert sorted(p.name for p in (Path(state).parent / "backups").iterdir()) == [done["name"], "status.json"]


def test_a_new_disk_is_filled_from_the_copy_elsewhere(state, bucket, tmp_path, monkeypatch, capsys):
    for day in range(3):
        bk.Backups(state, bucket.env, lambda: NOW + day * DAY).run()
    for name, value in bucket.env.items():
        monkeypatch.setenv(name, value)
    new = str(tmp_path / "new-disk" / "ledger.db")
    Path(new).parent.mkdir()
    assert cli.main(["--state", new, "backup", "list"]) == 0
    there = json.loads(capsys.readouterr().out)["elsewhere"]
    assert len(there) == 3 and there == sorted(there, reverse=True)
    assert cli.main(["--state", new, "backup", "fetch", there[0]]) == 0
    assert cli.main(["--state", new, "backup", "restore", there[0][:-4]]) == 0
    cli._restore_if_asked(new)
    assert rows(new) == 5


@pytest.mark.parametrize("method, code", [("PUT", 403), ("GET", 500)])
def test_a_failure_elsewhere_is_told_and_keeps_the_backup_here(state, bucket, method, code):
    bucket.fault[method] = code
    backups = bk.Backups(state, bucket.env, lambda: NOW)
    done = backups.run()
    assert done["at"] == NOW and done["error"] is None
    assert done["elsewhere"] == {"state": "failed", "at": None, "error": f"the storage elsewhere answered HTTP {code}"}
    assert backups.view()["level"] == "warning" and f"HTTP {code}" in backups.view()["text"]
    assert backups._wait() == bk.RETRY


def test_a_copy_changed_elsewhere_is_not_called_good(state, bucket, monkeypatch):
    real = bk.Elsewhere.send

    def send(self, archive):
        name = real(self, archive)
        bucket.held[name] = bucket.held[name][:-1] + b"\0\0"
        return name
    monkeypatch.setattr(bk.Elsewhere, "send", send)
    assert bk.Backups(state, bucket.env, lambda: NOW).run()["elsewhere"]["state"] == "failed"


@pytest.mark.parametrize("change, why", [
    ({"LEDGERSLAB_BACKUP_KEY": ""}, "missing LEDGERSLAB_BACKUP_KEY"),
    ({"LEDGERSLAB_BACKUP_KEY": "short"}, "32 characters"),
    ({"LEDGERSLAB_BACKUP_S3_ENDPOINT": "http://example.test"}, "https"),
    ({"LEDGERSLAB_BACKUP_S3_ENDPOINT": "https://example.test/bucket"}, "no path"),
    ({"LEDGERSLAB_BACKUP_S3_BUCKET": "a/b"}, "not a bucket name"),
])
def test_a_wrong_set_up_is_reported_without_its_values(bucket, change, why):
    with pytest.raises(bk.BackupError, match=why) as exc:
        bk.Elsewhere.from_env({**bucket.env, **change})
    assert "short" not in str(exc.value) and KEY not in str(exc.value)
    assert bk.Elsewhere.from_env({}) is None


# -------------------------------------------------------------- schedule ---

def test_old_backups_go_but_each_week_keeps_one(tmp_path):
    for hour in range(0, 60 * 24, 12):
        stamp = bk.datetime.fromtimestamp(NOW - hour * 3600, bk.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        (tmp_path / f"quadrahelm-{stamp}.tar.gz").touch()
    newest = bk.held(tmp_path)[0]
    (tmp_path / "quadrahelm-mine.tar.gz").touch()              # not one of ours: never removed
    bk.prune(tmp_path, NOW)
    left = bk.held(tmp_path)
    days = {p.name[11:19] for p in left}
    assert left[0] == newest and len(days) == len(left) and 9 <= len(left) <= 10
    assert all(NOW - bk.KEEP_FOR <= bk.datetime.strptime(p.name[11:27] + "+0000", "%Y%m%dT%H%M%SZ%z").timestamp()
               for p in left)
    assert (tmp_path / "quadrahelm-mine.tar.gz").exists()


def test_what_people_deleted_is_gone_from_every_copy_here_in_time(state, monkeypatch):
    """Backups and what a restore set aside hold deleted words. They go after a failed backup too,
    but the last good backup of all is never removed."""
    home, store = Path(state).parent, Path(state).parent / "backups"
    ask(state)
    bk.restore_if_asked(state, str(home / "control.db"))
    later = bk.make(state, NOW + DAY)
    aside, = store.glob("before-restore-*")
    made = int(aside.name.rpartition("-")[2])
    (store / f"controls-in-backup-{made}.db").touch()
    bk.prune(store, made + bk.KEEP_FOR - 1)
    assert aside.exists()
    monkeypatch.setattr(bk, "make", lambda *a: (_ for _ in ()).throw(bk.BackupError("no room")))
    bk.Backups(state, {}, lambda: max(made, NOW) + bk.KEEP_FOR + 2 * DAY).run()
    assert sorted(p.name for p in store.iterdir()) == sorted([later.name, "restore-done.json", "status.json"])


def test_one_a_day_across_restarts_and_every_hour_after_a_failure(state, monkeypatch):
    now = [NOW]
    backups = bk.Backups(state, {}, lambda: now[0])
    assert backups._wait() == 0
    backups.run()
    assert bk.Backups(state, {}, lambda: now[0])._wait() == bk.EVERY
    now[0] += DAY
    monkeypatch.setattr(bk, "make", lambda *a: (_ for _ in ()).throw(bk.BackupError("no room")))
    done = backups.run()
    assert done["error"] == "no room" and done["at"] == NOW    # the last good one is still the last good one
    assert backups._wait() == bk.RETRY


def test_a_backup_that_fails_its_practice_is_not_kept(state, monkeypatch):
    monkeypatch.setattr(bk, "practise", lambda *a: (_ for _ in ()).throw(bk.BackupError("bad")))
    assert bk.Backups(state, {}, lambda: NOW).run()["error"] == "bad"
    assert bk.held(Path(state).parent / "backups") == []


def test_the_loop_makes_one_and_goes_on_after_an_error(state, monkeypatch):
    backups, stop, waits = bk.Backups(state, {}, lambda: NOW), threading.Event(), []
    real = backups.run
    monkeypatch.setattr(backups, "run", lambda: real() if len(waits) > 1 else (_ for _ in ()).throw(OSError("full")))

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            stop.set()
    monkeypatch.setattr(stop, "wait", wait)
    backups.keep_going(stop)
    assert waits == [300, bk.RETRY, bk.RETRY] and backups.status()["at"] == NOW


def test_what_a_restart_cut_short_is_cleared_away(state, monkeypatch):
    store = Path(state).parent / "backups"
    (store / "x.work").mkdir(parents=True)
    (store / "x.tar.gz.part").touch()
    monkeypatch.setattr(bk.Backups, "keep_going", lambda self, stop: None)
    bk.Backups(state, {}).start()
    assert list(store.iterdir()) == []


@pytest.mark.parametrize("status, outside, level, words", [
    ({}, [], "warning", "No backup yet"),
    ({"error": "no room"}, [], "critical", "no room"),
    ({"at": NOW - 40 * 3600}, [], "critical", "40 hours old"),
    ({"at": NOW, "error": "no room"}, [], "warning", "tried again"),
    ({"at": NOW}, [], "warning", "only on this disk"),
    ({"at": NOW, "elsewhere": {"state": "ok"}}, ["LEDGERSLAB_CONTROL_DB"], "warning", "LEDGERSLAB_CONTROL_DB"),
    ({"at": NOW, "elsewhere": {"state": "ok"}}, [], "good", "both copies"),
])
def test_the_administrator_is_told_how_safe_the_data_is(state, status, outside, level, words):
    backups = bk.Backups(state, {}, lambda: NOW, outside)
    backups._save(status)
    view = backups.view()
    assert view["level"] == level and words in view["text"]


def test_the_public_answer_gives_times_and_states_only(state):
    backups = bk.Backups(state, {}, lambda: NOW)
    backups.run()
    assert backups.public() == {"at": NOW, "elsewhere": "off", "elsewhere_at": None}


def test_the_hosted_tower_backs_up_only_a_permanent_disk(state, monkeypatch):
    monkeypatch.setattr(bk.Backups, "start", lambda self: None)
    assert cli._backups(state, {}) is None                     # a temporary folder
    monkeypatch.setattr("runtime.hosting.in_temporary_folder", lambda p: False)
    home = Path(state).parent
    env = {"LEDGERSLAB_TENANT_ROOT": str(home / "tenants"), "LEDGERSLAB_CONTROL_DB": "/elsewhere/control.db"}
    assert cli._backups(state, env).outside == ["LEDGERSLAB_CONTROL_DB"]


def test_the_command_backs_up_checks_and_says_what_failed(state, capsys):
    run = lambda *what: (cli.main(["--state", state, "backup", *what]), capsys.readouterr().out)
    code, out = run("run")
    name = json.loads(out)["name"]
    assert code == 0 and run("check", name)[0] == 0
    code, out = run("check", "nothing.tar.gz")
    assert code == 1 and "can't be read" in out
    code, out = run("fetch", name + ".enc")
    assert code == 1 and "not set up" in out


def test_the_page_shows_every_field_the_record_gives():
    script = (Path(bk.__file__).parent / "tower_assets" / "admin.js").read_text()
    body = script[script.index("function renderBackups"):script.index("function renderSpend")]
    used = set(re.findall(r"\bb\.(\w+)", body))
    assert used == {"level", "text", "at", "databases", "rows", "size", "held", "left_out"}
