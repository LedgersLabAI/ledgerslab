"""Quadrahelm's own bug list (#360): what is caught, what is kept, and who sees it."""
import json
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from runtime import bugs as bugs_module
from runtime.bugs import BugLog, bug_log_from_env, misunderstood
from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import SessionAuth
from runtime.jarvis_voice import Voice
from runtime.store import Store
from runtime.team import Invites, TeamSessions
from runtime.tower import make_handler
from tests.test_jarvis import HOST, Writer, make_jarvis

SECRET = "Priya's salary is 91,250 and priya@example.com"
ASSETS = Path(bugs_module.__file__).parent / "tower_assets"
JSON = {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def log(tmp_path):
    return BugLog(str(tmp_path / "bugs.db"), clock=Clock(), version="a" * 40)


def _raised(exc):
    try:
        raise exc
    except type(exc) as caught:
        return caught


def _page(file="jarvis.js", line=3, kind="TypeError", **more):
    return {"kind": kind, "file": file, "line": line, **more}


# ------------------------------------------------------------------ the store ---

def test_repeats_are_one_bug_and_people_are_counted_not_named(log):
    for who in ("github:101", "github:101", "google:7"):
        assert log.server_error(_raised(KeyError(SECRET)), who)
    bug, = log.list()
    assert (bug["times"], bug["people"], bug["kind"], bug["source"]) == (3, 2, "KeyError", "server")
    log.server_error(_raised(ValueError("x")), "github:101")
    assert len(log.list()) == 2                              # another fault is another bug
    assert "github:101" not in json.dumps(log.list())


def test_nothing_private_reaches_the_file(log, tmp_path):
    log.server_error(_raised(KeyError(SECRET)), "google:priya@example.com")
    log.page_error(_page(message=SECRET, view=SECRET, stack=SECRET), SECRET)
    log.assistant(SECRET, SECRET)
    log.assistant("no_answer", SECRET)
    assert len(log.list()) == 3
    log.db.execute("VACUUM")
    kept = b"".join(p.read_bytes() for p in tmp_path.glob("bugs.db*"))
    for private in (b"Priya", b"priya", b"91,250", b"example.com"):
        assert private not in kept


@pytest.mark.parametrize("report", [
    None, [], {}, _page(kind="Error"), _page(kind=SECRET), _page(file="../bugs.py"), _page(file="secret.js"),
    _page(file=["jarvis.js"]), _page(line=0), _page(line=True), _page(line="3"), _page(line=10**9)])
def test_a_page_report_that_is_not_a_line_of_our_scripts_is_dropped(log, report):
    assert log.page_error(report, "a") is False
    assert log.list() == []


def test_a_page_bug_stays_one_when_a_release_moves_its_line(tmp_path):
    (tmp_path / "x.js").write_text("one();\nbroken();\n")
    log = BugLog(assets=tmp_path)
    assert log.page_error(_page("x.js", 2), "a")
    (tmp_path / "x.js").write_text("one();\nnew();\n  broken();\n")
    assert log.page_error(_page("x.js", 3), "b") and log.page_error(_page("x.js", 1), "b")
    assert sorted((b["line"], b["times"]) for b in log.list()) == [(1, 1), (3, 2)]


def test_a_fixed_bug_that_returns_reopens(log):
    log.assistant("no_answer", "a")
    bug = log.list()[0]["id"]
    assert log.mark(bug, "fixed") and log.list()[0]["status"] == "fixed"
    log.assistant("no_answer", "a")
    again, = log.list()
    assert (again["status"], again["reopened"], again["times"]) == ("open", 1, 2)


def test_not_a_bug_stays_hidden_unless_more_people_are_affected(log):
    log.assistant("misunderstood", "a")
    bug = log.list()[0]["id"]
    log.mark(bug, "ignored")
    log.assistant("misunderstood", "a")
    assert log.list()[0]["status"] == "ignored"
    log.assistant("misunderstood", "b")
    assert log.list()[0]["status"] == "open"
    assert "after a fix" not in log.signals()[0]["text"]     # nobody fixed it


def test_identical_lines_in_one_script_are_two_bugs(tmp_path):
    (tmp_path / "x.js").write_text("a();\n  go();\nb();\ngo();\n")
    log = BugLog(assets=tmp_path)
    for line in (2, 4, 4):
        assert log.page_error(_page("x.js", line), "a")
    assert sorted((b["line"], b["times"]) for b in log.list()) == [(2, 1), (4, 2)]


def test_a_path_that_only_looks_like_ours_is_not_named():
    scope = {}
    exec(compile("def leak():\n    raise KeyError()", str(ASSETS.parent / ".." / ".." / "priya.py"), "exec"), scope)
    try:
        scope["leak"]()
    except KeyError as exc:
        assert "priya" not in bugs_module.server_place(exc)[0]


def test_marking_takes_only_known_answers(log):
    assert log.mark("nope", "fixed") is False
    with pytest.raises(ValueError):
        log.mark("nope", "deleted")


def test_a_flood_cannot_fill_the_disk(log, monkeypatch):
    lines = len((ASSETS / "jarvis.js").read_text(encoding="utf-8").splitlines())
    assert lines > bugs_module.REPORTS_PER_HOUR
    taken = sum(log.page_error(_page(line=n), "a") for n in range(1, bugs_module.REPORTS_PER_HOUR + 20))
    assert taken == bugs_module.REPORTS_PER_HOUR
    assert log.page_error(_page(line=1), "b")               # one person's flood doesn't silence another
    log.clock.now += 3601
    assert log.page_error(_page(line=1), "a")
    monkeypatch.setattr(bugs_module, "MAX_BUGS", 5)
    monkeypatch.setattr(bugs_module, "MAX_PEOPLE", 2)
    for who in "abcd":
        log.assistant("no_answer", who)
    kept = log.list()
    assert len(kept) == 5 and next(b for b in kept if b["kind"] == "no_answer")["people"] == 2


def test_one_person_cannot_push_out_what_others_hit(log, monkeypatch):
    monkeypatch.setattr(bugs_module, "MAX_BUGS", 5)
    log.server_error(_raised(KeyError("x")), "b")
    for who in "bc":
        log.page_error(_page(line=1), who)
    for n in range(2, 30):
        log.clock.now += 1
        assert log.page_error(_page(line=n), "a")
    kept = log.list()
    assert len(kept) == 5 and {"server"} < {b["source"] for b in kept}
    assert next(b for b in kept if b["line"] == 1)["people"] == 2


def test_old_bugs_are_forgotten(log):
    log.assistant("no_answer", "a")
    log.clock.now += bugs_module.KEEP_SECONDS + 1
    log.assistant("misunderstood", "a")
    assert [b["kind"] for b in log.list()] == ["misunderstood"]
    assert log.db.execute("SELECT COUNT(*) FROM bug_people").fetchone()[0] == 1


def test_recording_never_raises(log):
    log.db.close()
    assert log.server_error(_raised(KeyError("x")), "a") is False
    assert log.page_error(_page(), "a") is False and log.assistant("no_answer", "a") is False


def test_the_tower_starts_without_a_bug_list_when_it_cannot_be_opened(tmp_path):
    assert bug_log_from_env(tmp_path / "missing" / "dash.db", {}) is None
    first = bug_log_from_env(tmp_path / "dash.db", {"RENDER_GIT_COMMIT": "not a commit"})
    first.assistant("no_answer", "a")
    assert first.list()[0]["version"] is None
    again = bug_log_from_env(tmp_path / "dash.db", {})
    again.assistant("no_answer", "a")
    assert (again.list()[0]["people"], again.list()[0]["version"]) == (1, None)   # the same person after a restart


@pytest.mark.parametrize("text,said", [
    ("No, that's not what I meant", True), ("you misunderstood me", True), ("I didn’t ask for that", True),
    ("What did you mean?", False), ("show me the tasks", False), ("", False), (None, False)])
def test_what_counts_as_being_misunderstood(text, said):
    assert misunderstood(text) is said


# ------------------------------------------------------------------ over HTTP ---

@pytest.fixture
def hosted(tmp_path):
    state = str(tmp_path / "dash.db")
    Store(state).db.close()
    centre = ControlCentre(LocalControlStore(str(tmp_path / "control.db")), state, AdminAuth("0" * 64), {})
    session, invites, people = SessionAuth(), Invites(str(tmp_path / "team.db")), TeamSessions()
    team = {"invites": invites, "sessions": people, "github": None, "google": None}
    cookies = {"admin": "ll_session=" + session.issue()}
    for who, (number, role) in {"sam": (101, "admin"), "alex": (202, "member")}.items():
        invites.invite(who, role, "AJ")
        role_now, invitation = invites.admit(number, who, "github")
        assert role_now == role
        cookies[who] = "ll_team=" + people.issue(number, who, "token", "github", invitation)
    j, _ = make_jarvis(tmp_path, writer=Writer(), centre=centre)
    j.poll()
    bugs = BugLog(str(tmp_path / "bugs.db"))
    handler = make_handler(j.tower, {"127.0.0.1", HOST}, centre,
                           {"session": session, "auth": centre.auth, "secure": False, "importer": None,
                            "ingest_secret": b"", "team": team}, j, Voice(lambda *a: (500, b""), env={}), bugs)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    httpd.handle_error = lambda *a: None                     # the expected failures would fill the test's output
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(path, body=None, who="admin", headers=None):
        request = urllib.request.Request(
            base + path, data=None if body is None else json.dumps(body).encode(),
            headers={"Host": HOST, **({"Cookie": cookies[who]} if who else {}), **({} if body is None else JSON),
                     **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())
    yield {"call": call, "bugs": bugs, "jarvis": j, "base": base, "centre": centre, "cookies": cookies}
    httpd.shutdown()
    httpd.server_close()


def _broken(*args, **kwargs):
    raise KeyError(SECRET)


def test_an_unexpected_error_is_answered_and_recorded(hosted, monkeypatch):
    call, j = hosted["call"], hosted["jarvis"]
    monkeypatch.setattr(j.tower, "snapshot", _broken)
    for who in ("admin", "admin", "sam"):
        status, answer = call("/api/snapshot", who=who)
        assert status == 500 and "noted" in answer["error"] and "Priya" not in answer["error"]
    bug, = call("/api/jarvis/bugs")[1]["bugs"]
    assert (bug["source"], bug["kind"], bug["place"], bug["times"], bug["people"]) == (
        "server", "KeyError", "tower.py _get", 3, 2)


def test_our_own_mistake_behind_an_error_answer_is_recorded_but_an_outage_is_not(hosted, monkeypatch):
    call, j = hosted["call"], hosted["jarvis"]

    def down(*args, **kwargs):
        raise OSError("GitHub is down")
    monkeypatch.setattr(j, "execute", down)
    assert call("/api/jarvis/confirm", {"token": "x"})[0] == 502
    assert hosted["bugs"].list() == []
    monkeypatch.setattr(j, "execute", _broken)
    assert call("/api/jarvis/confirm", {"token": "x"})[0] == 502
    assert [b["kind"] for b in hosted["bugs"].list()] == ["KeyError"]


def test_a_page_error_is_listed_and_can_be_marked(hosted):
    call = hosted["call"]
    assert call("/api/jarvis/bugs/report", _page(view="tasks", message=SECRET))[0] == 200
    bug, = call("/api/jarvis/bugs")[1]["bugs"]
    assert (bug["place"], bug["line"], bug["view"], bug["title"]) == (
        "jarvis.js", 3, "tasks", "A page stopped working properly")
    assert call("/api/jarvis/bugs/mark", {"id": bug["id"], "status": "fixed"})[0] == 200
    assert call("/api/jarvis/bugs")[1]["bugs"][0]["status"] == "fixed"
    assert call("/api/jarvis/bugs/mark", {"id": bug["id"], "status": "gone"})[0] == 400
    assert call("/api/jarvis/bugs/mark", {"id": "nope", "status": "open"})[0] == 404


def test_only_administrators_reach_the_list(hosted):
    call = hosted["call"]
    for who, refused in ((None, 401), ("alex", 403)):
        assert call("/api/jarvis/bugs", who=who)[0] == refused
        assert call("/api/jarvis/bugs/mark", {"id": "x", "status": "fixed"}, who=who)[0] == refused
        assert call("/api/jarvis/bugs/report", _page(), who=who)[0] == refused
    assert call("/api/jarvis/bugs/report", _page(), headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert hosted["bugs"].list() == []


def test_a_host_without_sign_in_pages_still_asks_for_the_administrators_token(hosted, tmp_path):
    j, centre, bugs = hosted["jarvis"], hosted["centre"], hosted["bugs"]
    bugs.assistant("no_answer", "a")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(j.tower, {"127.0.0.1"}, centre, None, j, None, bugs))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path, body=None):
        request = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}{path}", headers=JSON,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())
    try:
        assert call("/api/jarvis/bugs")[0] == 401
        assert call("/api/jarvis/bugs/mark", {"id": bugs.list()[0]["id"], "status": "fixed"})[0] == 401
        assert not [s for s in call("/api/jarvis/state")[1]["signals"] if s["kind"] == "bug"]
        assert bugs.list()[0]["status"] == "open"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_list_that_cannot_be_read_says_so_quickly(hosted, tmp_path):
    call, bugs = hosted["call"], hosted["bugs"]
    bugs.assistant("no_answer", "a")
    bug = bugs.list()[0]["id"]
    other = sqlite3.connect(str(tmp_path / "bugs.db"), isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    began = time.monotonic()
    assert call("/api/jarvis/bugs")[0] == 503
    assert call("/api/jarvis/bugs/mark", {"id": bug, "status": "fixed"})[0] == 503
    assert call("/api/jarvis/state")[0] == 200
    assert time.monotonic() - began < 4                      # three waits of a quarter second, not of two
    other.execute("ROLLBACK")
    assert call("/api/jarvis/bugs")[1]["bugs"][0]["times"] == 1


def test_an_answer_never_claims_a_fault_was_noted_when_it_was_not(hosted, monkeypatch):
    monkeypatch.setattr(hosted["jarvis"].tower, "snapshot", _broken)
    assert "noted" in hosted["call"]("/api/snapshot")[1]["error"]
    hosted["bugs"].db.close()
    status, answer = hosted["call"]("/api/snapshot")
    assert status == 500 and "noted" not in answer["error"]


def test_an_error_after_the_answer_began_adds_no_second_answer(hosted, monkeypatch):
    real = BaseHTTPRequestHandler.end_headers

    def end(self):
        real(self)
        if self.path == "/api/snapshot":
            raise KeyError(SECRET)
    monkeypatch.setattr(BaseHTTPRequestHandler, "end_headers", end)
    host, port = hosted["base"].removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=10) as s:
        s.sendall(f"GET /api/snapshot HTTP/1.0\r\nHost: {HOST}\r\nCookie: {hosted['cookies']['admin']}\r\n\r\n".encode())
        got = b"".join(iter(lambda: s.recv(65536), b""))
    assert got.count(b"HTTP/1.") == 1 and b" 200 " in got.splitlines()[0]
    assert [b["kind"] for b in hosted["bugs"].list()] == ["KeyError"]


def test_open_bugs_join_the_signals_administrators_already_see(hosted):
    call, bugs = hosted["call"], hosted["bugs"]
    before = call("/api/jarvis/state")[1]["signals"]
    for who in "aab":
        bugs.server_error(_raised(KeyError(SECRET)), who)
    bugs.assistant("no_answer", "a")
    added = [s for s in call("/api/jarvis/state")[1]["signals"] if s not in before]
    assert sorted(s["text"] for s in added) == ["Quadrahelm failed to answer a request: 3 times, affecting 2 people.",
                                                "The assistant couldn't answer: once, affecting 1 person."]
    assert "Priya" not in json.dumps(added) and {s["level"] for s in added} == {"warning"}
    for bug in bugs.list():
        bugs.mark(bug["id"], "fixed")
    assert call("/api/jarvis/state")[1]["signals"] == before
    bugs.assistant("no_answer", "a")
    assert call("/api/jarvis/state")[1]["signals"][-1]["text"].endswith("It came back after a fix.")
    bugs.db.close()
    assert call("/api/jarvis/state")[0] == 200               # a broken bug list never breaks the page


def test_the_assistant_failing_or_misunderstanding_is_recorded(hosted, monkeypatch):
    from runtime import jarvis_commands
    call, answers = hosted["call"], [{"reply": "x", "assistant_failed": True}, {"reply": "x"}, {"reply": "x"}]
    monkeypatch.setattr(jarvis_commands, "respond", lambda *a, **k: answers.pop(0))
    for text in (SECRET, "that's not what I meant, " + SECRET, "show the tasks"):
        assert call("/api/jarvis/command", {"text": text})[0] == 200
    assert sorted(b["kind"] for b in hosted["bugs"].list()) == ["misunderstood", "no_answer"]


# ------------------------------------------------------------------ in the page ---

def test_the_catcher_loads_first_and_the_page_knows_every_section():
    page = (ASSETS / "jarvis.html").read_text(encoding="utf-8")
    assert page.index('src="/bugs.js"') < page.index('src="/jarvis-map.js"') < page.index('src="/jarvis.js"')
    import re
    script = (ASSETS / "jarvis.js").read_text(encoding="utf-8")
    pages = set(re.findall(r'^  PAGES(?:\.([a-z]+)|\["([a-z-]+)"\]) = \{', script, re.M))
    assert {a or b for a, b in pages} - {"notfound"} == bugs_module.VIEWS


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_catcher_sends_the_type_and_place_and_never_the_message(tmp_path):
    check = tmp_path / "check.js"
    check.write_text("""
const sent = [], on = {};
globalThis.window = {location: {origin: "https://app.test", hash: "#/tasks?q=Priya"}, addEventListener: (k, f) => { on[k] = f; }};
globalThis.fetch = (path, o) => { sent.push([path, JSON.parse(o.body)]); return Promise.resolve(); };
require(process.argv[2]);
const err = (E, message, stack) => Object.assign(new E(message), {stack});
const at = "https://app.test/jarvis.js";
on.error({error: err(TypeError, "Priya is undefined"), filename: at, lineno: 7});
on.error({error: err(TypeError, "Priya is undefined"), filename: at, lineno: 7});
on.error({error: err(TypeError, "x"), filename: "https://elsewhere.test/a.js", lineno: 1});
on.error({error: null, filename: "", lineno: 0});
on.unhandledrejection({reason: err(RangeError, "Priya", "RangeError: Priya\\n    at f (https://app.test/stage.js:12:5)")});
on.unhandledrejection({reason: err(TypeError, "Failed to fetch", "at https://app.test/team.js:4:1")});
on.unhandledrejection({reason: err(Error, "Priya", "at https://app.test/team.js:4:1")});
on.unhandledrejection({reason: undefined});
const first = sent.slice();
for (let n = 100; n < 160; n++) on.error({error: err(TypeError, "x"), filename: at, lineno: n});
console.log(JSON.stringify([first, sent.length]));
""")
    done = subprocess.run(["node", str(check), str(ASSETS / "bugs.js")], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    first, total = json.loads(done.stdout)
    assert total == 20                                       # a page in a bad state doesn't flood the list
    assert first == [
        ["/api/jarvis/bugs/report", {"kind": "TypeError", "file": "jarvis.js", "line": 7, "view": "tasks"}],
        ["/api/jarvis/bugs/report", {"kind": "RangeError", "file": "stage.js", "line": 12, "view": "tasks"}]]
