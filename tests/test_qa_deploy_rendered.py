"""The whole way through the QA page in a real browser, against the host's real routes and a
pretend GitHub: the card, the four steps, a result with its cost, and each trouble with its
button. Needs Playwright and Chrome, and is skipped where either is absent.
"""
import os
import re

import pytest

from runtime import qa_board, qa_progress
from runtime import qa_deploy_run as run
from tests.test_jarvis_rendered import CHROME
from tests.test_qa_deploy import LAB, LAYER, REPO, SECRET, pem, pull, share, site, world  # noqa: F401  fixtures

SHOTS = os.environ.get("QA_SHOTS", "")       # a folder for pictures of the way through, when somebody wants them
playwright = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed; the rendered page is checked where it is")


@pytest.fixture
def page(site, world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(qa_board, "REFRESH_SECONDS", 0)
    world.missions.app_slug, world.missions.install_url = "quadrahelm", "https://github.com/apps/quadrahelm/installations/new"
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1440, "height": 950}, device_scale_factor=2 if SHOTS else 1)
        context.add_cookies([{"name": "ll_session", "value": site.cookie, "domain": "127.0.0.1", "path": "/"}])
        context.add_init_script("try { localStorage.setItem('jarvis.tour.done', '1'); localStorage.setItem('jarvis.intro', '1'); } catch (e) {}")
        tab, faults = context.new_page(), []
        tab.set_default_timeout(15000)
        tab.on("pageerror", lambda e: faults.append(str(e)))
        tab.goto(site.base + "/#/agents")
        yield tab
        assert faults == []
        browser.close()


def press(page, name):
    page.get_by_role("button", name=name, exact=True).click()


def runs(site, world, n, env=None):  # noqa: F811
    """One run of the workflow, heard by the host as it really is."""
    import json
    where = {"GITHUB_RUN_ID": str(1000 + n), "GITHUB_JOB": "qa-deployed", "LEDGERSLAB_TOWER_INGEST_URL": "https://x/",
             "LEDGERSLAB_TOWER_INGEST_SECRET": "s" * 32}

    def post(method, url, headers, body, timeout):
        qa_progress.store(site.ledger, json.loads(body))
        return 200, b""
    with qa_progress.reporting(where, 3000, post):
        return run.run_all({**LAYER, "LEDGERSLAB_REPOSITORY": LAB, **(env or {})}, world.orders(), world.app, policy=share(100.0),
                           secret=SECRET, state=str(world.tmp / f"r{n}.db"), halted=lambda: False, transport=world.layer)


def deploy(page, one=False):
    page.click(".qd-card a")
    page.wait_for_selector("text=GitHub is connected")
    press(page, "Next: choose repositories")
    page.set_viewport_size({"width": 320, "height": 700})
    assert page.evaluate("(() => { const s = document.querySelector('.qd-steps'); return s.scrollWidth <= s.clientWidth; })()")
    page.set_viewport_size({"width": 1440, "height": 950})
    page.locator(f'.qd-repo:has-text("{REPO}") label.cg-check').click()
    page.wait_for_selector(".qd-detail select")
    press(page, "Next")
    page.wait_for_selector("text=Most it can spend")
    if one:
        page.click("text=Try one first")
    press(page, "Next")
    page.wait_for_selector("text=At most $20.00 a week.")
    press(page, "Deploy QA")
    page.wait_for_selector(".qd-dep")


def reload(page):
    page.reload()
    page.wait_for_selector(".qd-dep")


def test_from_the_card_to_a_result_and_each_trouble_has_its_button(page, site, world):  # noqa: F811
    deploy(page)
    assert runs(site, world, 1)[REPO][0]["status"].startswith("reviewed: qa:pass")
    reload(page)
    page.wait_for_selector(".qd-result")
    assert "#3 Change 3" in page.inner_text(".qd-result") and "$0.01" in page.inner_text(".qd-result")

    runs(site, world, 2, {"AJ_LLM_LAYER_KEY": ""})
    reload(page)
    page.wait_for_selector(".qd-why:has-text('LLM Layer isn’t set up')")
    assert page.locator(".qd-why button").inner_text() == "Try again"

    world.at += 1
    world.deploy(per_pr_usd=0.01, weekly_usd=0.01)
    runs(site, world, 3)
    reload(page)
    page.wait_for_selector(".qd-why:has-text('weekly limit is reached')")
    assert page.locator(".qd-why button").inner_text() == "Change the limit"

    world.gh.installed = False
    world.missions.sync("op")
    reload(page)
    page.wait_for_selector(".qd-why:has-text('no longer connected')")
    assert page.locator(".qd-why a.btn").inner_text() == "Connect it again"


def test_a_change_to_a_trial_stays_a_trial_until_the_operator_says_otherwise(page, world):  # noqa: F811
    world.gh.pulls[4] = pull(4, head="c" * 40)
    deploy(page, one=True)
    tried = world.orders().now()[REPO]["only"]
    assert tried in (3, 4)

    def to_limits(button):
        page.locator(".qd-dep").get_by_role("button", name=button, exact=True).click()
        page.wait_for_selector(".qd-detail select")
        press(page, "Next")
        page.wait_for_selector("text=Most it can spend")
    to_limits("Change")
    assert page.is_checked("input[value=one]")
    page.get_by_label("On each pull request ($)").fill("2")
    press(page, "Next")
    page.wait_for_selector(f"text=Only #{tried}")
    press(page, "Deploy QA")
    page.wait_for_selector(".qd-dep:has-text('$2.00 each')")
    now = world.orders().now()[REPO]
    assert now["only"] == tried and now["per_pr_usd"] == 2

    del world.gh.pulls[tried]                             # it was merged: nothing wider starts by itself
    to_limits("Change")
    assert not page.is_checked("input[value=one]") and not page.is_checked("input[value=all]")
    press(page, "Next")
    assert re.search("isn’t open any more", page.inner_text(".qd-bad[role=alert]"))

    page.goto(page.url.split("#")[0] + "#/agents/qa")
    page.wait_for_selector(".qd-dep")
    to_limits("Run on every pull request")
    assert page.is_checked("input[value=all]")


def say(page, text):
    if not page.locator("#ask-text").is_visible():
        page.get_by_role("button", name="Type", exact=True).first.click()
    page.fill("#ask-text", text)
    page.press("#ask-text", "Enter")


def test_asked_for_in_words_it_deploys_on_one_yes_or_opens_the_step_it_needs(page, site, world):  # noqa: F811
    page.goto(site.base + "/#/dashboard")
    say(page, "connect to my app repository")
    page.wait_for_selector("text=at most $3")
    page.wait_for_timeout(300)
    assert world.gh.orders == []
    if SHOTS:
        page.screenshot(path=SHOTS + "/1-asked.png")
    press(page, "Yes, go ahead")
    page.wait_for_selector("text=QA is deployed to acme/app")
    assert world.host.status()["deployments"][0]["only"] == 3
    world.at += 1
    world.host.set_state(REPO, "removed", "op")
    world.at += 1
    say(page, "run QA on app and fix what it finds")
    page.wait_for_selector(".qd-detail select")
    assert page.evaluate("location.hash") == "#/agents/qa?step=2&repo=acme%2Fapp"
    assert page.locator(f'.qd-repo:has-text("{REPO}") input[type=checkbox]').is_checked()
    press(page, "Next")
    page.wait_for_selector("text=Most it can spend")
    if SHOTS:
        page.screenshot(path=SHOTS + "/2-step.png")
