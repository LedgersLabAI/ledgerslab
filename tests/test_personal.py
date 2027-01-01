"""What Quadrahelm remembers about each person (runtime/personal.py): theirs alone, by sign-in, and never a secret."""
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import SessionAuth
from runtime.jarvis import EventLog
from runtime.jarvis_brain import changes
from runtime.personal import MAX_FACTS, People, Refused, key_of
from runtime.team import TEAM_COOKIE, Invites, TeamSessions
from runtime.tower import make_handler
from tests.test_jarvis import HOST, Writer, _call, make_jarvis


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
    assert people.get("a") == {"name": "Vidya", "sound": "Vid-yah", "look": "#ff2d2d", "facts": ["Likes short answers"], "known": True}
    assert people.get("b") == {"name": "", "sound": "", "look": "", "facts": [], "known": False}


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
        status, body = me(ann, remember="my password is hunter2")
        assert status == 422 and "hunter2" not in json.dumps(body)
        assert _call(base, "/api/jarvis/me", "POST", b'{"name": "X"}', {**ann, "Content-Type": "application/json"})[0] == 403
        given = {}

        def respond(jarvis, text, context, **kw):
            given[text] = context["about"]
            return {"reply": "ok", "ui": []}
        from unittest import mock
        with mock.patch("runtime.jarvis_commands.respond", respond):
            for name, who in (("ann", ann), ("bob", bob)):
                _call(base, "/api/jarvis/command", "POST", json.dumps({"text": name, "context": {"about": ["forged"]}}).encode(),
                      {**who, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"})
        assert given == {"ann": ["Likes tea"], "bob": []}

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
