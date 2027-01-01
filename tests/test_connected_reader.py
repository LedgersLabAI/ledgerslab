"""A client repository is read through the connection its owner made, and what is
written in it reaches an AI company only when the person chose "Private"."""
import copy
import json

import pytest

from runtime.connected_reader import RETRY_S, TOKEN_S, ConnectedReader
from runtime.jarvis_brain import WITHHELD, _compact_state, _headlines, for_model, without_titles
from runtime.providers import choosing_models
from runtime.tenancy import CredentialBroker
from tests.test_jarvis import FakeApp, make_missions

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
        said = without_titles(f"#5: {TITLE}.", full)
        text = json.dumps([seen, _compact_state(seen), _headlines(seen)], default=str)
    assert TITLE not in text and "Explain tasks" in text and "own signal" in text
    assert seen["tasks"][0]["number"] == 5 and seen["tasks"][0]["status"] == "blocked"
    assert said == f"#5: {WITHHELD}."
    assert full == before                                            # the screen still shows it


def test_private_keeps_the_titles():
    full = state()
    with choosing_models("private"):
        assert for_model(full) is full and without_titles(TITLE, full) == TITLE
