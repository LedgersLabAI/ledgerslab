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
    said = ["Bye.", "bye bye", "Goodbye, Quadrahelm", "OK thanks, bye", "that's all", "Switch off", "good night"]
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


def about(*said, asked=False):
    return node(f"console.log(JSON.stringify({json.dumps(said)}.map((x) => T.about(x, {json.dumps(asked)}))))")


def test_it_learns_a_new_name_however_it_is_given():
    said = {"Call me Jay.": "Jay", "No, call me Jay": "Jay", "please call me jay from now on": "Jay", "You can call me M. J.": "MJ", "call me MJ": "MJ",
            "Don't call me AJ, call me Jay": "Jay", "My name is Jay": "Jay", "my name's actually Jay, not AJ": "Jay", "Change my name to Jay please": "Jay",
            "I'd rather be called Jay": "Jay", "I prefer to be called Mary Ann": "Mary Ann", "Quadrahelm, my name should be Jay": "Jay", "I go by Jay": "Jay",
            "call me O\u2019Brien": "O'Brien", "Can you call me Zo\u00eb instead?": "Zo\u00eb"}
    assert about(*said) == [{"do": "rename", "name": n} for n in said.values()]


def test_it_knows_when_you_ask_who_you_are():
    said = ["What is my name?", "what's my name", "Whats my name?", "Do you know my name?", "Say my name", "Tell me my name", "Who am I?", "What do you call me?",
            "What are you going to call me?", "Do you remember my name?", "Quadrahelm, what is my name?", "So what's my name then?", "do you know who I am", "Can you remember my name",
            "Have you forgotten my name?", "Do you know me?", "What am I called?"]
    assert about(*said) == [{"do": "who"}] * len(said)


def test_it_asks_or_tells_what_it_keeps():
    assert about("Change my name", "Don't call me AJ", "That's not my name", "stop calling me that") == [{"do": "ask"}] * 4
    assert about("What do you know about me?", "what do you remember about me", "What have you learned about me?") == [{"do": "know"}] * 3


def test_learning_is_switched_by_whole_sentences_only():
    on = ["Learn about me", "Please learn about me as we talk.", "Start learning about me", "Can you learn more about me?"]
    off = ["Stop learning about me", "Don't learn about me any more", "never learn about me"]
    assert about(*on) == [{"do": "learn", "on": True}] * len(on) and about(*off) == [{"do": "learn", "on": False}] * len(off)
    assert about("Build a page that can learn about me and my team", "Create a task: learn about me", "I want agents to learn from me and the code") == [None] * 3


def test_it_is_told_to_ignore_one_numbered_thing():
    on = ["Ignore issue 354", "Ignore issue, Jo. 354.", "Please ignore #354", "Stop bringing up task 354", "Don't mention 354 again", "never talk about issue number 354", "I told you to ignore 354"]
    off = ["Stop ignoring 354", "bring back issue 354", "Bring 354 back please"]
    assert about(*on) == [{"do": "ignore", "number": 354}] * len(on) and about(*off) == [{"do": "unignore", "number": 354}] * len(off)
    other = ["Ignore the first 3", "ignore the last 2 messages", "Ignore 354 and open 355", "Don't show me 3 tasks", "Create a task: ignore issue 354", "ignore the issue in 354", "pause 354", "Ignore task after 354", "Ignore task before 354", "ignore issue jo 354", "Ignore issue, NOT #354", "Ignore issue, Not. 354", "Ignore issue, Jo 354"]
    assert about(*other) == [None] * len(other)


def test_it_keeps_and_drops_a_fact_about_you():
    said = {"Remember that I like short answers": ("remember", "I like short answers"), "please remember I work late.": ("remember", "I work late"),
            "Can you remember that my dog is called Rex?": ("remember", "my dog is called Rex"), "Forget that I work late": ("forget", "I work late"),
            "forget about my dog": ("forget", "my dog"), "Forget everything you know about me": ("forget", "everything")}
    assert about(*said) == [{"do": do, "what": what} for do, what in said.values()]


def test_other_questions_are_left_alone():
    said = ["Forget it", "remember to call the bank", "Do you remember what we decided?", "Forget the last one", "Remember when we met?",
            "What is your name?", "Who are you?", "Call me when it's done", "call me back later", "What is the name of the project?", "Rename task 34", "I'm working late",
            "Show me my tasks", "Who is working?", "What are you doing?", "Name my top task", "Change my budget", "What do you know about task 34?", "I prefer the dark theme over light",
            "Tell me about the agents", "Who are you working for", "my pull requests", "Call the agents", ""]
    assert about(*said) == [None] * len(said)


def test_a_bare_name_counts_only_when_it_has_just_asked():
    assert about("Jay", "It's Jay.", "No, Jay please", "I'm Jay", asked=True) == [{"do": "rename", "name": "Jay"}] * 4
    assert about("Jay", "It's Jay.") == [None, None]
    assert about("What's running?", "show me the spending", "never mind", asked=True)[:2] == [None, None]


def test_your_name_is_answered_on_the_device_and_sent_along():
    app = (TALK.parent / "jarvis.js").read_text(encoding="utf-8")
    assert "state.operator_name ||" not in app.replace("(state && state.operator_name) ||", "")          # one place decides what you are called
    assert app.index("Talk.about(bare") < app.index('api("/api/jarvis/command"')
    assert "called: myName()" in app and 'id: "call-me"' in app


def test_switching_who_answers_by_company_or_model_name():
    said = {"Can you switch the model to Anthropic?": "anthropic", "use Claude": "anthropic", "talk to me with GPT": "openai",
            "switch from Claude to Grok": "xai", "let's try Gemini instead": "gemini", "go back to automatic": "auto",
            "you choose the model": "auto", "change the model": "ask"}
    got = node(f"console.log(JSON.stringify({json.dumps(list(said))}.map((t) => (T.maker(t) || {{}}).id || null)))")
    assert dict(zip(said, got)) == said


def test_talking_about_a_company_does_not_switch_to_it():
    said = ["how is Grok doing", "why did Claude fail", "send Claude to review 342", "what did we spend on OpenAI",
            "show me the agents"]
    assert node(f"console.log(JSON.stringify({json.dumps(said)}.map(T.maker)))") == [None] * len(said)


def test_the_page_and_the_server_know_the_same_companies():
    from runtime.jarvis_brain import COMPANIES
    from runtime.providers import CHAT_COMPANIES
    assert {m["id"]: m["name"] for m in node("console.log(JSON.stringify(T.makers))")} == COMPANIES
    assert set(CHAT_COMPANIES) == set(COMPANIES)


def test_changing_your_name_again_and_again_always_takes_the_last_one():
    said = ["Call me MJ", "no, call me AJ", "actually call me MJ", "My name is AJ", "Call me Aman"]
    assert [a["name"] for a in node(f"console.log(JSON.stringify({json.dumps(said)}.map((s) => T.about(s))))")] == ["MJ", "AJ", "MJ", "AJ", "Aman"]


def test_when_its_voice_fails_no_other_voice_takes_over():
    page = (TALK.parent / "jarvis.js").read_text()
    speak = page[page.index("async function speak("):page.index("function listening()")]
    own, browser = speak.split("new SpeechSynthesisUtterance", 1)
    failed = own[own.index("} catch (err) {\n        // One voice only"):]
    assert "return ended;\n      }\n    }" in failed           # its own voice failing never reaches the browser's


def test_names_from_anywhere_said_or_spelt():
    names = ["Vidya", "Chutia", "Lakshmi", "Oluwaseun", "Siobhan", "Zoë", "Søren", "Nguyễn", "O'Brien", "Anne-Marie", "محمد", "विद्या"]
    assert [a and a["name"] for a in about(*[f"call me {n}" for n in names])] == names
    said = ["my name is V I D Y A", "it's spelt V-I-D-Y-A", "my name is M J", "no, it's spelled L A K S H M I"]
    assert [a and a["name"] for a in about(*said)] == ["Vidya", "Vidya", "MJ", "Lakshmi"]


def test_it_learns_how_a_name_sounds():
    assert about("it's pronounced Vid-yah", "say my name like Shi-vawn", "pronounce it as Ay Jay") == [
        {"do": "sound", "name": n} for n in ("Vid-yah", "Shi-vawn", "Ay Jay")]
    assert about("say it like you mean it", "say that again", "how is it pronounced?") == [None, None, None]


def test_a_new_name_said_over_its_own_answer_is_heard():
    heard = [["call me AJ", "Got it. I'll call you AJ from now on."], ["No, call me MJ", "Got it. I'll call you MJ from now on."],
             ["I'll call you AJ from now on", "Got it. I'll call you AJ from now on."]]
    assert node(f"console.log(JSON.stringify({json.dumps(heard)}.map(([a, b]) => T.echo(a, b))))") == [False, False, True]


def test_the_sound_replaces_the_name_only_where_it_is_a_word():
    said = [["You're Al. Also, all is well, Al.", "Al", "Ahl"], ["Hello विद्या.", "विद्या", "Vid-yah"], ["Hi AJ", "AJ", ""]]
    assert node(f"console.log(JSON.stringify({json.dumps(said)}.map((x) => T.sounded(...x))))") == [
        "You're Ahl. Also, all is well, Ahl.", "Hello Vid-yah.", "Hi AJ"]


def test_a_screen_opens_by_name_and_anything_less_plain_goes_to_the_conversation():
    screens = {"ledger": "Spend", "needs-you": "Needs you", "qa": "QA reviews", "tasks": "Tasks", "more": "All screens"}
    def place(*said):
        return node(f"console.log(JSON.stringify({json.dumps(said)}.map((t) => T.place(t, {json.dumps(screens)}))))")
    opens = place("open the ledger", "Show me the spending, please", "can you go to needs you", "Q&A screen", "bring up QA", "show me all the screens")
    assert [p and p.get("to") for p in opens] == ["ledger", "ledger", "needs-you", None, "qa", "more"]
    assert [p["do"] for p in place("next", "go to the previous screen", "go home", "show me everything", "close it")] == ["turn", "turn", "home", "home", "home"]
    assert place("focus on the tasks")[0]["do"] == "focus"
    assert [(p["do"], p["to"]) for p in place("switch to light mode", "make it dark")] == [("theme", "light"), ("theme", "dark")]
    assert place("show me why 34 is blocked", "open a pull request for the login page", "what did we spend on QA",
                 "last", "open the ledger and pause Grok", "show me the spending by Claude last week") == [None] * 6


def test_basic_orders_need_no_model():
    cases = {"shut up": {"do": "quiet"}, "Bye!": {"do": "bye"}, "sign out": {"do": "leave"}, "wake up": {"do": "here"},
             "Quadrahelm, are you there?": {"do": "here"}, "take the tour": {"do": "tour"}, "Can you show me the tour again?": {"do": "tour"},
             "Which model are you using?": {"do": "who"}, "show me task 34": {"do": "record", "kind": "task", "number": 34},
             "open issue #34": {"do": "record", "kind": "task", "number": 34},
             "open pull request 358 please": {"do": "record", "kind": "pr", "number": 358}}
    assert node(f"console.log(JSON.stringify({json.dumps(list(cases))}.map(T.basic)))") == list(cases.values())


def test_the_music_stops_by_any_of_its_usual_orders_and_needs_no_model():
    off = ["Can you switch off the music, please?", "switch the music off", "turn off the music", "stop the music", "Please mute that song", "music off", "no music",
           "stop playing music", "kill the background music"]
    assert node(f"console.log(JSON.stringify({json.dumps(off)}.map(T.basic)))") == [{"do": "music", "intro": False}] * len(off)
    assert node('console.log(JSON.stringify(["no intro music", "turn off the intro music"].map(T.basic)))') == [{"do": "music", "intro": True}] * 2
    others = ["is the music too loud?", "stop task 34", "turn off the music feature flag on 34", "build a music page"]
    assert node(f"console.log(JSON.stringify({json.dumps(others)}.map(T.basic)))") == [None] * len(others)


def test_longer_requests_are_left_to_the_conversation():
    said = ["show me why task 34 is blocked", "which model is best for reviews?", "stop everything", "stop task 34",
            "what did the tour say about merging?", "hello, how is 34 doing?", "send Claude to task 34"]
    assert node(f"console.log(JSON.stringify({json.dumps(said)}.map(T.basic)))") == [None] * len(said)


def test_only_a_plain_yes_or_no_answers_the_briefings_question():
    said = {"yes": ["Yes", "yes please", "Sure.", "OK", "ok, let's", "Let\u2019s do it", "please do that", "Go ahead", "yeah, start with that", "please"],
            "no": ["No", "Not now", "not yet, thanks", "No thanks", "ok, not now", "never mind", "stop", "Please, not today"],
            "": ["please stop everything", "stop everything", "stop all the agents", "please show me the spending", "let's see the agents",
                 "yes, but stop task 34", "no, show me the agents", "ok what is blocked", "thanks", "now", "first", "Quadrahelm", "thank you, Quadrahelm", "cancel task 34", "sure, merge 36", ""]}
    for answer, lines in said.items():
        got = node(f"console.log(JSON.stringify({json.dumps(lines)}.map(T.reply)))")
        assert dict(zip(lines, got)) == dict.fromkeys(lines, answer)


def test_closing_what_is_open_needs_no_model():
    """AJ said "Okay, close the screen" over an open task on 1 January; the model failed and nothing closed."""
    screens = {"needs-you": "Needs you", "tasks": "Tasks", "prs": "Pull requests", "agents": "Agents", "ledger": "Spend", "settings": "Settings", "guide": "Guide", "log": "What I did", "controls": "Controls", "more": "All screens"}

    def closes(*said):
        out = node(f"console.log(JSON.stringify({json.dumps(said)}.map((t) => T.place(t, {json.dumps(screens)}))))")
        return {t: bool(p) and p["do"] == "home" for t, p in zip(said, out)}
    yes = closes("Okay, close the screen", "Okay, close the screen.", "close this screen please", "Quadrahelm, can you close that window for me, please?", "close the panel now",
                 "close the task screen", "close the task 354 panel", "close the tasks page", "close the pull request tab", "hide the screen", "shut the screen", "dismiss that popup",
                 "exit this page", "get out of this screen", "close out of the window", "close all the screens", "close everything", "close settings", "close the ledger", "close it", "close",
                 "can we close the screen", "could we close this page", "close the spend screen", "close the what I did page", "close all the tabs", "shut the windows",
                 "minimise the screen", "minimize this window", "close the task screen now please", "close this one", "close that one", "close a window", "close every screen",
                 "close the whole screen", "close the other screen", "close our screen", "close the help page")
    assert all(yes.values()), yes
    no = closes("close the task", "close task 354", "close 34", "close the pull request", "close the issue", "close the agents", "close the project", "close the tasks", "close the login page",
                "shut everything down", "shut it all down", "shut down everything", "close everything down", "close down the agents", "shut down the screen", "leave everything", "get rid of everything",
                "leave settings", "close the screen and pause 34", "why did you close the screen", "don't close the screen", "close the controls", "shut everything", "close all settings", "close every task", "close the whole project")
    assert not any(no.values()), no


def test_signing_out_is_an_order_however_it_is_put():
    """AJ asked "Can you sign out for me?" on 1 January and was told there was no such control."""
    said = ["Can you sign out for me?", "Can you sign out?", "sign out", "Sign me out, please.", "log out", "log me out of here", "Quadraham, sign out", "I want to log out now", "okay, sign out of Quadrahelm",
            "could you log me off", "sign out of my account please", "I need to sign out", "go ahead and sign out"]
    assert node(f"console.log(JSON.stringify({json.dumps(said)}.map(T.basic)))") == [{"do": "leave"}] * len(said)
    assert orders(*said) == [""] * len(said)                       # not just the microphone closing
    assert node('console.log(JSON.stringify(["how do I sign out?", "where can I log out"].map(T.basic)))') == [{"do": "leave", "how": True}] * 2
    others = ["don't sign out", "did Claude sign out?", "sign off on task 34", "sign off", "why was I signed out", "build a sign out button", "sign out and pause 34", "log out the errors in 34"]
    assert node(f"console.log(JSON.stringify({json.dumps(others)}.map(T.basic)))") == [None] * len(others)
    # Said over an answer that has just used the same words, it is still you.
    assert node('console.log(JSON.stringify(T.echo("Can you sign out for me?", "I can sign you out for now. Can you tell me if you want to sign out?")))') is False
    # Just as it said those very words, nobody can tell whose they were: never dropped, and never done without asking.
    heard = [["sign out", "You don't need to sign out."], ["Can you sign out for me?", "Your week is quiet."], ["Shall I sign you out?", "Shall I sign you out?"], ["how do I sign out?", "You asked how do I sign out."],
             ["signout", "Say sign out, and I will do it."], ["log out", "Press logout there."]]
    assert node(f"console.log(JSON.stringify({json.dumps(heard)}.map(([a, b]) => [T.echo(a, b), T.unsure(a, b)])))") == [[False, True], [False, False], [True, False], [True, False], [False, True], [False, True]]


def test_every_switch_in_settings_has_its_words():
    on = {"turn on the daily briefing": "dailyBrief", "read every reply aloud": "speakAll", "Can you read all your answers out loud?": "speakAll", "switch the talking intro on": "intro",
          "turn on the intro music": "introMusic", "enable the wake word": "wake", "wake word on": "wake"}
    off = {"turn off the daily briefing": "dailyBrief", "stop reading every reply aloud": "speakAll", "don't read all the replies": "speakAll", "no intro": "intro", "switch the intro off": "intro",
           "turn off the wake word, please": "wake", "disable the wakeword": "wake"}
    for words, state in ((on, True), (off, False)):
        assert node(f"console.log(JSON.stringify({json.dumps(list(words))}.map(T.basic)))") == [{"do": "switch", "name": n, "on": state} for n in words.values()]
    others = ["what is the wake word", "read the reply on 34", "brief me", "turn on the agents", "turn off the lights", "why is there no intro"]
    assert node(f"console.log(JSON.stringify({json.dumps(others)}.map(T.basic)))") == [None] * len(others)


def test_the_other_buttons_in_settings_have_their_words_too():
    cases = {"play the intro again": {"do": "intro"}, "replay the talking intro": {"do": "intro"}, "show me the classic tables": {"do": "away", "to": "/tower"}, "replay the tour": {"do": "tour"}}
    assert node(f"console.log(JSON.stringify({json.dumps(list(cases))}.map(T.basic)))") == list(cases.values())
    got = node('console.log(JSON.stringify(["match my system", "follow the system theme", "switch to my device theme", "use the system", "open the controls"].map((t) => T.place(t, {controls: "Controls"}))))')
    assert [(p["do"], p["to"]) for p in got] == [("theme", "system")] * 4 + [("place", "controls")]


def test_home_however_it_is_put():
    """On 1 January AJ said "go to home screen" and the Admin page opened."""
    screens = {"dashboard": "Overview", "admin": "Admin", "ledger": "Spend"}
    place = lambda *said: node(f"console.log(JSON.stringify({json.dumps(said)}.map((t) => T.place(t, {json.dumps(screens)}))))")  # noqa: E731
    said = ["go to home screen", "Go to the home screen.", "Quadraham, go to home screen", "take me home", "open the home screen", "back to home", "show me the home page",
            "okay, go to homepage", "close this and go home", "navigate home", "don't go to admin, go to home screen", "close admin and go home", "go back home from admin", "I want to go to the main screen", "home"]
    assert place(*said) == [{"do": "home", "say": "Here's everything."}] * len(said)
    assert place("open home insurance", "home loans", "start", "build a home screen", "what is on the home screen") == [None] * 5
    admin = ["open Admin", "go to the admin page", "open the Control Centre", "take me to the control center"]
    assert place(*admin) == [{"do": "place", "to": "admin", "say": "Here's Admin."}] * len(admin)
    assert place("close admin")[0]["do"] == "home"


def test_a_sentence_that_stops_part_way_is_not_the_end():
    """On 1 January it cut AJ off at "… improvements I want to do in Quadrahem, my"."""
    going = ["It learns about me and what I want to build and improvements I want to do in Quadrahem, my", "pause task 34 and", "I want to", "So,", "show me the", "I was thinking...", "And because.", "move it to"]
    done = ["what needs me", "Turn it on.", "what is it for?", "Where is it from?", "pause task 34", "yes", "", "open the ledger", "Who are you?", "That's what I am.", "go home"]
    assert node(f"console.log(JSON.stringify({json.dumps(going + done)}.map(T.unfinished)))") == [True] * len(going) + [False] * len(done)


def test_twenty_seconds_of_talking_is_cut_and_a_pause_is_not():
    out = node("""const ends = (quiet) => { const g = new T.Gate(); let n = 0; while (n++ < 900) if (g.step(n < quiet ? 40 : 1, false) === "end") return [n * 50, g.cut]; };
      console.log(JSON.stringify([ends(900), ends(60)]))""")
    assert out[0][1] is True and out[0][0] > 20000 and out[1][1] is False
