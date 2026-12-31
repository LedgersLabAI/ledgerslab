"""Quadrahelm on display glasses (/glasses): the same sign-in, read only, and the server's own figures.

The rendered checks drive the real page against a local dashboard with a made-up
journal. They need Playwright and Chrome and are skipped where either is absent
(CI installs neither); the access and read-only checks always run.
"""
import hashlib
import json
import re
import shutil
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import SessionAuth
from runtime.jarvis_voice import Voice
from runtime.store import Store
from runtime.tower import ASSETS, make_handler
from tests.test_jarvis import HEAD, HOST, PASSWORD, Writer, make_jarvis, record
from tests.test_team import HOST as TEAM_HOST
from tests.test_team import _member_cookie, hosted  # noqa: F401  (a pytest fixture)

CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
PAGES = ("/glasses", "/glasses.css", "/glasses.js")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def call(base, path, headers=None):
    req = urllib.request.Request(base + path, headers={"Host": HOST, **(headers or {})})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


@pytest.fixture
def dashboard(tmp_path):
    state = str(tmp_path / "dash.db")
    Store(state).db.close()
    centre = ControlCentre(LocalControlStore(str(tmp_path / "control.db")), state,
                           AdminAuth(hashlib.sha256(PASSWORD.encode()).hexdigest()), {})
    session = SessionAuth()
    hosting = {"session": session, "auth": centre.auth, "secure": False, "importer": None, "ingest_secret": b""}
    j, reader = make_jarvis(tmp_path, writer=Writer(), centre=centre)
    j.poll()
    handler = make_handler(j.tower, {"127.0.0.1", HOST}, centre, hosting, j, Voice(lambda *a: (500, b""), env={}))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", session.issue(), j, reader
    httpd.shutdown()
    httpd.server_close()


def test_the_page_needs_the_same_sign_in_as_the_dashboard(dashboard):
    base, cookie, _, _ = dashboard
    for path in PAGES:
        status, headers, _ = call(base, path)
        assert status == 303 and headers["Location"] == "/login", path
        status, headers, _ = call(base, path, {"Cookie": "ll_session=" + cookie})
        assert status == 200 and "script-src 'self'" in headers["Content-Security-Policy"], path


def test_an_invited_member_cannot_open_it(hosted):  # noqa: F811
    member = {**_member_cookie(hosted), "Host": TEAM_HOST}
    for path in PAGES:
        status, headers, _ = call(hosted["base"], path, member)
        assert status == 303 and headers["Location"] == "/", path


def test_the_page_can_only_read():
    script = (ASSETS / "glasses.js").read_text(encoding="utf-8")
    assert set(re.findall(r"/api/[a-z/]+", script)) == {"/api/jarvis/state", "/api/jarvis/events", "/api/jarvis/stream"}
    assert script.count("fetch(") == 1 and "method" not in script          # every request is a plain GET
    for word in ("innerHTML", "insertAdjacentHTML", "document.write", "eval(", "sendBeacon", "XMLHttpRequest", "WebSocket"):
        assert word not in script, word                                    # titles and findings are only ever text
    page = (ASSETS / "glasses.html").read_text(encoding="utf-8")
    assert "http://" not in page and "https://" not in page and "style=" not in page and "<script>" not in page


@pytest.fixture
def glasses(dashboard):
    sync = pytest.importorskip("playwright.sync_api")
    if not CHROME:
        pytest.skip("Chrome is not installed; the rendered page is checked where it is")
    base, cookie, j, reader = dashboard
    with sync.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 600, "height": 600})
        context.add_cookies([{"name": "ll_session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
        page = context.new_page()
        page.wrong, page.sent = [], []
        page.on("pageerror", lambda e: page.wrong.append(str(e)))
        page.on("console", lambda m: page.wrong.append(m.text) if m.type == "error" else None)
        page.on("request", lambda r: page.sent.append(r.method))
        page.goto(base + "/glasses")
        page.wait_for_selector(".count")
        yield page, context, j, reader
        browser.close()


def serve(answer):
    body = json.dumps(answer)
    return lambda route: route.fulfill(status=200, content_type="application/json", body=body)


def until(page, check, seconds=8):
    """Waits for ``check``. Not wait_for_function: the page's own security policy refuses it."""
    for _ in range(seconds * 10):
        if check():
            return True
        page.wait_for_timeout(100)
    return False


def counts(page):
    return page.eval_on_selector_all(".count b", "els => els.map((e) => e.textContent)")


def test_the_figures_are_the_servers_own_and_a_new_event_arrives_by_itself(glasses):
    page, _, j, reader = glasses
    s = j.state()["summary"]
    assert counts(page) == [str(s[k]) for k in ("agents_working", "tasks_open", "needs_you", "stages_passed_24h")]
    assert "Anthropic peer started build #34" in page.inner_text(".live")
    assert page.inner_text("header span") == "Live"
    # The builder finishes; the dashboard's next poll sees it and the page hears without being reloaded.
    reader.journal.append(record("passed", "ready", "peer-anthropic", "anthropic", 7, result=HEAD, tests_passed=True, usd=0.42))
    reader.issue["updated_at"] = "2027-01-15T08:07:00Z"
    j.poll()
    assert until(page, lambda: "Anthropic peer passed build #34" in page.inner_text(".live"))
    assert until(page, lambda: counts(page)[3] == str(s["stages_passed_24h"] + 1))
    assert counts(page)[0] == str(j.state()["summary"]["agents_working"])
    # Earlier stages didn't say what they cost, so the total is a minimum, not the whole.
    assert page.inner_text(".side.r").split("\n")[-2:] == ["$0.42", "at least, 24h"]
    assert set(page.sent) == {"GET"} and page.wrong == []


def test_it_works_with_arrow_keys_and_enter_alone(glasses):
    page, _, j, _ = glasses
    for key in ("ArrowLeft", "Enter"):
        page.keyboard.press(key)
    assert page.inner_text("h1").startswith("Open tasks") and "#34 Explain tasks" in page.inner_text("li.on")
    page.keyboard.press("Enter")
    assert page.inner_text("h1") == "#34 Explain tasks" and "Read only" in page.inner_text("footer")
    page.keyboard.press("Enter")                      # Back is the only thing to press
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")                      # the list's Back row
    assert page.query_selector(".count.on span").inner_text() == "tasks open"
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    assert page.inner_text("h1").startswith("Live feed")
    for _ in range(12):                               # nothing is cut off at the bottom however far it goes
        page.keyboard.press("ArrowDown")
        assert page.evaluate("[...document.querySelectorAll('li, footer')].every((e) => e.getBoundingClientRect().bottom <= 600)")
    assert page.wrong == []


def test_unread_is_unknown_not_zero_and_old_data_says_so(glasses):
    page, context, j, _ = glasses
    state = j.state()
    unread = {**state, "projects": [{**p, "fetched_at": None} for p in state["projects"]]}
    old = {**state, "stale": True, "age_seconds": 600}
    for answer, header in ((unread, "GitHub not read"), (old, "Old, 10 min")):
        page.route("**/api/jarvis/state", serve(answer))
        page.reload()
        page.wait_for_selector(".count")
        assert page.inner_text("header span") == header
        page.unroute("**/api/jarvis/state")
    page.route("**/api/jarvis/state", serve(unread))
    page.reload()
    page.wait_for_selector(".count")
    assert counts(page) == ["–"] * 4 and "spend unknown" in page.inner_text(".side.r")


def test_a_session_that_ends_while_open_clears_the_lens(glasses):
    page, context, j, reader = glasses
    context.clear_cookies()
    reader.journal.append(record("passed", "ready", "peer-anthropic", "anthropic", 7, result=HEAD, tests_passed=True))
    reader.issue["updated_at"] = "2027-01-15T08:07:00Z"
    j.poll()                                          # any event makes the page ask again, now without a session
    page.wait_for_selector(".say", timeout=8000)
    assert "Signed out" in page.inner_text("#app") and "#34" not in page.inner_text("#app")
