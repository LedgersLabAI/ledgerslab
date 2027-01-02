"""Websites and music by typing or voice, in a real browser: what opens, what a blocked window says, and that music
obeys. Local server and invented pages: nothing leaves the machine. Skipped without Playwright and Chrome."""
import pytest

from tests.test_jarvis_rendered import CHROME, dashboard  # noqa: F401  (dashboard is a fixture)
from tests.test_talk_rendered import answers, page, type_in  # noqa: F401  (page is a fixture)

pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed")
BLOCK = "() => { window.asks = 0; window.open = () => { window.asks++; return null; }; }"
ON = "() => { const A = window.sources || []; return A.filter((s) => s.on).length; }"
WATCH = """() => { window.sources = []; const make = AudioContext.prototype.createBufferSource;
  AudioContext.prototype.createBufferSource = function () { const s = make.call(this); window.sources.push(s); const start = s.start.bind(s), stop = s.stop.bind(s);
    s.start = (...a) => { s.on = true; start(...a); }; s.stop = (...a) => { s.on = false; stop(...a); }; return s; }; }"""


def said(page):  # noqa: F811
    return page.inner_text("#it")


def test_a_website_opens_beside_the_conversation_without_a_model(page):  # noqa: F811
    asked = []
    page.on("request", lambda r: asked.append(r.url) if "/api/jarvis/command" in r.url else None)
    page.context.route("https://www.youtube.com/**", lambda r: r.fulfill(content_type="text/html", body="<title>Videos</title>"))
    with page.context.expect_page() as opened:
        type_in(page, "Open YouTube")
    opened.value.wait_for_url("https://www.youtube.com/")
    assert opened.value.evaluate("window.opener") is None
    assert said(page) == "Opening YouTube." and not asked and page.url.startswith(page.base)


def test_a_blocked_window_is_never_called_open_and_waits_for_a_press(page):  # noqa: F811
    page.evaluate(BLOCK)
    type_in(page, "open YouTube and the BBC")
    page.wait_for_selector("#acts button")
    assert page.locator("#acts button").all_inner_texts() == ["Open YouTube", "Open the BBC"]
    assert said(page).startswith("Your browser stopped me opening YouTube and the BBC. Press the buttons")
    page.evaluate("() => { window.open = () => ({closed: false, opener: 1, location: {replace: (u) => { window.went = u; }}}); }")
    page.click("#acts button >> nth=0")
    assert page.evaluate("window.went") == "https://www.youtube.com/"
    assert page.locator("#acts button").all_inner_texts() == ["Open the BBC"]


def test_what_the_model_opens_is_checked_and_a_refused_address_is_not_called_open(page):  # noqa: F811
    page.evaluate(BLOCK)
    answers(page, {"find me that thing": {"reply": "Opening it.", "ui": [{"do": "site", "name": ""}]},
                   "the accounts one please": {"reply": "Opening it.", "ui": [{"do": "site", "name": "Nowhere Known"}]}})
    for words, answer in (("find me that thing", "Tell me that page's address"), ("the accounts one please", "I don't know the address of Nowhere Known")):
        type_in(page, words)
        page.wait_for_function("(t) => document.getElementById('it').textContent.includes(t)", arg=answer)
    assert page.evaluate("window.asks") == 0


def test_music_plays_gets_louder_and_stops(page):  # noqa: F811
    page.evaluate(WATCH)
    type_in(page, "play something calm")
    page.wait_for_function(ON, timeout=20000)
    assert said(page) == "Here's something calm."
    type_in(page, "play something upbeat")
    page.wait_for_function("() => window.sources.length === 2", timeout=30000)
    assert page.evaluate(ON) == 1                          # the first stopped: never two at once
    type_in(page, "louder")
    assert said(page) == "Louder."
    type_in(page, "stop the music")
    page.wait_for_function("() => !window.sources.some((s) => s.on)")
    type_in(page, "louder")
    assert said(page) == "There's no music playing."
