"""Sign-in and the People panel in a real browser (QA on #337, fourth review).

It needs Playwright and Chrome and is skipped where either is absent (CI
installs neither), like test_jarvis_rendered.py: a check for reviewers, not a
CI gate. The server is local and nothing is sent anywhere.
"""
import json
import shutil

import pytest

from tests.test_hosting import PASSWORD
from tests.test_team import _remove, hosted  # noqa: F401  (hosted is a fixture)

playwright = pytest.importorskip("playwright.sync_api")
CHROME = next((c for c in map(shutil.which, ("google-chrome", "chromium", "chromium-browser")) if c), None)


@pytest.fixture
def browser():
    with playwright.sync_playwright() as p:
        if not CHROME:
            pytest.skip("Chrome is not installed")
        chrome = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        yield chrome
        chrome.close()


@pytest.mark.parametrize("on, off", [("github", "google"), ("google", "github")])
def test_only_the_provider_that_is_on_is_offered(hosted, browser, on, off):  # noqa: F811
    """R4-F1."""
    hosted["team"][off] = None
    page = browser.new_page(reduced_motion="reduce")
    page.goto(hosted["base"] + "/login")
    page.wait_for_selector(f"#with-{on}", state="visible")
    assert not page.is_visible(f"#with-{off}")


# The page's ten-second timer runs only when a test says so (``_tick``), and each
# request for the list is noted once the page has dealt with its answer: its own
# code runs before the zero timeout that follows the answer.
WATCH = """
window.ticks = []; window.setInterval = (f) => window.ticks.push(f);
window.asked = 0;
const real = window.fetch;
window.fetch = async (url, opts) => {
  if (url !== "/api/team/people" || (opts && opts.method === "POST")) return real(url, opts);
  const n = window.asked++, note = () => setTimeout(() => document.documentElement.setAttribute("data-dealt-with-" + n, ""));
  let r; try { r = await real(url, opts); } catch (e) { note(); throw e; }
  const read = r.json.bind(r);
  r.json = async () => { try { return await read(); } finally { note(); } };
  return r;
};
"""


def _dealt_with(page, n):
    """Wait until the page has handled the answer to its n-th request for the list."""
    page.wait_for_selector(f"html[data-dealt-with-{n}]", state="attached")


def _tick(page):
    n = page.evaluate("() => { const n = window.asked; window.ticks.forEach((f) => f()); return n; }")
    assert page.evaluate("window.asked") == n + 1
    _dealt_with(page, n)


def _panel(hosted, browser, before_admin=None):  # noqa: F811
    page = browser.new_page(reduced_motion="reduce")
    page.add_init_script(WATCH)
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(hosted["base"] + "/login")
    page.fill("#token", PASSWORD)
    page.click("#submit")
    page.wait_for_url(hosted["base"] + "/")
    if before_admin:
        before_admin(page)
    page.goto(hosted["base"] + "/admin")
    page.wait_for_selector("#people-stale" if before_admin else "#people-panel", state="visible")
    return page


def test_an_email_invite_does_not_promise_that_google_will_accept_it(hosted, browser):  # noqa: F811
    """R4-F2."""
    page = _panel(hosted, browser)
    page.fill("#invite-login", "sam@corp.test")
    page.click("#invite button[type=submit]")
    page.wait_for_selector('[aria-label="Remove sam@corp.test"]')
    said = page.text_content("#people-done")
    assert "is saved" in said and "only if Google confirms" in said and "can now sign in" not in said


def test_a_list_that_could_not_be_refreshed_says_so_until_it_is(hosted, browser):  # noqa: F811
    """R4-F3."""
    hosted["team"]["invites"].invite("sam-dev", "member", "aj")
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove sam-dev"]')
    page.route("**/api/team/people", lambda r: r.abort() if r.request.method == "GET" else r.continue_())
    page.click('[aria-label="Remove sam-dev"]')
    page.wait_for_selector("#people-stale", state="visible")
    assert "no longer has access" in page.text_content("#people-done")
    assert hosted["team"]["invites"].people()[0]["status"] == "removed"
    asked = page.evaluate("window.asked")
    page.click("#people-retry")  # still unreachable: the warning stays
    _dealt_with(page, asked)
    assert page.is_visible("#people-stale")
    page.unroute("**/api/team/people")
    page.click("#people-retry")
    page.wait_for_selector("#people-stale", state="hidden")
    assert not page.query_selector('[aria-label="Remove sam-dev"]') and "removed" in page.text_content("#people")


@pytest.mark.parametrize("answer", ["network", "server"])
def test_a_first_load_that_fails_can_be_retried(hosted, browser, answer):  # noqa: F811
    """R5-F2: the section, the reason and the retry are on screen, and nothing half-loaded is."""
    hosted["team"]["invites"].invite("sam-dev", "member", "aj")

    def fail(route):
        route.abort() if answer == "network" else route.fulfill(status=503, json={"error": "busy"})
    page = _panel(hosted, browser, lambda p: p.route("**/api/team/people", fail))
    assert "couldn't be loaded" in page.text_content("#people-stale") and page.is_visible("#people-title")
    assert not page.is_visible("#people-panel") and not page.is_visible("#invite")
    page.unroute("**/api/team/people")
    page.click("#people-retry")
    page.wait_for_selector('[aria-label="Remove sam-dev"]', state="visible")
    assert not page.is_visible("#people-stale")


@pytest.mark.parametrize("late", ["answer", "error"])
def test_a_late_older_answer_never_replaces_a_newer_one(hosted, browser, late):  # noqa: F811
    """R5-F3: two removals, and the first one's refresh comes back last."""
    for name in ("sam-dev", "kim-dev"):
        hosted["team"]["invites"].invite(name, "member", "aj")
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove kim-dev"]')
    held, older_request = [], page.evaluate("window.asked")

    def hold_first(route):
        if route.request.method == "GET" and not held:
            held.append(route)
        else:
            route.continue_()
    page.route("**/api/team/people", hold_first)
    page.click('[aria-label="Remove sam-dev"]')
    page.wait_for_selector("#people-done:has-text('sam-dev')")
    older = {"people": hosted["team"]["invites"].people(), "signin": {"github": True, "google": True}}
    assert page.is_visible('[aria-label="Remove kim-dev"]')
    page.click('[aria-label="Remove kim-dev"]')
    page.wait_for_selector('[aria-label="Remove kim-dev"]', state="detached")
    # The second refresh has been drawn, so the first one is certainly being held.
    held[0].fulfill(json=older) if late == "answer" else held[0].abort()
    _dealt_with(page, older_request)
    assert not page.query_selector("#people button") and not page.is_visible("#people-stale")


# ------------------------------------------- the review of #337 that passed it ---

def test_the_list_keeps_itself_up_to_date(hosted, browser):  # noqa: F811
    """N1: another administrator's invitation appears by itself, and unchanged rows are left alone."""
    invites = hosted["team"]["invites"]
    invites.invite("sam-dev", "member", "aj")
    page = _panel(hosted, browser)
    row = page.wait_for_selector('[aria-label="Remove sam-dev"]')
    assert "List last updated at" in page.text_content("#people-loaded")
    row.focus()
    _tick(page)
    assert row.evaluate("b => b.isConnected && b === document.activeElement")
    invites.invite("kim-dev", "member", "someone else")
    _tick(page)
    assert page.is_visible('[aria-label="Remove kim-dev"]')
    # QA on #347 (R1-F5): someone else's row appeared above it, was changed and went; this one never moved.
    invites.admit(7, "kim-dev")
    _tick(page)
    _remove(invites, "kim-dev", "someone else")
    _tick(page)
    assert page.inner_text("#people tr:first-child").startswith("sam-dev") and "removed" in page.inner_text("#people").lower()
    assert row.evaluate("b => b.isConnected && b === document.activeElement")
    page.route("**/api/team/people", lambda r: r.abort())
    _tick(page)
    assert page.is_visible("#people-stale")
    page.unroute("**/api/team/people")
    _tick(page)
    assert not page.is_visible("#people-stale")


@pytest.mark.parametrize("answer", ["lost", "unreadable"])
def test_a_change_whose_answer_is_lost_says_so_and_shows_what_was_saved(hosted, browser, answer):  # noqa: F811
    """N1 and N8."""
    page = _panel(hosted, browser)

    def lose(route):
        if route.request.method == "GET":
            return route.continue_()
        route.fetch()  # it reaches the server and is saved
        route.abort() if answer == "lost" else route.fulfill(status=200, body="<html>")
    page.route("**/api/team/people", lose)
    page.fill("#invite-login", "sam-dev")
    page.click("#invite button[type=submit]")
    page.wait_for_selector('[aria-label="Remove sam-dev"]')
    page.wait_for_selector("#people-error", state="visible")
    said = page.text_content("#people-error")
    assert "may or may not have been saved" in said and "up to date" in said
    assert not page.text_content("#people-done")


ROW = {"id": "x", "login": "kim-dev", "invited_as": "kim-dev", "role": "member", "via": "github", "status": "active",
       "last_seen": None}
ON = {"github": True, "google": True}


@pytest.mark.parametrize("body", [
    "<html>", "null", "[]", "{}", json.dumps({"people": [ROW]}), json.dumps({"people": {}, "signin": ON}),
    json.dumps({"people": [ROW, None], "signin": ON}),
    json.dumps({"people": [ROW, {**ROW, "role": "admin"}], "signin": ON}), json.dumps({"people": [ROW], "signin": {"github": True}}),
    *(json.dumps({"people": [{**ROW, **bad}], "signin": ON}) for bad in (
        {"id": None}, {"login": 5}, {"invited_as": None}, {"role": ""}, {"via": "other"}, {"status": "odd"},
        {"last_seen": "yesterday"}, {"last_seen": 1e300}, {"last_seen": False}, {"last_seen": []}, {"last_seen": -1},
        {"via": "constructor"}, {"via": ["github"]}, {"role": "owner"}, {"role": ["admin"]}))])
def test_an_unreadable_list_is_not_taken_for_an_up_to_date_one(hosted, browser, body):  # noqa: F811
    """N8, and QA on #347 (R1-F2): the rows and the time they were loaded stay as they were."""
    hosted["team"]["invites"].invite("sam-dev", "member", "aj")
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove sam-dev"]')
    page.evaluate("document.getElementById('people-loaded').textContent = 'as before'")
    page.route("**/api/team/people", lambda r: r.fulfill(status=200, body=body))
    _tick(page)
    assert page.text_content("#people-loaded") == "as before"
    assert page.is_visible("#people-stale") and page.is_visible('[aria-label="Remove sam-dev"]')


def test_a_list_on_screen_is_marked_when_its_page_is_gone(hosted, browser):  # noqa: F811
    """QA on #347 (R3-F4): "not found" means switched off only before a list was ever shown."""
    hosted["team"]["invites"].invite("sam-dev", "member", "aj")
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove sam-dev"]')
    page.route("**/api/team/people", lambda r: r.fulfill(status=404, json={"error": "not found"}))
    _tick(page)
    assert page.is_visible("#people-stale") and page.is_visible('[aria-label="Remove sam-dev"]')
    page.reload()
    page.wait_for_selector("#people-hint:has-text('switched off on this host')")
    assert not page.is_visible("#people-stale") and not page.is_visible("#people-panel")


@pytest.mark.parametrize("typed, kept", [(" @Sam-Dev ", "Sam-Dev"), ("Sam@Example.com", "sam@example.com")])
def test_a_name_the_server_tidied_up_is_still_the_one_that_was_invited(hosted, browser, typed, kept):  # noqa: F811
    """QA on #347 (R3-F5)."""
    page = _panel(hosted, browser)
    page.fill("#invite-login", typed)
    page.click("#invite button[type=submit]")
    page.wait_for_selector(f'[aria-label="Remove {kept}"]')
    assert page.text_content("#people-done") and not page.is_visible("#people-error")


@pytest.mark.parametrize("action, body", [
    ("remove", {"removed": "false"}), ("remove", {"removed": 1}), ("remove", {"login": "sam-dev", "role": "member"}),
    ("invite", {"removed": True}), ("invite", {"login": "kim-dev", "role": "admin"}), ("invite", {"login": 5, "role": "member"}),
    ("invite", {"login": "lee-dev", "role": "member"}),
    ("invite", None)])
def test_only_an_answer_to_the_change_that_was_asked_for_counts(hosted, browser, action, body):  # noqa: F811
    """QA on #347 (R2-F4)."""
    hosted["team"]["invites"].invite("sam-dev", "member", "aj")
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove sam-dev"]')
    page.route("**/api/team/people", lambda r: r.continue_() if r.request.method == "GET" else r.fulfill(json=body))
    if action == "remove":
        page.click('[aria-label="Remove sam-dev"]')
    else:
        page.fill("#invite-login", "kim-dev")
        page.click("#invite button[type=submit]")
    page.wait_for_selector("#people-error", state="visible")
    assert "may or may not have been saved" in page.text_content("#people-error")
    assert not page.text_content("#people-done")


def test_unlocking_with_the_password_loads_the_list(hosted, browser):  # noqa: F811
    """N8: the controls' first request failed, so the page asked for the password."""
    hosted["team"]["invites"].invite("sam-dev", "member", "aj")
    page = browser.new_page(reduced_motion="reduce")
    page.goto(hosted["base"] + "/login")
    page.fill("#token", PASSWORD)
    page.click("#submit")
    page.wait_for_url(hosted["base"] + "/")
    page.route("**/api/control", lambda r: r.abort())
    page.goto(hosted["base"] + "/admin")
    page.wait_for_selector("#login", state="visible")
    page.unroute("**/api/control")
    page.fill("#token", PASSWORD)
    page.click("#login-form button[type=submit]")
    page.wait_for_selector('[aria-label="Remove sam-dev"]', state="visible")


def test_nobody_is_shown_as_active_through_a_provider_that_is_off(hosted, browser):  # noqa: F811
    """N2 and QA's R6-F1."""
    invites = hosted["team"]["invites"]
    for name, account, provider in (("sam-dev", 1, "github"), ("kim@example.com", "2", "google")):
        invites.invite(name, "admin", "aj")
        invites.admit(account, name, provider)
    hosted["team"]["github"] = None
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove sam-dev"]')
    rows = {r.split("\t")[0]: r for r in page.inner_text("#people").splitlines() if "\t" in r}
    assert "github sign-in is off" in rows["sam-dev"].lower() and "active" not in rows["sam-dev"].lower()
    assert "active" in rows["kim@example.com"].lower()
    page.click('[aria-label="Remove sam-dev"]')
    page.wait_for_selector('[aria-label="Remove sam-dev"]', state="detached")


def test_a_removal_that_changed_nothing_says_so(hosted, browser):  # noqa: F811
    """N7: someone else had already removed them; the list's state is told truthfully."""
    invites = hosted["team"]["invites"]
    for name in ("sam-dev", "kim-dev"):
        invites.invite(name, "member", "aj")
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove kim-dev"]')
    _remove(invites, "sam-dev", "someone else")
    page.click('[aria-label="Remove sam-dev"]')
    page.wait_for_selector("#people-error", state="visible")
    said = page.text_content("#people-error")
    assert "nobody's access was changed" in said and "The list is up to date" in said
    assert not page.text_content("#people-done")
    _remove(invites, "kim-dev", "someone else")
    page.route("**/api/team/people", lambda r: r.abort() if r.request.method == "GET" else r.continue_())
    page.click('[aria-label="Remove kim-dev"]')
    page.wait_for_selector("#people-stale", state="visible")
    page.wait_for_selector("#people-error:has-text('kim-dev')")
    assert "up to date" not in page.text_content("#people-error")


def test_a_renamed_person_is_listed_under_both_names(hosted, browser):  # noqa: F811
    """N7."""
    invites = hosted["team"]["invites"]
    invites.invite("old-name", "member", "aj")
    invites.admit(1, "old-name")
    invites.admit(1, "new-name")
    page = _panel(hosted, browser)
    page.wait_for_selector('[aria-label="Remove new-name (invited as old-name)"]')


@pytest.mark.parametrize("github", [True, False])
def test_a_refused_address_is_explained(hosted, browser, github):  # noqa: F811
    """N7 and N9: GitHub is suggested only where it is on."""
    if not github:
        hosted["team"]["github"] = None
    page = browser.new_page(reduced_motion="reduce")
    page.goto(hosted["base"] + "/login?team=unproven&as=sam%40corp.test")
    page.wait_for_selector("#team-error", state="visible")
    said = page.text_content("#team-error")
    assert "sam@corp.test" in said and "isn't a Gmail or Google Workspace address" in said
    assert ("GitHub" in said) == github
