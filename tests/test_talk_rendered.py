"""Talking to Quadrahelm in a real browser: what a "yes" agrees to, late answers and the microphone.

Independent QA of #358 found these by reading; each test is its failing case. Local
server, invented answers and a pretend microphone: nothing is sent anywhere. Needs
Playwright and Chrome, and is skipped where either is absent.
"""
import json

import pytest

from tests.test_jarvis_rendered import CHROME, dashboard, playwright  # noqa: F401  (dashboard is a fixture)

pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed")

START = """
localStorage.setItem('jarvis.tour.done', '1');
localStorage.setItem('jarvis.prefs', JSON.stringify({intro: false}));
window.opened = [];
const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
navigator.mediaDevices.getUserMedia = async (c) => { const s = await real(c); window.opened.push(s); return s; };
// A sound system slow to start, as on a phone.
const resume = AudioContext.prototype.resume;
AudioContext.prototype.resume = function () { return new Promise((r) => setTimeout(r, 300)).then(() => resume.call(this)); };
let first = true; const state = Object.getOwnPropertyDescriptor(BaseAudioContext.prototype, 'state');
Object.defineProperty(BaseAudioContext.prototype, 'state', {get() { const t = this.madeAt = this.madeAt || performance.now(); return performance.now() - t < 250 ? 'suspended' : state.get.call(this); }});
"""
OPEN = "() => window.opened.filter((s) => s.getTracks().some((t) => t.readyState === 'live')).length"


@pytest.fixture
def page(dashboard):  # noqa: F811
    base, cookie = dashboard
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True, args=[
            "--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_cookies([{"name": "ll_session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
        context.add_init_script(START)
        page = context.new_page()
        page.confirmed = []

        def state(route):
            answer = route.fetch()
            body = answer.json()
            body["voice"] = {**body.get("voice", {}), "provider": "elevenlabs"}
            route.fulfill(response=answer, body=json.dumps(body))

        def confirm(route):
            page.confirmed.append(route.request.post_data_json)
            route.fulfill(json={"ok": True, "message": "Done."})

        page.route("**/api/jarvis/state*", state)
        page.route("**/api/jarvis/confirm", confirm)
        page.route("**/api/jarvis/voice/**", lambda r: r.fulfill(json={"text": ""}))
        page.goto(base + "/#dashboard")
        page.wait_for_selector("#ask-text", state="attached")
        page.wait_for_timeout(800)
        yield page
        browser.close()


def proposal(name):
    return {"token": name, "id": name, "action": "pause", "summary": f"Do {name}", "expires_at": 9999999999}


def type_in(page, text):
    page.evaluate("(t) => { document.getElementById('ask-text').value = t; document.getElementById('ask').requestSubmit(); }", text)


def answers(page, replies):
    held = {}

    def command(route):
        said = route.request.post_data_json["text"]
        held[said] = route
        reply = replies[said]
        if reply is not None:
            route.fulfill(json={"ui": [], **reply})
    page.route("**/api/jarvis/command", command)
    return held


def test_a_yes_to_a_later_question_never_confirms_an_earlier_proposal(page):
    answers(page, {"pause #12": {"reply": "Shall I pause 12?", "proposal": proposal("P1")},
                   "can you export a PDF?": {"reply": "I can't yet. Would you like the agents to build that?"},
                   "yes": {"reply": "All right."}})
    for said in ("pause #12", "can you export a PDF?", "yes"):
        type_in(page, said)
        page.wait_for_timeout(300)
    assert page.confirmed == []


def test_a_yes_straight_after_a_proposal_still_confirms_it(page):
    answers(page, {"pause #12": {"reply": "Shall I pause 12?", "proposal": proposal("P1")}})
    type_in(page, "pause #12")
    page.wait_for_timeout(300)
    type_in(page, "yep")
    page.wait_for_timeout(300)
    assert len(page.confirmed) == 1


def test_a_late_answer_neither_replaces_a_newer_one_nor_acts(page):
    held = answers(page, {"pause #12": None, "resume #15": {"reply": "Shall I resume 15?", "proposal": proposal("P2")}})
    type_in(page, "pause #12")
    page.wait_for_timeout(200)
    type_in(page, "resume #15")
    page.wait_for_timeout(300)
    held["pause #12"].fulfill(json={"reply": "Shall I pause 12?", "proposal": proposal("P1"), "ui": [{"do": "open", "page": "agents"}]})
    page.wait_for_timeout(300)
    assert "agents" not in page.evaluate("() => location.hash")
    type_in(page, "yes")
    page.wait_for_timeout(300)
    assert len(page.confirmed) == 1 and "P2" in json.dumps(page.confirmed) and "P1" not in json.dumps(page.confirmed)


def test_a_double_tap_opens_one_microphone_and_leaving_closes_it(page):
    page.evaluate("() => { document.getElementById('orb-btn').click(); setTimeout(() => document.getElementById('orb-btn').click(), 120); }")
    page.wait_for_timeout(1500)
    assert page.evaluate("() => window.opened.length") == 1 == page.evaluate(OPEN)
    page.evaluate("() => window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    page.wait_for_timeout(200)
    assert page.evaluate(OPEN) == 0


def test_leaving_while_the_microphone_is_opening_leaves_none_open(page):
    page.evaluate("() => { document.getElementById('orb-btn').click(); setTimeout(() => window.dispatchEvent(new PageTransitionEvent('pagehide')), 120); }")
    page.wait_for_timeout(1500)
    assert page.evaluate(OPEN) == 0
