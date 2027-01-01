"""The page while the site restarts, in a real browser: a file that never arrived, and a server that stops answering.

On 31 December the live page opened during a restart without talk.js and showed "Cannot read properties of
undefined (reading 'Gate')"; speaking to it then said "Transcription failed: unreadable response". Local server,
pretend error pages: nothing is sent anywhere.
"""
import pytest

from tests.test_jarvis_rendered import CHROME, dashboard  # noqa: F401  (dashboard is a fixture)
from tests.test_talk_rendered import page, type_in  # noqa: F401  (page is a fixture)

pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome is not installed")
WORDS = "() => document.getElementById('it').textContent"


def host_error(route, status=502):
    """What the host itself answers with while the server is away: a page, not JSON."""
    route.fulfill(status=status, content_type="text/html", body="<!DOCTYPE html><title>502</title>Bad Gateway")


@pytest.fixture
def faults(page):  # noqa: F811
    seen = []
    page.on("pageerror", lambda e: seen.append(str(e)))
    return seen


@pytest.mark.parametrize("file", ["talk.js", "look.js", "home.css", "jarvis.js"])
def test_a_file_lost_in_a_restart_is_explained_and_the_page_opens_again_by_itself(page, faults, file):  # noqa: F811
    down = {"on": True}
    for path in (f"**/{file}", "**/healthz"):
        page.route(path, lambda r: host_error(r) if down["on"] else r.continue_())
    page.reload()
    page.wait_for_function("() => document.getElementById('it').textContent.includes('restarting')")
    page.wait_for_timeout(3500)                     # still down: it waits, and doesn't reload into another error
    assert "restarting" in page.evaluate(WORDS)
    down["on"] = False
    page.wait_for_function("() => window.QuadrahelmRestart && !window.QuadrahelmRestart.incomplete && document.querySelectorAll('#minis .mini').length > 0")
    assert page.evaluate("() => !!window.QuadrahelmTalk.Gate")
    assert faults == []


def test_a_file_that_never_comes_back_stops_the_reloading(page, faults):  # noqa: F811
    opened = []
    page.on("domcontentloaded", lambda _: opened.append(1))
    page.route("**/talk.js", lambda r: host_error(r))
    page.evaluate("() => sessionStorage.setItem('quadrahelm.reloads', JSON.stringify([1, 2, 3].map((n) => Date.now() - n * 1000)))")
    page.reload()
    page.wait_for_function("() => document.getElementById('it').textContent.includes('still isn’t loading')")
    count = len(opened)
    page.wait_for_timeout(4000)
    assert count == len(opened) == 2                # the page as opened, one more try, then it says so and stops
    assert faults == []


@pytest.mark.parametrize("status", [502, 503, 504])
def test_a_question_during_a_restart_says_so_and_says_when_it_is_back(page, faults, status):  # noqa: F811
    down = {"on": True}
    for path in ("**/api/jarvis/command", "**/healthz"):
        page.route(path, lambda r: host_error(r, status) if down["on"] else r.continue_())
    type_in(page, "what is the oldest open task about")
    page.wait_for_function("() => document.getElementById('it').textContent.includes('probably restarting')")
    type_in(page, "and the newest one")
    page.wait_for_function("() => document.getElementById('it').textContent.includes('Still no answer')")
    down["on"] = False
    page.wait_for_function("() => document.getElementById('it').textContent === 'I’m back. Please ask me again.'")
    assert faults == []


def test_it_does_not_say_it_is_back_while_the_server_comes_and_goes(page, faults):  # noqa: F811
    down, asked = {"on": True}, []

    def state(route):
        asked.append(1)
        host_error(route) if down["on"] else route.fallback()
    page.route("**/api/jarvis/command", lambda r: host_error(r))
    page.route("**/api/jarvis/state*", state)       # /healthz answers, but the page still can't catch up
    type_in(page, "what is the oldest open task about")
    page.wait_for_function("() => document.getElementById('it').textContent.includes('probably restarting')")
    page.wait_for_timeout(4500)
    assert asked and "I’m back" not in page.evaluate(WORDS)
    down["on"] = False
    page.wait_for_function("() => document.getElementById('it').textContent === 'I’m back. Please ask me again.'")
    assert faults == []


def test_without_its_restart_watcher_the_page_still_says_when_the_server_is_back(page, faults):  # noqa: F811
    page.route("**/restart.js", lambda r: host_error(r))
    page.reload()
    page.wait_for_function("() => document.querySelectorAll('#minis .mini').length > 0")
    assert page.evaluate("() => window.QuadrahelmRestart === undefined")
    page.route("**/api/jarvis/command", lambda r: host_error(r))
    type_in(page, "what is the oldest open task about")
    page.wait_for_function("() => document.getElementById('it').textContent === 'I’m back. Please ask me again.'")
    assert faults == []


def test_speaking_during_a_restart_never_says_the_transcription_failed(page, faults):  # noqa: F811
    down, sent = {"on": True}, []

    def transcribe(route):
        sent.append(1)
        host_error(route)
    page.route("**/api/jarvis/voice/transcribe", transcribe)
    page.route("**/healthz", lambda r: host_error(r) if down["on"] else r.continue_())
    said = []
    page.expose_function("heard", lambda text: said.append(text))
    page.evaluate("() => new MutationObserver(() => window.heard(document.getElementById('it').textContent)).observe(document.getElementById('it'), {childList: true, subtree: true, characterData: true})")
    # You speak once: heard after half a second, finished a second later.
    page.evaluate("""() => { let n = 0; window.QuadrahelmTalk.Gate.prototype.step = function () { n += 1;
      if (n === 10) { this.speech = true; return 'start'; } if (n === 30) { this.speech = false; return 'end'; } return ''; }; }""")
    page.click("#mic")
    page.wait_for_function("() => document.getElementById('it').textContent.includes('probably restarting')", timeout=20000)
    down["on"] = False
    page.wait_for_timeout(4500)
    assert sent and any("I’m back" in s for s in said)
    assert not any("Transcription failed" in s for s in said)
    assert faults == []
