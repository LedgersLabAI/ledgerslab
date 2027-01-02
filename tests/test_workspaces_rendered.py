"""A customer's own page in a real browser (#447). Skipped without Playwright
and Chrome, like test_team_rendered.py. Nothing is sent anywhere."""
import pytest

from runtime.workspaces import Workspaces
from tests.test_team import hosted  # noqa: F401  (fixture)
from tests.test_team_rendered import _panel, browser  # noqa: F401  (fixture)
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
    for step in ("#step-choose", "#step-repositories"):
        assert "done" not in (page.get_attribute(step, "class") or "")


def test_an_administrator_turns_a_customers_agents_on(hosted, browser, tmp_path):  # noqa: F811
    team = hosted["team"]
    team.update(workspaces=Workspaces(str(tmp_path / "workspaces.db")))
    team["invites"].admit(501, "sam-customer", signup=True)
    workspace = team["workspaces"].of({"via": "github", "id": 501})
    page = _panel(hosted, browser)
    assert "Only people listed here can sign in" in page.inner_text("#people-hint")
    team["signup"] = True
    page.reload()
    page.wait_for_selector("#people-hint:has-text('Anyone can sign up')")
    page.evaluate("window.confirm = (text) => { window.question = text; return false; }")
    page.click("#people button[aria-label='Off · turn on agents for sam-customer']")
    assert "You pay" in page.evaluate("window.question") and not team["workspaces"].may_run(workspace)
    page.evaluate("window.confirm = () => true")
    page.click("#people button[aria-label='Off · turn on agents for sam-customer']")
    page.wait_for_selector("#people-done:has-text('Agents are on for sam-customer.')")
    page.wait_for_selector("#people button[aria-label='On · turn off agents for sam-customer']")
    assert team["workspaces"].may_run(workspace)
    page.locator("#people-block").screenshot(path="/tmp/people.png")


@pytest.mark.parametrize("query, says", [
    ("team=not-invited&via=github&as=sam", "ask them for a new invitation"),
    ("team=unproven&as=sam@example.com", "Gmail or Google Workspace address, or a GitHub account"),
])
def test_a_refused_sign_up_says_what_to_do(site, browser, query, says):  # noqa: F811
    page = browser.new_page(reduced_motion="reduce")
    page.goto(site.base + "/login?" + query)
    page.wait_for_selector(f"#team-error:has-text('{says}')")


def test_the_page_says_whether_agents_are_on_and_what_is_missing(site, browser):  # noqa: F811
    sam = _sign_up(site)
    page = _open(site, browser, sam)
    page.wait_for_selector("#repositories-note:has-text('turned off for your workspace')")
    spaces = site.team["workspaces"]
    spaces.set_agents(spaces.of({"via": "github", "id": 101}), True, "aj")
    site.missions.install_url = None
    page.reload()
    page.wait_for_selector("#repositories-note:has-text('Agents are turned on for your workspace')")
    assert "available here yet" in page.inner_text("#choose-note") and not page.is_visible("#choose")
