"""What the audit of 1 January 2027 found: connections lost at a release, and home figures that
counted only part of GitHub."""
import socket
import threading
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from runtime import hosting
from runtime.tower import make_handler
from tests.test_jarvis import make_jarvis

PROJECT = "Ledger’s Lab"


def test_hosted_connections_live_beside_the_ledger_unless_set(tmp_path):
    state = str(tmp_path / "ledger.db")
    assert hosting.tenant_root(state, {}) == str(tmp_path.resolve() / "tenants")
    assert hosting.tenant_root(state, {"LEDGERSLAB_TENANT_ROOT": ""}) == str(tmp_path.resolve() / "tenants")
    assert hosting.tenant_root(state, {"LEDGERSLAB_TENANT_ROOT": "/x/y"}) == "/x/y"


def test_a_setting_on_another_disk_is_named(tmp_path, monkeypatch):
    assert hosting._disk(tmp_path / "not" / "made" / "yet") == tmp_path.stat().st_dev
    data = (tmp_path / "data").resolve()
    monkeypatch.setattr(hosting, "_disk", lambda path: data in (Path(path), *Path(path).parents))
    places = {"A": str(data / "tenants" / "new"), "B": str(tmp_path / "tmp" / "control.db"), "C": None}
    assert hosting.not_on_ledger_disk(str(data / "ledger.db"), places) == ["B"]


def test_a_ledger_in_a_temporary_folder_is_noticed(tmp_path, monkeypatch):
    monkeypatch.setattr(hosting.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    assert hosting.in_temporary_folder(tmp_path / "tmp" / "ledger.db")
    assert hosting.in_temporary_folder(tmp_path / "tmp" / "deep" / "ledger.db")
    assert not hosting.in_temporary_folder(tmp_path / "data" / "ledger.db")


def test_connections_left_in_the_old_folder_are_noticed(tmp_path):
    state, old = str(tmp_path / "data" / "ledger.db"), tmp_path / ".ledgerslab"
    assert hosting.left_behind(state, {}, old) is None
    old.mkdir()
    (old / "tenants.db").touch()
    assert hosting.left_behind(state, {}, old) == str(old.resolve())
    assert hosting.left_behind(state, {"LEDGERSLAB_TENANT_ROOT": str(old)}, old) is None
    (tmp_path / "data" / "tenants").mkdir(parents=True)
    assert hosting.left_behind(state, {}, old) is None


def test_settings_says_which_files_a_release_may_delete(tmp_path):
    j, _ = make_jarvis(tmp_path)
    assert "storage" not in j.poll()["sources"]["why"]
    j.forgets = ["LEDGERSLAB_CONTROL_DB"]
    assert "LEDGERSLAB_CONTROL_DB" in j.poll()["sources"]["why"]["storage"]


class Pulls:
    """A repository with 130 open pull requests, and 150 merges of which 120 are recent."""
    def __init__(self, broken=False):
        self.asked, self.broken = [], broken

    def get(self, path):
        self.asked.append(path)
        if self.broken and "page=2" in path:
            raise OSError("down")
        page = int(path.rsplit("page=", 1)[1])
        day = lambda i: "2027-01-14T00:00:00Z" if i < 120 else "2027-01-01T00:00:00Z"
        rows = ([{"number": i} for i in range(130)] if "state=open" in path else
                [{"number": 1000 + i, "merged_at": day(i) if i % 2 or i >= 120 else None, "updated_at": day(i)}
                 for i in range(250)])
        return rows[(page - 1) * 100:page * 100]


def test_every_pull_request_is_counted_not_only_the_newest_hundred(tmp_path):
    j, _ = make_jarvis(tmp_path)
    j.reader, now = Pulls(), 1800000000          # 15 January 2027
    got = j._pull_counts(PROJECT, now)
    assert got["open"] == 130 and len(got["merged"]) == 60
    asked = len(j.reader.asked)
    assert asked == 4                            # stopped once the merges were older than a week
    assert j._pull_counts(PROJECT, now + 200) == got and len(j.reader.asked) == asked
    j._pull_counts(PROJECT, now + 301)
    assert len(j.reader.asked) == asked * 2


def test_a_count_that_could_not_finish_is_unknown_and_soon_tried_again(tmp_path):
    j, _ = make_jarvis(tmp_path)
    j.reader, now = Pulls(broken=True), 1800000000
    assert j._pull_counts(PROJECT, now) is None
    j.reader = Pulls()
    assert j._pull_counts(PROJECT, now + 61)["open"] == 130


@pytest.mark.parametrize("size,known", [(1000, 1000), (1001, None)])
def test_a_full_last_page_is_a_whole_count_only_if_nothing_follows(tmp_path, size, known):
    class Full:
        def get(self, path):
            page = int(path.rsplit("page=", 1)[1])
            rows = [{"number": i} for i in range(size)] if "state=open" in path else []
            return rows[(page - 1) * 100:page * 100]
    j, _ = make_jarvis(tmp_path)
    j.reader = Full()
    got = j._pull_counts(PROJECT, 1800000000)
    assert (got and got["open"]) == known


def test_the_screens_are_sent_the_counts(tmp_path):
    j, _ = make_jarvis(tmp_path)
    j._pull_counts = lambda name, now: {"open": 7, "merged": []}
    rows = {p["name"]: p["pulls"] for p in j.poll()["projects"]}
    assert rows == {PROJECT: {"open": 7, "merged": []}, "Caliber": None}


@pytest.fixture
def site(tmp_path):
    j, _ = make_jarvis(tmp_path)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(j.tower, {"127.0.0.1"}, None, None, j))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def ask(method, path, **headers):
        with closing(HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)) as client:
            client.request(method, path, headers=headers)
            answer = client.getresponse()
            return answer.status, answer.headers, answer.read()
    ask.port = httpd.server_address[1]
    yield ask
    httpd.shutdown()
    httpd.server_close()


def test_a_browser_keeps_a_script_until_it_changes(site):
    status, headers, body = site("GET", "/jarvis.js")
    assert status == 200 and body and headers["Cache-Control"] == "private, no-cache"
    for tag in (headers["ETag"], "W/" + headers["ETag"], '"x", ' + headers["ETag"]):
        again = site("GET", "/jarvis.js", **{"If-None-Match": tag})
        assert again[0] == 304 and again[2] == b"" and again[1]["ETag"] == headers["ETag"]
    assert site("GET", "/jarvis.js", **{"If-None-Match": '"old"'})[2] == body
    page = site("GET", "/")
    assert page[1]["Cache-Control"] == "no-store" and page[1]["ETag"] is None


def test_head_answers_a_page_without_its_body_and_never_the_api(site):
    for path in ("/", "/healthz"):
        status, headers, body = site("HEAD", path)
        assert status == 200 and body == b"" and headers["Content-Length"] == str(len(site("GET", path)[2]))
    with socket.create_connection(("127.0.0.1", site.port), timeout=10) as raw:  # http.client would hide a body
        raw.sendall(b"HEAD / HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        sent = b"".join(iter(lambda: raw.recv(65536), b""))
    assert b" 200 " in sent.split(b"\r\n")[0] and sent.partition(b"\r\n\r\n")[2] == b""
    assert site("HEAD", "/api/jarvis/state")[0] == 405 and site("HEAD", "/auth/github/callback")[0] == 405


def test_a_task_held_by_its_pull_requests_label_says_so(tmp_path):
    j, reader = make_jarvis(tmp_path)
    real = reader.get

    def get(path):
        found = real(path)
        if "/pulls?" in path:
            found[0]["labels"] = [{"name": "needs-aj"}]
        return found
    reader.get = get
    task = next(t for t in j.poll()["tasks"] if t["number"] == 34)
    assert task["status"] == "blocked" and "Pull request #36 is labelled needs-aj" in task["blockers"]
