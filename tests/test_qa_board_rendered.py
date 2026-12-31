"""The QA reviews page's filter chips in a real browser (QA on #350, rounds 2 and 3).

It needs Playwright and Chrome and is skipped where either is absent (CI
installs neither), like test_jarvis_rendered.py. The chips' links are also
checked by watch_live.test.js, which CI does run. The server is local and the
answer is made up: nothing is sent anywhere.
"""
import json

import pytest

from tests.test_jarvis import PROJECT
from tests.test_jarvis_rendered import CHROME, dashboard, playwright  # noqa: F401  (dashboard is a fixture)

ROW = {"draft": False, "url": "https://github.com/example/app/pull/1", "updated_at": None, "last_verdict": None,
       "rounds": 1, "vendor": "openai", "model": None, "reviewed_at": None,
       "findings": {"blocking": 1, "other": 1}, "person_decides": False, "cost_usd": 0.1}
STATES = ("changes", "changes", "passed", "advisory", "person", "outdated", "not_reviewed")


@pytest.mark.skipif(not CHROME, reason="Chrome is not installed; the rendered page is checked where it is")
def test_each_chip_filters_the_rows_and_is_kept_in_the_address(dashboard):  # noqa: F811
    base, cookie = dashboard
    answer = json.dumps({"signatures": "checked", "now": 0, "projects": [
        {"project": PROJECT, "status": "connected", "read_at": 0, "complete": True, "waiting": 0, "unread": 0,
         "pulls": [{**ROW, "number": n, "title": f"Change {n}", "state": s} for n, s in enumerate(STATES, 1)]}]})
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1440, "height": 950})
        context.add_cookies([{"name": "ll_session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
        context.add_init_script("try { localStorage.setItem('jarvis.tour.done', '1'); sessionStorage.setItem('jarvis.intro', '1'); } catch (e) {}")
        page = context.new_page()
        page.route("**/api/jarvis/qa*", lambda r: r.fulfill(status=200, content_type="application/json", body=answer))
        page.goto(base + "/#/qa")
        rows = page.locator("tbody a.gh")
        for label, key, count in (("Changes needed", "changes", 2), ("Passed", "passed", 2),
                                  ("No verdict on this version", "waiting", 3), ("All open", "all", 7)):
            page.locator(".chips[aria-label=Filters] a", has_text=label).click()
            page.wait_for_selector(f".chips[aria-label=Filters] a.on:has-text('{label}')")
            playwright.expect(rows).to_have_count(count)
            assert page.url.endswith(f"#/qa?f={key}")
        browser.close()
