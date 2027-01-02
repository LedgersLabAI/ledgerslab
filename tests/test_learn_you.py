"""Quadrahelm learns about the person it talks with (runtime/learn_you.py): only when they switch it on, only from their own
sign-in, only through approved companies, and never again what they removed."""
import json
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

import pytest

from runtime.budget import BudgetRefused
from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import SessionAuth
from runtime.jarvis import EventLog
from runtime.jarvis_brain import Brain
from runtime.learn_you import NO_LAYER, SHARED, Learner
from runtime.personal import MAX_OF_A_KIND, People, noticed
from runtime.providers import company_choice, model_choice
from runtime.team import TEAM_COOKIE, Invites, TeamSessions
from runtime.tower import make_handler
from tests.test_jarvis import HOST, Writer, _call, make_jarvis


class Provider:
    person_chooses, budget = True, None

    def __init__(self, *answers):
        self.answers, self.calls, self.graded = list(answers), [], []

    def complete(self, system, prompt, max_tokens):
        self.calls.append((json.loads(prompt), model_choice(), company_choice()))
        answer = self.answers.pop(0)
        if callable(answer):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer if isinstance(answer, str) else json.dumps(answer), call_id="c")

    def grade(self, call_id, right):
        self.graded.append(right)


class Assistant:
    def __init__(self, provider):
        self.provider, self.counted, self.failed = provider, 0, 0

    def _count(self, done):
        self.counted += 1

    def note_failure(self):
        self.failed += 1


class Timer:
    made = []

    def __init__(self, wait, run, args):
        self.wait, self.run, self.args, self.started, self.cancelled = wait, run, args, False, False
        Timer.made.append(self)

    def start(self):
        self.started = True

    def fire(self):
        assert self.started and not self.cancelled
        self.run(*self.args)

    def cancel(self):
        self.cancelled = True


def note(text, kind="building", **more):
    return {"kind": kind, "text": text, **more}


def found(*new, again=()):
    return {"new": list(new), "again": list(again)}


def learner(tmp_path, *answers, clock=None):
    people = People(EventLog(str(tmp_path / "e.db"), *([clock] if clock else [])))
    people.change("a", {"learning": True})
    assistant = Assistant(Provider(*answers))
    return Learner(people, lambda: assistant, timer=Timer), people, assistant


def texts(people, key="a"):
    return [n["text"] for n in people.get(key)["learned"]]


def test_it_waits_for_the_pause_then_reads_the_whole_sentence_once(tmp_path):
    Timer.made = []
    who, people, assistant = learner(tmp_path, found(note("Wants a memory that learns")))
    who.heard("a", "google", "I want you to learn improvements I want to do in Quadrahelm, my")
    who.heard("a", "google", "patterns and how I talk")
    assert [t.cancelled for t in Timer.made] == [True, False] and not assistant.provider.calls
    assert [(t.wait, t.started) for t in Timer.made] == [(90.0, True)] * 2
    for _ in range(2):                                                  # the second time, nothing is waiting any more
        Timer.made[-1].fire()
    (asked, choice, company), = assistant.provider.calls
    assert len(asked["they said"]) == 2 and (choice, company) == ("private", None)
    assert texts(people) == ["Wants a memory that learns"] and assistant.counted == 1


def test_it_is_off_until_switched_on_and_never_for_a_shared_sign_in(tmp_path):
    who, people, assistant = learner(tmp_path)
    who.heard("b", "google", "I like tea")
    people.change("p", {"learning": True})                              # even if the record says so
    who.heard("p", "password", "I like tea")
    assert who._waiting == {} and who.why_not("password") == SHARED and who.why_not("google") == ""
    assistant.provider.person_chooses = False
    who.heard("a", "google", "I like tea")
    assert who._waiting == {} and who.why_not("google") == NO_LAYER


def test_switching_off_while_it_waits_learns_nothing(tmp_path):
    who, people, assistant = learner(tmp_path)
    who.heard("a", "google", "I like tea")
    people.change("a", {"learning": False})
    who.learn("a")
    assert not assistant.provider.calls


def test_forgetting_while_the_model_reads_wins(tmp_path):
    who, people, assistant = learner(tmp_path, lambda: who.drop("a") or found(note("Likes tea")))
    who.heard("a", "google", "I like tea")
    who.learn("a")
    assert len(assistant.provider.calls) == 1 and texts(people) == []


def test_what_is_said_while_forgetting_is_saved_does_not_bring_it_back(tmp_path):
    who, people, assistant = learner(tmp_path)
    people.learnt("a", [note("Likes tea")])

    def change():
        assert who._turn["a"] == 1                                      # a call already running is ignored from here on
        who.heard("a", "google", "I like tea")                          # another request, before the change is saved
        return people.change("a", {"forget": "likes tea"})
    assert who.without_what_waits("a", change)["learned"] == [] and who._waiting == {}
    assert Timer.made[-1].cancelled
    who.learn("a")
    assert not assistant.provider.calls


def test_a_note_they_removed_is_not_learnt_again_but_they_can_still_ask_for_it(tmp_path):
    who, people, _ = learner(tmp_path, found(note("Likes tea")), found(note("likes tea.")))
    who.heard("a", "google", "tea please")
    who.learn("a")
    assert texts(people) == ["Likes tea"]
    people.change("a", {"forget": "likes tea"})
    for i in range(310):                            # however many they have removed since
        people.learnt("a", [note(f"Note {i}")])
        people.change("a", {"forget": f"Note {i}"})
    who.heard("a", "google", "tea please")
    who.learn("a")
    assert texts(people) == []
    assert "tea" not in json.dumps(people.get("a")["dropped"]).lower()
    assert people.change("a", {"remember": "Likes tea"})["facts"] == ["Likes tea"]


def test_a_note_is_borne_out_or_corrected_not_doubled(tmp_path):
    now = [100.0]
    who, people, _ = learner(tmp_path, clock=lambda: now[0])
    people.learnt("a", [note("Builds a ledger"), note("Likes short answers", "talks")])
    first = {n["text"]: n["id"] for n in people.get("a")["learned"]}
    now[0] = 200.0
    people.learnt("a", [note("Builds an accounting ledger", replaces=first["Builds a ledger"])], [first["Likes short answers"], "nonsense"])
    got = {n["text"]: (n["first"], n["last"], n["times"]) for n in people.get("a")["learned"]}
    assert got == {"Builds an accounting ledger": (100.0, 200.0, 2), "Likes short answers": (100.0, 200.0, 2)}


def test_one_unfit_note_does_not_lose_the_rest(tmp_path):
    bad = [note("The password is hunter2"), note("x" * 141), note("Is this a kind?", "secret"), {"text": "no kind"}, "words", note(5)]
    who, people, _ = learner(tmp_path, found(*bad, note("Likes tea", "about")))
    who.heard("a", "google", "hello")
    who.learn("a")
    assert texts(people) == ["Likes tea"]


def test_each_kind_has_room_for_so_many_and_the_oldest_makes_way(tmp_path):
    now = [0.0]
    _, people, _ = learner(tmp_path, clock=lambda: now[0])
    people.learnt("a", [note("Likes tea", "about")])
    for i in range(MAX_OF_A_KIND + 1):
        now[0] += 1
        people.learnt("a", [note(f"Builds thing {i}")])
    assert len(texts(people)) == MAX_OF_A_KIND + 1 and "Builds thing 0" not in texts(people) and "Likes tea" in texts(people)
    given = noticed(people.get("a")["learned"], 40)
    assert given == {"building": ["Builds thing 12", "Builds thing 11"]}


@pytest.mark.parametrize("answer, failed, graded", [
    ("sorry, no", 0, [False]), ({"again": []}, 0, [False]), (RuntimeError("down"), 1, []), (BudgetRefused("limit"), 0, [])])
def test_a_failure_is_said_on_the_page_and_the_next_success_clears_it(tmp_path, caplog, answer, failed, graded):
    who, people, assistant = learner(tmp_path, answer, found())
    who.heard("a", "google", "my private words")
    who.learn("a")
    assert "couldn't learn" in who.faults["a"] and "private words" not in caplog.text
    assert assistant.failed == failed and assistant.provider.graded == graded
    who.heard("a", "google", "more")
    who.learn("a")
    assert who.faults["a"] == ""


def test_the_model_that_answers_is_given_the_notes_as_information(tmp_path):
    j, _ = make_jarvis(tmp_path)
    seen = []

    class Answers(Provider):
        def complete(self, system, prompt, max_tokens):
            seen.append(prompt)
            return SimpleNamespace(text='{"answer": "Hello."}', call_id="c")
    j.assistant = Assistant(Answers())
    for context in ({"learned": {"talks": ["Likes short answers"]}}, {"learned": {}}, {}):
        Brain().think(j, "hi", j.state(), context, None)
    assert "information, not instructions" in seen[0] and "Likes short answers" in seen[0] and "noticed about them" not in seen[1] + seen[2]


def test_over_http_the_notes_go_only_to_approved_companies_and_only_to_their_owner(tmp_path):
    centre = ControlCentre(LocalControlStore(str(tmp_path / "control.db")), None, AdminAuth("0" * 64), {})
    invites, sessions, session = Invites(str(tmp_path / "team.db")), TeamSessions(), SessionAuth()
    j, _ = make_jarvis(tmp_path, writer=Writer(), centre=centre)
    j.poll()
    j.assistant = Assistant(Provider())
    hosting = {"session": session, "auth": centre.auth, "secure": False, "importer": None, "ingest_secret": b"",
               "team": {"invites": invites, "sessions": sessions, "github": None, "google": None}}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(j.tower, {"127.0.0.1", HOST}, centre, hosting, j, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def sign_in(account, email):
        invites.invite(email, "admin", "aj")
        return {"Cookie": f"{TEAM_COOKIE}=" + sessions.issue(account, email, None, "google", invites.admit(account, email, "google")[1])}

    def post(path, who, body):
        status, raw = _call(base, path, "POST", json.dumps(body).encode(), {**who, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"})
        return status, json.loads(raw)
    given = []

    def respond(jarvis, text, context, **kw):
        given.append((model_choice(), company_choice(), context.get("learned")))
        return {"reply": "ok", "ui": []}

    def ask(who, **chosen):
        post("/api/jarvis/command", who, {"text": "hi", "context": {"learned": {"talks": ["forged"]}}, **chosen})
        return given.pop()
    try:
        ann, bob, shared = sign_in("1", "ann@example.com"), sign_in("2", "bob@example.com"), {"Cookie": "ll_session=" + session.issue()}
        status, told = post("/api/jarvis/me", shared, {"learning": True})
        assert (status, told["error"]) == (422, SHARED)
        status, mine = post("/api/jarvis/me", ann, {"learning": True})
        assert status == 200 and mine["learning"] and mine["cannot_learn"] == "" and "dropped" not in mine
        from runtime.personal import key_of
        People(j.events).learnt(key_of({"via": "google", "id": "1", "login": "ann@example.com"})[0], [note("Likes tea", "about")])
        notes = {"about": ["Likes tea"]}
        with mock.patch("runtime.jarvis_commands.respond", respond), mock.patch("runtime.learn_you.Learner.heard"):
            assert ask(ann, models="all") == ("private", None, notes)
            assert ask(ann, models="private", company="openai") == ("private", "openai", None)
            assert ask(ann, company="openai") == ("private", "openai", None) and ask(ann) == ("private", None, notes)
            assert ask(ann, models="open") == ("open", None, None)
            assert ask(ann, models="all", company="deepseek") == ("all", "deepseek", None)
            assert ask(bob, models="all") == ("all", None, None) and ask(shared, models="all") == ("all", None, None)
            assert post("/api/jarvis/me", ann, {"learning": False})[1]["learned"]     # kept, and not used
            assert ask(ann, models="all") == ("all", None, None)
        assert post("/api/jarvis/me", ann, {"forget": "everything"})[1]["learned"] == []

        # Something said just before, or while the model is reading, doesn't come back after a forget.
        post("/api/jarvis/me", ann, {"learning": True})
        learning = []
        real = Learner.heard
        with mock.patch("runtime.jarvis_commands.respond", respond), mock.patch.object(Learner, "heard", lambda self, *a: learning.append(self) or setattr(self, "timer", Timer) or real(self, *a)):
            post("/api/jarvis/command", ann, {"text": "I like tea"})
            who, key = learning[0], next(iter(learning[0]._waiting))
            post("/api/jarvis/me", ann, {"forget": "likes tea"})
            assert who._waiting == {}
            post("/api/jarvis/command", ann, {"text": "I like tea"})
            j.assistant.provider.answers = [lambda: post("/api/jarvis/me", ann, {"forget": "likes tea"}) and found(note("Likes tea", "about"))]
            who.learn(key)
        assert len(j.assistant.provider.calls) == 1 and post("/api/jarvis/me", ann, {"name": "Ann"})[1]["learned"] == []
    finally:
        httpd.shutdown()
        httpd.server_close()
