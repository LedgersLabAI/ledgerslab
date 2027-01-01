"""A customer's own page in a real browser, against the real routes (tests/test_qa_customers.py) and a
pretend GitHub: from connected to a result, by pressing and by asking. Skipped without Playwright and Chrome."""
import json
import os

import pytest

from runtime import qa_board
from tests.test_jarvis_rendered import CHROME
from tests.test_qa_customers import ANN, site  # noqa: F401  fixtures
from tests.test_qa_deploy import REPO, pem, world  # noqa: F401  fixtures

playwright = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed; the rendered page is checked where it is")
SHOTS = os.environ.get("QA_SHOTS", "")


@pytest.fixture
def page(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(qa_board, "REFRESH_SECONDS", 0)
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2 if SHOTS else 1,
                                      extra_http_headers={"X-Who": "ann"}, reduced_motion="reduce")
        tab, faults = context.new_page(), []
        tab.set_default_timeout(15000)
        tab.on("pageerror", lambda e: faults.append(str(e)))
        # Sign-up and the workspace are tested in test_workspaces; here Ann has connected one repository.
        mine = {"workspace": ANN, "agents": True, "checked_at": 1, "install_url": "https://github.com/apps/quadrahelm/installations/new",
                "github": {"available": True, "login": "ann"}, "repositories": [{"repository": REPO, "private": True, "yours": True}]}
        tab.route("**/api/workspace*", lambda r: r.fulfill(json=mine))
        tab.route("**/api/workspace/refresh", lambda r: r.fulfill(json=mine))
        tab.route("**/api/team/me", lambda r: r.fulfill(json={"login": "ann@example.com"}))
        tab.goto(site.base + "/")
        yield tab
        assert faults == []
        browser.close()


def press(page, name):
    page.get_by_role("button", name=name, exact=True).click()


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_a_customer_deploys_qa_from_their_own_page_and_reads_the_result(page, world):  # noqa: F811
    page.wait_for_selector("#agents .qd-card")
    page.click(".qd-card a")
    page.wait_for_selector("text=GitHub is connected")
    may = page.inner_text(".qd-may")
    assert "push to your repositories" in may and "Push a fix" not in may
    press(page, "Next: choose repositories")
    page.locator(f'.qd-repo:has-text("{REPO}") label.cg-check').click()
    page.wait_for_selector(".qd-detail select")
    press(page, "Next")
    page.wait_for_selector("text=Most it can spend")
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert fits(page)
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/customer-limits-{width}.png", full_page=True)
    press(page, "Next")
    page.wait_for_selector("text=At most $20.00 a week.")
    assert world.gh.orders == []
    press(page, "Deploy QA")
    page.wait_for_selector(".qd-dep")
    assert world.host.records(fresh=True)[REPO]["workspace"] == ANN
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass")
    page.reload()
    page.wait_for_selector(".qd-result:has-text('#3')")
    assert "LLM Layer" not in page.inner_text("#agents") and "administrator" not in page.inner_text("#agents")
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert fits(page)
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/customer-page-{width}.png", full_page=True)


def test_a_customer_starts_qa_by_asking(page, world):  # noqa: F811
    page.wait_for_selector("#ask-text")
    page.fill("#ask-text", "run QA on my app repository")
    press(page, "Send")
    page.wait_for_selector("#ask-reply:has-text('Shall I proceed?')")
    assert world.gh.orders == []
    press(page, "Yes, go ahead")
    page.wait_for_selector(".qd-dep")
    assert world.host.records(fresh=True)[REPO]["only"] == 3
    page.fill("#ask-text", "turn on the emergency stop")
    press(page, "Send")
    page.wait_for_selector("#ask-reply:has-text('I can connect a GitHub repository')")


def test_the_answer_carries_its_questions_id(page):
    asked = []

    def answer(route):
        asked.append(route.request.post_data_json)
        route.fulfill(json={"reply": "Which repository should QA check?", "question": f"q{len(asked)}", "ui": [], "proposal": None})
    page.route("**/api/jarvis/qa/ask", answer)
    for text in ("pause QA on app", "acme"):
        page.fill("#ask-text", text)
        press(page, "Send")
        page.wait_for_function("() => document.querySelector('#ask-text').value === ''")
        page.wait_for_timeout(300)
    assert asked[1]["recent"][-1]["question"] == "q1"


def test_the_agents_stay_hidden_until_there_is_something_to_run(page):
    page.wait_for_selector("#agents .qd-card")
    page.evaluate("document.querySelector('#agents').hidden = true")
    assert not page.is_visible("#agents")
