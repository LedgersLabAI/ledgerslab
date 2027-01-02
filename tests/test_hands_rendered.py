"""Websites and music by typing or voice, in a real browser: what opens, what a blocked window says, and that music
obeys. Local server and invented pages: nothing leaves the machine. Skipped without Playwright and Chrome."""
import json

import pytest

from runtime.songs import Songs
from tests import test_jarvis_rendered as shared
from tests.test_jarvis_rendered import CHROME, dashboard  # noqa: F401  (dashboard is a fixture)
from tests.test_talk_rendered import answers, page, talks, type_in  # noqa: F401  (page is a fixture)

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


# A pretend YouTube player: it says it is ready and playing, and keeps what it was told.
PLAYER = """<title>x</title><script>window.told = []; const say = (d) => parent.postMessage(JSON.stringify(d), '*');
  addEventListener('message', (e) => { const d = JSON.parse(e.data); if (d.event === 'listening') { say({event: 'onReady'}); say({event: 'onStateChange', info: 1}); } else told.push([d.func, ...d.args]); });</script>"""


@pytest.fixture(autouse=True)
def server(monkeypatch):
    """The dashboard's own Jarvis, with a song search that has no key until a test gives it one."""
    made, make = [], shared.make_jarvis

    def with_songs(*a, **k):
        j, reader = make(*a, **k)
        j.songs = Songs(lambda *a: (500, b"{}"), env={})
        made.append(j)
        return j, reader
    monkeypatch.setattr(shared, "make_jarvis", with_songs)
    return made


@pytest.fixture
def songs(server, page):  # noqa: F811
    """The same page on a server that can find songs: the real address rule (CSP) is the one that lets the player in."""
    found = [{"id": "abcdefghijk", "title": "Feeling Good", "by": "Nina Simone"}, {"id": "bcdefghijkl", "title": "Another", "by": "Nina Simone"}]
    page.server = server[0]
    page.server.songs.env = {"JARVIS_YOUTUBE_KEY": "made-up"}
    page.server.songs.transport = lambda *a: (200, json.dumps({"items": [{"id": {"videoId": v["id"]}, "snippet": {"title": v["title"]}} for v in found]}).encode())
    page.asked = []
    page.context.route("https://www.youtube.com/embed/**", lambda r: (page.asked.append(r.request), r.fulfill(content_type="text/html", body=PLAYER)))
    page.reload()
    page.wait_for_function("() => document.querySelector('#minis a, #minis button')")
    page.wait_for_timeout(800)
    yield page


def told(page):  # noqa: F811
    return page.frame_locator("#song iframe").locator("html").evaluate("() => window.told")


def test_a_named_song_plays_in_view_and_obeys(songs):
    type_in(songs, "play Nina Simone")
    songs.wait_for_selector("#song iframe")
    assert said(songs) == "Finding “Nina Simone” on YouTube."
    songs.wait_for_timeout(600)
    sent = songs.asked[0]
    assert "/embed/abcdefghijk?" in sent.url and "autoplay=1" in sent.url and "playlist=bcdefghijkl" in sent.url
    assert sent.headers.get("referer", "").startswith(songs.base)            # YouTube plays nothing for a site that won't say who it is
    box = songs.locator("#song iframe").bounding_box()
    assert box["width"] >= 200 and box["height"] >= 200 and box["x"] >= 0 and box["x"] + box["width"] <= 1440 and box["y"] + box["height"] <= 900
    assert songs.evaluate("([x, y]) => document.elementFromPoint(x, y).tagName", [box["x"] + 200, box["y"] + 130]) == "IFRAME"     # nothing on top
    for words in ("louder", "pause the music", "resume the music", "next song"):
        type_in(songs, words)
        songs.wait_for_timeout(250)
    got = told(songs)
    assert [g[0] for g in got] == ["setVolume", "setVolume", "pauseVideo", "playVideo", "nextVideo"] and got[1][1] > got[0][1]
    type_in(songs, "stop the music")
    songs.wait_for_selector("#song", state="detached")


def test_a_question_that_needs_a_yes_pauses_the_song(songs):
    answers(songs, {"pause 34 please": {"reply": "Shall I?", "proposal": {"token": "t", "id": "t", "action": "pause", "summary": "x", "expires_at": 9999999999}}})
    type_in(songs, "play Nina Simone")
    songs.wait_for_selector("#song iframe")
    songs.wait_for_timeout(500)
    type_in(songs, "pause 34 please")
    songs.wait_for_timeout(500)
    assert told(songs)[-1] == ["pauseVideo"]
    type_in(songs, "no")
    songs.wait_for_timeout(500)
    assert told(songs)[-1] == ["playVideo"] and songs.confirmed == []


def test_the_words_of_a_song_are_never_taken_as_yours(songs):
    """A "yeah" sung just before the question was asked is heard after it. Your own, once the song has paused, counts."""
    heard, sent = ["yeah yeah yeah", "merge it all tonight", "Quadrahelm, what about 34?", "yeah", "yes"], []
    offer = {"reply": "Shall I?", "proposal": {"token": "t", "id": "t", "action": "pause", "summary": "x", "expires_at": 9999999999}}
    songs.route("**/api/jarvis/command", lambda r: (sent.append(r.request.post_data_json["text"]), r.fulfill(json={"ui": [], **offer})))
    talks(songs, heard)
    type_in(songs, "play Nina Simone")
    songs.wait_for_selector("#song iframe")
    songs.click("#mic")
    songs.wait_for_timeout(1200)
    for left in (4, 3):
        songs.evaluate("window.say = 1")
        songs.wait_for_timeout(900)
        assert len(heard) == left and sent == [] and "first while a song plays" in songs.inner_text("#voice-state")
    songs.evaluate("window.say = 1")
    songs.wait_for_timeout(1000)                           # the song has paused by now, and its question waits
    assert sent == ["what about 34?"]
    songs.evaluate("window.say = 1")                       # sung before it paused
    songs.wait_for_timeout(900)
    assert songs.confirmed == []
    songs.wait_for_timeout(2800)
    songs.evaluate("window.say = 1")
    songs.wait_for_timeout(900)
    assert len(songs.confirmed) == 1


def test_a_song_that_cannot_be_found_offers_youtube_instead(songs):
    songs.server.songs.transport = lambda *a: (403, b'{"error": {"errors": [{"reason": "quotaExceeded"}]}}')
    type_in(songs, "play Another Song Entirely")
    songs.wait_for_selector("#acts button")
    assert "searches are used up" in said(songs) and songs.locator("#acts button").inner_text() == "Open YouTube" and not songs.locator("#song").count()


def test_without_a_key_the_page_may_show_no_other_site(page):  # noqa: F811
    answer = page.request.get(page.base + "/")
    assert "frame-src 'self';" in answer.headers["content-security-policy"]
