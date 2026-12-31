"""The talking intro (runtime/tower_assets/stage.js), run in Node with made-up figures and sound.

What it says must match the figures it is given, a figure that was not read must
be called unknown, panels must stay in view, and only a double clap wakes it.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "runtime" / "tower_assets"
JS = (ASSETS / "stage.js").read_text(encoding="utf-8")
APP = (ASSETS / "jarvis.js").read_text(encoding="utf-8")
FACTS = {"spent": "$42", "budget": "$100", "qa": {"open": 3, "passed": 2, "changes": 1}, "agents": 4, "working": 1, "agentPanels": ["agent:a"],
         "leader": {"name": "DeepSeek", "passed": 4}, "open": 20, "blocked": 3, "needs": 0, "merged": 8}


def node(code):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    done = subprocess.run(["node", "-e", f"const S = require({json.dumps(str(ASSETS / 'stage.js'))});" + code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def brief(**changes):
    return node(f"console.log(JSON.stringify(S.brief({json.dumps({**FACTS, **changes})})))")


def test_the_briefing_reads_the_figures_in_the_agreed_order():
    said = brief()
    assert [s["text"] for s in said] == [
        "AI spending this week is $42 of $100.",
        "QA has passed 2 of 3 open pull requests, and asked for changes on 1.",
        "1 of your 4 agents is working. DeepSeek leads the board, with 4 passed.",
        "20 tasks are open, and 3 are blocked.",
        "8 pull requests were merged in the last seven days.",
        "Nothing is waiting on you. What shall we build today?"]
    assert [s["show"] for s in said] == [["spend"], ["qa"], ["agent:a"], ["next"], ["activity"], ["needs"]]


def test_a_figure_that_was_not_read_is_unknown_never_zero():
    said = brief(spent=None, budget=None, qa=None)
    assert "unknown" in said[0]["text"] and "$" not in said[0]["text"] and "0" not in said[0]["text"]
    assert not any("QA" in s["text"] for s in said)
    assert brief(spent="$0.00", budget=None)[0]["text"] == "AI spending this week is $0.00, with no weekly budget set."


def test_one_and_none_read_naturally():
    said = " ".join(s["text"] for s in brief(open=1, blocked=1, needs=1, merged=1, agents=1, working=0, leader=None, qa={"open": 0, "passed": 0, "changes": 0}))
    for part in ("1 task is open, and 1 is blocked.", "1 pull request was merged", "1 thing needs you.", "Your agents are ready.", "No pull request is open for QA."):
        assert part in said
    assert "No task is open." in [s["text"] for s in brief(open=0, blocked=0)]


@pytest.mark.parametrize("aspect", [0.46, 0.75, 1.33, 1.78, 2.4])
def test_the_panels_being_talked_about_stay_on_screen_and_apart(aspect):
    for n in (1, 2, 3, 4):
        spots = node(f"console.log(JSON.stringify(S.slots({n}, {aspect})))")
        assert len(spots) == n
        for s in spots:
            assert abs(s["x"]) + s["w"] / 2 <= aspect and abs(s["y"]) + s["h"] / 2 <= 1, (n, s)
        for i, a in enumerate(spots):
            for b in spots[i + 1:]:
                assert abs(a["x"] - b["x"]) >= a["w"] or abs(a["y"] - b["y"]) >= a["h"], (n, a, b)


def test_the_panels_open_from_the_centre_and_hold_still_when_motion_is_reduced():
    start, later, still, still_later = node("console.log(JSON.stringify([S.ring(3, 9, 0, 1.6), S.ring(3, 9, 6, 1.6), S.ring(3, 9, 0, 1.6, true), S.ring(3, 9, 6, 1.6, true)]))")
    assert abs(start["x"]) < .01 and abs(start["z"]) < .01 and start["alpha"] == 0
    assert abs(later["x"]) + abs(later["z"]) > .5 and later["alpha"] == 1
    assert still == still_later and still["alpha"] == 1


def test_only_a_double_clap_wakes_it():
    heard = node("""
      const RATE = 48000, run = (sound) => { let n = 0; const d = new S.ClapDetector(RATE, () => n++);
        for (let i = 0; i + 512 <= sound.length; i += 512) d.push(sound.subarray(i, i + 512)); return n; };
      let seed = 7; const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x3fffffff - 1; };
      const make = (secs, fn) => Float32Array.from({length: secs * RATE}, (_, i) => fn(i / RATE) + rnd() * .001);
      const clap = (t, at) => t < at ? 0 : rnd() * .6 * Math.exp(-(t - at) * 90);
      console.log(JSON.stringify({two: run(make(2, (t) => clap(t, .6) + clap(t, 1.0))), one: run(make(2, (t) => clap(t, .6))),
        slow: run(make(3, (t) => clap(t, .5) + clap(t, 2.0))),
        voice: run(make(3, (t) => .3 * Math.sin(2 * Math.PI * 140 * t) * Math.max(0, Math.sin(2 * Math.PI * 1.7 * t)))), hush: run(make(2, () => 0))}));""")
    assert heard == {"two": 1, "one": 0, "slow": 0, "voice": 0, "hush": 0}


def test_the_intro_reads_and_sends_nothing_itself():
    for word in ("fetch(", "XMLHttpRequest", "WebSocket", "localStorage", "sessionStorage", "innerHTML", "MediaRecorder"):
        assert word not in JS, word


def test_it_opens_once_a_session_for_the_administrator_and_can_be_switched_off():
    due = re.search(r"function introDue\(\) \{(.*?)\n  \}", APP, re.S).group(1)
    for need in ("state.operator", "prefs.intro", "!reduced()", 'sessionStorage.getItem("jarvis.intro")'):
        assert need in due
    assert 'pref("intro"' in APP


def test_every_letter_of_the_title_has_its_moment():
    title = re.search(r'TITLE = "([^"]+)"', JS).group(1)
    cues = json.loads(re.search(r"CUES = (\[[^\]]+\])", JS).group(1))
    assert title == "RSL-EAMAOL" and len(cues) == len(title) and cues == sorted(cues)
