"""Sign-in and the People panel in a real browser (QA on #337, fourth review).

It needs Playwright and Chrome and is skipped where either is absent (CI
installs neither), like test_jarvis_rendered.py: a check for reviewers, not a
CI gate. The server is local and nothing is sent anywhere.
"""
import shutil

import pytest

from tests.test_hosting import PASSWORD
from tests.test_team import hosted  # noqa: F401  (a fixture)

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


def _panel(hosted, browser, before_admin=None):  # noqa: F811
    page = browser.new_page(reduced_motion="reduce")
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
    page.click("#people-retry")  # still unreachable: the warning stays
    page.wait_for_timeout(300)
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
    held = []

    def hold_first(route):
        if route.request.method == "GET" and not held:
            held.append((route, route.fetch()))
        else:
            route.continue_()
    page.route("**/api/team/people", hold_first)
    page.click('[aria-label="Remove sam-dev"]')
    page.wait_for_selector("#people-done:has-text('sam-dev')")
    page.wait_for_timeout(300)
    assert held and page.is_visible('[aria-label="Remove kim-dev"]')
    page.click('[aria-label="Remove kim-dev"]')
    page.wait_for_selector('[aria-label="Remove kim-dev"]', state="detached")
    route, older = held[0]
    route.fulfill(response=older) if late == "answer" else route.abort()
    page.wait_for_timeout(300)
    assert not page.query_selector("#people button") and not page.is_visible("#people-stale")
