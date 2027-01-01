"""QA runs and their activity on the QA reviews screen, in a real browser.

The rows are written by the real ``store`` and, once, by the real ``Reporter`` through the signed
``/api/ingest`` route, and read back through ``/api/jarvis/state``: the screen is tested against the
schema the server really sends. Needs Playwright and Chrome, and is skipped where either is absent,
like tests/test_jarvis_rendered.py. Nothing leaves this machine.
"""
import hashlib
import json
import threading
import time
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from runtime import qa_progress
from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import LedgerImporter, SessionAuth
from runtime.jarvis_voice import Voice
from runtime.providers import urllib_transport
from runtime.store import Store
from runtime.tower import make_handler
from tests.test_jarvis import HOST, PASSWORD, Writer, make_jarvis
from tests.test_jarvis_rendered import CHROME

playwright = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed; the rendered page is checked where it is")
SECRET = b"s" * 32
RUNS, FEED = ".qa-runs", ".qa-feed"


@pytest.fixture
def screen(tmp_path):
    state = str(tmp_path / "ledger.db")
    Store(state).db.close()
    centre = ControlCentre(LocalControlStore(str(tmp_path / "control.db")), state,
                           AdminAuth(hashlib.sha256(PASSWORD.encode()).hexdigest()), {})
    session = SessionAuth()
    hosting = {"session": session, "auth": centre.auth, "secure": False, "importer": LedgerImporter(state), "ingest_secret": SECRET}
    j, _ = make_jarvis(tmp_path, writer=Writer(), centre=centre)
    j.clock = time.time                                                  # heartbeats are judged by the server's clock
    j.poll()
    handler = make_handler(j.tower, {"127.0.0.1", HOST}, centre, hosting, j, Voice(lambda *a: (500, b""), env={}))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1440, "height": 950})
        context.add_cookies([{"name": "ll_session", "value": session.issue(), "domain": "127.0.0.1", "path": "/"}])
        context.add_init_script("try { localStorage.setItem('jarvis.tour.done', '1'); localStorage.setItem('jarvis.intro', '1'); } catch (e) {}")
        page = context.new_page()
        page.base, page.db, page.faults = base, j.tower.path, []
        page.on("pageerror", lambda e: page.faults.append(str(e)))
        page.route("**/api/jarvis/qa*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"signatures": "checked", "now": 0, "projects": []}'))
        yield page
        assert page.faults == []
        browser.close()
    httpd.shutdown()
    httpd.server_close()


def report(page, run_id, ago=0, lanes=(), steps=(), seq=1, **run):
    """One post, received ``ago`` seconds ago, through the server's own ``store``. ``lanes`` and ``steps`` are changes to a plain one."""
    at = time.time() - ago
    whole = {"started": at - 100, "stage_started": at - 90, "stage": "Working on pull requests", "reason": "", "status": "running", "outcome": "",
             "run_timeout": 3000, "dropped": 0, "job_repo": "owner/repo", "job_id": "77", "rev": seq, **run}
    lane = {"repo": "owner/repo", "pr": 12, "part": "", "started": at, "stage_started": at, "stage": "Review", "reason": "Waiting for a model’s reply",
            "status": "running", "outcome": "", "wait_timeout": 120, "request_timeout": 600, "rev": seq}
    step = {"n": seq, "at": at, "repo": "owner/repo", "pr": 12, "part": "", "stage": "Review", "reason": "", "status": "running", "outcome": ""}
    qa_progress.store(page.db, {"kind": "qa_progress", "v": 2, "run_id": run_id, "seq": seq, "sent": at, "run": whole,
                                "lanes": [{**lane, **x} for x in lanes], "steps": [{**step, "n": seq + i, **x} for i, x in enumerate(steps)]}, now=at)


def shows(page, box, want):
    page.wait_for_function("([b, w]) => (document.querySelector(b)?.innerText || '').includes(w)", arg=[box, want], timeout=15000)
    return page.inner_text(box)


MODEL = SimpleNamespace(timeout=120)


def test_real_lanes_reach_the_screen_side_by_side_and_the_end_is_not_a_pass(screen):
    page = screen

    def to_this_server(method, url, headers, body, timeout):             # the reporter insists on https; the test server is local
        return urllib_transport(method, page.base + "/api/ingest", headers, body, timeout)
    page.goto(page.base + "/#/qa")
    shows(page, RUNS, "No QA run has reported here")
    shows(page, FEED, "No QA activity has reached Quadrahelm")
    env = {"LEDGERSLAB_TOWER_INGEST_URL": "https://example.invalid/api/ingest", "LEDGERSLAB_TOWER_INGEST_SECRET": SECRET.decode(),
           "GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_JOB": "qa", "GITHUB_REPOSITORY": "owner/repo"}
    with qa_progress.reporting(env, 3000, to_this_server):
        with qa_progress.lane("owner/repo", 12) as one, qa_progress.lane("owner/repo", 13, "2") as two:
            qa_progress.update("Review", "Waiting for a model’s reply", MODEL)
            token = qa_progress._lane.set(one.key)
            qa_progress.update("Fix", "A model is writing and testing the fix", MODEL)
            seen = shows(page, RUNS, "writing and testing the fix")      # both appear, without a reload
            assert "77-2-qa" in seen and "Running" in seen and "fresh" in seen and "50 minutes for all of its work" in seen
            assert "owner/repo #12" in seen and "owner/repo #13, part 2" in seen and "Waiting for a model’s reply" in seen
            assert "10 minutes for each request" in seen and "120 seconds without data" not in seen and "2 minutes without data" in seen
            qa_progress._lane.reset(token)
            one.result({"status": "fix pushed"})
            two.end("part_done")
        qa_progress.outcome("worked")
    seen = shows(page, RUNS, "Process finished")
    assert "This is not a QA pass" in seen and "Running" not in seen and page.locator(RUNS + " .badge.good").count() == 0
    shows(page, FEED, "Process finished")
    assert page.locator(FEED + " .qa-event").count() == 6 and page.locator(FEED + " .badge.good").count() == 0
    assert page.evaluate("document.querySelector('.qa-feed').getBoundingClientRect().top < document.querySelector('#view table').getBoundingClientRect().top")
    page.click(RUNS + " a.drow")
    seen = shows(page, "#view", "Pull requests in this run")
    assert "Fix pushed, not reviewed yet" in seen and "Part done, no result yet" in seen and page.locator("#view .qa-event").count() == 6
    assert page.url.endswith("#/record/qarun/77-2-qa") and page.locator("#view a[href='https://github.com/owner/repo/actions/runs/77']").count() == 1


def test_stale_failed_and_silent_runs_and_what_a_finished_one_did(screen):
    page = screen
    report(page, "quiet", ago=300, run_timeout=0, lanes=[{"wait_timeout": 0, "request_timeout": 0, "reason": ""}])
    report(page, "broken", ago=50, status="failed", outcome="crashed", lanes=[{"status": "ended", "outcome": "not_finished"}])
    report(page, "idle", ago=40, status="completed", outcome="nothing_reviewed", lanes=[{"status": "ended", "outcome": "ci"}])
    report(page, "alive")
    report(page, "cut-off", ago=7200)
    page.goto(page.base + "/#/qa")
    seen = shows(page, RUNS, "Process failed")
    assert "It reviewed nothing" in seen and "cut off by a fault" in seen and "not a verdict on any pull request" in seen
    rows = page.locator(".qa-run")
    assert rows.count() == 2 and "alive" in rows.nth(0).inner_text()                 # the live one first
    old = page.locator(RUNS + " a.drow", has_text="cut-off").inner_text()            # silent for an hour: listed with the earlier runs, still stale
    assert "Stale" in old and "2 h ago" in old
    quiet = rows.nth(1).inner_text()
    assert "Stale" in quiet and "5 min ago" in quiet and "without saying it had finished" in quiet and "none given" in quiet
    facts = dict(zip(rows.nth(1).locator("dt").all_inner_texts(), rows.nth(1).locator("dd").all_inner_texts()))
    assert facts["Whole-run timeout"] == facts["Model request timeout"] == facts["Longest silence"] == "unknown"


def test_every_way_of_having_nothing_to_show_has_its_own_words(screen):
    page = screen
    report(page, "alive")
    say = {}

    def changed(route):
        answer = route.fetch()
        body = answer.json()
        for name in ("qa_progress", "qa_events"):
            body[name] = say["value"]
            if say["value"] is None:
                del body[name]
        route.fulfill(response=answer, body=json.dumps(body))
    page.route("**/api/jarvis/state", changed)
    for value, words in ((None, "doesn’t send QA"), ({"status": "unavailable", "receiving": True}, "couldn’t read its record"),
                         ({"status": "sign_in", "receiving": False}, "Sign in as the administrator"),
                         ({"status": "ok", "receiving": False, "runs": [], "steps": []}, "isn’t set up to receive")):
        say["value"] = value
        page.goto(page.base + "/#/qa")
        page.reload()
        for box in (RUNS, FEED):
            assert "No QA" not in shows(page, box, words)
    page.unroute("**/api/jarvis/state")
    shows(page, RUNS, "Running")
    page.route("**/api/jarvis/state", lambda r: r.abort())
    seen = shows(page, RUNS, "Connection lost")
    assert "Can’t tell" in seen and "Running" not in seen and "Stale" not in seen    # our own lost link says nothing about the run
    page.reload()
    shows(page, RUNS, "QA progress is unavailable")


def test_a_run_s_own_page_has_all_its_steps_and_says_when_it_could_not_read_them(screen):
    page = screen
    report(page, "long", ago=30, steps=[{"n": n, "at": time.time() - 100 + n, "reason": f"step {n}"} for n in range(1, 41)])
    trim = lambda b: {**b, "qa_events": {**b["qa_events"], "steps": b["qa_events"]["steps"][:5], "truncated": True}}  # noqa: E731
    page.route("**/api/jarvis/state", lambda r: (lambda a: r.fulfill(response=a, body=json.dumps(trim(a.json()))))(r.fetch()))
    page.goto(page.base + "/#/record/qarun/long")
    shows(page, "#view", "step 1")
    page.wait_for_function("document.querySelectorAll('#view .qa-event').length === 40")
    page.route("**/api/jarvis/qa/run*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"status": "unavailable"}'))
    page.reload()
    shows(page, "#view", "Only its latest steps could be read")
    assert page.locator("#view .qa-event").count() == 5


def test_long_values_fit_a_phone_and_untrusted_text_stays_text(screen):
    page = screen
    report(page, "r" * 80, lanes=[{"repo": "o" * 50 + "/" + "r" * 49, "stage": "S" * 80, "reason": "<img src=x onerror=alert(1)>" + "w" * 130, "part": "fit"}],
           steps=[{"repo": "o" * 50 + "/" + "r" * 49, "reason": "<img src=x onerror=alert(1)>" + "w" * 130}, {"status": "ended", "outcome": "pass_limit"}])
    page.set_viewport_size({"width": 390, "height": 844})
    wide = "(s) => [...document.querySelectorAll(s + ',' + s + ' *')].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).length"
    page.goto(page.base + "/#/qa")
    shows(page, RUNS, "<img src=x")
    assert page.locator(f"{RUNS} img, {FEED} img").count() == 0
    assert page.evaluate(wide, RUNS) == 0 and page.evaluate(wide, FEED) == 0
    page.goto(page.base + "/#/record/qarun/" + "r" * 80)
    shows(page, "#view", "Pull requests in this run")
    page.wait_for_timeout(800)                                           # the window has finished opening
    assert page.evaluate(wide, "#view") == 0
