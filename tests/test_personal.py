"""What Quadrahelm remembers about each person (runtime/personal.py): theirs alone, by sign-in, and never a secret."""
import json
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import SessionAuth
from runtime.jarvis import EventLog
from runtime.jarvis_brain import Brain, _compact_state, changes, for_model
from runtime.jarvis_commands import respond, stuck_tasks
from runtime.personal import MAX_FACTS, People, Refused, key_of, set_aside
from runtime.team import TEAM_COOKIE, Invites, TeamSessions
from runtime.tower import make_handler
from tests.test_jarvis import HEAD, HOST, JOURNAL, PROJECT, Writer, _call, make_jarvis, record


@pytest.fixture
def people(tmp_path):
    return People(EventLog(str(tmp_path / "e.db")))


def test_it_is_filed_by_email_whatever_the_device_and_the_email_is_not_stored():
    a, via = key_of({"via": "google", "id": "1", "login": "jo.smith@gmail.com"})
    assert via == "google" and a == key_of({"via": "google", "id": "1", "login": "josmith@googlemail.com"})[0]
    assert "smith" not in a
    keys = {a, key_of({"via": "google", "id": "2", "login": "ann@example.com"})[0], key_of({"via": "github", "id": 1, "login": "jo"})[0], key_of(None)[0]}
    assert len(keys) == 4


def test_nobody_gets_anybody_elses(people):
    people.change("a", {"name": "Vidya", "sound": "Vid-yah", "look": "#ff2d2d", "remember": "likes short answers."})
    assert people.get("a") == {"name": "Vidya", "sound": "Vid-yah", "look": "#ff2d2d", "facts": ["Likes short answers"], "known": True,
                               "rules": [], "ignored": [], "learning": False, "learned": [], "dropped": []}
    assert people.get("b") == {"name": "", "sound": "", "look": "", "facts": [], "known": False, "rules": [], "ignored": [], "learning": False, "learned": [], "dropped": []}


def test_facts_can_be_dropped_one_by_one_or_all(people):
    for f in ("Works late", "Likes tea", "works late"):
        people.change("a", {"remember": f})
    assert people.get("a")["facts"] == ["Works late", "Likes tea"]                      # said twice, kept once
    assert people.change("a", {"forget": "likes tea"})["facts"] == ["Works late"]
    people.change("a", {"name": "Jo"})
    done = people.change("a", {"forget": "everything"})
    assert done["facts"] == [] and done["name"] == "Jo"


@pytest.mark.parametrize("asked", [
    {"remember": "my password is hunter2"}, {"remember": "The PIN is 1234"}, {"remember": "card 4111 1111 1111 1111"},
    {"remember": "ghp_" + "a1B2" * 9}, {"remember": "x" * 141}, {"remember": "  "}, {"name": "<b>"}, {"look": "red; }"}, {"sound": "1"}])
def test_what_is_refused_changes_nothing(people, asked):
    people.change("a", {"name": "Jo", "remember": "Likes tea"})
    before = people.get("a")
    with pytest.raises(Refused):
        people.change("a", asked)
    assert people.get("a") == before


def test_it_holds_so_many_and_no_more(people):
    for i in range(MAX_FACTS):
        people.change("a", {"remember": f"Fact number {i}"})
    with pytest.raises(Refused):
        people.change("a", {"remember": "One more"})


def test_a_year_unused_is_deleted(tmp_path):
    now = [0.0]
    p = People(EventLog(str(tmp_path / "e.db"), lambda: now[0]))
    p.change("old", {"remember": "Likes tea"})
    now[0] = 366 * 86400
    p.change("new", {"remember": "Likes tea"})
    assert p.get("old")["known"] is False and p.get("new")["known"]


def test_one_that_is_read_but_never_changed_is_in_use(tmp_path):
    now = [0.0]
    people = People(EventLog(str(tmp_path / "e.db"), lambda: now[0]))
    people.change("a", {"ignore": {"number": 354}})
    for _ in range(3):
        now[0] += 200 * 86400
        people.get("a")
        people.change("b", {"name": "Jo"})                          # a write clears what is a year old
    assert people.get("a")["ignored"] == [{"number": 354, "project": ""}]


def test_the_model_can_keep_and_drop_facts_only_as_plain_text():
    assert changes([{"act": "remember", "to": "Likes  tea"}, {"act": "forget", "to": "Likes tea"}, {"act": "remember", "to": "x" * 141}]) == [
        {"do": "remember", "to": "Likes tea"}, {"do": "forget", "to": "Likes tea"}]


def test_two_people_and_the_shared_password_over_http(tmp_path):
    """Each sign-in reads and changes its own memory only, and the model is given the right one."""
    centre = ControlCentre(LocalControlStore(str(tmp_path / "control.db")), None, AdminAuth("0" * 64), {})
    invites, sessions, session = Invites(str(tmp_path / "team.db")), TeamSessions(), SessionAuth()
    j, _ = make_jarvis(tmp_path, writer=Writer(), centre=centre)
    j.poll()
    hosting = {"session": session, "auth": centre.auth, "secure": False, "importer": None, "ingest_secret": b"",
               "team": {"invites": invites, "sessions": sessions, "github": None, "google": None}}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(j.tower, {"127.0.0.1", HOST}, centre, hosting, j, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def sign_in(account, email, role):
        invites.invite(email, role, "aj")
        return {"Cookie": f"{TEAM_COOKIE}=" + sessions.issue(account, email, None, "google", invites.admit(account, email, "google")[1])}

    def me(who, **asked):
        head = {**who, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}
        status, body = _call(base, "/api/jarvis/me", "POST" if asked else "GET", json.dumps(asked).encode() if asked else None, head)
        return status, json.loads(body)
    try:
        ann, bob, member = sign_in("1", "ann@example.com", "admin"), sign_in("2", "bob@example.com", "admin"), sign_in("3", "eve@example.com", "member")
        shared = {"Cookie": "ll_session=" + session.issue()}
        assert me(ann, name="Ann", remember="Likes tea")[1]["facts"] == ["Likes tea"]
        assert me(bob)[1]["facts"] == [] and me(shared)[1]["facts"] == []
        assert me(ann)[1]["login"] == "ann@example.com" and me(shared)[1]["via"] == "password" and me(shared)[1]["login"] is None
        assert len({me(x)[1]["tag"] for x in (ann, bob, shared)}) == 3                 # so a shared browser never mixes them up
        assert me({})[0] == 401 and me(member)[0] == 403
        assert me(ann, ignore={"number": 354})[0] == 200
        status, body = me(ann, remember="my password is hunter2")
        assert status == 422 and "hunter2" not in json.dumps(body)
        assert _call(base, "/api/jarvis/me", "POST", b'{"name": "X"}', {**ann, "Content-Type": "application/json"})[0] == 403
        given = {}

        def respond(jarvis, text, context, **kw):
            given[text] = context["about"], context["ignored"]
            return {"reply": "ok", "ui": []}
        from unittest import mock
        with mock.patch("runtime.jarvis_commands.respond", respond):
            for name, who in (("ann", ann), ("bob", bob)):
                _call(base, "/api/jarvis/command", "POST", json.dumps({"text": name, "context": {"about": ["forged"], "ignored": ["forged"]}}).encode(),
                      {**who, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"})
        assert given == {"ann": (["Likes tea"], [{"number": 354, "project": ""}]), "bob": ([], [])}

        # The page is told whether any AI company may be shown the answer again later.
        def opened(models, **answer):
            with mock.patch("runtime.jarvis_commands.respond", lambda *a, **k: {"reply": "ok", "ui": [], **answer}):
                return json.loads(_call(base, "/api/jarvis/command", "POST", json.dumps({"text": "hm", "models": models}).encode(),
                                        {**ann, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"})[1])["open"]
        assert opened("all", assistant=True) is True and opened("open", assistant=True) is True
        assert opened("private", assistant=True) is False and opened(None, assistant=True) is False
        assert opened("all") is False and opened("all", assistant=True, understood_as="status") is False
        assert "ann@example.com" not in "\n".join(j.events.db.iterdump())
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_standing_request_is_kept_until_it_is_taken_back(people):
    people.change("a", {"rule": "never offer to draft a task."})
    assert people.change("a", {"rule": "Never offer to draft a task"})["rules"] == ["Never offer to draft a task"]
    with pytest.raises(Refused):
        people.change("a", {"rule": "The password is hunter2"})
    assert people.change("a", {"forget": "never offer to draft a task"})["rules"] == []
    for i in range(20):
        people.change("a", {"rule": f"Rule {i}"})
    with pytest.raises(Refused):
        people.change("a", {"rule": "One more"})


def test_a_task_is_ignored_in_its_own_project_until_it_is_brought_back(people):
    for project in ("One", "Two", "One"):
        people.change("a", {"ignore": {"number": 354, "project": project}})
    assert len(people.get("a")["ignored"]) == 2
    assert people.change("a", {"unignore": {"number": 354, "project": "One"}})["ignored"] == [{"number": 354, "project": "Two"}]
    assert people.change("a", {"unignore": {"number": 354}})["ignored"] == []
    for bad in (354, {"number": "354"}, {"number": True}, {"number": 0}, {}):
        with pytest.raises(Refused):
            people.change("a", {"ignore": bad})


def test_ignored_everywhere_stays_so_when_one_project_is_named(people):
    people.change("a", {"ignore": {"number": 354}})
    assert people.change("a", {"ignore": {"number": 354, "project": "One"}})["ignored"] == [{"number": 354, "project": ""}]


def test_an_ignored_task_is_not_brought_up_but_can_still_be_asked_about():
    def task(number, project="One"):
        return {"id": f"task:{project}#{number}", "number": number, "project": project, "title": f"Title {number}", "status": "blocked",
                "phase": {"state": "failed", "rounds": 1}, "attention": {"level": "critical", "reason": f"reason {number}"}}
    tasks = [task(354), task(354, "Two"), task(7)]
    signals = [{"kind": "stalled", "text": "#354 stalled", "task": "task:One#354", "project": "One"}, {"kind": "x", "text": "#354 and #7 failed", "task": None, "project": "One"},
               {"kind": "x", "text": "No number", "task": None, "project": "One"}]
    state = {"tasks": tasks, "attention": list(tasks), "signals": signals, "summary": {"needs_you": 3, "blocked": 3, "tasks_open": 3}}
    seen = set_aside(state, [{"number": 354, "project": "One"}])
    assert [(t["number"], t["project"]) for t in seen["attention"]] == [(354, "Two"), (7, "One")] and seen["signals"] == signals[2:]
    assert [(t["number"], t["project"]) for t in stuck_tasks(seen)] == [(354, "Two"), (7, "One")]
    assert seen["summary"] == {"needs_you": 2, "blocked": 2, "tasks_open": 3}
    assert len(seen["tasks"]) == 3 and state["tasks"][0]["attention"] and set_aside(state, []) is state
    assert [(t["number"], t["project"]) for t in _compact_state(seen)["tasks"]] == [(354, "Two"), (7, "One")]
    asked = json.loads(Brain().tool(None, seen, "task", {"number": 354}))
    assert [(t["project"], t["title"]) for t in asked] == [("One", "Title 354"), ("Two", "Title 354")]


ASKED = ("brief me", "what happened overnight?", "what completed today?", "what's going on?", "status", "who is working?", "which agents are busy?",
         "what is blocked?", "what needs me?", "anything I should know?", "what should I look at?", "tell me about the anthropic agent")


@pytest.mark.parametrize("more", [
    [],                                                                 # rejected, and being built again
    [record("passed", "ready", "peer-anthropic", "anthropic", 7, result=HEAD, tests_passed=True), record("start", "review:2", "peer-openai", "openai", 8),
     record("passed", "review:2", "peer-openai", "openai", 9, result=HEAD, tests_passed=True)],                     # finished
    [record("rejected", "review:1", "peer-google", "google", 7, findings="No tests"), record("rejected", "review:1", "peer-google", "google", 8, findings="No tests")]])
def test_no_built_in_answer_names_an_ignored_task_unless_asked_by_number(tmp_path, more):
    j, reader = make_jarvis(tmp_path)
    reader.journal = JOURNAL + more
    j.poll()
    ignored = {"ignored": [{"number": 34, "project": PROJECT}]}
    named = [q for q in ASKED if re.search(r"#3[46]\b|Explain tasks", respond(j, q)["reply"])]
    assert {"brief me", "what happened overnight?"} <= set(named)       # without the request, they do
    for q in ASKED:
        assert not re.search(r"#3[46]\b|Explain tasks", respond(j, q, ignored)["reply"]), q
    assert "#34" in respond(j, "why is #34 blocked?", ignored)["reply"]


def test_a_client_task_they_ignored_is_not_listed_for_a_model_either():
    from runtime.providers import choosing_models
    task = {"id": "c", "number": 354, "project": "Client", "title": "Secret", "status": "ready", "labels": [], "attention": None, "prs": []}
    state = set_aside({"tasks": [task, {**task, "id": "d", "number": 355}]}, [{"number": 354, "project": "Client"}])
    for choice in ("private", "all"):
        with choosing_models(choice, None):
            assert [t["number"] for t in _compact_state(for_model(state))["tasks"]] == [355]


def test_what_is_ignored_makes_room_and_a_signal_without_a_project_is_kept_if_it_may_be_another(tmp_path):
    tasks = [{"id": f"{p}#{n}", "number": n, "project": p, "status": "ready", "attention": {"level": "critical", "reason": "x"}, "prs": []}
             for p, n in [("One", n) for n in range(1, 22)] + [("Two", 1)]]
    state = {"tasks": tasks, "attention": tasks[:20], "signals": [{"text": "#1 is odd", "task": None, "project": None}]}
    seen = set_aside(state, [{"number": 1, "project": "One"}])
    assert [t["number"] for t in seen["attention"]] == list(range(2, 22)) and seen["signals"]
    assert set_aside(state, [{"number": 1, "project": ""}])["signals"] == []


def test_ignoring_too_many_drops_none_of_them(people):
    for n in range(1, 101):
        people.change("a", {"ignore": {"number": n}})
    with pytest.raises(Refused):
        people.change("a", {"ignore": {"number": 101}})
    people.change("a", {"ignore": {"number": 1}})                   # one of them again is no problem
    assert {x["number"] for x in people.get("a")["ignored"]} == set(range(1, 101))


def test_the_model_is_told_to_keep_to_them_and_can_set_them(tmp_path):
    asked = [{"act": "ignore", "to": "#354"}, {"act": "unignore", "to": "354"}, {"act": "ignore", "to": "it"}, {"act": "rule", "to": "Be brief"}]
    assert changes(asked) == [{"do": "ignore", "number": 354}, {"do": "unignore", "number": 354}, {"do": "rule", "to": "Be brief"}]
    from types import SimpleNamespace
    j, _ = make_jarvis(tmp_path)
    seen = []
    provider = SimpleNamespace(budget=None, complete=lambda system, prompt, max_tokens: seen.append(prompt) or SimpleNamespace(text='{"answer": "ok"}'))
    j.assistant = SimpleNamespace(provider=provider, _count=lambda done: None)
    Brain().think(j, "hi", j.state(), {"rules": ["Be brief"], "ignored": [{"number": 354, "project": "One"}]}, None)
    assert "STANDING REQUESTS" in seen[0] and "Be brief" in seen[0] and "#354 (One)" in seen[0]
