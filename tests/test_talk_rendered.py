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
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))          # one yes is enough: nothing to type
    page.locator("#acts button", has_text="Yes, go ahead").click()
    page.wait_for_timeout(500)
    assert [c["reason"] for c in page.confirmed] == ["Emergency stop via Quadrahelm"] and asked == []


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
    page.wait_for_function("() => document.getElementById('it').textContent.startsWith('Good to see you')")
    greeting = page.inner_text("#it")
    assert "can’t read GitHub" in greeting and "nothing needs you" not in greeting


WITH_INTRO = "localStorage.setItem('jarvis.prefs', JSON.stringify({intro: true, introMusic: false}));"


def test_the_page_waits_in_the_dark_for_the_intro_and_another_tab_does_not_play_it_again(page):
    context = page.context
    context.add_init_script(WITH_INTRO + """
      window.seen = []; const look = () => { const b = document.querySelector('.tb'), s = document.querySelector('.stage');
        if (b && document.body) window.seen.push([!!s, getComputedStyle(b).opacity]); if (!s) requestAnimationFrame(look); }; requestAnimationFrame(look);""")
    first = context.new_page()
    first.goto(page.base + "/")
    first.wait_for_selector(".stage")
    shown = [opacity for stage, opacity in first.evaluate("() => window.seen") if not stage]
    assert shown[-1] == "0", shown[-5:]                          # the page was dark when the intro came
    # Where sound is allowed it starts by itself, so the line asking for a tap may already be gone.
    assert "clap" not in first.inner_text(".stage").lower()
    second = context.new_page()
    second.goto(page.base + "/")
    second.wait_for_function("() => document.getElementById('it').textContent.startsWith('Good to see you')")
    assert second.locator(".stage").count() == 0
    assert second.evaluate("() => getComputedStyle(document.querySelector('.tb')).opacity") == "1"


def blocked(page):
    def state(route):
        answer = route.fetch()
        body = answer.json()
        for t in body["tasks"]:
            t.update(status="blocked", attention=None)
        route.fulfill(response=answer, body=json.dumps(body))
    page.route("**/api/jarvis/state*", state)
    page.reload()
    page.wait_for_function("() => document.getElementById('it').textContent.startsWith('Good to see you')")


def test_the_question_after_the_briefing_can_be_answered(page):
    blocked(page)
    for answer in ("Yes", "Not now"):
        page.evaluate("() => { location.hash = '#/dashboard'; }")
        type_in(page, "brief me")
        page.wait_for_function("() => document.querySelector('.stage-words').textContent.includes('unblock that first')", timeout=60000)
        page.wait_for_function("() => !document.querySelector('.stage')", timeout=15000)
        assert page.locator("#acts button").all_inner_texts() == ["Yes", "Not now"]
        page.locator("#acts button", has_text=answer).click()
        page.wait_for_timeout(500)
        assert ("#/tasks/" in page.url) == (answer == "Yes")
        assert page.inner_text("#it") == ("Here it is." if answer == "Yes" else "OK. I'm here when you need me.")
        assert page.locator("#acts button").count() == 0
    assert page.confirmed == []


def test_a_request_after_the_briefing_is_carried_out_not_taken_for_yes(page):
    blocked(page)
    type_in(page, "brief me")
    page.wait_for_function("() => document.querySelector('.stage-words').textContent.includes('unblock that first')", timeout=60000)
    page.wait_for_function("() => !document.querySelector('.stage')", timeout=15000)
    with page.expect_request("**/api/jarvis/command") as sent:
        type_in(page, "please stop everything")
    assert sent.value.post_data_json["text"] == "please stop everything"
    page.wait_for_function("() => [...document.querySelectorAll('#acts button')].some((b) => b.textContent === 'Yes, go ahead')")
    assert "#/tasks/" not in page.url and page.confirmed == []          # the stop is proposed, and waits for you


def test_a_briefing_left_before_its_question_offers_no_yes(page):
    blocked(page)
    type_in(page, "brief me")
    page.wait_for_function("() => (document.querySelector('.stage-words') || {textContent: ''}).textContent.trim()", timeout=30000)
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('.stage')", timeout=15000)
    page.wait_for_timeout(500)
    assert "?" not in page.inner_text("#it") and page.locator("#acts button").count() == 0


def test_music_that_is_ready_after_the_intro_ended_never_starts(page):
    page.evaluate(COUNT)
    page.evaluate("""() => { window.makers = []; const Real = Worker; window.Worker = function (...a) {
      const w = new Real(...a); w.terminate = () => {}; if (String(a[0]).includes('stage-music')) {
        let mine; Object.defineProperty(w, 'onmessage', {set(f) { mine = f; }}); w.addEventListener('message', (e) => window.makers.push(() => mine(e))); }
      return w; }; }""")                                            # the finished music is held back
    page.mouse.click(5, 300)
    page.evaluate("() => document.getElementById('mic').click()")
    page.wait_for_timeout(800)
    type_in(page, "brief me")
    page.wait_for_function("() => window.makers.length > 0", timeout=30000)
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('.stage')", timeout=15000)
    page.evaluate("() => window.makers.forEach((deliver) => deliver())")
    page.wait_for_timeout(500)
    assert page.evaluate("() => window.playing.size") == 0


def test_bye_quiets_the_page_until_you_come_back(page):
    page.click("#off")
    page.wait_for_function("() => document.getElementById('health').textContent === 'Off. Your agents carry on'")
    assert page.inner_text("#it") == "Tap to wake me" and page.locator("#off").is_hidden()
    # "Bye." is spoken with a voice clip that arrives and plays a moment later; if it then fails, that must
    # not overwrite the words with a generic voice-error message.
    page.wait_for_timeout(1500)
    assert page.inner_text("#it") == "Tap to wake me"
    type_in(page, "show me the agents")
    page.wait_for_function("() => location.hash.startsWith('#/agents')")
    assert page.locator("#off").is_visible() and page.inner_text("#health") != "Off. Your agents carry on"


@pytest.mark.parametrize("width,height", [(1440, 900), (1206, 910), (952, 719)])
def test_the_typing_box_never_covers_a_panel(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    if page.locator("#ask").is_hidden():
        page.click("#kbd")
    page.wait_for_timeout(700)
    covered = page.evaluate("""() => { const a = document.getElementById('ask').getBoundingClientRect();
      return [...document.querySelectorAll('#minis .mini')].filter((m) => { const r = m.getBoundingClientRect();
        return r.width && r.left < a.right && r.right > a.left && r.top < a.bottom && r.bottom > a.top; }).map((m) => m.textContent); }""")
    assert covered == []


@pytest.mark.parametrize("width,height", [(1440, 900), (952, 719), (800, 600)])
def test_a_long_answer_stays_above_the_typing_box_beside_an_open_screen(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    said = "what is blocked, and who does each of those tasks need to hear from today"
    answers(page, {said: {"reply": "Four tasks are blocked. " + "This one waits for a person to answer a question. " * 12,
                          "proposal": proposal("P1")}})
    page.evaluate("() => { location.hash = '#/agents'; }")
    page.wait_for_function("() => document.getElementById('space').classList.contains('open')")
    if page.locator("#ask").is_hidden():
        page.click("#kbd")
    type_in(page, said)
    page.wait_for_selector("#acts button")
    page.wait_for_timeout(500)
    words, foot, shown, line = page.evaluate("""() => { const box = (id) => document.getElementById(id).getBoundingClientRect(), it = document.getElementById('it');
      const last = Math.max(...[...document.querySelectorAll('#talkbox > *')].map((e) => e.getBoundingClientRect().bottom));
      return [last, box('foot').top, it.clientHeight, parseFloat(getComputedStyle(it).lineHeight)]; }""")
    assert words <= foot
    assert shown >= 2 * line - 1        # still readable, and it scrolls to the rest


@pytest.mark.parametrize("width", [1440, 1206, 952, 800, 390])
def test_long_names_in_settings_stay_inside_their_card(page, width):
    page.set_viewport_size({"width": width, "height": 900})

    def state(route):
        answer = route.fetch()
        body = answer.json()
        body["sources"].update(controls="saved here, not yet published", why={"controls": "Set LEDGERSLAB_CONTROL_PUBLISH_TOKEN_FOR_THIS_HOST to publish."})
        route.fulfill(response=answer, body=json.dumps(body))
    page.route("**/api/jarvis/state*", state)
    page.goto(page.base + "/#/settings")
    page.reload()
    page.wait_for_function("() => (document.querySelector('.src-list') || {}).textContent?.includes('PUBLISH_TOKEN')")
    page.wait_for_timeout(700)
    out, column = page.evaluate("""() => { const list = document.querySelector('.src-list'), card = list.closest('.panel').getBoundingClientRect(), out = [];
      const walk = document.createTreeWalker(list, NodeFilter.SHOW_TEXT);
      while (walk.nextNode()) { const r = document.createRange(); r.selectNodeContents(walk.currentNode);
        for (const b of r.getClientRects()) if (b.right > card.right - 8 || b.left < card.left + 8) out.push(walk.currentNode.data.slice(0, 40)); }
      return [out, Math.min(...[...list.querySelectorAll('li > div')].map((d) => d.getBoundingClientRect().width))]; }""")
    assert out == []
    assert column >= 130                # the words keep a readable width beside the status


@pytest.mark.parametrize("width", [320, 390])
def test_the_sign_in_card_and_its_form_fit_a_phone(page, width):
    page.context.clear_cookies()
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(page.base + "/login")
    page.wait_for_selector("#submit")
    card, button, field = page.evaluate("""() => ['.card', '#submit', '.field'].map((q) => {
      const r = document.querySelector(q).getBoundingClientRect(); return [r.left, r.right]; })""")
    assert card[0] >= 14 and card[1] <= width - 14
    for inside in (button, field):
        assert inside[0] >= card[0] + 14 and inside[1] <= card[1] - 14


@pytest.mark.parametrize("width,height,screen", [(320, 568, ""), (360, 640, ""), (390, 844, ""), (800, 600, "spend"), (1440, 900, "spend")])
def test_the_hint_in_the_typing_box_is_never_cut(page, width, height, screen):
    page.set_viewport_size({"width": width, "height": height})
    if screen:
        page.evaluate("(s) => { location.hash = '#' + s; }", screen)
        page.wait_for_selector("#space.open")
    if not page.locator("#ask-text").is_visible():
        page.click("#kbd")
    page.wait_for_timeout(700)
    hint, needs, room = page.evaluate("""() => { const t = document.getElementById('ask-text'), s = getComputedStyle(t), c = document.createElement('canvas').getContext('2d');
      c.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
      return [t.placeholder, c.measureText(t.placeholder).width, t.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight)]; }""")
    assert hint and needs <= room, (hint, needs, room)
    if width in (390, 1440):
        assert hint == "Type to Quadrahelm"


@pytest.mark.parametrize("aloud", [True, False])
def test_closing_the_open_screen_needs_no_model(page, aloud):
    """Said over an open task while the model gives nothing usable: the screen closes and the model isn't asked."""
    asked = []
    page.route("**/api/jarvis/command", lambda r: asked.append(1) or r.fulfill(json={"reply": "My language model did not answer.", "ui": []}))
    page.route("**/api/jarvis/voice/transcribe", lambda r: r.fulfill(json={"text": "Okay, close the screen."}))
    page.evaluate("() => { location.hash = document.querySelector('a[href^=\"#/tasks/\"]')?.getAttribute('href') || '#tasks'; }")
    page.wait_for_selector("#space.open")
    if aloud:                                       # you speak once: heard after half a second, finished a second later
        page.evaluate("""() => { let n = 0; window.QuadrahelmTalk.Gate.prototype.step = function () { n += 1;
          if (n === 10) { this.speech = true; return 'start'; } if (n === 30) { this.speech = false; return 'end'; } return ''; }; }""")
        page.click("#mic")
    else:
        type_in(page, "Okay, close the screen")
    page.wait_for_function("() => !document.getElementById('space').classList.contains('open')", timeout=15000)
    assert page.evaluate("() => document.getElementById('win').hidden || !!document.getElementById('win').getAnimations().length")
    assert page.evaluate("() => document.getElementById('it').textContent") == "Here's everything."
    assert asked == []


def test_a_long_answer_is_never_cut_off_without_saying_so(page):
    """The live site on 1 Jan 2027 showed the first six lines of an answer and hid the rest, with nothing to say so."""
    usual = ("Task 354 was tried by two vendors, DeepSeek and Moonshot AI, and both gave it up because the tests would not pass. "
             "The system has paused the task as impossible as written. It can be restarted by editing the issue to clarify or "
             "narrow the scope, or by opening a pull request that a person reviews. Until then no more money is spent on it, "
             "and nothing else waits for it. Shall I open the task so that you can read what each of them tried? THE END.")
    answers(page, {"usual": {"reply": usual}, "long": {"reply": "This is a sentence of a very long answer. " * 90 + "THE END."}})
    look = """() => { const b = document.getElementById('it'), r = b.getBoundingClientRect(), t = document.getElementById('foot').getBoundingClientRect();
      return {hidden: b.scrollHeight - b.clientHeight, over: b.classList.contains('over'), more: b.classList.contains('more'), top: r.top, bottom: r.bottom, foot: t.top}; }"""
    for width, height, screen in ((1512, 830, ""), (1512, 830, "tasks"), (1100, 700, ""), (390, 800, ""), (390, 800, "tasks")):
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("(s) => { location.hash = '#/' + (s || 'dashboard'); }", screen)
        for said in ("usual", "long"):
            type_in(page, said)
            page.wait_for_function("(s) => document.getElementById('you').textContent === s && document.getElementById('it').textContent.endsWith('THE END.')", arg=said)
            page.wait_for_timeout(700)
            box, where = page.evaluate(look), (width, screen, said)
            assert box["top"] >= 0 and (screen or box["bottom"] <= box["foot"]), (where, box)
            if said == "usual" and not screen:
                assert box["hidden"] <= 4 and not box["over"], (where, box)        # all of it, at once
            assert box["over"] == box["more"] == (box["hidden"] > 4), (where, box)   # or it shows that there is more
            if box["over"]:
                page.evaluate("() => { const b = document.getElementById('it'); b.scrollTop = b.scrollHeight; }")
                page.wait_for_function("() => !document.getElementById('it').classList.contains('more')")
                assert page.evaluate("() => getComputedStyle(document.getElementById('it')).scrollbarWidth") == "thin"


def says(page, words, aloud):
    if not aloud:
        return type_in(page, words)
    page.unroute("**/api/jarvis/voice/**")
    page.route("**/api/jarvis/voice/**", lambda r: r.fulfill(json={"text": words}) if "transcribe" in r.request.url else r.fulfill(status=503, json={"error": "no voice here"}))
    page.evaluate("""() => { let n = 0; window.QuadrahelmTalk.Gate.prototype.step = function () { n += 1;
      if (n === 10) { this.speech = true; return 'start'; } if (n === 30) { this.speech = false; return 'end'; } return ''; }; }""")
    page.click("#mic")


@pytest.mark.parametrize("words, aloud", [("Can you sign out for me?", True), ("Can you sign out?", True), ("Can you sign out?", False)])
def test_asking_to_sign_out_signs_you_out_without_the_model(page, words, aloud):
    asked = []
    page.route("**/api/jarvis/command", lambda r: asked.append(1) or r.fulfill(json={"reply": "There's no sign-out control on my side.", "ui": []}))
    says(page, words, aloud)
    page.wait_for_url("**/login", timeout=15000)
    assert not [c for c in page.context.cookies() if c["name"] == "ll_session" and c["value"]]
    assert asked == []


@pytest.mark.parametrize("status", [404, 429, 503])
def test_a_sign_out_that_failed_says_you_are_still_signed_in(page, status):
    page.route("**/logout", lambda r: r.fulfill(status=status, body="<html>not now</html>"))
    type_in(page, "sign out")
    page.wait_for_function("() => document.getElementById('it').textContent.includes('still signed in')")
    assert "/login" not in page.url


def test_something_else_said_before_it_signs_out_keeps_you_signed_in(page):
    out = []
    page.route("**/logout", lambda r: out.append(1) or r.fulfill(json={"ok": True}))
    page.evaluate("() => { type = (t) => { document.getElementById('ask-text').value = t; document.getElementById('ask').requestSubmit(); }; type('sign out'); type('open settings'); }")
    page.wait_for_function("() => location.hash.includes('settings')")
    page.wait_for_timeout(500)
    assert out == [] and "/login" not in page.url


def test_signing_out_while_a_question_waits_for_a_yes_drops_the_question(page):
    answers(page, {"pause #12": {"reply": "Shall I pause 12?", "proposal": proposal("P1")}})
    type_in(page, "pause #12")
    page.wait_for_timeout(300)
    type_in(page, "sign me out")
    page.wait_for_url("**/login", timeout=15000)
    assert page.confirmed == []


def test_each_settings_button_can_be_asked_for(page):
    asked = []
    page.route("**/api/jarvis/command", lambda r: asked.append(r.request.post_data_json["text"]) or r.fulfill(json={"reply": "No.", "ui": []}))
    page.evaluate("() => { localStorage.setItem('jarvis.used', '[1]'); window.confirm = () => true; window.SpeechRecognition = window.webkitSpeechRecognition = class { start() { window.hearing = true; } stop() { window.hearing = false; } }; location.hash = '#settings'; }")
    page.wait_for_selector("text=Wake word")
    prefs = "() => JSON.parse(localStorage.getItem('jarvis.prefs'))"
    for words, key, value in [("turn on the daily briefing", "dailyBrief", True), ("read every reply aloud", "speakAll", True), ("stop reading every reply aloud", "speakAll", False),
                              ("match my system", "theme", "system"), ("turn on the intro", "intro", True), ("turn off the intro", "intro", False), ("no intro music", "introMusic", False)]:
        type_in(page, words)
        page.wait_for_timeout(150)
        assert page.evaluate(prefs)[key] == value, words
    assert page.evaluate("() => localStorage.getItem('jarvis.used')") is None        # as its switch promises
    wake = page.locator("label.pref", has_text="Wake word").locator("input")
    for words, on in (("turn on the wake word", True), ("turn off the wake word", False)):
        type_in(page, words)
        page.wait_for_timeout(150)
        assert page.evaluate("() => window.hearing") is on and wake.is_checked() is on
    type_in(page, "play the intro")
    page.wait_for_selector(".stage")
    page.goto(page.base + "/#dashboard")
    page.reload()
    page.wait_for_selector("#ask-text", state="attached")
    page.wait_for_timeout(800)
    type_in(page, "show me the classic tables")
    page.wait_for_url("**/tower", timeout=15000)
    assert asked == []


@pytest.mark.parametrize("status", [401, 405])
def test_signing_out_where_there_is_no_session_goes_to_the_sign_in_page(page, status):
    """401: it had already ended. 405: what local mode answers."""
    page.route("**/logout", lambda r: r.fulfill(status=status, json={"error": "no session"}))
    type_in(page, "sign out")
    page.wait_for_url("**/login", timeout=15000)


LEAVING = [("sign out", "Signing you out", "**/logout"), ("show me the classic tables", "Opening the classic tables", "**/tower")]


def leaves_after(page, words, where, gate):
    """Says `words`; the voice never finishes, so only the limit ends the wait. Later clips stay unread.
    Counted in steps, not time, so a busy machine changes nothing: you go on talking once the limit is running, and it passes at step `limit`."""
    out, clips = [], []
    page.said = False
    page.route(where, lambda r: out.append(1) or r.fulfill(json={"ok": True}))
    page.route("**/api/jarvis/voice/speak", lambda r: None)
    page.route("**/api/jarvis/voice/transcribe", lambda r: clips.append(r) if page.said else (setattr(page, "said", True), r.fulfill(json={"text": words})))
    page.evaluate("""(gate) => { const real = window.setTimeout; window.setTimeout = (f, ms, ...a) => ms === 8000 ? (window.limit = f, 0) : real(f, ms, ...a);
      let n = 0; window.QuadrahelmTalk.Gate.prototype.step = function () { if (n === 15 && !window.limit) return ''; n += 1; window.steps = n; if (n === gate.limit) window.limit(); if (gate.loud && n >= gate.loud && n < gate.start) this.loud = 50;
      if (n === 5 || n === gate.start) { this.speech = true; return 'start'; } if (n === 15 || n === gate.end) { this.speech = false; this.loud = 0; return 'end'; } return ''; }; }""", gate)
    page.click("#mic")
    return out, clips


@pytest.mark.parametrize("words, answer, where", LEAVING)
def test_it_does_not_leave_while_you_are_still_talking(page, words, answer, where):
    """You say "sign out", then start again before the limit: nothing happens until those words are known."""
    out, clips = leaves_after(page, words, where, {"start": 30, "limit": 35, "end": 65})
    page.wait_for_function("(t) => document.getElementById('it').textContent.startsWith(t)", arg=answer)
    page.wait_for_function("() => window.steps > 45")                      # past the limit, still talking
    assert out == [] and clips == []
    page.wait_for_function("() => window.steps > 85")                      # and now being read
    assert out == [] and len(clips) == 1
    clips[0].fulfill(json={"text": "open settings"})
    page.wait_for_function("() => location.hash.includes('settings')")
    page.wait_for_timeout(300)
    assert out == [] and page.evaluate("() => location.pathname") not in ("/login", "/admin", "/tower")


@pytest.mark.parametrize("words, answer, where", LEAVING)
def test_it_does_not_leave_just_as_you_start_to_talk(page, words, answer, where):
    """The first moments of a word are only a louder level, not yet speech: the limit passes during them."""
    out, clips = leaves_after(page, words, where, {"loud": 18, "limit": 24, "start": 70, "end": 80})
    page.wait_for_function("(t) => document.getElementById('it').textContent.startsWith(t)", arg=answer)
    page.wait_for_function("() => window.steps > 40")                      # past the limit, and not yet speech
    assert out == [] and clips == []
    for _ in range(200):                                                   # a busy machine takes longer to reach the word's end
        if clips:
            break
        page.wait_for_timeout(50)
    assert out == [] and len(clips) == 1
    clips[0].fulfill(json={"text": "open settings"})
    page.wait_for_function("() => location.hash.includes('settings')")
    assert out == []


def talks(page, heard):
    """Each `window.say = 1` is one thing said, heard as the next of `heard`; always as if just after an answer."""
    page.route("**/api/jarvis/voice/transcribe", lambda r: r.fulfill(json={"text": heard.pop(0)}))
    page.route("**/api/jarvis/voice/speak", lambda r: r.fulfill(status=503, json={"error": "no voice here"}))
    page.evaluate("""() => { window.say = 0; let n = 0; window.QuadrahelmTalk.Gate.prototype.step = function () {
      if (!n && !window.say) return ''; n += 1; if (n === 1) { window.say = 0; this.speech = true; return 'start'; }
      if (n === 4) { n = 0; this.speech = false; this.length = 1e6; return 'end'; } return ''; }; }""")


SAID = "(t) => document.getElementById('it').textContent.startsWith(t)"


def test_it_does_not_leave_while_the_first_of_two_things_is_still_being_read(page):
    """The second was only a noise, which lets the answer carry on; the first is still unknown."""
    out, clips = [], []
    page.route("**/logout", lambda r: out.append(1) or r.fulfill(json={"ok": True}))
    page.route("**/api/jarvis/voice/speak", lambda r: None)
    def read(route):
        clips.append(route)
        if len(clips) != 2:
            route.fulfill(json={"text": "sign out" if len(clips) == 1 else ""})
    page.route("**/api/jarvis/voice/transcribe", read)
    page.evaluate("""() => { const real = window.setTimeout; window.setTimeout = (f, ms, ...a) => ms === 8000 ? (window.limit = f, 0) : real(f, ms, ...a);
      let n = 0; window.QuadrahelmTalk.Gate.prototype.step = function () { if (n === 15 && !window.limit) return ''; n += 1; window.steps = n; if (n === 65) window.limit();
      if ([5, 30, 45].includes(n)) { this.speech = true; return 'start'; } if ([15, 40, 55].includes(n)) { this.speech = false; return 'end'; } return ''; }; }""")
    page.click("#mic")
    for _ in range(200):
        if len(clips) == 3:
            break
        page.wait_for_timeout(50)
    page.wait_for_function("() => window.steps > 85")                      # past the limit
    assert out == [] and len(clips) == 3
    clips[1].fulfill(json={"text": "open settings"})
    page.wait_for_function("() => location.hash.includes('settings')")
    page.wait_for_timeout(300)
    assert out == []


def test_a_later_yes_never_answers_an_old_question_about_signing_out(page):
    out = []
    answers(page, {"what now": {"reply": "You don't need to sign out."}, "what is blocked": {"reply": "Nothing is."}, "Yes": {"reply": "Yes to what?"}})
    page.route("**/logout", lambda r: out.append(1) or r.continue_())
    talks(page, ["what now", "sign out"])
    page.click("#mic")
    for reply in ("You don't need to sign out", "Shall I sign you out?"):
        page.evaluate("() => { window.say = 1; }")
        page.wait_for_function(SAID, arg=reply)
    for words, reply in (("what is blocked", "Nothing is"), ("Yes", "Yes to what?")):
        type_in(page, words)
        page.wait_for_function(SAID, arg=reply)
    page.wait_for_timeout(300)
    assert out == [] and "/login" not in page.url


@pytest.mark.parametrize("heard, sent", [(["improvements I want to do, my", "patterns and how I talk"], "improvements I want to do, my patterns and how I talk"), (["tell me about the"], "tell me about the")])
def test_it_waits_for_the_rest_of_an_unfinished_sentence(page, heard, sent):
    asked, pieces, heard_first = [], len(heard), heard[0]
    answers(page, {sent: {"reply": "Understood."}})
    page.on("request", lambda q: asked.append(q.post_data_json["text"]) if q.url.endswith("/api/jarvis/command") else None)
    talks(page, heard)
    page.click("#mic")
    for n in range(pieces):
        page.evaluate("() => { window.say = 1; }")
        if n < pieces - 1:
            page.wait_for_function(SAID, arg="Go on")
            assert page.evaluate("() => document.getElementById('you').textContent") == heard_first
            assert asked == []
    page.wait_for_function(SAID, arg="Understood.")
    assert asked == [sent]


def test_words_are_taken_in_the_order_they_were_said(page):
    """The beginning takes longer to read than the rest: it is still one sentence, the right way round."""
    asked, clips, whole = [], [], "improvements I want to do, my patterns and how I talk"
    answers(page, {whole: {"reply": "Understood."}})
    page.on("request", lambda q: asked.append(q.post_data_json["text"]) if q.url.endswith("/api/jarvis/command") else None)
    talks(page, [])
    page.route("**/api/jarvis/voice/transcribe", lambda r: clips.append(r) if not clips else (clips.append(r), r.fulfill(json={"text": "patterns and how I talk"})))
    page.click("#mic")
    for n in (1, 2):
        page.evaluate("() => { window.say = 1; }")
        for _ in range(200):
            if len(clips) == n:
                break
            page.wait_for_timeout(50)
    page.wait_for_timeout(500)
    assert len(clips) == 2 and asked == []
    clips[0].fulfill(json={"text": "improvements I want to do, my"})
    page.wait_for_function(SAID, arg="Understood.")
    assert asked == [whole]


def clips_read_by_hand(page, *read):
    """Says one thing for each of `read`; each is transcribed as that text at once, or by the test later where it is None."""
    clips = []
    def take(route):
        clips.append(route)
        text = read[len(clips) - 1]
        if text is False:
            route.fulfill(status=503, json={"error": "no transcriber"})
        elif text is not None:
            route.fulfill(json={"text": text})
    talks(page, [])
    page.route("**/api/jarvis/voice/transcribe", take)
    page.click("#mic")
    return clips


def say_it(page, clips, n):
    page.evaluate("() => { window.say = 1; }")
    for _ in range(200):
        if len(clips) == n:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"only {len(clips)} of {n} recorded")


def sent(page):
    asked = []
    page.on("request", lambda q: asked.append(q.post_data_json["text"]) if q.url.endswith("/api/jarvis/command") else None)
    return asked


def whole_conversation(page):
    page.evaluate("() => { location.hash = '#/command'; }")
    return page.locator("#convo-full").inner_text()


def test_a_stop_in_between_keeps_the_order_of_what_follows(page):
    asked = sent(page)
    answers(page, {"what needs me": {"reply": "Nothing needs you."}})
    clips = clips_read_by_hand(page, None, "stop", "Quadrahelm, what needs me")
    for n in (1, 2, 3):
        say_it(page, clips, n)
    page.wait_for_timeout(300)
    assert asked == []
    clips[0].fulfill(json={"text": "tell me about the tasks"})
    page.wait_for_function(SAID, arg="Nothing needs you.")
    page.wait_for_timeout(300)
    assert asked == ["what needs me"]                                      # you said stop after the first


def test_typing_while_earlier_words_are_still_being_read_leaves_them_out(page):
    asked = sent(page)
    answers(page, {"what needs me": {"reply": "Nothing needs you."}})
    clips = clips_read_by_hand(page, None)
    say_it(page, clips, 1)
    type_in(page, "what needs me")
    page.wait_for_function(SAID, arg="Nothing needs you.")
    clips[0].fulfill(json={"text": "improvements I want to do, my"})
    page.wait_for_function("() => document.getElementById('voice-state').textContent === 'Listening'")
    page.wait_for_timeout(300)
    assert asked == ["what needs me"] and page.evaluate(SAID, "Nothing needs you.")
    said = whole_conversation(page)
    assert said.index("improvements I want to do, my") < said.index("You typed something else, so I left that out.") < said.index("what needs me")


def test_a_failed_piece_never_joins_the_words_around_it(page):
    asked = sent(page)
    answers(page, {"patterns and how I talk": {"reply": "Understood."}})
    clips = clips_read_by_hand(page, "improvements I want to do, my", False, "patterns and how I talk")
    say_it(page, clips, 1)
    page.wait_for_function(SAID, arg="Go on")
    say_it(page, clips, 2)
    page.wait_for_function(SAID, arg="Transcription failed")
    say_it(page, clips, 3)
    page.wait_for_function(SAID, arg="Understood.")
    assert asked == ["patterns and how I talk"] and "You didn't finish that, so I left it out." in whole_conversation(page)


def test_shut_up_never_waits_for_earlier_words_to_be_read(page):
    clips = []
    talks(page, [])
    page.route("**/api/jarvis/voice/transcribe", lambda r: clips.append(r) if not clips else (clips.append(r), r.fulfill(json={"text": "shut up"})))
    page.click("#mic")
    for n in (1, 2):
        page.evaluate("() => { window.say = 1; }")
        for _ in range(200):
            if len(clips) == n:
                break
            page.wait_for_timeout(50)
    page.wait_for_function("() => document.getElementById('voice-state').textContent.startsWith('Quiet')", timeout=5000)
    clips[0].fulfill(json={"text": "what needs me"})


@pytest.mark.parametrize("how", ["type", "close"])
def test_an_unfinished_sentence_you_leave_is_marked_and_never_sent(page, how):
    asked = []
    answers(page, {"what needs me": {"reply": "Nothing needs you."}})
    page.on("request", lambda q: asked.append(q.post_data_json["text"]) if q.url.endswith("/api/jarvis/command") else None)
    talks(page, ["improvements I want to do, my"])
    page.click("#mic")
    page.evaluate("() => { window.say = 1; }")
    page.wait_for_function(SAID, arg="Go on")
    if how == "type":
        type_in(page, "what needs me")
        page.wait_for_function(SAID, arg="Nothing needs you.")
        said = whole_conversation(page)                                    # marked at once, not only when the wait would have ended
        assert "You didn't finish that, so I left it out." in said and "Go on" not in said
    else:
        page.click("#mic")
        page.wait_for_function(SAID, arg="You didn't finish that, so I left it out.")
        assert page.evaluate("() => document.getElementById('you').textContent") == "improvements I want to do, my"
    page.wait_for_timeout(3000)                                            # past the wait for the rest
    assert asked == (["what needs me"] if how == "type" else [])


def test_bye_while_it_is_quiet_is_answered_on_screen_too(page):
    talks(page, ["shut up", "bye"])
    page.click("#mic")
    page.wait_for_function("() => document.getElementById('mic').textContent === 'Listening'")
    page.evaluate("() => { window.say = 1; }")
    page.wait_for_function("() => document.getElementById('voice-state').textContent.startsWith('Quiet')")
    page.evaluate("() => { window.say = 1; }")
    page.wait_for_function(SAID, arg="Bye. The microphone is off")


@pytest.mark.parametrize("words", ["go to home screen", "Quadraham, take me home"])
def test_home_works_while_a_question_waits_for_a_yes(page, words):
    """With a question open, "go to home screen" went to the model, which opened Admin. It drops the question too."""
    asked = []
    answers(page, {"pause #12": {"reply": "Shall I pause 12?", "proposal": proposal("P1")}, "yes": {"reply": "Yes to what?"}})
    page.evaluate("() => { location.hash = '#/settings'; }")
    page.wait_for_selector("#space.open")
    page.on("request", lambda q: asked.append(q.post_data_json["text"]) if q.url.endswith("/api/jarvis/command") else None)
    type_in(page, "pause #12")
    page.wait_for_function(SAID, arg="Shall I pause 12?")
    type_in(page, words)
    page.wait_for_function("() => !document.getElementById('space').classList.contains('open')")
    assert asked == ["pause #12"] and "/admin" not in page.url
    type_in(page, "yes")
    page.wait_for_function(SAID, arg="Yes to what?")
    assert page.confirmed == []


def test_you_can_go_on_talking_on_the_admin_screen(page):
    """AJ, 1 January: "on this screen, Quadrahelm does not talk to you." The same microphone stays open, and nothing said presses a button there."""
    changed = []
    page.on("request", lambda q: changed.append(q.url) if q.method == "POST" and "/api/control" in q.url else None)
    answers(page, {"what needs me": {"reply": "Nothing needs you."}, "press stop all development": {"reply": "That button is yours to press."}})
    talks(page, ["open the Control Centre", "what needs me", "press stop all development", "go to home screen"])
    page.click("#mic")
    page.evaluate("() => { window.say = 1; }")
    admin = page.frame_locator("iframe.admin-frame")
    admin.locator("#kill").wait_for()
    assert page.evaluate("() => location.pathname + location.hash") == "/#/admin"
    assert not admin.locator(".tb").is_visible() and not admin.locator("#ball2d").is_visible() and not admin.locator(".close").is_visible()
    for reply in ("Nothing needs you", "That button is yours to press"):
        page.evaluate("() => { window.say = 1; }")
        page.wait_for_function(SAID, arg=reply)
        assert admin.locator("#kill").is_visible() and not admin.locator("dialog[open]").count()
    page.evaluate("() => { window.say = 1; }")
    page.wait_for_function("() => !document.getElementById('space').classList.contains('open')")
    assert changed == [] and page.evaluate("() => document.getElementById('mic').textContent") in ("Listening", "Answering")


def test_admin_follows_light_and_dark_and_keeps_what_you_typed_there(page):
    page.evaluate("() => { location.hash = '#/admin'; }")
    admin = page.frame_locator("iframe.admin-frame")
    admin.locator("#b-name").fill("openrouter")
    type_in(page, "light mode")
    page.wait_for_function("() => document.querySelector('iframe.admin-frame').contentDocument.documentElement.dataset.theme === 'light'")
    assert admin.locator("#b-name").input_value() == "openrouter"


@pytest.mark.parametrize("answer", ["Yes", "No", "No, don't sign out"])
def test_sign_out_heard_as_it_says_the_same_words_is_asked_about(page, answer):
    """It may be you or its own voice, so it neither signs out nor drops what you said."""
    out, heard = [], ["what now", "sign out", "yes", answer]
    answers(page, {"what now": {"reply": "You don't need to sign out.", "ui": []}})
    page.route("**/logout", lambda r: out.append(1) or r.continue_())
    talks(page, heard)
    said = "(t) => document.getElementById('it').textContent.startsWith(t)"
    page.click("#mic")
    for reply in ("You don't need to sign out", "Shall I sign you out?"):
        page.evaluate("() => { window.say = 1; }")
        page.wait_for_function(said, arg=reply)
        page.wait_for_timeout(300)
        assert out == []
    page.evaluate("() => { window.say = 1; }")                               # a yes before the question has been heard whole: asked again
    for _ in range(100):
        if len(heard) == 1:
            break
        page.wait_for_timeout(50)
    page.wait_for_timeout(300)
    page.wait_for_function("() => !document.body.classList.contains('qh-speaking')")
    assert out == []
    page.evaluate("() => { window.say = 1; }")
    if answer == "Yes":
        page.wait_for_url("**/login", timeout=15000)
        assert out == [1]
    else:
        page.wait_for_function(said, arg="OK. You're still signed in")
        page.wait_for_timeout(300)
        assert out == [] and "/login" not in page.url


def test_the_wake_word_waits_until_the_microphone_is_free(page):
    page.evaluate("() => { window.confirm = () => true; window.hearing = false; window.SpeechRecognition = window.webkitSpeechRecognition = class { start() { window.hearing = true; } stop() { window.hearing = false; } }; }")
    page.click("#mic")
    page.wait_for_function("() => document.getElementById('mic').textContent === 'Listening'")
    type_in(page, "turn on the wake word")
    page.wait_for_function("() => document.getElementById('it').textContent.startsWith('Listening for my name')")
    assert page.evaluate("() => window.hearing") is False
    page.click("#mic")
    page.wait_for_function("() => window.hearing")


def test_bye_said_aloud_is_answered_on_screen_too(page):
    """On 1 January AJ said "Can you sign out?" on the live site, where that still meant "bye": the microphone closed with no word on screen."""
    says(page, "Bye", True)
    page.wait_for_function("() => document.getElementById('it').textContent.startsWith('Bye. The microphone is off')", timeout=15000)
    page.wait_for_function("() => document.getElementById('mic').textContent === 'Talk'")
    assert "/login" not in page.url


def test_what_it_learnt_is_listed_by_kind_and_each_note_can_go(page):
    mine = {"name": "Jo", "sound": "", "look": "", "facts": ["Likes tea"], "known": True, "via": "google", "login": "jo@example.com", "tag": "mine",
            "learning": False, "learned": [], "cannot_learn": "", "learn_fault": ""}
    sent = []

    def me(route):
        if route.request.method == "POST":
            asked = route.request.post_data_json
            sent.append(asked)
            if "learning" in asked:
                mine.update(learning=asked["learning"])
            if "forget" in asked:
                mine["learned"] = [n for n in mine["learned"] if n["text"] != asked["forget"]]
        route.fulfill(json=mine)
    later = [{"id": "1", "kind": "building", "text": "Wants a memory that learns", "first": 1, "last": 1.8e9, "times": 3},
             {"id": "2", "kind": "talks", "text": "Likes short answers", "first": 1, "last": 1.8e9, "times": 1}]
    page.route("**/api/jarvis/me", me)
    page.reload()
    page.wait_for_function("() => window.location.hash !== undefined && document.querySelector('#ask-text')")
    type_in(page, "Learn about me")
    page.wait_for_selector("#learning")
    page.wait_for_timeout(500)
    assert {"learning": True} in sent and "Wants a memory that learns" not in page.inner_text("#view")
    mine["learned"] = later                     # learnt after the pause: the open page finds them by itself
    page.wait_for_selector("text=Wants a memory that learns", timeout=60000)
    view = page.inner_text("#view")
    assert "What you're building" in view and "Came up 3 times" in view and "How you talk" in view and "What you want better" not in view
    page.click("[aria-label='Forget: Likes short answers']")
    page.wait_for_selector("[aria-label='Forget: Likes short answers']", state="detached")
    assert "Likes tea" in page.inner_text("#view")
    mine.update(cannot_learn="This sign-in is shared.", learning=False, learned=[], via="password")
    page.reload()
    page.wait_for_selector("text=This sign-in is shared.")
    assert page.query_selector("#learning") is None
