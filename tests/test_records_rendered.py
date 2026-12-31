"""Ready to merge, New task and the drill-down to one record, in a real browser on made-up answers.

Needs Playwright and Chrome and is skipped where either is absent, like tests/test_jarvis_rendered.py. Nothing
leaves this machine: the server is local, and the QA and spending answers are intercepted.
"""
import json

import pytest

from tests.test_jarvis import PROJECT
from tests.test_jarvis_rendered import CHROME, dashboard  # noqa: F401  (fixture)

playwright = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed; the rendered page is checked where it is")


def pull(number, state, merge, **more):
    return {"number": number, "title": f"Change {number}", "url": f"https://github.com/x/y/pull/{number}", "draft": False,
            "updated_at": 1.8e9, "state": state, "merge": merge, "goes_to": "staging", "last_verdict": None, "rounds": 1,
            "vendor": "openai", "model": "openai/x", "reviewed_at": 1.8e9, "findings": None, "person_decides": False,
            "cost_usd": None, **more}


CALL = {"id": "7", "ts": 1.8e9, "project": "p", "task": "", "model": "openrouter/openai/x", "agent": None, "function": None,
        "status": "settled", "outcome": None, "actual_usd": 0.5, "reserved_usd": 0.5, "estimated": True,
        "input_tokens": None, "output_tokens": None, "seconds": None}


@pytest.fixture
def page(dashboard):  # noqa: F811
    base, cookie = dashboard
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": 1280, "height": 860})
        context.add_cookies([{"name": "ll_session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
        context.add_init_script("try { localStorage.setItem('jarvis.tour.done', '1'); sessionStorage.setItem('jarvis.intro', '1'); } catch (e) {}")
        page = context.new_page()
        page.faults = []
        page.on("pageerror", lambda e: page.faults.append(str(e)))
        qa = {"status": "connected", "projects": [{"project": PROJECT, "status": "connected", "pulls": [
            pull(1, "passed", "ready"), pull(2, "person", "blocked", goes_to="live"), pull(3, "changes", None), pull(4, "unknown", None)]}]}
        page.route("**/api/jarvis/qa*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(qa)))
        page.route("**/api/control/calls*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"status": "connected", "window": "week", "total": 1, "calls": [CALL]})))
        page.base = base
        yield page
        assert page.faults == []
        browser.close()


def text(page, want):
    page.wait_for_function("(w) => document.querySelector('#view').innerText.includes(w)", arg=want, timeout=10000)
    return page.evaluate("document.querySelector('#view').innerText")


def test_ready_to_merge_lists_only_what_qa_finished_and_merges_nowhere_but_github(page):
    page.goto(page.base + "/#/merge")
    seen = text(page, "#1 Change 1")
    assert "#2 Change 2" in seen and "#3 Change 3" not in seen and "couldn’t be read for 1 pull request" in seen
    assert seen.count("ready for you") == 1 and "the live version" in seen and "unknown" in seen      # the cost isn't invented
    links = page.evaluate("[...document.querySelectorAll('#view a.go')].map((a) => a.href)")
    assert links == ["https://github.com/x/y/pull/1", "https://github.com/x/y/pull/2"]


def test_a_new_task_asks_first_and_carries_its_limit(page):
    page.goto(page.base + "/#/newtask")
    assert "unknown" in text(page, "Takes about")                                                    # too few past jobs to say
    page.fill("#task-what", "Make the sign-in page load faster.")
    page.fill("#task-cap", "2")
    with page.expect_request("**/api/jarvis/*", timeout=10000) as sent:
        page.evaluate("document.querySelector('#view form button').click()")
    assert "with a limit of $2" in sent.value.post_data
    page.wait_for_function("() => document.body.innerText.includes('It may spend at most $2.')", timeout=10000)


def test_every_list_leads_down_to_the_original_record(page):
    page.goto(page.base + "/#/log")
    text(page, "#34")
    page.evaluate("document.querySelector('#view a.feed-row').click()")
    assert '"kind"' in text(page, "Original record") and "#/record/event/" in page.url
    page.evaluate("document.querySelector('#view a.drow').click()")                                  # and across to its task
    page.wait_for_function("() => location.hash.startsWith('#/tasks/34')", timeout=10000)
    page.goto(page.base + "/#/calls")
    assert "about $0.50" in text(page, "1 call")                                                     # an estimate says so
    page.evaluate("document.querySelector('#view a.drow').click()")
    assert "not reported" in text(page, "Original record")
    page.goto(page.base + "/#/record/event/gone")
    text(page, "older than what I keep")
