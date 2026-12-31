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
         "leader": {"name": "DeepSeek", "passed": 4}, "open": 20, "blocked": 3, "needs": 0, "merged": 8, "next": "Wallet screening"}


def node(code):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    done = subprocess.run(["node", "-e", f"const S = require({json.dumps(str(ASSETS / 'stage.js'))});" + code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def brief(**changes):
    return node(f"console.log(JSON.stringify(S.brief({json.dumps({**FACTS, **changes})})))")


def texts(**changes):
    return [x["text"] for x in brief(**changes)]


def test_an_ordinary_day_goes_urgent_done_running_planned_then_spending():
    said = brief(needs=3, urgent=["Wallet screening"], qa={"open": 3, "passed": 2, "changes": 0}, blocked=0, running=["Faster sign-in"], news=[{"show": ["news"], "text": "A new model is out."}])
    assert [x["text"] for x in said] == [
        "First, what's waiting on you: 3 things need you. The first is Wallet screening.",
        "8 pull requests were merged in the last seven days.",
        "Running now: Faster sign-in.",
        "QA has passed 2 of 3 open pull requests.",
        "Next up is Wallet screening.",
        "AI spending this week is $42 of $100.",
        "A new model is out.",
        "Shall we start with the first one?"]
    assert [x["show"] for x in said] == [["needs"], ["activity"], ["running", "agent:a"], ["qa"], ["next"], ["spend"], ["news"], []]


def test_the_briefing_is_different_when_the_day_is():
    calm = {"needs": 0, "blocked": 0, "working": 0, "qa": None}
    assert texts(**calm)[0] == "Nothing is waiting on you, and nothing is blocked. 20 tasks are open."
    assert texts(**calm)[-1] == "Shall we start on Wallet screening?" and texts(**calm, next=None)[-1] == "What shall we build today?"
    assert "3 tasks are blocked, starting with Bench." in texts(stuck=["Bench"]) and not any("blocked" in x and "tasks are" in x for x in texts(**calm)[1:])
    over = texts(needs=1, critical=1, urgent=["The build is down"], share=1.04, spent="$104")
    assert over[0] == "This is urgent: The build is down." and over[1] == "AI spending this week is $104 of $100: the budget is used up."
    assert "Since you were last here, 1 pull request was merged. The latest is Sign-in." in texts(away={"merged": 1, "latest": "Sign-in"})
    assert not any("merged" in x for x in texts(away={"merged": 0}))               # nothing new is not worth saying
    assert len(texts(needs=2, share=.9, running=["a"], away={"merged": 2})) <= 8


def test_the_pace_and_the_music_follow_the_day():
    moods = node(f"const f = {json.dumps(FACTS)}; console.log(JSON.stringify([S.mood({{...f, blocked: 0, qa: null, working: 0}}), S.mood(f), S.mood({{...f, critical: 1}}), S.mood({{...f, share: 1.2}})]))")
    assert moods == ["calm", "busy", "urgent", "urgent"]
    assert "m.maker.postMessage(window.QuadrahelmStage.mood(stageFigures()))" in APP


def test_only_the_panels_it_talks_about_open():
    spread = re.search(r"function spread\(steps\) \{(.*?)\n    \}", JS, re.S).group(1)
    assert "steps.flatMap((x) => x.show)" in spread and "order.includes(p.id)" in spread


def test_a_title_is_read_as_words():
    assert texts(needs=1, urgent=["`runtime/qa.py`: *retry* the   call."])[0].endswith(": runtime/qa.py: retry the call.")
    assert len(texts(needs=1, urgent=["word " * 60])[0]) < 150


def test_it_settles_into_the_page_and_the_music_follows_the_last_line():
    read = re.search(r"async function read\(\) \{(.*?)\n    \}", JS, re.S).group(1)
    assert 'if (step === steps[steps.length - 1]) app.music("last")' in read and read.rstrip().endswith("settle(true);")
    settle = re.search(r"function settle\(keepTalking\) \{(.*?)\n    \}", JS, re.S).group(1)
    assert "if (still) return close(keepTalking);" in settle and "x.inert = false" in settle and "app.panelSpot" in settle


GREET = """
  const at = (day, hour, min = 0) => new Date(2026, 11, day, hour, min).getTime(), slot = (ms) => Math.floor(ms / 600000);
  const worked = (day, hour, hours) => Array.from({length: hours * 6}, (_, i) => slot(at(day, hour, i * 10)));
  // Every line that can come up at that moment
  const all = (now, used, name = 'AJ') => [...new Set(Array.from({length: 60}, (_, i) => S.greeting(name, now + i * 1000, used, null)))].sort();
"""


def test_the_greeting_follows_the_clock_of_the_device():
    hours = node(GREET + "console.log(JSON.stringify(Array.from({length: 24}, (_, h) => all(at(20, h), []))))")
    for h, lines in enumerate(hours):
        want = "late" if h >= 22 or h < 5 else "early" if h < 7 else "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
        assert len(lines) > 1 and all(want in x and "AJ" in x for x in lines), (h, lines)
        assert not any("again" in x or "hours" in x for x in lines)          # nothing is claimed without a record


def test_the_greeting_notices_late_nights_and_long_days():
    again, long_late, long_day, short, old, tonight = node(GREET + """console.log(JSON.stringify([
      all(at(20, 23), worked(18, 23, 1)), all(at(20, 23), worked(20, 9, 5)), all(at(20, 16), worked(20, 9, 5)),
      all(at(20, 16), worked(20, 9, 3)), all(at(20, 23), worked(10, 23, 1)), all(at(21, 1), worked(20, 23, 1))]))""")
    assert "Late night again, AJ? Still grinding?" in again and not any("hours" in x for x in again)
    assert "5 hours in here today, AJ, and you're still going." in long_late and not any("again" in x for x in long_late)
    assert all("5 hours in here today" in x for x in long_day)
    assert not any("hours" in x for x in short)
    assert not any("again" in x or "Another" in x for x in old + tonight)    # over a week ago, or the same night


def test_the_greeting_varies_and_works_without_a_name():
    same, unnamed = node(GREET + """const first = S.greeting('AJ', at(20, 23), [], null);
      console.log(JSON.stringify([Array.from({length: 60}, (_, i) => S.greeting('AJ', at(20, 23) + i * 1000, [], first)).includes(first), all(at(20, 9), [], '')]))""")
    assert same is False
    assert all(", " not in x and "undefined" not in x for x in unnamed)


def test_what_you_did_stays_in_the_browser():
    assert APP.count('"jarvis.used"') == 3                                   # read, written, cleared: never put in a request
    assert "if (slot === slotNoted || !prefs.intro) return;" in APP


def test_a_figure_that_was_not_read_is_unknown_never_zero():
    said = brief(spent=None, budget=None, qa=None)
    spend = next(s["text"] for s in said if s["show"] == ["spend"])
    assert "unknown" in spend and "$" not in spend and "0" not in spend
    assert not any("QA" in s["text"] for s in said)
    assert "AI spending this week is $0.00, with no weekly budget set." in [s["text"] for s in brief(spent="$0.00", budget=None)]


def test_when_nothing_was_read_the_briefing_says_so_and_never_all_quiet():
    said = [s["text"] for s in brief(unread=True, needs=0, blocked=0, open=0, merged=0, running=[], next=None, leader=None, agents=0, working=0, urgent=[], stuck=[], qa=None)]
    assert said[0].startswith("I can't read GitHub just now") and not any("quiet" in x or "Nothing is waiting" in x for x in said)


def test_one_and_none_read_naturally():
    said = " ".join(s["text"] for s in brief(open=1, blocked=1, needs=1, merged=1, agents=1, working=0, leader=None, qa={"open": 0, "passed": 0, "changes": 0}))
    for part in ("1 task is blocked", "1 pull request was merged", "1 thing needs you."):
        assert part in said
    assert "no task is open" in brief(open=0, blocked=0)[0]["text"]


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


def test_claps_start_the_sound_and_the_briefing_waits_for_its_figures():
    wake = re.search(r"async function wake\(\) \{(.*?)\n    \}", JS, re.S).group(1)
    assert wake.index("app.unlock()") < wake.index('app.music("rise")')
    read = re.search(r"async function read\(\) \{(.*?)\n    \}", JS, re.S).group(1)
    assert "return read();" in wake
    assert read.index("Promise.race([app.ready(), wait(4000)])") < read.index("app.figures()") < read.index("spread(steps)")


def test_it_starts_by_itself_only_when_it_can_be_heard():
    assert "if (app.sound && app.sound()) { wake(); return; }" in JS and 'app.start === "brief") briefing()' in JS
    assert 'sessionStorage.removeItem("jarvis.intro")' in (ASSETS / "login.js").read_text(encoding="utf-8")     # every sign-in
    assert "intro: true, introMusic: true" in APP                                                               # on unless switched off


def test_asking_for_a_brief_plays_it_and_other_requests_do_not():
    pattern = re.search(r"const BRIEF = (/.*?/i);", APP).group(1)
    said = {"Brief me.": True, "give me the brief": True, "OK, give me my morning briefing please": True, "Can you brief me again?": True, "catch me up": True,
            "Quadrahelm, brief me": True, "write a brief for task 34": False, "brief the agents on 34": False, "what did the briefing say about spending?": False}
    assert node(f"console.log(JSON.stringify({json.dumps(list(said))}.map((x) => {pattern}.test(x))))") == list(said.values())


def test_every_letter_of_the_title_has_its_moment():
    title = re.search(r'TITLE = "([^"]+)"', JS).group(1)
    cues = json.loads(re.search(r"CUES = (\[[^\]]+\])", JS).group(1))
    assert title == "RSL-EAMAOL" and len(cues) == len(title) and cues == sorted(cues)


@pytest.mark.parametrize("mood, tempo", [("calm", 112), ("busy", 132), ("urgent", 144)])
def test_the_music_is_made_from_notes_and_never_clips(mood, tempo):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    done = subprocess.run(["node", "-e", f"""const m = require({json.dumps(str(ASSETS / 'stage-music.js'))}).song('{mood}');
      const level = (x, a, b) => {{ let s = 0; for (let i = a; i < b; i++) s += x[i] * x[i]; return Math.sqrt(s / (b - a)); }};
      console.log(JSON.stringify({{build: m.build, end: m.end, sides: m.sides.map((x) => ({{n: x.length, bad: x.some((v) => !Number.isFinite(v)), peak: x.reduce((p, v) => Math.max(p, Math.abs(v)), 0),
        bars: Array.from({{length: 11}}, (_, b) => level(x, Math.floor(b * x.length / 11), Math.floor((b + 1) * x.length / 11)))}}))}}));"""], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    made = json.loads(done.stdout)
    assert abs(made["build"] - 720 / tempo) < .001 and abs(made["end"] - 2640 / tempo) < .001
    for side in made["sides"]:
        assert side["n"] == round(2640 / tempo * 44100) and not side["bad"] and .5 < side["peak"] <= .8901
        assert min(side["bars"][3:]) > max(side["bars"][1:3])                # it opens up when the panels do
    assert not list(ASSETS.glob("*.mp3"))
