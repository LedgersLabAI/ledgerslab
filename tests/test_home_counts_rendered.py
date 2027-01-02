"""The home screen's pull request figures count all of GitHub, or say unknown (needs a browser)."""
import json
import time

import pytest

playwright = pytest.importorskip("playwright.sync_api")
from tests.test_jarvis_rendered import CHROME, dashboard  # noqa: E402,F401  (fixture)


@pytest.mark.skipif(not CHROME, reason="Chrome is not installed")
@pytest.mark.parametrize("pulls,unread,open_now,merged", [
    ({"open": 15}, False, "15", "3"), (None, False, "Unknown", "Unknown"),
    ({"open": 15}, True, "Unknown", "Unknown")])  # another project has never been read
def test_home_shows_the_whole_count_or_says_unknown(dashboard, pulls, unread, open_now, merged):  # noqa: F811
    base, cookie = dashboard
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_cookies([{"name": "ll_session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
        context.add_init_script("try { localStorage.setItem('jarvis.tour.done', '1'); localStorage.setItem('jarvis.intro', '1'); } catch (e) {}")
        page = context.new_page()

        def state(route):
            answer = route.fetch()
            body = answer.json()
            recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(body["now"] - 3600))
            for row in body["projects"]:
                if row.get("fetched_at"):
                    row["pulls"] = pulls and {**pulls, "merged": [recent] * 3}
            if unread:
                body["projects"].append({**body["projects"][0], "name": "Never read", "status": "unavailable",
                                         "fetched_at": None, "pulls": None})
            route.fulfill(response=answer, body=json.dumps(body))
        page.route("**/api/jarvis/state*", state)
        page.goto(base + "/#dashboard")
        for name, want in (("Pull requests", open_now), ("History", merged)):
            page.wait_for_function("([n, w]) => [...document.querySelectorAll('a,button')].some((e) => e.textContent.includes(n) && e.textContent.includes(w))",
                                   arg=[name, want], timeout=10000)
        browser.close()


@pytest.mark.skipif(not CHROME, reason="Chrome is not installed")
def test_a_pull_request_waiting_for_you_is_counted_and_listed(dashboard):  # noqa: F811
    from tests.test_qa_board_rendered import PROJECT
    base, cookie = dashboard
    board = {"status": "connected", "projects": [{"project": PROJECT, "status": "connected", "pulls": [
        {"number": 90, "title": "Waits for a person", "state": "person", "draft": False, "merge": "ready", "goes_to": "staging",
         "cost_usd": 1, "url": "https://github.com/x/y/pull/90"},
        {"number": 91, "title": "Still a draft", "state": "person", "draft": True, "merge": "draft", "goes_to": "staging",
         "cost_usd": 1, "url": "https://github.com/x/y/pull/91"}]}]}
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_cookies([{"name": "ll_session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
        context.add_init_script("try { localStorage.setItem('jarvis.tour.done', '1'); localStorage.setItem('jarvis.intro', '1'); } catch (e) {}")
        page = context.new_page()
        faults = []
        page.on("pageerror", lambda e: faults.append(str(e)))
        page.route("**/api/jarvis/qa*", lambda r: r.fulfill(json=board))
        page.goto(base + "/#/needs-you")
        page.wait_for_function("() => document.querySelector('#view').innerText.includes('Waits for a person')", timeout=10000)
        seen = page.evaluate("document.querySelector('#view').innerText")
        assert "Still a draft" not in seen
        page.goto(base + "/#/ledger")
        page.wait_for_timeout(500)
        assert faults == []
        browser.close()
