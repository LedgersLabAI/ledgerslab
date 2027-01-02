"""Open sign-up, workspaces and Connect GitHub for customers (#447).

Synthetic people and repositories; the real server over HTTP, with a stand-in
for GitHub and Google. What matters most here is what one customer can't see
or do.
"""
import json
import sqlite3
import threading
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from runtime.github_app import AppAuthError
from runtime.hosting import SessionAuth
from runtime.jarvis import EventLog
from runtime.store import Store
from runtime.team import GitHubSignIn, GoogleSignIn, Invites, TeamError, TeamSessions, team_from_env
from runtime.tenancy import TenantRegistry
from runtime.tower import Tower, make_handler
from runtime.workspaces import CLAIM_SECONDS, PROOF_SECONDS, RECHECK_SECONDS, REFRESH_SECONDS, Workspaces, WorkspaceError
from tests.test_hosting import HOST, SECRET, _call
from tests.test_team import GOOGLE_CLIENT, USER_TOKEN, FakeGitHub, FakeGoogle

POST = {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}


class World(FakeGitHub):
    """GitHub: who administers, or only reads, which repository of which installation."""

    def __init__(self):
        super().__init__()
        self.shared = {7: ["Acme/App", "acme/site"], 9: ["alex-dev/notes"]}
        self.admins = {"sam-ledgerslab": {"Acme/App"}, "alex-dev": {"alex-dev/notes"}}
        self.readers = {"alex-dev": {"Acme/App"}}
        self.status, self.fail_as_app = 200, False

    def __call__(self, method, url, headers, body, timeout):
        path = url.removeprefix("https://api.github.com")
        if not path.startswith("/user/installations"):
            return super().__call__(method, url, headers, body, timeout)
        self.sent.append((method, url, headers, body))
        if self.status != 200:
            return self.status, b"{}"
        login = headers["Authorization"].removeprefix("Bearer " + USER_TOKEN)
        admin, read = self.admins.get(login, set()), self.readers.get(login, set())
        seen = {i: [r for r in repos if r in admin | read] for i, repos in self.shared.items()}
        if path.startswith("/user/installations?"):
            return 200, json.dumps({"installations": [{"id": i} for i, r in seen.items() if r]}).encode()
        iid = int(path.split("/")[3])
        return 200, json.dumps({"repositories": [
            {"full_name": r, "private": True, "permissions": {"admin": r in admin, "pull": True}}
            for r in seen[iid]]}).encode()

    # -- as the App ---
    def installation(self, iid):
        if self.fail_as_app:
            raise OSError("secret detail")
        return {"id": iid, "account": {"login": self.shared[iid][0].split("/")[0], "type": "User"}}

    def installation_repositories(self, inst):
        return [{"full_name": r} for r in self.shared[inst["id"]]]


@pytest.fixture
def site(tmp_path):
    state = str(tmp_path / "dash.db")
    Store(state).db.close()
    world, now = World(), [1_800_000_000.0]
    registry = TenantRegistry(str(tmp_path / "tenants.db"))
    team = {"invites": Invites(str(tmp_path / "team.db")), "sessions": TeamSessions(), "signup": True,
            "workspaces": Workspaces(str(tmp_path / "workspaces.db"), clock=lambda: now[0]),
            "github": GitHubSignIn("Iv1.client", "client-secret", world),
            "google": GoogleSignIn(GOOGLE_CLIENT, "google-secret", FakeGoogle())}
    missions = SimpleNamespace(registry=registry, app=world, install_url="https://github.com/apps/quadrahelm/installations/new")
    hosting = {"session": SessionAuth(), "auth": None, "secure": False, "importer": None, "ingest_secret": SECRET, "team": team}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
        Tower(state, {}, None), {HOST, "127.0.0.1"}, None, hosting, SimpleNamespace(events=EventLog(), missions=missions)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield SimpleNamespace(base=f"http://127.0.0.1:{httpd.server_address[1]}", team=team, world=world, registry=registry,
                          now=now, tmp=tmp_path, missions=missions, hosting=hosting)
    httpd.shutdown()
    httpd.server_close()


def _through(site, start, code, cookies=None):
    """Go to a provider from ``start`` and come back with ``code``: (body, session cookie or None)."""
    _, headers, _ = _call(site.base, start, headers=cookies or {})
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers["Location"]).query))
    provider = "google" if "google" in headers["Location"] else "github"
    if provider == "google":
        site.team["google"].transport.nonce = query["nonce"]
    req = urllib.request.Request(
        f"{site.base}/auth/{provider}/callback?code={urllib.parse.quote(code)}&state={query['state']}",
        # SameSite=Strict: the session cookie doesn't come back from another site.
        headers={"Host": HOST, "Cookie": headers["Set-Cookie"].split(";")[0], "Sec-Fetch-Site": "cross-site"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        session = [c.split(";")[0] for c in resp.headers.get_all("Set-Cookie") or [] if c.startswith("ll_team=")]
        return resp.read(), {"Cookie": session[0]} if session else None


def _sign_up(site, code="code-sam"):
    body, who = _through(site, "/auth/google" if "~" in code else "/auth/github", code)
    assert who, body
    return who


def _view(site, who, refresh=False):
    site.now[0] += REFRESH_SECONDS
    status, _, body = _call(site.base, "/api/workspace/refresh" if refresh else "/api/workspace",
                            "POST" if refresh else "GET", b"{}" if refresh else None, {**who, **(POST if refresh else {})})
    return status, json.loads(body)


def _yours(view):
    return [r["repository"] for r in view["repositories"] if r["yours"]]


def _person(site, who):
    return site.team["sessions"].read(who["Cookie"])


# ------------------------------------------------------------------ sign-up ---

def test_sign_up_is_off_unless_opened(site, tmp_path):
    site.team["signup"] = False
    body, who = _through(site, "/auth/github", "code-sam")
    assert who is None and b"not-invited" in body and site.team["invites"].people() == []
    on = {"LEDGERSLAB_TEAM_SIGNIN": "on", "LEDGERSLAB_GITHUB_CLIENT_ID": "a", "LEDGERSLAB_GITHUB_CLIENT_SECRET": "b"}
    for value, opened in (("", False), ("off", False), (" Open ", True)):
        assert team_from_env(str(tmp_path / "s.db"), None, {**on, "LEDGERSLAB_SIGNUP": value})["signup"] is opened
    with pytest.raises(TeamError):
        team_from_env(str(tmp_path / "s.db"), None, {**on, "LEDGERSLAB_SIGNUP": "yes"})


@pytest.mark.parametrize("code", ["code-sam", "55~lee@example.com"])
def test_someone_nobody_invited_signs_up_as_a_member_only(site, code):
    who = _sign_up(site, code)
    assert json.loads(_call(site.base, "/api/team/me", headers=who)[2])["role"] == "member"
    assert _call(site.base, "/api/jarvis/state", headers=who)[0] == 403
    first = _view(site, who)[1]["workspace"]
    assert _view(site, _sign_up(site, code))[1]["workspace"] == first   # the same person, the same workspace
    assert len(site.team["invites"].people()) == 1


def test_an_invited_member_is_an_ordinary_customer_while_sign_up_is_closed(site):
    site.team["signup"] = False
    site.team["invites"].invite("sam-ledgerslab", "member", "aj")
    who = _sign_up(site)                                                 # signed in while sign-up is closed
    workspace = _view(site, who)[1]["workspace"]
    assert workspace.startswith("ws_") and not site.team["workspaces"].may_run(workspace)
    site.team["signup"] = True                                           # opening it changes nothing for them
    assert _view(site, _sign_up(site))[1]["workspace"] == workspace
    assert _call(site.base, "/api/jarvis/state", headers=who)[0] == 403


def test_someone_removed_cannot_sign_up_again_until_invited(site):
    invites = site.team["invites"]
    who = _sign_up(site)
    invites.remove(invites.people()[0]["id"], "aj")
    assert _call(site.base, "/api/workspace", headers=who)[0] == 401
    assert invites.admit(101, "sam-ledgerslab", signup=True) is None
    assert invites.admit(101, "sam-renamed", signup=True) is None        # nor under a new name
    assert invites.admit(777, "sam-ledgerslab", signup=True)             # someone else took the old name
    assert invites.admit(101, "sam-ledgerslab", signup=True) is None     # and the first is still out
    invites.invite("sam-renamed", "member", "aj")
    assert invites.admit(101, "sam-renamed", signup=True)[0] == "member"


def test_a_removed_account_stays_out_when_its_old_name_is_invited_again(site):
    """R2-F1: the new invitation is for whoever holds the name now."""
    invites = site.team["invites"]
    _sign_up(site)
    invites.remove(invites.people()[0]["id"], "aj")
    invites.invite("sam-ledgerslab", "member", "aj")
    assert invites.admit(101, "sam-renamed", signup=True) is None        # removed, now under another name
    assert invites.admit(777, "sam-ledgerslab", signup=True)             # the name's new holder takes the invitation
    assert invites.admit(101, "sam-renamed", signup=True) is None
    assert sorted(p["status"] for p in invites.people()) == ["active", "removed"]


def test_a_withdrawn_invitation_is_not_a_way_in_and_a_flood_stops(site, monkeypatch):
    invites = site.team["invites"]
    invites.invite("lee", "admin", "aj")
    invites.remove(invites.people()[0]["id"], "aj")
    assert invites.admit(5, "lee", signup=True) is None
    monkeypatch.setattr("runtime.team.SIGNUPS_A_DAY", 2)
    assert [bool(invites.admit(n, f"new-{n}", signup=True)) for n in (11, 12, 13)] == [True, True, False]
    assert invites.admit(11, "new-11", signup=True)                      # those already in still come in


# ---------------------------------------------------------- whose repository ---

def test_a_customer_gets_only_what_they_administer(site):
    sam, alex = _sign_up(site), _sign_up(site, "code-alex")
    assert _yours(_view(site, sam, refresh=True)[1]) == ["acme/app"]     # acme/site isn't theirs to give
    # alex can read acme/app, so GitHub lists that installation too. It doesn't count.
    status, seen = _view(site, alex, refresh=True)
    assert status == 200 and _yours(seen) == ["alex-dev/notes"] and "acme" not in json.dumps(seen).lower()
    reach = {name: site.team["workspaces"].reach(_person(site, who), site.registry) for name, who in (("sam", sam), ("alex", alex))}
    assert reach["sam"].repositories == {(7, "acme/app")} and reach["alex"].repositories == {(9, "alex-dev/notes")}
    assert reach["sam"].workspace != reach["alex"].workspace


def test_nothing_the_browser_sends_names_a_workspace_or_repository(site):
    sam, alex = _sign_up(site), _sign_up(site, "code-alex")
    theirs = _view(site, sam, refresh=True)[1]["workspace"]
    site.now[0] += REFRESH_SECONDS
    status, _, body = _call(site.base, f"/api/workspace/refresh?workspace={theirs}&installation=7", "POST",
                            json.dumps({"workspace": theirs, "installation": 7, "repository": "acme/app"}).encode(),
                            {**alex, **POST})
    assert status == 200 and json.loads(body)["workspace"] != theirs and "acme" not in body.decode().lower()
    assert _call(site.base, "/api/workspace/refresh", "POST", b"{}", alex)[0] == 403    # no header of ours: cross-site
    assert _call(site.base, "/api/workspace/refresh", headers=alex)[0] == 405
    assert _call(site.base, "/api/workspace")[0] == 401


def test_the_proof_ends(site):
    sam, spaces = _sign_up(site), site.team["workspaces"]
    _view(site, sam, refresh=True)
    person = _person(site, sam)

    def reach():
        return spaces.reach(person, site.registry).repositories
    assert reach()
    site.registry.remove_repositories(7, ["acme/app"])                   # taken out of the App: at once
    assert not reach() and _view(site, sam)[1]["repositories"] == []
    _view(site, sam, refresh=True)
    assert reach()
    site.registry.disconnect(7)                                          # the operator disconnected it
    assert not reach()
    assert _yours(_view(site, sam, refresh=True)[1]) == [] and not site.registry.tenant(7).active
    site.registry.connect(7, "acme", "User", ["acme/app"], reconnect=True)
    _view(site, sam, refresh=True)
    assert reach()
    site.now[0] += PROOF_SECONDS                                         # old
    assert not reach()
    _view(site, sam, refresh=True)
    site.world.admins["sam-ledgerslab"] = set()                          # no longer an administrator there
    _view(site, sam, refresh=True)
    assert not reach()


def test_a_repository_belongs_to_one_workspace_at_a_time(site):
    sam, alex = _sign_up(site), _sign_up(site, "code-alex")
    site.world.admins["alex-dev"].add("Acme/App")
    _view(site, sam, refresh=True)
    seen = _view(site, alex, refresh=True)[1]
    assert {r["repository"]: r["yours"] for r in seen["repositories"]} == {"acme/app": False, "alex-dev/notes": True}
    site.now[0] += CLAIM_SECONDS + 1                                     # sam's workspace went quiet
    assert "acme/app" in _yours(_view(site, alex, refresh=True)[1])
    assert _yours(_view(site, sam, refresh=True)[1]) == []
    assert not site.team["workspaces"].reach(_person(site, sam), site.registry).repositories
    site.world.admins["alex-dev"].discard("Acme/App")                    # alex lets go of it
    _view(site, alex, refresh=True)
    assert _yours(_view(site, sam, refresh=True)[1]) == ["acme/app"]


# ------------------------------------------------------------ connect GitHub ---

def test_a_google_customer_connects_github_and_stays_who_they_are(site):
    lee = _sign_up(site, "55~lee@example.com")
    before = _view(site, lee)[1]
    assert before["github"] == {"available": True, "login": None}
    assert _view(site, lee, refresh=True)[0] == 409
    body, session = _through(site, "/auth/github/link", "code-sam", lee)
    assert b"/?github=connected" in body and session is None             # the same session goes on
    status, after = _view(site, lee, refresh=True)
    assert status == 200 and after["workspace"] == before["workspace"] and after["github"]["login"] == "sam-ledgerslab"
    assert _yours(after) == ["acme/app"]
    assert [p["login"] for p in site.team["invites"].people()] == ["lee@example.com"]   # GitHub didn't sign anyone up


def test_connecting_needs_a_signed_in_customer_and_ends_with_the_session(site):
    status, headers, _ = _call(site.base, "/auth/github/link")
    assert status == 303 and headers["Location"] == "/login"
    lee = _sign_up(site, "55~lee@example.com")
    assert _call(site.base, "/auth/github/link", headers={**lee, "Sec-Fetch-Site": "cross-site"})[1]["Location"] == "/login"
    _, headers, _ = _call(site.base, "/auth/github/link", headers=lee)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers["Location"]).query))["state"]
    sessions = site.team["sessions"]
    sid = _person(site, lee)["sid"]
    assert sessions.linking(state) == sid and sessions.linking("") is None
    sessions.end(sid)                                                    # signed out meanwhile
    assert sessions.linking(state) is None and not sessions.link(sid, "t", "x")
    body, _ = _through(site, "/auth/github", "bad")
    assert b"team=failed" in body


@pytest.mark.parametrize("fault, status", [("expired", 409), ("down", 502), ("app", 502)])
def test_a_failed_check_keeps_the_last_answer_and_tells_no_detail(site, fault, status):
    sam = _sign_up(site)
    _view(site, sam, refresh=True)
    site.world.status, site.world.fail_as_app = {"expired": (401, False), "down": (500, False), "app": (200, True)}[fault]
    got, answer = _view(site, sam, refresh=True)
    assert got == status and "secret" not in answer["error"]
    view = _view(site, sam)[1]
    assert _yours(view) == ["acme/app"] and (view["github"]["login"] is None) == (fault == "expired")


def test_github_is_not_asked_over_and_over(site):
    sam = _sign_up(site)
    _view(site, sam, refresh=True)
    assert _call(site.base, "/api/workspace/refresh", "POST", b"{}", {**sam, **POST})[0] == 429


def test_without_the_app_the_page_says_so(site):
    site.missions.app = site.missions.registry = None
    sam = _sign_up(site)
    assert _view(site, sam)[1]["github"]["available"] is False
    assert _view(site, sam, refresh=True)[0] == 503


def test_uninstalling_on_github_or_taking_a_repository_out_ends_access(site):
    sam = _sign_up(site)
    assert _yours(_view(site, sam, refresh=True)[1]) == ["acme/app"]
    person, spaces = _person(site, sam), site.team["workspaces"]

    def reach():
        return {repo for _, repo in spaces.reach(person, site.registry).repositories}

    whole, read = dict(site.world.shared), site.world.installation
    site.world.shared[7] = ["acme/site"]
    site.now[0] += RECHECK_SECONDS
    assert reach() == set()                                              # taken out of the App
    site.world.shared = whole
    site.now[0] += RECHECK_SECONDS
    assert reach() == {"acme/app"}                                       # and put back

    def answers(status):
        def installation(iid):
            raise AppAuthError("GitHub GET app returned HTTP", status)
        return installation
    site.world.installation = answers(503)
    site.now[0] += RECHECK_SECONDS
    assert reach() == {"acme/app"}                                       # GitHub is down: the last answer stands
    site.world.installation = answers(404)
    assert reach() == {"acme/app"}                                       # not asked again within the minute
    site.now[0] += RECHECK_SECONDS
    assert reach() == set() and not site.registry.tenant(7).active       # uninstalled
    site.world.installation = read
    assert _yours(_view(site, sam, refresh=True)[1]) == ["acme/app"]     # installed again


@pytest.mark.parametrize("limit", ["MAX_PAGES", "MAX_INSTALLATIONS"])
def test_a_list_too_long_to_read_is_refused_and_changes_nothing(site, monkeypatch, limit):
    sam = _sign_up(site)
    assert _yours(_view(site, sam, refresh=True)[1]) == ["acme/app"]
    monkeypatch.setattr("runtime.workspaces." + limit, 0)
    status, answer = _view(site, sam, refresh=True)
    assert status == 400 and "nothing was changed" in answer["error"]
    assert _yours(_view(site, sam)[1]) == ["acme/app"]


def test_no_github_token_is_sent_stored_or_logged(site, capfd, caplog):
    caplog.set_level("DEBUG")
    sam = _sign_up(site)
    status, headers, body = _call(site.base, "/api/workspace/refresh", "POST", b"{}", {**sam, **POST})
    assert status == 200 and USER_TOKEN not in body.decode() + str(headers)
    for failure in (500, 401):                                           # 401 last: it ends the connection
        site.world.status = failure
        status, answer = _view(site, sam, refresh=True)
        assert status in (502, 409) and USER_TOKEN not in json.dumps(answer)
    out, err = capfd.readouterr()
    assert USER_TOKEN not in out + err + caplog.text
    assert all(USER_TOKEN.encode() not in f.read_bytes() for f in site.tmp.glob("*.db*"))


# ------------------------------------------------------- removal, agents on ---

def test_removing_a_person_forgets_their_proof_and_tells_whoever_asked(site):
    sam = _sign_up(site)
    workspace = _view(site, sam, refresh=True)[1]["workspace"]
    person, told = _person(site, sam), []
    site.team["workspaces"].changed.append(lambda *what: told.append(what))
    invites = site.team["invites"]
    invites.invite("AJ78607860", "admin", "aj")
    admin = _sign_up(site, "code-aj")
    assert _call(site.base, "/api/workspace", headers=admin)[0] == 404   # an administrator isn't a customer
    row = next(p for p in invites.people() if p["login"] == "sam-ledgerslab")
    assert json.loads(_call(site.base, "/api/team/people", "POST", json.dumps(
        {"action": "remove", "id": row["id"]}).encode(), {**admin, **POST})[2]) == {"removed": True}
    assert told == [(workspace, "removed")]
    assert not site.team["workspaces"].reach(person, site.registry).repositories


@pytest.mark.parametrize("moment", ["before anything is asked", "while GitHub answers"])
def test_what_github_says_after_a_removal_is_not_kept(site, monkeypatch, moment):
    """Removed, and invited again, during a refresh that had been let in."""
    spaces, invites, sam = site.team["workspaces"], site.team["invites"], _sign_up(site)
    _view(site, sam)
    person = _person(site, sam)

    def remove(*_):
        row = next(p for p in invites.people() if p["status"] == "active" and p["login"] == "sam-ledgerslab")
        assert invites.remove(row["id"], "aj", also=spaces.forget)
        invites.invite("sam-ledgerslab", "member", "aj")
        assert invites.admit(person["id"], "sam-ledgerslab")
    where = (spaces, "of") if moment.startswith("before") else (site.team["github"], "ask")
    real, done = getattr(*where), []
    monkeypatch.setattr(*where, lambda *a: (done or done.append(remove()), real(*a))[1])
    before = [(t.installation_id, t.status, tuple(t.repositories))
              for t in (site.registry.tenant(7), site.registry.tenant(9)) if t]
    status, answer = _view(site, sam, refresh=True)
    assert status == 409 and "access changed" in answer["error"] and len(done) == 1
    monkeypatch.undo()
    after = [(t.installation_id, t.status, tuple(t.repositories))
             for t in (site.registry.tenant(7), site.registry.tenant(9)) if t]
    assert after == before   # a 409 after removal must not leave registry changes
    assert not spaces.view(person, site.registry)["repositories"]
    assert _yours(_view(site, _sign_up(site), refresh=True)[1]) == ["acme/app"]   # signed in again, it counts


def test_removing_a_person_frees_their_repositories(site):
    sam, alex = _sign_up(site), _sign_up(site, "code-alex")
    site.world.admins["alex-dev"].add("Acme/App")
    _view(site, sam, refresh=True)
    assert "acme/app" not in _yours(_view(site, alex, refresh=True)[1])
    site.team["workspaces"].removed("github", _person(site, sam)["id"])
    assert "acme/app" in _yours(_view(site, alex, refresh=True)[1])


def _admin(site):
    site.team["invites"].invite("alex-dev", "admin", "aj")
    return {**_sign_up(site, "code-alex"), **POST}


def _people(site, admin, **change):
    return _call(site.base, "/api/team/people", "POST", json.dumps(change).encode(), admin)[0]


def test_a_removal_that_is_cut_short_can_be_finished(site, monkeypatch):
    """R2-F2: never removed with the workspace left as it was."""
    spaces, invites, sam, admin = site.team["workspaces"], site.team["invites"], _sign_up(site), _admin(site)
    workspace = _view(site, sam, refresh=True)[1]["workspace"]
    spaces.set_agents(workspace, True, "aj")
    person, one = _person(site, sam), next(p["id"] for p in invites.people() if p["login"] == "sam-ledgerslab")

    def cut_short(*who):
        raise WorkspaceError("no disk")
    with monkeypatch.context() as broken:
        broken.setattr(spaces, "forget", cut_short)
        assert _people(site, admin, action="remove", id=one) == 400
    assert invites.access(101)[0] == "member" and spaces.may_run(workspace)   # nothing happened, so it can be done again
    assert _people(site, admin, action="remove", id=one) == 200
    assert invites.access(101) is None and not spaces.may_run(workspace)
    assert not spaces.reach(person, site.registry).repositories


def test_agents_cannot_come_back_on_while_someone_is_removed(site, monkeypatch):
    """R2-F6: the switch is held up after its check, and the removal waits for it."""
    spaces, invites, sam, admin = site.team["workspaces"], site.team["invites"], _sign_up(site), _admin(site)
    workspace = _view(site, sam)[1]["workspace"]
    one = next(p["id"] for p in invites.people() if p["login"] == "sam-ledgerslab")
    checked, go, switch = threading.Event(), threading.Event(), spaces.set_agents

    def slowly(*args, **kw):
        checked.set()
        assert go.wait(10)
        return switch(*args, **kw)
    monkeypatch.setattr(spaces, "set_agents", slowly)
    turning_on = threading.Thread(target=_people, args=(site, admin), kwargs={"action": "agents", "id": one, "on": True})
    removing = threading.Thread(target=_people, args=(site, admin), kwargs={"action": "remove", "id": one})
    turning_on.start()
    assert checked.wait(10)
    removing.start()
    removing.join(0.3)
    assert removing.is_alive()
    go.set()
    turning_on.join(10), removing.join(10)
    assert invites.access(101) is None and not spaces.may_run(workspace)


def test_connecting_github_never_signs_anyone_in(site):
    """Signed out while at GitHub: coming back is not a new sign-in."""
    lee = _sign_up(site, "55~lee@example.com")
    _, headers, _ = _call(site.base, "/auth/github/link", headers=lee)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers["Location"]).query))["state"]
    site.team["sessions"].end(_person(site, lee)["sid"])
    status, back, body = _call(site.base, f"/auth/github/callback?code=code-alex&state={state}",
                               headers={"Cookie": headers["Set-Cookie"].split(";")[0], "Sec-Fetch-Site": "cross-site"})
    assert status == 200 and b"/?github=failed" in body and "ll_team=" not in str(back)
    assert [p["login"] for p in site.team["invites"].people()] == ["lee@example.com"]


def test_a_late_answer_does_not_replace_a_newer_connection(site):
    """R2-F3."""
    sessions = site.team["sessions"]
    sid = _person(site, _sign_up(site, "55~lee@example.com"))["sid"]
    sessions.expect_link(sid, "first")
    sessions.expect_link(sid, "second")
    assert sessions.link(sid, "old-token", "someone-else", "first") is False and sessions.github(sid) is None
    assert sessions.linking("second") == sid
    assert sessions.link(sid, "token", "sam-ledgerslab", "second") and sessions.github(sid) == "sam-ledgerslab"


def test_a_member_reaches_nothing_else_over_http(site):
    """R2-F10."""
    sam = _sign_up(site)
    for path in ("/api/workspace/other", "/api/workspaces", "/api/jarvis/state", "/api/control", "/api/team/people", "/admin.js"):
        assert _call(site.base, path, headers=sam)[0] in (303, 403, 404), path
        assert _call(site.base, path, "POST", b"{}", {**sam, **POST})[0] in (403, 404), path


def test_agents_are_off_until_the_operator_switches_them_on(site):
    spaces, told = site.team["workspaces"], []
    spaces.changed.append(lambda *what: told.append(what))
    one, other = (spaces.of({"via": "github", "id": n}) for n in (1, 2))
    assert not spaces.may_run(one) and not spaces.may_run("ws_unknown")
    for bad in (1, "on", None):
        with pytest.raises(WorkspaceError):
            spaces.set_agents(one, bad, "aj")
    with pytest.raises(WorkspaceError):
        spaces.set_agents("ws_unknown", True, "aj")
    spaces.set_agents(one, True, "aj")
    assert spaces.may_run(one) and not spaces.may_run(other)
    spaces.set_agents(one, False, "aj")
    assert not spaces.may_run(one) and told == [(one, "agents")] * 2
    db = sqlite3.connect(spaces.path)
    for change in ("DELETE FROM workspace_history", "UPDATE workspace_history SET actor='x'"):
        with pytest.raises(sqlite3.DatabaseError):
            db.execute(change)
    db.close()


def test_an_administrator_switches_a_customers_agents_on_and_off(site):
    spaces, who = site.team["workspaces"], _sign_up(site)
    site.team["invites"].invite("alex-dev", "admin", "aj")
    site.team["invites"].invite("not-yet", "member", "aj")
    admin = {**_sign_up(site, "code-alex"), **POST}

    def people():
        return {p["login"]: p for p in json.loads(_call(site.base, "/api/team/people", headers=admin)[2])["people"]}

    def switch(one, on, headers=admin):
        return _call(site.base, "/api/team/people", "POST", json.dumps({"action": "agents", "id": one, "on": on}).encode(), headers)[0]

    before = people()
    assert {n: p["agents"] for n, p in before.items()} == {"sam-ledgerslab": False, "alex-dev": None, "not-yet": None}
    sam = before["sam-ledgerslab"]["id"]
    assert switch(sam, True, {**who, **POST}) == 403                     # not by the customer
    assert [switch(sam, "yes"), switch(before["not-yet"]["id"], True), switch(before["alex-dev"]["id"], True), switch([], True)] == [400] * 4
    workspace = spaces.of(_person(site, who))
    assert not spaces.may_run(workspace)
    assert switch(sam, True) == 200 and spaces.may_run(workspace) and people()["sam-ledgerslab"]["agents"] is True
    assert switch(sam, False) == 200 and not spaces.may_run(workspace)
    switch(sam, True)
    _call(site.base, "/api/team/people", "POST", json.dumps({"action": "remove", "id": sam}).encode(), admin)
    site.team["invites"].invite("sam-ledgerslab", "member", "aj")
    assert spaces.of(_person(site, _sign_up(site))) == workspace
    assert not spaces.may_run(workspace)                                 # and not back on with a new invitation


def test_one_person_gets_one_workspace_however_they_arrive(site):
    spaces, got = site.team["workspaces"], []
    threads = [threading.Thread(target=lambda: got.append(spaces.of({"via": "google", "id": "55"}))) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(got) == 8 and len(set(got)) == 1
    assert spaces.of({"via": "github", "id": "55"}) != got[0]            # the same number elsewhere is someone else


def test_a_registry_fault_is_a_plain_error_and_a_disconnected_one_is_not_read(tmp_path):
    from runtime import workspaces as w

    asked = []
    app = SimpleNamespace(installation=lambda iid: asked.append(iid) or {"id": iid, "account": None},
                          installation_repositories=lambda inst: [])

    def broken(*a, **k):
        raise ValueError("a detail")

    spaces = Workspaces(str(tmp_path / 'w.db'))
    registry = SimpleNamespace(tenant=lambda iid: None, connect=broken)
    with pytest.raises(WorkspaceError) as error:   # the kind _recheck keeps the earlier answer for
        spaces._register(registry, app, 7)
    assert error.value.status == 502 and "a detail" not in str(error.value)
    asked.clear()
    registry.tenant = lambda iid: SimpleNamespace(revoked_by=w.HUMAN)
    assert spaces._register(registry, app, 7) is False and not asked


def test_an_older_read_is_never_saved_over_a_newer_one(site, monkeypatch):
    spaces, world, sam = site.team["workspaces"], site.world, _sign_up(site)
    real, newer = world.installation_repositories, []

    def slow(inst):
        answer = real(inst)
        if not newer:   # somebody else's look starts later and is saved first
            newer.append(True)
            world.shared[7] = ["Acme/App", "acme/new"]
            spaces._read.clear()
            spaces._recheck(site.registry, 7)   # so the page itself won't look again yet
        return answer
    monkeypatch.setattr(world, "installation_repositories", slow)
    status, answer = _view(site, sam, refresh=True)
    assert status == 200 and _yours(answer) == ["acme/app"]
    assert set(site.registry.tenant(7).repositories) == {"acme/app", "acme/new"}


@pytest.mark.parametrize("looked_today", [True, False])
def test_a_removal_keeps_the_claim_only_for_a_colleague_with_a_current_proof(site, looked_today):
    spaces, sam, kim = site.team["workspaces"], _sign_up(site), _sign_up(site, "code-alex")
    site.world.admins["alex-dev"].add("Acme/App")
    workspace, kim_id = spaces.of(_person(site, sam)), _person(site, kim)["id"]
    spaces.of(_person(site, kim))

    def holders():
        with sqlite3.connect(spaces.path) as db:
            return [w for w, in db.execute("SELECT workspace FROM claims WHERE repository='acme/app'")]
    with sqlite3.connect(spaces.path) as db:   # kim works in sam's company
        db.execute("UPDATE members SET workspace=? WHERE account_id=?", (workspace, str(kim_id)))
    _view(site, kim, refresh=True)
    site.now[0] += 60 if looked_today else PROOF_SECONDS + 1
    _view(site, sam, refresh=True)
    assert holders() == [workspace]
    spaces.removed("github", _person(site, sam)["id"])
    assert holders() == ([workspace] if looked_today else [])


@pytest.mark.parametrize("then", ["kim refreshes", "kim is removed"])
def test_a_colleague_never_loses_what_someone_else_proved_yesterday(site, then):
    spaces, sam, kim = site.team["workspaces"], _sign_up(site), _sign_up(site, "code-alex")
    workspace = spaces.of(_person(site, sam))
    spaces.of(_person(site, kim))
    with sqlite3.connect(spaces.path) as db:
        db.execute("UPDATE members SET workspace=? WHERE account_id=?", (workspace, str(_person(site, kim)["id"])))
    _view(site, sam, refresh=True)
    site.now[0] += PROOF_SECONDS + 1
    _view(site, kim, refresh=True)   # kim doesn't administer acme/app
    if then == "kim is removed":
        spaces.removed("github", _person(site, kim)["id"])
    with sqlite3.connect(spaces.path) as db:
        assert db.execute("SELECT workspace FROM claims WHERE repository='acme/app'").fetchall() == [(workspace,)]


def test_a_repository_a_newer_read_took_out_is_neither_proven_nor_claimed(site, monkeypatch):
    spaces, world, sam = site.team["workspaces"], site.world, _sign_up(site)
    _view(site, sam, refresh=True)
    site.now[0] += REFRESH_SECONDS
    with sqlite3.connect(spaces.path) as db:
        db.execute("DELETE FROM claims")
    real, newer = world.installation_repositories, []

    def slow(inst):
        answer = real(inst)
        if not newer:
            newer.append(True)
            world.shared[7] = ["acme/site"]   # the customer takes Acme/App out of the App
            spaces._read.clear()
            spaces._recheck(site.registry, 7)
        return answer
    monkeypatch.setattr(world, "installation_repositories", slow)
    assert _view(site, sam, refresh=True)[0] == 200 and newer
    assert site.registry.tenant(7).active
    with sqlite3.connect(spaces.path) as db:
        for table in ("proofs", "claims"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE repository='acme/app'").fetchall()


def test_a_connection_whose_state_has_no_mark_is_still_not_a_sign_in(site, monkeypatch):
    github, lee = site.team["github"], _sign_up(site, "55~lee@example.com")
    start = github.start
    monkeypatch.setattr(github, "start", lambda uri, link=False: start(uri))
    _, headers, _ = _call(site.base, "/auth/github/link", headers=lee)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers["Location"]).query))["state"]
    assert not state.startswith("link~")
    _, back, body = _call(site.base, f"/auth/github/callback?code=code-alex&state={state}",
                          headers={"Cookie": headers["Set-Cookie"].split(";")[0], "Sec-Fetch-Site": "cross-site"})
    assert b"/?github=connected" in body and "ll_team=" not in str(back)
    assert [p["login"] for p in site.team["invites"].people()] == ["lee@example.com"]


def test_no_newer_read_is_saved_while_a_refresh_saves(site, monkeypatch):
    """A recheck in another thread waits for the save, then has the last word."""
    spaces, world, sam = site.team["workspaces"], site.world, _sign_up(site)
    note, tried, free, asked = spaces._note, [], [], threading.Event()

    def recheck():
        if spaces._applying.acquire(blocking=False):
            free.append(True)
            spaces._applying.release()
        asked.set()
        world.shared[7] = ["acme/site"]
        spaces._register(site.registry, world, 7)

    def saving(db, workspace, what, *a, **k):
        if what == "github_checked":   # the last thing in the block
            tried.append(threading.Thread(target=recheck))
            tried[0].start()
            assert asked.wait(10) and not free   # nobody else may save now
            assert "acme/app" in site.registry.tenant(7).repositories
        return note(db, workspace, what, *a, **k)
    monkeypatch.setattr(spaces, "_note", saving)
    assert _view(site, sam, refresh=True)[0] == 200
    tried[0].join(10)
    assert site.registry.tenant(7).repositories == ("acme/site",)
    assert not _yours(_view(site, sam)[1])


def test_a_refresh_that_fails_part_way_changes_nothing(site, monkeypatch):
    spaces, world, registry, sam = site.team["workspaces"], site.world, site.registry, _sign_up(site)
    world.admins["sam-ledgerslab"].add("alex-dev/notes")
    _view(site, sam, refresh=True)

    def state():
        with sqlite3.connect(spaces.path) as db:
            rows = [db.execute(f"SELECT * FROM {t} ORDER BY 1,2,3,4").fetchall() if t == "proofs" else
                    db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ("proofs", "claims")]
        return rows, registry.tenant(7), registry.tenant(9), dict(spaces._applied)
    before = state()
    assert before[1].repositories and before[2].repositories
    world.shared[7] = ["Acme/App", "acme/new"]
    connect, first = registry.connect, []

    def failing(iid, *a, **k):
        if iid == 9:
            first.append("acme/new" in registry.tenant(7).repositories)
            raise OSError("disk full")
        return connect(iid, *a, **k)
    site.now[0] += REFRESH_SECONDS
    monkeypatch.setattr(registry, "connect", failing)
    spaces._read.update({7: site.now[0], 9: site.now[0]})   # so only the refresh reads
    assert _view(site, sam, refresh=True)[0] == 502
    assert first == [True]   # the first one went well, and was taken back
    assert state() == before


def _asker(world, code="sam-ledgerslab", slow=None):
    """GitHub as one person sees it. ``slow()`` runs once it has said what they administer."""
    def ask(path):
        if path == "/user":
            return {"id": 1, "login": code}
        if path.startswith("/user/installations?"):
            return {"installations": [{"id": 7}]}
        answer = {"repositories": [{"full_name": n, "private": True, "permissions": {"admin": n in world.admins[code]}}
                                   for n in world.shared[7]]}
        if slow:
            slow()
        return answer
    return ask


@pytest.mark.parametrize("newer", ["they ask again", "the App asks"])
def test_an_older_answer_never_gives_back_what_a_newer_one_took_away(site, newer):
    spaces, world, sam = site.team["workspaces"], site.world, _sign_up(site)
    _view(site, sam, refresh=True)
    person = _person(site, sam)
    workspace = spaces.of(person)
    site.now[0] += REFRESH_SECONDS
    ran = []

    def refresh(slow=None):
        spaces.refresh(person, _asker(world, slow=slow), site.registry, world, lambda: nullcontext(True))

    def meanwhile():
        ran.append(True)
        world.admins["sam-ledgerslab"] = set()   # GitHub takes the role away
        site.now[0] += REFRESH_SECONDS
        if newer == "they ask again":
            refresh()
        else:
            assert spaces.lapsed(workspace, "Acme/App", site.now[0])
        assert not spaces.reach(person, site.registry).repositories
    refresh(meanwhile)
    assert ran and not spaces.reach(person, site.registry).repositories
    with sqlite3.connect(spaces.path) as db:
        assert not db.execute("SELECT 1 FROM claims WHERE repository='acme/app'").fetchall()
    world.admins["sam-ledgerslab"] = {"Acme/App"}   # given back: the next answer counts again
    site.now[0] += REFRESH_SECONDS
    refresh()
    assert [name for _, name in spaces.reach(person, site.registry).repositories] == ["acme/app"]


def test_a_registry_that_cannot_be_committed_leaves_the_workspace_as_it_was(site):
    spaces, world, registry, sam = site.team["workspaces"], site.world, site.registry, _sign_up(site)
    _view(site, sam, refresh=True)

    def state():
        with sqlite3.connect(spaces.path) as db:
            rows = [sorted(db.execute(f"SELECT * FROM {t}").fetchall())
                    for t in ("proofs", "claims", "github_accounts", "workspace_history")]
        return rows, registry.tenant(7), dict(spaces._applied)
    before, real, failed = state(), registry.db, []

    class Full:
        def execute(self, sql, *a):
            if sql == "COMMIT":
                failed.append(True)
                raise sqlite3.OperationalError("disk I/O error")
            return real.execute(sql, *a)

        def __getattr__(self, name):
            return getattr(real, name)
    world.shared[7] = ["Acme/App", "acme/new"]
    site.now[0] += REFRESH_SECONDS
    registry.db = Full()
    try:
        with pytest.raises(sqlite3.OperationalError):
            spaces.refresh(_person(site, sam), _asker(world), registry, world, lambda: nullcontext(True))
    finally:
        registry.db = real
    assert failed and state() == before
