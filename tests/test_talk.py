"""The spoken conversation's rules (runtime/tower_assets/talk.js), run in Node: which words are
orders, telling Quadrahelm's own voice from yours, and hearing you start and stop."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

TALK = Path(__file__).resolve().parents[1] / "runtime" / "tower_assets" / "talk.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def node(code):
    done = subprocess.run(["node", "-e", f"const T = require({json.dumps(str(TALK))});" + code],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def orders(*said):
    return node(f"console.log(JSON.stringify({json.dumps(said)}.map(T.order)))")


def test_shut_up_and_quiet_work_the_first_time_however_they_are_said():
    said = ["Shut up.", "shut up please", "OK, be quiet now", "Quiet!", "Quadrahelm, stop talking", "stop", "enough",
            "Oh just shut up", "go quiet for a bit", "Jarvis, hush"]
    assert orders(*said) == ["quiet"] * len(said)


def test_bye_closes_the_microphone():
    said = ["Bye.", "bye bye", "Goodbye, Quadrahelm", "OK thanks, bye", "log out", "that's all", "Switch off", "good night"]
    assert orders(*said) == ["off"] * len(said)


def test_ordinary_requests_are_not_orders():
    said = ["Stop everything", "stop the agents", "stop working on task 34", "Why did it go quiet yesterday?",
            "enough about that, show me the spending", "switch off the auto merge", "what is off today", ""]
    assert orders(*said) == [""] * len(said)


def test_its_name_or_wake_up_brings_it_back_with_what_was_asked():
    got = node("""console.log(JSON.stringify(["wake up", "Quadrahelm, show me the agents", "Quadraham wake up", "hey Jarvis what's running", "Codraham, the PRs", "Quadra hem, stop",
        "I told her to pass the salt", "the quadrant is full"].map(T.woken)))""")
    assert got[:6] == ["", "show me the agents", "", "what's running", "the PRs", "stop"]
    assert got[6] is None and got[7] is None


def test_its_own_voice_is_not_taken_for_yours():
    got = node("""const own = "Four agents are working and two pull requests are waiting for you.";
      console.log(JSON.stringify([T.echo("two pull requests are waiting", own), T.echo("agents are working", own),
        T.echo("show me the spending", own), T.echo("", own)]))""")
    assert got == [True, True, False, False]


GATE = """
  function run(gate, parts) {           // parts: [milliseconds, level, is it talking]
    const seen = []; let at = 0;
    for (const [ms, level, talking] of parts) for (let i = 0; i < ms; i += 50, at += 50) {
      const e = gate.step(level * (.8 + .4 * ((i / 50) % 2)), talking); if (e) seen.push([e, at]);
    }
    return seen;
  }
"""


def test_it_hears_you_start_and_stop():
    seen = node(GATE + "console.log(JSON.stringify(run(new T.Gate(), [[2000, 1, false], [1500, 20, false], [400, 1, false], [800, 20, false], [2000, 1, false]])))")
    assert [e for e, _ in seen] == ["start", "end"]          # the short pause in the middle doesn't cut you off
    assert 2000 <= seen[0][1] <= 2250 and 5400 <= seen[1][1] <= 5800


def test_its_own_voice_from_the_speakers_does_not_interrupt_it():
    seen = node(GATE + "console.log(JSON.stringify(run(new T.Gate(), [[2000, 1, false], [10000, 6, true], [1500, 1, false]])))")
    assert seen == []


def test_you_interrupt_it_within_a_third_of_a_second():
    seen = node(GATE + "console.log(JSON.stringify(run(new T.Gate(), [[2000, 1, false], [3000, 6, true], [1000, 30, true]])))")
    assert seen and seen[0][0] == "start" and seen[0][1] - 5000 <= 300


def test_a_knock_is_not_speech():
    assert node(GATE + "console.log(JSON.stringify(run(new T.Gate(), [[2000, 1, false], [100, 60, false], [2000, 1, false]])))") == []


def test_after_a_mistake_it_takes_more_to_interrupt():
    got = node("const g = new T.Gate(), before = g.limit(true); g.mistaken(12); console.log(JSON.stringify([before, g.limit(true)]))")
    assert got[1] > got[0]
