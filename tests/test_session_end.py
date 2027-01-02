"""Signing out ends a session everywhere, uploads are checked before they are read, and answers
ask for https."""
import json
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer

import pytest

from runtime import tower as tower_module
from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import (ADMIT_SECONDS, LedgerImporter, SessionAuth, admin_secret_digest, admitted, push_ledger,
                             sign_body, signed_headers)
from runtime.store import Store
from runtime.tower import Tower, make_handler

PASSWORD, SECRET, KEY = "correct horse battery", b"s" * 32, b"k" * 32
ASK = {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}


def cookie(auth):
    return f"ll_session={auth.issue()}"


def test_ending_one_session_leaves_the_others():
    auth = SessionAuth(clock=lambda: 1000.0)
    one, two = cookie(auth), cookie(auth)
    assert one != two                          # also in the same second
    auth.end(one)
    assert not auth.valid(one) and auth.valid(two)
    for crafted in ("ll_session=", "ll_session=a.b.c.d", "ll_session=99999999999.x.é", "ll_session=99999999999.deadbeef", None):
        auth.end(crafted)
        assert not auth.valid(crafted)
    assert len(auth._ended) == 1               # only a real session is ever listed


def test_an_ended_session_stays_ended_after_a_restart_and_is_then_forgotten(tmp_path):
    path, now = str(tmp_path / "ledger.db-sessions.db"), [1000.0]
    before = SessionAuth(clock=lambda: now[0], secret=KEY, path=path)
    gone, kept = cookie(before), cookie(before)
    before.end(gone)
    after = SessionAuth(clock=lambda: now[0], secret=KEY, path=path)
    assert not after.valid(gone) and after.valid(kept)
    with closing(sqlite3.connect(path)) as db:
        assert gone.split(".")[1] not in str(db.execute("SELECT * FROM ended_sessions").fetchall())
    now[0] += 13 * 3600
    after.end(cookie(after))
    assert len(SessionAuth(clock=lambda: now[0], secret=KEY, path=path)._ended) == 1


def test_a_session_from_before_this_change_works_and_can_be_ended():
    auth = SessionAuth(clock=lambda: 1000.0, secret=KEY)
    old = "ll_session=5000." + auth._mac("5000")
    assert auth.valid(old)
    auth.end(old)
    assert not auth.valid(old)


def test_a_list_that_cannot_be_read_signs_everyone_out(tmp_path):
    path = tmp_path / "sessions.db"
    path.write_bytes(b"not a database at all" * 100)
    old = cookie(SessionAuth(secret=KEY))
    auth = SessionAuth(secret=KEY, path=str(path))
    assert not auth.valid(old) and auth.valid(cookie(auth))


def test_headers_alone_prove_a_sender():
    body, now = b"x" * 10, [5000.0]
    h = signed_headers(SECRET, body, clock=lambda: now[0])
    signature, admit = h["X-Ledgerslab-Signature"], h["X-Ledgerslab-Admit"]

    def ok(secret=SECRET, length=10, signature=signature, admit=admit):
        return admitted(secret, length, signature, admit, clock=lambda: now[0])
    assert ok()
    assert not ok(secret=b"y" * 32) and not ok(length=11) and not ok(signature=sign_body(SECRET, b"y")) and not ok(secret=b"")
    for bad in (None, "", "5000", "5000.", "x." + "0" * 64, "5000.é", "²." + "0" * 64):
        assert not ok(admit=bad)
    now[0] += ADMIT_SECONDS + 1
    assert not ok()


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(tower_module, "UNPROVEN_UPLOADS", threading.BoundedSemaphore(2))
    monkeypatch.setattr(tower_module, "UNPROVEN_SECONDS", 1)
    state = str(tmp_path / "ledger.db")
    centre = ControlCentre(LocalControlStore(str(tmp_path / "c.db")), state,
                           AdminAuth(admin_secret_digest({"LEDGERSLAB_ADMIN_TOKEN": PASSWORD})))

    class Reader:
        def get(self, path):
            return []
    hosting = {"session": SessionAuth(), "auth": centre.auth, "secure": True, "importer": LedgerImporter(state),
               "ingest_secret": SECRET}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Tower(state, {}, Reader()), {"127.0.0.1"}, centre, hosting))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], state
    httpd.shutdown()
    httpd.server_close()


def call(port, path, method="GET", body=None, headers=None):
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a):
            return None
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method, headers=headers or {})
    try:
        with urllib.request.build_opener(Stay).open(request, timeout=10) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def sign_in(port, **more):
    status, headers, _ = call(port, "/login", "POST", json.dumps({"token": PASSWORD}).encode(), {**ASK, **more})
    assert status == 200
    return {"Cookie": headers["Set-Cookie"].split(";")[0]}


def test_signing_out_ends_a_copied_cookie(site):
    port, _ = site
    mine, other = sign_in(port), sign_in(port)
    assert call(port, "/api/overview", headers=mine)[0] == 200
    assert call(port, "/logout", "POST", b"{}", {**ASK, **mine})[0] == 200
    assert call(port, "/api/overview", headers=mine)[0] == 401 and call(port, "/", headers=mine)[0] == 303
    assert call(port, "/api/overview", headers=other)[0] == 200
    again = sign_in(port, **other)             # signing in again in the same browser replaces its session
    assert call(port, "/api/overview", headers=other)[0] == 401 and call(port, "/api/overview", headers=again)[0] == 200


def test_every_answer_asks_for_https_and_none_names_python(site):
    port, _ = site
    for method, path in (("GET", "/login"), ("GET", "/"), ("GET", "/api/overview"), ("HEAD", "/login"), ("PUT", "/")):
        headers = call(port, path, method)[1]
        assert headers["Strict-Transport-Security"] == "max-age=31536000", (method, path)
        assert headers["Server"] == "ControlTower"


def opened(port, length, **headers):
    """An upload whose headers are sent and whose body isn't."""
    raw = socket.create_connection(("127.0.0.1", port), timeout=10)
    lines = "".join(f"{k.replace('_', '-')}: {v}\r\n" for k, v in headers.items())
    raw.sendall(f"POST /api/ingest HTTP/1.0\r\nHost: 127.0.0.1\r\nContent-Length: {length}\r\n{lines}\r\n".encode())
    return raw


def status(raw):
    with raw:
        return int(raw.recv(4096).split()[1])


def test_a_large_upload_that_is_not_signed_is_refused_unread(site):
    assert status(opened(site[0], 5_000_000)) == 413
    assert status(opened(site[0], 5_000_000, X_Ledgerslab_Signature="sha256=nope")) == 413


def test_slow_strangers_cannot_hold_up_a_real_run(site):
    port, state = site
    slow = [opened(port, 5_000_000, X_Ledgerslab_Signature="sha256=" + "0" * 64) for _ in range(2)]
    time.sleep(0.2)
    assert status(opened(port, 10)) == 503     # their places are taken
    run = state + "-run"
    Store(run).db.close()

    def transport(method, url, headers, body, timeout):
        answer = call(port, "/api/ingest", method, body, headers)
        return answer[0], answer[2]
    assert push_ledger(run, f"http://127.0.0.1:{port}/api/ingest", SECRET, "t", transport) is not None
    assert [status(raw) for raw in slow] == [408, 408]
    body = b'{"version": 1, "tables": {}}'     # a run on older code, with one signature
    assert call(port, "/api/ingest", "POST", body, {"X-Ledgerslab-Signature": sign_body(SECRET, body)})[0] == 200
