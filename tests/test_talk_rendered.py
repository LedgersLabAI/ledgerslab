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
        page.confirmed, page.base = [], base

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
    page.evaluate("() => { document.getElementById('mic').click(); setTimeout(() => document.getElementById('mic').click(), 120); }")
    page.wait_for_timeout(1500)
    assert page.evaluate("() => window.opened.length") == 1 == page.evaluate(OPEN)
    page.evaluate("() => window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    page.wait_for_timeout(200)
    assert page.evaluate(OPEN) == 0


def test_leaving_while_the_microphone_is_opening_leaves_none_open(page):
    page.evaluate("() => { document.getElementById('mic').click(); setTimeout(() => window.dispatchEvent(new PageTransitionEvent('pagehide')), 120); }")
    page.wait_for_timeout(1500)
    assert page.evaluate(OPEN) == 0


@pytest.mark.parametrize("route, words", [
    ("replay", "Claude started build #34"), ("ledger", "no change merged in 7 days"), ("tasks", "$0.00")])
def test_a_screen_opened_by_its_own_address_fills_in_once_the_data_arrives(page, route, words):
    page.goto("about:blank")
    page.goto(page.base + "/#/" + route)
    page.wait_for_function("(w) => document.getElementById('view').innerText.includes(w)", arg=words, timeout=9000)
    assert "Nothing recorded yet" not in page.inner_text("#view")


def test_plain_orders_work_without_a_model(page):
    page.unroute("**/api/jarvis/state*")
    for said, seen in (("bye", "Bye for now"), ("use Claude", "No AI model is connected"), ("show me task 34", "Here's task 34")):
        type_in(page, said)
        page.wait_for_function("(w) => document.getElementById('it').textContent.includes(w)", arg=seen, timeout=5000)
    assert "#/tasks/34" in page.url
    type_in(page, "take the tour")
    page.wait_for_selector(".tour-card")


@pytest.mark.parametrize("width", [390, 1440])
def test_a_long_title_wraps_instead_of_running_under_close(page, width):
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(page.base + "/#/tasks")
    page.wait_for_selector("#win:not([hidden])")
    page.evaluate("() => { document.getElementById('page-title').textContent = 'QA run ' + 'LongRunIdentifier_'.repeat(4); }")
    assert page.evaluate("() => { const t = document.getElementById('page-title'); return t.scrollWidth <= t.clientWidth + 1; }")


def test_a_browser_that_cannot_record_says_so_and_closes_the_microphone(page):
    page.evaluate("() => { window.MediaRecorder = class { constructor() { throw new Error('unsupported'); } }; }")
    page.locator("#foot button", has_text="Talk").first.click()
    page.wait_for_function("() => document.body.textContent.includes(\"This browser can't record sound\")", timeout=8000)
    assert page.evaluate("() => window.opened.length") == 1
    assert page.evaluate(OPEN) == 0


def test_drop_downs_keep_the_field_colour_and_draw_their_own_arrow(page):
    page.goto(page.base + "/#missions")
    page.wait_for_selector(".ms-field select")
    look = page.evaluate("() => { const s = getComputedStyle(document.querySelector('.ms-field select')); return [s.appearance, s.backgroundImage.includes('gradient'), parseFloat(s.paddingRight) >= 24]; }")
    assert look == ["none", True, True]


@pytest.mark.parametrize("via,known,held_by,name", [
    ("google", False, None, ""),               # a name left in a shared browser is not this person's
    ("password", False, None, "Zed"),          # the shared password's memory takes in what the browser knew
    ("password", False, "someone-else", ""),
    ("google", True, "someone-else", "Priya")])
def test_a_name_left_in_the_browser_never_becomes_another_persons(page, via, known, held_by, name):
    sent = []

    def me(route):
        if route.request.method == "POST":
            sent.append(route.request.post_data_json)
        route.fulfill(json={"name": "Priya" if known else "", "sound": "", "look": "", "facts": [], "known": known,
                            "via": via, "login": None, "tag": "mine"})
    page.route("**/api/jarvis/me", me)
    page.context.add_init_script("localStorage.setItem('jarvis.prefs', JSON.stringify({intro: false, callMe: 'Zed', meOf: %s}))" % json.dumps(held_by))
    page.reload()
    page.wait_for_function("() => JSON.parse(localStorage.getItem('jarvis.prefs')).meOf === 'mine'")
    page.wait_for_timeout(300)
    assert page.evaluate("() => JSON.parse(localStorage.getItem('jarvis.prefs')).callMe") == name
    assert [s["name"] for s in sent if s.get("name")] == (["Zed"] if via == "password" and not held_by else [])


def test_single_calls_opens_by_name_and_home_asks_before_acting(page):
    type_in(page, "open single calls")
    page.wait_for_function("() => location.hash === '#/calls'")
    page.evaluate("() => { location.hash = '#/'; }")
    type_in(page, "stop everything")
    page.wait_for_selector("#acts button.go")
    assert page.locator("#acts button").all_inner_texts() == ["Yes, go ahead", "Not now"] and page.confirmed == []
    page.once("dialog", lambda d: d.accept("Testing"))          # the emergency stop asks why, for the audit log
    page.locator("#acts button", has_text="Yes, go ahead").click()
    page.wait_for_timeout(500)
    assert [c["reason"] for c in page.confirmed] == ["Testing"]


COUNT = """() => { window.playing = new Set(); const P = AudioBufferSourceNode.prototype, start = P.start, stop = P.stop;
  P.start = function (...a) { if (this.loop) window.playing.add(this); return start.apply(this, a); };
  P.stop = function (...a) { window.playing.delete(this); return stop.apply(this, a); }; }"""


def test_one_piece_of_music_plays_and_every_way_out_stops_it(page):
    """Where sound is already allowed the stage starts by itself, before its music is asked for."""
    page.evaluate(COUNT)
    page.mouse.click(5, 300)                                    # sound is allowed from here on
    page.evaluate("() => document.getElementById('mic').click()")
    page.wait_for_timeout(1200)
    for out in ("escape", "order", "end"):
        type_in(page, "brief me")
        page.wait_for_function("() => window.playing.size > 0", timeout=20000)
        page.wait_for_timeout(1500)
        assert page.evaluate("() => window.playing.size") == 1, out
        if out == "escape":
            page.keyboard.press("Escape")
        elif out == "order":
            type_in(page, "Can you switch off the music, please?")
        else:
            page.evaluate("() => window.QuadrahelmStage.settle()")
        page.wait_for_function("() => window.playing.size === 0", timeout=5000)
        page.evaluate("() => window.QuadrahelmStage.close()")
        page.wait_for_timeout(1500)
        assert page.evaluate("() => window.playing.size") == 0, out


def test_home_says_unknown_when_github_was_never_read(page):
    def state(route):
        answer = route.fetch()
        body = answer.json()
        for p in body["projects"]:
            if p["status"] != "not authorised":
                p.update(status="unavailable", fetched_at=None)
        route.fulfill(response=answer, body=json.dumps({**body, "stale": True, "tasks": [], "prs": [], "agents": [], "runs": []}))
    page.route("**/api/jarvis/state*", state)
    page.reload()
    page.wait_for_function("() => document.getElementById('health').textContent.includes('GitHub can’t be read')")
    figures = dict(page.evaluate("() => [...document.querySelectorAll('#minis .mini')].map((x) => [x.querySelector('h2').textContent, x.querySelector('b').textContent])"))
    for name in ("Needs you", "Agents", "Work", "Pull requests", "History", "Deploy", "Behind the scenes"):
        assert figures[name] == "Unknown", figures
