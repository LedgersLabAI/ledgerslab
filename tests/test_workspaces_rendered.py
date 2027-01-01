"""A customer's own page in a real browser (#447). Skipped without Playwright
and Chrome, like test_team_rendered.py. Nothing is sent anywhere."""
import pytest

from tests.test_team_rendered import browser  # noqa: F401  (fixture)
from tests.test_workspaces import _sign_up, _through, site  # noqa: F401  (fixture)

pytest.importorskip("playwright.sync_api")


def _open(site, browser, who, width=1280):  # noqa: F811
    context = browser.new_context(reduced_motion="reduce", viewport={"width": width, "height": 800})
    name, _, value = who["Cookie"].partition("=")
    context.add_cookies([{"name": name, "value": value, "url": site.base}])
    page, faults = context.new_page(), []
    page.on("pageerror", lambda e: faults.append(str(e)))
    page.faults = faults
    page.goto(site.base + "/")
    return page


@pytest.mark.parametrize("width", [1280, 390])
def test_connect_choose_and_see_your_repositories(site, browser, width):  # noqa: F811
    lee = _sign_up(site, "55~lee@example.com")
    page = _open(site, browser, lee, width)
    page.wait_for_selector("#connect", state="visible")
    assert page.inner_text("#who") == "lee@example.com"
    assert not page.is_visible("#choose") and not page.is_visible("#repositories")
    _through(site, "/auth/github/link", "code-sam", lee)
    page.goto(site.base + "/?github=connected")
    page.wait_for_selector("#repositories li:has-text('acme/app')")
    assert page.inner_text("#repositories li") == "acme/app\nPrivate · connected"
    assert "Connected as sam-ledgerslab" in page.inner_text("#github-note") and not page.is_visible("#connect")
    assert page.get_attribute("#choose", "href").startswith("https://github.com/apps/")
    assert page.url == site.base + "/" and not page.is_visible("#notice")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth") and page.faults == []


def test_a_failure_says_so_and_offers_the_next_step(site, browser):  # noqa: F811
    site.world.status = 401
    page = _open(site, browser, _sign_up(site))
    page.wait_for_selector("#notice:has-text('expired')")
    page.wait_for_selector("#connect", state="visible")
    assert not page.is_visible("#check") and page.faults == []


def test_sign_in_says_what_signing_up_gives(site, browser):  # noqa: F811
    page = browser.new_page(reduced_motion="reduce")
    page.goto(site.base + "/login")
    page.wait_for_selector("#team-note:has-text('workspace of your own')")
    assert not page.is_visible("#token")
    page.click("#as-admin")
    assert page.is_visible("#token") and not page.is_visible("#as-admin")


def test_a_repository_in_another_workspace_is_not_called_connected(site, browser):  # noqa: F811
    site.world.admins["alex-dev"] = {"Acme/App"}
    for who in (_sign_up(site), _sign_up(site, "code-alex")):
        page = _open(site, browser, who)
        page.wait_for_selector("#repositories li")
    assert "Already in another workspace" in page.inner_text("#repositories")
    assert "Another workspace" in page.inner_text("#repositories-note")
    assert "done" not in (page.get_attribute("#step-repositories", "class") or "")
