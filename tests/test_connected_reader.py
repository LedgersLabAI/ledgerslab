"""A client repository is read through the connection its owner made, and what is
written in it reaches an AI company only when the person chose "Private"."""
import copy
import json
import threading
import time

import pytest

from runtime.connected_reader import RETRY_S, TOKEN_S, ConnectedReader
from runtime.jarvis import PublicReader
from runtime.jarvis_brain import COMPANIES, SWITCHES, WITHHELD, _compact_state, _headlines, for_model, page_look, replayable
from runtime.providers import choosing_models
from runtime.tenancy import CredentialBroker
from tests.test_jarvis import FakeApp, make_missions
from tests.test_jarvis_brain import brainy

CLIENT, TITLE = "acme/app", "Fix the Hopper invoice rounding"


class Client:
    def __init__(self, token):
        self._token = token


class App(FakeApp):
    def __init__(self, repo=CLIENT):
        super().__init__()
        self.repo, self.refuse = repo, False

    def installation_repositories(self, inst):
        return [{"full_name": self.repo}]

    def readonly_token(self, inst, repository=None):
        self.tokens.append(repository)
        if self.refuse:
            raise OSError("refused")
        return Client(f"app-{len(self.tokens)}")


class Base:
    remaining = 7

    def __init__(self):
        self.paths = []

    def limited(self):
        return 123.0

    def get(self, path):
        self.paths.append(path)
        return "host"


def setup(tmp_path, repo=CLIENT, configured=CLIENT, connect=True):
    m, _, _ = make_missions(tmp_path)
    m.app = app = App(repo)
    m._broker = CredentialBroker(app, m.registry)
    m.sync("op")
    if connect:
        m.set_project(7, repo, {"enabled": True}, "op")
    seen, now, base, status = [], [1000.0], Base(), [200]

    def opener(url, headers):
        seen.append((url, headers["Authorization"]))
        return status[0], {}, json.dumps("client").encode()
    r = ConnectedReader(base, [configured], opener, lambda: now[0])
    r.use(m)
    return r, m, app, base, seen, now, status


def test_only_the_client_repository_uses_its_connection(tmp_path):
    r, _, app, base, seen, now, _ = setup(tmp_path)
    assert r.get("/repos/acme/app/issues?state=all") == "client"
    assert r.get("/repos/acme/app/pulls") == "client"
    assert r.get("/repos/example/lab/issues") == "host" and r.get("/repos/acme/app2/issues") == "host"
    assert app.tokens == [CLIENT]                                   # one token, for that repository alone
    assert seen[0] == ("https://api.github.com/repos/acme/app/issues?state=all", "token app-1")
    assert base.paths == ["/repos/example/lab/issues", "/repos/acme/app2/issues"]
    assert r.limited() == 123.0 and r.remaining == 7                # the host's own allowance
    now[0] += TOKEN_S
    r.get("/repos/acme/app/pulls")
    assert seen[-1][1] == "token app-2"
    assert "app-" not in repr(r) + repr(r._connections)


def test_disconnecting_ends_the_reads_at_once(tmp_path):
    r, m, _, base, seen, _, _ = setup(tmp_path)
    r.get("/repos/acme/app/issues")
    m.set_project(7, CLIENT, {"enabled": False}, "op")
    assert r.get("/repos/acme/app/issues") == "host" and len(seen) == 1


def test_a_cached_answer_is_not_served_after_disconnecting(tmp_path):
    r, m, _, base, seen, _, _ = setup(tmp_path)
    sent = []

    def opener(url, headers):
        sent.append(headers.get("If-None-Match"))
        return (304, {}, b"") if headers.get("If-None-Match") else (200, {"ETag": "v1"}, b'"client"')
    r._connections[CLIENT]._opener = opener
    assert [r.get("/repos/acme/app/issues") for _ in range(2)] == ["client"] * 2 and sent == [None, "v1"]
    m.set_project(7, CLIENT, {"enabled": False}, "op")
    assert r.get("/repos/acme/app/issues") == "host" and len(sent) == 2


@pytest.mark.parametrize("waiting", [True, False])
def test_disconnecting_while_a_read_waits_or_gets_its_token_stops_it(tmp_path, waiting):
    r, m, app, base, seen, _, _ = setup(tmp_path)
    off = lambda: m.set_project(7, CLIENT, {"enabled": False}, "op")
    if waiting:                                                 # another read holds the lock, with a token ready
        r.get("/repos/acme/app/issues")
        connection, got = r._connections[CLIENT], []
        connection._minting.acquire()
        t = threading.Thread(target=lambda: got.append(r.get("/repos/acme/app/issues")))
        t.start()
        time.sleep(.05)
        off()
        connection._minting.release()
        t.join(5)
        assert got == ["host"] and len(seen) == 1
    else:
        mint = app.readonly_token
        app.readonly_token = lambda *a, **k: (off(), mint(*a, **k))[1]
        assert r.get("/repos/acme/app/issues") == "host" and not seen


@pytest.mark.parametrize("cached", [True, False])
def test_an_answer_that_arrives_after_disconnecting_is_dropped(tmp_path, cached):
    r, m, _, _, _, _, _ = setup(tmp_path)
    off = []

    def opener(url, headers):
        if off:
            m.set_project(7, CLIENT, {"enabled": False}, "op")
        return (304, {}, b"") if headers.get("If-None-Match") else (200, {"ETag": "v1"}, b'"client"')
    r._connections[CLIENT]._opener = opener
    if cached:
        assert r.get("/repos/acme/app/issues") == "client"
    off.append(1)
    assert r.get("/repos/acme/app/issues") == "host"


def test_another_installation_never_reuses_the_old_ones_answers(tmp_path, monkeypatch):
    """Also after a 401, which drops the old token first."""
    r, _, _, _, _, _, _ = setup(tmp_path)
    connection, sent, status, urls = r._connections[CLIENT], [], [200], []

    def opener(url, headers):
        sent.append(headers.get("If-None-Match"))
        urls.append(url)
        return status[0], {"ETag": "v1", "X-Final-Url": "https://api.github.com/repositories/5/issues"}, b'"client"'
    connection._opener = opener
    r.get("/repos/acme/app/issues")
    status[0] = 401
    with pytest.raises(LookupError):
        r.get("/repos/acme/app/issues")
    status[0] = 200
    monkeypatch.setattr(connection, "where", lambda: (8, CLIENT))
    monkeypatch.setattr(connection._missions._broker, "reader", lambda iid, name: Client("other"))
    assert r.get("/repos/acme/app/issues") == "client" and sent == [None, "v1", None]
    first = "https://api.github.com/repos/acme/app/issues"
    assert urls[0] == urls[2] == first != urls[1]                   # nor the address the old one was sent on to


def test_a_late_answer_leaves_nothing_for_the_next_installation(tmp_path, monkeypatch):
    r, _, _, _, _, _, _ = setup(tmp_path)
    connection, sent, now = r._connections[CLIENT], [], [7]
    monkeypatch.setattr(connection, "where", lambda: (now[0], CLIENT))
    monkeypatch.setattr(connection._missions._broker, "reader", lambda iid, name: Client(f"app-{iid}"))

    def opener(url, headers):
        sent.append((url, headers["Authorization"], headers.get("If-None-Match")))
        if len(sent) == 1:                                          # while it is on its way, the next one connects and reads
            now[0] = 8
            assert r.get("/repos/acme/app/issues") == "client"
            return 200, {"ETag": "old", "X-Final-Url": "https://api.github.com/repositories/5/issues"}, b'"late"'
        return 200, {"ETag": "new"}, b'"client"'
    connection._opener = opener
    with pytest.raises(LookupError, match="changed"):
        r.get("/repos/acme/app/issues")
    assert r.get("/repos/acme/app/issues") == "client"
    assert sent[-1] == ("https://api.github.com/repos/acme/app/issues", "token app-8", "new")      # its own answer, not the late one


@pytest.mark.parametrize("how", ["project", "installation"])
def test_switched_off_and_on_again_is_a_new_connection(tmp_path, how):
    r, m, _, _, _, _, _ = setup(tmp_path)
    connection, sent = r._connections[CLIENT], []

    def toggle():
        if how == "project":
            m.set_project(7, CLIENT, {"enabled": False}, "op")
            m.set_project(7, CLIENT, {"enabled": True}, "op")
        else:
            m.registry.set_status(7, "suspended", "op")
            m.registry.set_status(7, "active", "op")

    def opener(url, headers):
        sent.append((url, headers.get("If-None-Match")))
        if len(sent) == 1:
            toggle()
            return 200, {"ETag": "old", "X-Final-Url": "https://api.github.com/repositories/5/issues"}, b'"late"'
        return 200, {"ETag": "new"}, b'"client"'
    connection._opener = opener
    with pytest.raises(LookupError, match="changed"):
        r.get("/repos/acme/app/issues")
    assert r.get("/repos/acme/app/issues") == "client"
    assert sent[-1] == ("https://api.github.com/repos/acme/app/issues", None)
    m.set_project(7, CLIENT, {"weekly_usd": 5}, "op")                 # another setting doesn't end it
    r.get("/repos/acme/app/issues")
    assert sent[-1][1] == "new"


def test_a_late_answer_cant_be_used_while_it_is_being_refused(tmp_path, monkeypatch):
    r, _, _, _, _, _, _ = setup(tmp_path)
    connection, sent, now, late = r._connections[CLIENT], [], [7], []
    monkeypatch.setattr(connection._missions._broker, "reader", lambda iid, name: Client(f"app-{iid}"))

    def where():
        if late:                                                    # the old read has its answer and looks again: the next one reads now
            late.clear()
            assert r.get("/repos/acme/app/issues") == "client"
        return now[0], CLIENT
    monkeypatch.setattr(connection, "where", where)

    def opener(url, headers):
        sent.append((url, headers["Authorization"], headers.get("If-None-Match")))
        if len(sent) == 1:
            now[0] = 8
            assert r.get("/repos/acme/app/pulls") == "client"       # the next one is connected before the late answer is in
            late.append(True)
            return 200, {"ETag": "old", "X-Final-Url": "https://api.github.com/repositories/5/issues"}, b'"late"'
        return 200, {"ETag": "new"}, b'"client"'
    connection._opener = opener
    with pytest.raises(LookupError, match="changed"):
        r.get("/repos/acme/app/issues")
    assert sent[-1] == ("https://api.github.com/repos/acme/app/issues", "token app-8", None)


def test_without_a_connection_or_the_app_the_hosts_token_is_used(tmp_path):
    r, m, app, _, seen, _, _ = setup(tmp_path, connect=False)
    assert r.get("/repos/acme/app/issues") == "host"
    m._broker = None
    assert r.get("/repos/acme/app/issues") == "host"
    r.use(None)
    assert r.get("/repos/acme/app/issues") == "host" and not seen and not app.tokens


def test_a_refused_token_is_not_asked_for_on_every_poll(tmp_path):
    r, _, app, base, _, now, _ = setup(tmp_path)
    app.refuse = True
    for _ in range(3):
        with pytest.raises(Exception):
            r.get("/repos/acme/app/issues")
    assert len(app.tokens) == 1 and not base.paths
    app.refuse = False
    now[0] += RETRY_S
    assert r.get("/repos/acme/app/issues") == "client"


def test_a_token_github_ended_early_is_replaced(tmp_path):
    r, _, _, _, seen, _, status = setup(tmp_path)
    r.get("/repos/acme/app/issues")
    status[0] = 401
    with pytest.raises(LookupError):
        r.get("/repos/acme/app/issues")
    status[0] = 200
    r.get("/repos/acme/app/issues")
    assert [s[1] for s in seen] == ["token app-1", "token app-1", "token app-2"]


def test_a_host_set_to_the_old_address_finds_the_connection(tmp_path):
    r, _, app, _, seen, _, _ = setup(tmp_path, "Caliber-AI-Work/Caliber", "AJ78607860/Caliber")
    assert r.get("/repos/AJ78607860/Caliber/pulls") == "client"
    assert seen[0][0].endswith("/repos/caliber-ai-work/caliber/pulls")


def task(project, number, title):
    return {"id": f"{project}:{number}", "number": number, "project": project, "title": title, "status": "blocked",
            "labels": ["hold"], "blockers": [title], "dependencies": [], "journal": [{"findings": title}],
            "phase": {"state": "rejected", "function": "verify", "since": 1, "note": title},
            "attention": {"level": "warning", "reason": title}, "body": title, "prs": [{"title": title}]}


def state():
    tasks = [task("Caliber", 5, TITLE), task("Ledger’s Lab", 6, "Explain tasks")]
    return {"tasks": tasks, "attention": list(tasks), "agents": [], "projects": [], "summary": {},
            "signals": [{"project": "Caliber", "text": TITLE, "level": "warning", "number": 5},
                        {"project": "Ledger’s Lab", "text": "own signal", "level": "info", "number": 6}]}


@pytest.mark.parametrize("choice", ["all", "open"])
def test_client_text_is_withheld_unless_private(choice):
    full = state()
    before = copy.deepcopy(full)
    with choosing_models(choice):
        seen = for_model(full)
        text = json.dumps([seen, _compact_state(seen), _headlines(seen)], default=str)
    assert TITLE not in text and "Explain tasks" in text and "own signal" in text
    assert seen["tasks"][0]["number"] == 5 and seen["tasks"][0]["status"] == "blocked"
    assert seen["tasks"][0]["title"] == WITHHELD
    assert seen["tasks"][0]["blockers"] == _compact_state(seen)["tasks"][0]["blockers"] == [WITHHELD]    # blocked, not by what
    with choosing_models(choice):
        assert for_model({**full, "tasks": [{**full["tasks"][0], "blockers": []}]})["tasks"][0]["blockers"] == []
    assert full == before                                            # the screen still shows it


def test_private_keeps_the_titles():
    full = state()
    with choosing_models("private"):
        assert for_model(full) is full


def test_a_401_on_one_read_does_not_break_another(tmp_path):
    """The second read has its token; the first one's 401 then drops it before the second is sent."""
    r, _, _, _, seen, _, status = setup(tmp_path)
    connection = r._connections[CLIENT]
    r.get("/repos/acme/app/issues")
    plain, inner = connection._opener, []

    def opener(url, headers):
        if url.endswith("/pulls") and not inner:
            inner.append(1)
            status[0] = 401
            with pytest.raises(LookupError):
                r.get("/repos/acme/app/issues")           # drops the shared token
            status[0] = 200
            assert r.get("/repos/acme/app/issues") == "client"     # and asks for a new one
            status[0] = 401                                # the old token's own late 401
        return plain(url, headers)
    connection._opener = opener
    with pytest.raises(LookupError, match="401"):
        r.get("/repos/acme/app/pulls")
    status[0] = 200
    r.get("/repos/acme/app/pulls")
    assert [s[1] for s in seen] == ["token app-1", "token app-1", "token app-2", "token app-1", "token app-2"]


def test_a_read_keeps_the_token_it_was_given(tmp_path, monkeypatch):
    """The shared token is dropped after a read took it, and before that read builds its request."""
    r, _, _, _, seen, _, _ = setup(tmp_path)
    real = PublicReader.get

    mine, sent = [], []

    def get(self, path, auth=None, kept=None):
        self._minted = None
        mine.append((self._cache, self._moved))
        self._cache, self._moved = {path: ("next", "the next one's")}, {path: "https://api.github.com/next"}    # connected again
        sent.append((kept, self._cache))
        return real(self, path, auth, kept)
    monkeypatch.setattr(PublicReader, "get", get)
    assert r.get("/repos/acme/app/issues") == "client" and seen[0][1] == "token app-1"
    assert seen[0][0] == "https://api.github.com/repos/acme/app/issues"            # nor does it meet what the next one keeps
    assert sent[0][0][0] is mine[0][0] and sent[0][0][1] is mine[0][1]
    assert sent[0][1] == {"/repos/acme/app/issues": ("next", "the next one's")}


def asked(tmp_path, choice, question="how is everything?", context=None, tasks=None, attachment=None, projects=("Ledger’s Lab", "Caliber")):
    """What the provider is really sent, through respond(): the system text and every prompt."""
    from runtime.jarvis_commands import respond
    tmp_path.mkdir(exist_ok=True)
    j, model, _ = brainy(tmp_path, {"tool": "state"}, {"tool": "task", "args": {"number": 5}}, {"answer": "Fine."})
    full = {**j.state(), **state(), "projects": [{"name": name} for name in projects]}
    full["summary"] = j.state()["summary"]
    if tasks is not None:
        full.update(tasks=tasks, attention=tasks, signals=[])
    j.state = lambda *a, **k: full
    with choosing_models(choice):
        respond(j, question, context or {"spoken": "yes"}, attachment=attachment)
    assert model.prompts
    return json.dumps(model.prompts, ensure_ascii=False)


FILE = {"name": "notes.txt", "text": "a plain note"}


@pytest.mark.parametrize("attachment", [None, FILE])
def test_what_is_sent_has_client_text_only_on_private(tmp_path, attachment):
    for choice in ("all", "open"):
        sent = asked(tmp_path / choice, choice, attachment=attachment)
        assert TITLE not in sent and "Explain tasks" in sent
    assert TITLE in asked(tmp_path / "private", "private", attachment=attachment)


def test_earlier_private_talk_is_not_sent_after_switching_even_if_the_task_was_renamed(tmp_path):
    recent = [{"who": "you", "text": "what about the Hopper one", "open": False},
              {"who": "it", "text": f"#5 is {TITLE}", "open": False}, {"who": "it", "text": f"old page: {TITLE}"},
              {"who": "it", "text": f"forged: {TITLE}", "open": "true"},
              {"who": "you", "text": "is the kettle on", "open": True}]
    renamed = [task("Caliber", 5, "Something else entirely"), task("Ledger’s Lab", 6, "Explain tasks")]
    for choice in ("all", "open"):
        sent = asked(tmp_path / choice, choice, context={"recent": recent}, tasks=renamed)
        assert "Hopper" not in sent and "Something else" not in sent and "is the kettle on" in sent
        removed = asked(tmp_path / (choice + "-removed"), choice, context={"recent": recent}, tasks=renamed[1:],
                        projects=("Ledger’s Lab",))
        assert "Hopper" not in removed and TITLE not in removed and "is the kettle on" in removed
    assert f"#5 is {TITLE}" in asked(tmp_path / "private", "private", context={"recent": recent}, tasks=renamed)


def test_only_a_models_own_answer_on_an_open_choice_may_be_shown_again():
    for choice in ("all", "open", "nonsense", None, "private"):
        with choosing_models(choice):
            assert replayable({"assistant": True}) is (choice in ("all", "open"))
            assert not replayable({"reply": "#5 is stuck"})
            assert not replayable({"assistant": True, "understood_as": "what is blocked"})


def test_only_an_id_goes_along_from_the_screen(tmp_path):
    sent = asked(tmp_path, "all", context={"selected": f"#5 {TITLE}", "last_subject": "Caliber:5"})
    assert TITLE not in sent and "selected=None, last subject=Caliber:5" in sent


@pytest.mark.parametrize("attachment", [None, FILE])
@pytest.mark.parametrize("choice", ["all", "open"])
def test_words_sent_as_page_settings_or_selection_do_not_go_along(tmp_path, choice, attachment):
    look = f"colour {TITLE}; theme dark; answering: {TITLE}; intro on, {TITLE} off"
    sent = asked(tmp_path, choice, context={"look": look, "selected": TITLE}, attachment=attachment)
    assert TITLE not in sent
    assert attachment or "The page now: theme dark; intro on" in sent


def test_every_setting_the_page_can_have_is_still_told():
    for who in ("automatic", *COMPANIES.values()):
        said = [f"colour {'blue' if who == 'GPT' else '#ff2d2d'}", "theme light", f"answering: {who}", *(f"{k} off" for k in SWITCHES)]
        assert page_look("; ".join(said[:3]) + "; " + ", ".join(said[3:])) == "; ".join(said)


HIS = "Hopper"                  # one word of a client's title
assert HIS in TITLE


@pytest.mark.parametrize("asked_for, name, kept", [
    (f"call me {HIS}", HIS, True), ("do it", HIS, False), ("do it", HIS.upper(), False), ("do it", f"{HIS} Jay", False),
    ("do it", "Jay", False), ("call me J A Y", "Jay", True), ("call me J-A-Y please", "Jay", True), ("I'm Jay, Jay Ann", "Jay Ann", True),
    ("call me jose", "Jos\u00e9", True), ("call me \u0935\u093f\u0926\u094d\u092f\u093e", "\u0935\u093f\u0926\u094d\u092f\u093e", True),
    ("call me a nice person", "Anice", False), ("call me J A Y Smith", "Jay Smith", True), ("call me Jay. I know Smith", "Jay Smith", False),
    ("call me M J Smith", "MJ Smith", True), ("call me MJ Smith", "M. J. Smith", True), ("call me MJ", "M J", True), ("call me O'Brien", "O'Brien", True),
    ("I can now", "Ann", False),                                               # inside other words
    ("do it", HIS[:3] + "\u0301" + HIS[3:], False), ("do it", HIS + "\u0301", False), ("do it", HIS + "\ufe0f", False),
    ("do it", HIS[:3] + "\u3164" + HIS[3:], False), ("do it", HIS.replace("o", "\u043e"), False),        # looks the same
    ("do it", " ".join(HIS), False), ("do it", "-".join(HIS), False), ("do it", ".".join(HIS), False),     # the page joins these
    ("call me \u0915\u0930\u0923", "\u0915\u093f\u0930\u0923", False), ("call me \u0915\u093f\u0930\u0923", "\u0915\u0930\u0923", False),     # Karan is not Kiran
    ("do it", "Zephyr", False)])                                               # from a pull request, say
def test_on_private_only_your_own_words_become_your_name(tmp_path, asked_for, name, kept):
    from runtime.jarvis_brain import NOT_SAID, a_name
    from runtime.jarvis_commands import respond
    assert a_name(name)                                                        # it would be taken otherwise
    does = [{"act": "name", "to": name}, {"act": "theme", "to": "dark"}]
    j, _, _ = brainy(tmp_path, {"answer": f"Done, I call you {name} now.", "do": does})
    with choosing_models("private"):
        answer = respond(j, asked_for)
    assert answer["ui"] == ([{"do": "name", "to": name}] if kept else []) + [{"do": "theme", "to": "dark"}]
    assert answer["reply"] == (f"Done, I call you {name} now." if kept else NOT_SAID + " The rest is done.")       # never says it did what it didn't
    if not kept:
        (tmp_path / "none").mkdir()
        j, _, _ = brainy(tmp_path / "none", {"answer": "", "do": does[:1]})
        with choosing_models("private"):
            answer = respond(j, asked_for)
        assert (answer["reply"], answer["ui"]) == (NOT_SAID, [])


def test_a_model_that_sees_nothing_of_a_clients_may_write_your_name_its_own_way(tmp_path):
    from runtime.jarvis_commands import respond
    j, _, _ = brainy(tmp_path, {"answer": "Done.", "do": [{"act": "name", "to": "Vidya"}]})
    with choosing_models("open"):
        assert respond(j, "\u092e\u0947\u0930\u093e \u0928\u093e\u092e \u0935\u093f\u0926\u094d\u092f\u093e \u0939\u0948")["ui"] == [{"do": "name", "to": "Vidya"}]


def test_a_name_keeps_its_vowel_signs_on_the_way_to_a_model(tmp_path):
    name = "\u0935\u093f\u0926\u094d\u092f\u093e"
    assert f"likes to be called: {name}" in str(asked(tmp_path, "open", context={"called": name + "<b>"}))


def test_a_short_colour_is_one_of_the_pages_settings_too():
    from runtime.jarvis_brain import page_look
    assert page_look("colour #0af; theme dark") == "colour #0af; theme dark"
    assert page_look("colour #0af1; theme dark") == page_look("colour #0a; theme dark") == "theme dark"
