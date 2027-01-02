"""Invite-only team sign-in with GitHub and Google (#166, #336): invites, sessions,
the OAuth flow with state and PKCE, and members reaching only their routes."""
import base64
import hashlib
import http.client
import json
import re
import socket
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.control import LocalControlStore
from runtime.control_centre import AdminAuth, ControlCentre
from runtime.hosting import LedgerImporter, SessionAuth
from runtime.jarvis import EventLog
from runtime.providers import no_redirect_transport
from runtime.store import Store
from runtime.team import (MEMBER_PATHS, GitHubSignIn, GoogleSignIn, Invites, TeamError, TeamSessions,
                          UnprovenEmail, clean_login, clean_name, team_from_env)
from runtime.tower import Tower, make_handler

from tests.test_hosting import HOST, PASSWORD, SECRET, _call

USER_TOKEN = "ghu_" + "T" * 36
USERS = {"code-sam": {"id": 101, "login": "sam-ledgerslab"},
         "code-alex": {"id": 202, "login": "alex-dev"},
         "code-aj": {"id": 218475713, "login": "AJ78607860"}}


class FakeGitHub:
    """GitHub's token and user endpoints, recording what was sent."""

    def __init__(self):
        self.sent = []
        self.codes = {}

    def __call__(self, method, url, headers, body, timeout):
        self.sent.append((method, url, headers, body))
        if url.endswith("/login/oauth/access_token"):
            form = dict(urllib.parse.parse_qsl(body.decode()))
            user = USERS.get(form.get("code"))
            if user is None:
                return 200, b'{"error":"bad_verification_code"}'
            self.codes[USER_TOKEN + user["login"]] = (user, form["code_verifier"])
            return 200, json.dumps({"access_token": USER_TOKEN + user["login"]}).encode()
        if url.endswith("/user"):
            token = headers["Authorization"].removeprefix("Bearer ")
            user, _ = self.codes[token]
            return 200, json.dumps(user).encode()
        return 404, b"{}"


GOOGLE_CLIENT = "123.apps.googleusercontent.com"
GOOGLE_TOKEN = "ya29." + "G" * 36
WORKSPACE = "example.com"


class FakeGoogle:
    """Google's token endpoint. The code names the account; ``change`` alters
    the ID token's claims. The nonce is the one sent at the start."""

    def __init__(self):
        self.sent, self.change, self.nonce, self.tokens = [], {}, None, [GOOGLE_TOKEN]

    def __call__(self, method, url, headers, body, timeout):
        assert (method, url) == ("POST", "https://oauth2.googleapis.com/token")
        form = dict(urllib.parse.parse_qsl(body.decode()))
        self.sent.append(form)
        if form["code"] == "bad":
            return 400, b'{"error":"invalid_grant"}'
        sub, email = form["code"].split("~")
        claims = {"iss": "https://accounts.google.com", "aud": GOOGLE_CLIENT, "sub": sub, "email": email,
                  "email_verified": True, "exp": 9e9, "nonce": self.nonce, "hd": WORKSPACE, **self.change}
        part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        self.tokens.append(f"e30.{part}.sig")
        return 200, json.dumps({"access_token": GOOGLE_TOKEN, "id_token": self.tokens[-1]}).encode()


def _remove(invites, login, actor):
    """Remove the one active invitation listed under this name, as the panel does."""
    ids = [p["id"] for p in invites.people() if p["status"] != "removed" and p["login"].lower() == login.lower()]
    assert len(ids) < 2
    return bool(ids) and invites.remove(ids[0], actor)


# ------------------------------------------------------------------ units ---

def test_logins_are_checked():
    assert clean_login(" @Sam-Dev ") == "Sam-Dev"
    for bad in ("", "-sam", "sam-", "sa--m", "a" * 40, "sam dev", "sam/x", None):
        with pytest.raises(TeamError):
            clean_login(bad)


def test_invites_bind_the_github_id_on_first_sign_in(tmp_path):
    invites = Invites(str(tmp_path / "t.db"))
    assert invites.admit(1, "sam") is None
    invites.invite("Sam", "member", "aj")
    assert invites.admit(1, "SAM")[0] == "member"
    assert invites.role_of(1) == "member"
    # The login was renamed and taken by someone else: the invite stays with id 1.
    assert invites.admit(2, "sam") is None
    assert invites.admit(1, "sam-renamed")[0] == "member"
    assert [p["status"] for p in invites.people()] == ["active"]
    assert _remove(invites, "sam-renamed", "aj")
    assert not invites.remove(invites.people()[0]["id"], "aj")  # already removed
    assert invites.role_of(1) is None and invites.admit(1, "sam") is None
    assert invites.people()[0]["status"] == "removed"
    with pytest.raises(TeamError):
        invites.invite("x", "owner", "aj")


def test_invite_history_is_append_only(tmp_path):
    path = str(tmp_path / "t.db")
    invites = Invites(path)
    invites.invite("sam", "member", "aj")
    _remove(invites, "sam", "aj")
    db = sqlite3.connect(path)
    assert [r[0] for r in db.execute("SELECT action FROM invite_history ORDER BY seq")] == ["invite", "remove"]
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("DELETE FROM invite_history")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE invite_history SET actor='x'")


def test_session_cookie_is_signed_expires_and_never_holds_the_token():
    now = [1000.0]
    sessions = TeamSessions(clock=lambda: now[0])
    value = sessions.issue(101, "sam", USER_TOKEN)
    assert USER_TOKEN not in value and USER_TOKEN not in base64.urlsafe_b64decode(
        value.split(".")[0] + "==").decode()
    who = sessions.read(f"x=y; ll_team={value}")
    assert who["id"] == 101 and who["login"] == "sam"
    assert sessions.token(who["sid"]) == USER_TOKEN
    body, mac = value.split(".")
    forged = base64.urlsafe_b64encode(json.dumps({"sid": "s", "id": 1, "login": "aj", "exp": 9e9}).encode()
                                      ).decode().rstrip("=")
    assert sessions.read(f"ll_team={forged}.{mac}") is None
    assert TeamSessions(clock=lambda: now[0]).read(f"ll_team={value}") is None  # another process
    now[0] += 12 * 3600 + 1
    assert sessions.read(f"ll_team={value}") is None and sessions.token(who["sid"]) is None


def test_sign_in_state_is_one_time_bound_and_uses_pkce():
    github = FakeGitHub()
    now = [0.0]
    flow = GitHubSignIn("Iv1.client", "client-secret", github, clock=lambda: now[0])
    url, binding = flow.start("https://app.test/auth/github/callback")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert query["code_challenge_method"] == "S256" and "client_secret" not in url
    with pytest.raises(TeamError):  # another browser
        flow.finish("code-sam", query["state"], "not-the-binding", "https://app.test/auth/github/callback")
    url, binding = flow.start("https://app.test/auth/github/callback")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    user, token = flow.finish("code-sam", query["state"], binding, "https://app.test/auth/github/callback")
    assert user == {"id": 101, "login": "sam-ledgerslab"} and token
    _, verifier = github.codes[token]
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip(
        "=") == query["code_challenge"]
    with pytest.raises(TeamError):  # replayed
        flow.finish("code-sam", query["state"], binding, "https://app.test/auth/github/callback")
    url, binding = flow.start("https://app.test/auth/github/callback")
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    now[0] += 601
    with pytest.raises(TeamError):  # expired
        flow.finish("code-sam", state, binding, "https://app.test/auth/github/callback")


def test_team_sign_in_is_off_unless_switched_on_and_configured(tmp_path):
    state = str(tmp_path / "s.db")
    assert team_from_env(state, None, {}) is None
    assert team_from_env(state, None, {"LEDGERSLAB_GITHUB_CLIENT_ID": "a",
                                       "LEDGERSLAB_GITHUB_CLIENT_SECRET": "b"}) is None
    with pytest.raises(TeamError):
        team_from_env(state, None, {"LEDGERSLAB_TEAM_SIGNIN": "on", "LEDGERSLAB_GITHUB_CLIENT_ID": "a"})
    team = team_from_env(state, None, {"LEDGERSLAB_TEAM_SIGNIN": "on", "LEDGERSLAB_GITHUB_CLIENT_ID": "a",
                                       "LEDGERSLAB_GITHUB_CLIENT_SECRET": "b"})
    assert set(team) == {"invites", "sessions", "signup", "workspaces", "github", "google"} and team["google"] is None
    google = {"LEDGERSLAB_TEAM_SIGNIN": "on", "LEDGERSLAB_GOOGLE_CLIENT_ID": "a"}
    with pytest.raises(TeamError):  # half set, even beside a complete GitHub
        team_from_env(state, None, {**google, "LEDGERSLAB_GITHUB_CLIENT_ID": "a",
                                    "LEDGERSLAB_GITHUB_CLIENT_SECRET": "b"})
    team = team_from_env(state, None, {**google, "LEDGERSLAB_GOOGLE_CLIENT_SECRET": "b"})
    assert team["github"] is None and isinstance(team["google"], GoogleSignIn)
    with pytest.raises(TeamError):
        team_from_env(state, None, {"LEDGERSLAB_TEAM_SIGNIN": "on"})
    complete = {f"LEDGERSLAB_{p}_CLIENT_{part}": "x" for p in ("GITHUB", "GOOGLE") for part in ("ID", "SECRET")}
    for value in ("", "1", "true", "yes", "off"):
        assert team_from_env(state, None, {**complete, "LEDGERSLAB_TEAM_SIGNIN": value}) is None
    assert team_from_env(state, None, {**complete, "LEDGERSLAB_TEAM_SIGNIN": "on"})


# ------------------------------------------------------------------ hosted ---

@pytest.fixture
def hosted(tmp_path):
    state = str(tmp_path / "dash.db")
    Store(state).db.close()
    centre = ControlCentre(LocalControlStore(str(tmp_path / "control.db")), state,
                           AdminAuth(hashlib.sha256(PASSWORD.encode()).hexdigest()),
                           {"ledgerslab": "AJ78607860/ledgerslab"})
    github, google = FakeGitHub(), FakeGoogle()
    team = {"invites": Invites(str(tmp_path / "team.db")), "sessions": TeamSessions(),
            "github": GitHubSignIn("Iv1.client", "client-secret", github),
            "google": GoogleSignIn(GOOGLE_CLIENT, "google-secret", google)}
    hosting = {"session": SessionAuth(), "auth": centre.auth, "secure": False,
               "importer": LedgerImporter(state), "ingest_secret": SECRET, "team": team}
    handler = make_handler(Tower(state, {}, None), {"127.0.0.1", "localhost", HOST}, centre, hosting)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{httpd.server_address[1]}", "team": team, "hosting": hosting, "github": github, "google": google,
           "tmp": tmp_path}
    httpd.shutdown()
    httpd.server_close()


def _callback_response(base, code, provider="github"):
    """(status, every response header, body) of a sign-in coming back."""
    import urllib.request
    _, headers, _ = _call(base, f"/auth/{provider}")
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers["Location"]).query))["state"]
    binding = headers["Set-Cookie"].split(";")[0]
    req = urllib.request.Request(base + f"/auth/{provider}/callback?code={code}&state={state}",
                                 headers={"Host": HOST, "Cookie": binding, "Sec-Fetch-Site": "cross-site"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.headers, resp.read()


def _call_raw_callback(base, code, provider="github"):
    status, headers, body = _callback_response(base, code, provider)
    return status, headers.get_all("Set-Cookie") or [], body


def _member_cookie(hosted, login="sam-ledgerslab", code="code-sam", role="member"):
    hosted["team"]["invites"].invite(login, role, "aj")
    status, cookies, body = _call_raw_callback(hosted["base"], code)
    assert status == 200 and b'url=/"' in body
    team = [c for c in cookies if c.startswith("ll_team=") and "Max-Age=0" not in c]
    assert len(team) == 1 and "SameSite=Strict" in team[0] and "HttpOnly" in team[0]
    return {"Cookie": team[0].split(";")[0]}


def test_sign_in_button_shows_only_when_on(hosted):
    assert json.loads(_call(hosted["base"], "/auth/status")[2]) == {"github": True, "google": True, "signup": False}
    hosted["team"]["google"] = None
    assert json.loads(_call(hosted["base"], "/auth/status")[2]) == {"github": True, "google": False, "signup": False}
    assert _call(hosted["base"], "/auth/google")[0] == 404


def test_uninvited_person_is_refused_and_gets_no_session(hosted):
    status, cookies, body = _call_raw_callback(hosted["base"], "code-alex")
    assert status == 200 and b"/login?team=not-invited&amp;via=github&amp;as=alex-dev" in body
    assert not [c for c in cookies if c.startswith("ll_team=") and "Max-Age=0" not in c]


def test_forged_or_replayed_callback_is_refused(hosted):
    base = hosted["base"]
    hosted["team"]["invites"].invite("sam-ledgerslab", "member", "aj")
    status, headers, body = _call(base, "/auth/github/callback?code=code-sam&state=made-up",
                                  headers={"Cookie": "ll_oauth=x"})
    assert status == 200 and b"team=failed" in body and "ll_team=" not in headers.get("Set-Cookie", "")


def test_member_reaches_only_member_routes(hosted):
    base = hosted["base"]
    member = _member_cookie(hosted)
    status, _, body = _call(base, "/", headers=member)
    assert status == 200 and b"team.js" in body
    assert _call(base, "/team.js", headers=member)[0] == 200
    me = json.loads(_call(base, "/api/team/me", headers=member)[2])
    assert me == {"login": "sam-ledgerslab", "role": "member", "via": "github"}
    for path in ("/api/control", "/api/overview", "/api/snapshot", "/api/jarvis/state",
                 "/api/team/people", "/api/task?project=x&number=1"):
        assert _call(base, path, headers=member)[0] == 403, path
    for path in ("/admin", "/tower", "/jarvis.js", "/admin.js", "/tower.js"):
        status, headers, _ = _call(base, path, headers=member)
        assert status == 303 and headers["Location"] == "/", path
    post = {**member, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}
    for path in ("/api/control/change", "/api/jarvis/ask", "/api/jarvis/voice/transcribe",
                 "/api/team/people"):
        assert _call(base, path, "POST", b'{"change":{}}', post)[0] == 403, path


def test_every_route_is_closed_to_members_unless_listed():
    """Deny by default: every path the Tower names stays administrator-only
    unless it is in MEMBER_PATHS, so a new route can't open by accident."""
    source = (Path(__file__).resolve().parents[1] / "runtime" / "tower.py").read_text()
    paths = set(re.findall(r'"(/api/[a-z0-9_/-]+)"', source))
    assert paths, "no routes found"
    opened = {p for p in paths if p in MEMBER_PATHS}
    # A customer's QA answers only about their own repositories (tests/test_qa_customers.py).
    qa = {"/api/jarvis/github/repositories", "/api/jarvis/qa/deployments", "/api/jarvis/qa/deployments/results",
          "/api/jarvis/qa/deployments/repository", "/api/jarvis/qa/deployments/live"}
    assert opened == {"/api/team/me", "/api/workspace", "/api/workspace/refresh"} | qa
    assert MEMBER_PATHS == {"/", "/team.js", "/team.css", "/api/team/me", "/api/workspace", "/api/workspace/refresh",
                            "/auth/github/link", "/logout", "/team-qa.js", "/team-qa.css", "/qa-deploy.js", "/qa-deploy.css"} | qa


def test_removing_the_invite_ends_the_session_at_the_next_request(hosted):
    base = hosted["base"]
    member = _member_cookie(hosted)
    assert _call(base, "/api/team/me", headers=member)[0] == 200
    _remove(hosted["team"]["invites"], "sam-ledgerslab", "aj")
    assert _call(base, "/api/team/me", headers=member)[0] == 401
    status, headers, _ = _call(base, "/", headers=member)
    assert status == 303 and headers["Location"] == "/login"


def test_invited_administrator_is_an_administrator(hosted):
    base = hosted["base"]
    admin = _member_cookie(hosted, "AJ78607860", "code-aj", "admin")
    assert _call(base, "/api/control", headers=admin)[0] == 200
    status, _, body = _call(base, "/", headers=admin)
    assert status == 200 and b"team.js" not in body


def test_administrator_invites_and_removes_people(hosted):
    base = hosted["base"]
    login = {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}
    status, headers, _ = _call(base, "/login", "POST", json.dumps({"token": PASSWORD}).encode(), login)
    admin = {"Cookie": headers["Set-Cookie"].split(";")[0]}
    post = {**admin, **login}
    assert _call(base, "/api/team/people", "POST", b'{"action":"invite","login":"priya-k"}', post)[0] == 200
    assert _call(base, "/api/team/people", "POST", b'{"action":"invite","login":"bad login"}', post)[0] == 400
    assert _call(base, "/api/team/people", "POST", b'{"action":"invite","login":"x"}', admin)[0] == 403
    people = json.loads(_call(base, "/api/team/people", headers=admin)[2])["people"]
    assert [(p["login"], p["status"], p["role"]) for p in people] == [("priya-k", "invited", "member")]
    remove = json.dumps({"action": "remove", "id": people[0]["id"]}).encode()
    assert json.loads(_call(base, "/api/team/people", "POST", remove, post)[2]) == {"removed": True}
    assert _call(base, "/api/team/people")[0] in (401, 403)


def test_sign_out_ends_the_member_session(hosted):
    base = hosted["base"]
    member = _member_cookie(hosted)
    who = hosted["team"]["sessions"].read(member["Cookie"])
    assert hosted["team"]["sessions"].token(who["sid"])
    status, headers, _ = _call(base, "/logout", "POST", None,
                               {**member, "X-Requested-With": "ledgerslab-admin"})
    assert status == 200
    assert hosted["team"]["sessions"].token(who["sid"]) is None
    # The same cookie, replayed after signing out, no longer works.
    assert _call(base, "/api/team/me", headers=member)[0] == 401
    status, headers, _ = _call(base, "/", headers=member)
    assert status == 303 and headers["Location"] == "/login"


def test_the_user_token_never_leaves_the_process(hosted):
    base = hosted["base"]
    member = _member_cookie(hosted)
    seen = b""
    for path in ("/", "/api/team/me", "/team.js"):
        status, headers, body = _call(base, path, headers=member)
        seen += body + json.dumps(headers).encode()
    seen += member["Cookie"].encode()
    for path in Path(hosted["tmp"]).rglob("*"):
        if path.is_file():
            seen += path.read_bytes()
    assert USER_TOKEN.encode() not in seen


def test_a_new_invite_for_a_renamed_account_takes_over(tmp_path):
    """QA #167: Sam was invited as sam-old (member), renamed, and was invited
    again as sam-new (admin). The new invite's role applies, the old one is
    retired, and removing sam-new ends access."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("sam-old", "member", "aj")
    assert invites.admit(1, "sam-old")[0] == "member"
    invites.invite("sam-new", "admin", "aj")
    assert invites.admit(1, "sam-new")[0] == "admin" and invites.role_of(1) == "admin"
    assert {p["login"]: p["status"] for p in invites.people()} == {"sam-new": "active", "sam-old": "removed"}
    assert _remove(invites, "sam-new", "aj") and invites.role_of(1) is None


def test_removing_by_the_accounts_current_name_works(tmp_path):
    """A person renamed on GitHub after being invited: the list shows their
    current name, and removing them by it works."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("sam-old", "member", "aj")
    assert invites.admit(1, "sam-old")[0] == "member"
    assert invites.admit(1, "sam-new")[0] == "member"  # same GitHub id, new name
    assert [p["login"] for p in invites.people()] == ["sam-new"]
    assert _remove(invites, "sam-new", "aj") and invites.role_of(1) is None


def test_one_active_invite_per_github_id_is_enforced(tmp_path):
    path = str(tmp_path / "t.db")
    invites = Invites(path)
    invites.invite("a", "member", "aj")
    invites.invite("b", "member", "aj")
    invites.admit(7, "a")
    with pytest.raises(sqlite3.IntegrityError):
        with sqlite3.connect(path) as db:
            db.execute("UPDATE invites SET github_id=7 WHERE login_key='b'")


def test_anonymous_visitors_cannot_lock_out_sign_in():
    """QA #167: nothing is stored server-side before the person returns, so
    many anonymous starts can't fill a table and refuse everyone else."""
    github = FakeGitHub()
    flow = GitHubSignIn("Iv1.client", "client-secret", github)
    for _ in range(2000):
        flow.start("https://app.test/auth/github/callback")
    url, binding = flow.start("https://app.test/auth/github/callback")
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    assert flow.finish("code-sam", state, binding, "https://app.test/auth/github/callback")[0]["id"] == 101
    # The binding cookie is signed: changing its verifier or expiry is refused.
    url, binding = flow.start("https://app.test/auth/github/callback")
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    s, v, exp, mac = binding.split(".")
    for forged in (f"{s}.{v}x.{exp}.{mac}", f"{s}.{v}.{int(exp) + 9999}.{mac}", f"{s}.{v}.{exp}"):
        with pytest.raises(TeamError):
            flow.finish("code-sam", state, forged, "https://app.test/auth/github/callback")


def test_members_get_no_administrator_route_by_request(hosted):
    """Deny by default, by real requests: every route and page the Tower
    names, GET and POST, refused to a member unless in MEMBER_PATHS."""
    base = hosted["base"]
    member = _member_cookie(hosted)
    source = (Path(__file__).resolve().parents[1] / "runtime" / "tower.py").read_text()
    paths = set(re.findall(r'"(/(?:api|admin|tower|login|logout)[a-z0-9_/.-]*)"', source))
    paths |= {"/" + f.name for f in (Path(__file__).resolve().parents[1] / "runtime" / "tower_assets").glob("*.*")}
    public = {"/login", "/login.js", "/ball.js", "/login.css", "/admin.css", "/brand.css", "/theme.js", "/jarvis-mark.svg", "/team.html"}
    checked = 0
    for path in sorted(paths - MEMBER_PATHS - public):
        status = _call(base, path, headers=member)[0]
        assert status in (303, 403, 404, 405), (path, status)
        post = {**member, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}
        if path not in ("/logout", "/login", "/api/ingest"):
            status = _call(base, path, "POST", b"{}", post)[0]
            assert status in (401, 403, 404, 405), ("POST", path, status)
        checked += 1
    assert checked >= 15
    assert _call(base, "/api/team/me", "POST", b"{}", {**member, "Content-Type": "application/json",
                                                         "X-Requested-With": "ledgerslab-admin"})[0] == 405


# ------------------------------------------------------------------ Google (#336) ---

CALLBACK = "https://app.test/auth/google/callback"


def _start(flow, google):
    url, binding = flow.start(CALLBACK)
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    google.nonce = query["nonce"]
    return query, binding


def test_google_sign_in_uses_state_pkce_and_nonce():
    google = FakeGoogle()
    now = [0.0]
    flow = GoogleSignIn(GOOGLE_CLIENT, "google-secret", google, clock=lambda: now[0])
    query, binding = _start(flow, google)
    assert query["scope"] == "openid email" and query["code_challenge_method"] == "S256"
    assert "google-secret" not in json.dumps(query)
    user, token = flow.finish("77~Priya@Example.com", query["state"], binding, CALLBACK)
    assert user == {"id": "77", "login": "priya@example.com"} and token is None
    sent = google.sent[-1]
    assert sent["grant_type"] == "authorization_code" and sent["redirect_uri"] == CALLBACK
    assert base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).decode().rstrip(
        "=") == query["code_challenge"]
    calls = len(google.sent)
    with pytest.raises(TeamError):  # replayed
        flow.finish("77~priya@example.com", query["state"], binding, CALLBACK)
    query, binding = _start(flow, google)
    for state, cookie in ((query["state"], "x"), ("made-up", binding), ("\xe9", binding), (query["state"], None)):
        with pytest.raises(TeamError):
            flow.finish("77~priya@example.com", state, cookie, CALLBACK)
    now[0] += 601
    with pytest.raises(TeamError):  # expired
        flow.finish("77~priya@example.com", query["state"], binding, CALLBACK)
    assert len(google.sent) == calls  # none of them reached Google


@pytest.mark.parametrize("change", [
    {"iss": "https://evil.test"}, {"azp": "another-app"}, {"aud": "another-app"}, {"aud": [GOOGLE_CLIENT, "another-app"]}, {"exp": 1},
    {"exp": None}, {"exp": float("inf")}, {"exp": float("nan")}, {"exp": True}, {"exp": "9e9"}, {"exp": 10**400}, {"exp": 10**11},
    {"nonce": "another"}, {"nonce": None}, {"email_verified": False}, {"email_verified": None}, {"email_verified": "true"}, {"email_verified": 1},
    {"email": None}, {"email": "a@b.test\"><script>"}, {"sub": ""}, {"sub": 77}, {"sub": None}])
def test_google_id_token_claims_are_checked(change):
    google = FakeGoogle()
    google.change = change
    flow = GoogleSignIn(GOOGLE_CLIENT, "google-secret", google)
    query, binding = _start(flow, google)
    with pytest.raises(TeamError):
        flow.finish("77~priya@example.com", query["state"], binding, CALLBACK)


@pytest.mark.parametrize("answer", [
    (400, b"{}"), (200, b"not json"), (200, b"[]"), (200, b"{}"), (200, b'{"id_token": 5}'),
    (200, b'{"id_token": "one"}'), (200, b'{"id_token": "a.!.c"}'), (200, b'{"id_token": "a.W10.c"}')])
def test_a_broken_answer_from_google_is_refused(answer):
    flow = GoogleSignIn(GOOGLE_CLIENT, "google-secret", lambda *a: answer)
    query, binding = _start(flow, FakeGoogle())
    with pytest.raises(TeamError):
        flow.finish("code", query["state"], binding, CALLBACK)


def test_one_providers_state_cannot_finish_the_others():
    google = FakeGoogle()
    flow = GoogleSignIn(GOOGLE_CLIENT, "google-secret", google)
    url, binding = GitHubSignIn("Iv1.client", "client-secret", FakeGitHub()).start(CALLBACK)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    with pytest.raises(TeamError):
        flow.finish("77~priya@example.com", state, binding, CALLBACK)
    assert not google.sent


def test_email_invites_bind_the_google_account(tmp_path):
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("Priya@Example.com", "member", "aj")
    assert invites.admit("88", "other@example.com", "google") is None
    assert invites.admit("77", "priya@example.com", "google")[0] == "member"
    assert invites.role_of("77", "google") == "member"
    # The address was handed to someone else: the invite stays with account 77.
    assert invites.admit("99", "priya@example.com", "google") is None
    # An id from the other provider is a different person, whatever its value.
    assert invites.role_of(77) is None and invites.admit(77, "priya") is None
    assert [(p["login"], p["via"], p["status"]) for p in invites.people()] == [
        ("priya@example.com", "google", "active")]
    assert _remove(invites, "PRIYA@example.com", "aj") and invites.role_of("77", "google") is None
    # Invited again, the address may be claimed afresh.
    invites.invite("priya@example.com", "member", "aj")
    assert invites.admit("99", "priya@example.com", "google")[0] == "member"


def test_spellings_of_one_gmail_address_are_one_invite(tmp_path):
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("sam.dev+work@gmail.com", "member", "aj")
    assert invites.admit("5", "samdev@googlemail.com", "google")[0] == "member"
    assert _remove(invites, "samdev@googlemail.com", "aj") and invites.role_of("5", "google") is None
    # Elsewhere, dots and tags can be different people.
    invites.invite("sam.dev@example.com", "member", "aj")
    assert invites.admit("6", "samdev@example.com", "google") is None


def test_names_are_an_email_address_or_a_github_username():
    assert clean_name(" @Sam-Dev ") == "Sam-Dev" and clean_name("A.B+c@Example.co.uk") == "a.b+c@example.co.uk"
    for bad in ("", "a@b", "a b@example.com", "a@example.com\nb", "<a@example.com>", "@", "a@@example.com",
                "x" * 250 + "@example.com"):
        with pytest.raises(TeamError):
            clean_name(bad)


def test_an_invites_database_made_before_google_keeps_working(tmp_path):
    path = str(tmp_path / "t.db")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE invites (login_key TEXT PRIMARY KEY, login TEXT NOT NULL, github_id INTEGER,"
                   " role TEXT NOT NULL, active INTEGER NOT NULL, invited_by TEXT NOT NULL,"
                   " invited_at REAL NOT NULL, last_seen REAL, removed_at REAL)")
        db.execute("INSERT INTO invites VALUES ('sam','sam',1,'member',1,'aj',0,0,NULL)")
        db.execute("INSERT INTO invites VALUES ('kim','kim',2,'member',1,'aj',0,0,NULL)")
    ids = [p["id"] for p in Invites(path).people()]
    invites = Invites(path)  # opening it again changes nothing
    assert [p["id"] for p in invites.people()] == ids and len(set(ids)) == 2 and all(ids)
    assert [p["invited_as"] for p in invites.people()] == ["kim", "sam"]
    assert invites.role_of(1) == "member"
    assert _remove(invites, "kim", "aj") and invites.role_of(2) is None and invites.role_of(1) == "member"
    invites.invite("priya@example.com", "member", "aj")
    assert invites.admit("77", "priya@example.com", "google")[0] == "member"


def _google_callback(hosted, code, call=_call_raw_callback):
    google, flow = hosted["google"], hosted["team"]["google"]
    start = flow.start

    def remember(uri):
        url, binding = start(uri)
        google.nonce = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["nonce"]
        return url, binding
    flow.start = remember
    return call(hosted["base"], code, "google")


def test_invited_person_signs_in_with_google_as_a_member_only(hosted, capfd, caplog):
    base = hosted["base"]
    hosted["team"]["invites"].invite("priya@example.com", "member", "aj")
    status, headers, body = _google_callback(hosted, "77~priya@example.com", _callback_response)
    assert status == 200 and b'url=/"' in body
    session = next(c for c in headers.get_all("Set-Cookie") if c.startswith("ll_team="))
    assert "SameSite=Strict" in session and "HttpOnly" in session
    member = {"Cookie": session.split(";")[0]}
    assert json.loads(_call(base, "/api/team/me", headers=member)[2]) == {
        "login": "priya@example.com", "role": "member", "via": "google"}
    assert b"team.js" in _call(base, "/", headers=member)[2]
    for path in ("/api/control", "/api/overview", "/api/jarvis/state", "/api/team/people"):
        assert _call(base, path, headers=member)[0] == 403, path
    _remove(hosted["team"]["invites"], "priya@example.com", "aj")
    assert _call(base, "/api/team/me", headers=member)[0] == 401
    seen = b"".join(p.read_bytes() for p in Path(hosted["tmp"]).rglob("*") if p.is_file())
    seen += body + str(headers).encode() + "".join(capfd.readouterr()).encode() + caplog.text.encode()
    tokens = hosted["google"].tokens
    assert len(tokens) == 2 and not [t for t in tokens if t.encode() in seen]


def test_uninvited_google_account_gets_no_session(hosted):
    status, cookies, body = _google_callback(hosted, "88~o'neil%2Bx@example.com")
    assert status == 200 and b"team=not-invited&amp;via=google&amp;as=o%27neil%2Bx%40example.com" in body
    assert not [c for c in cookies if c.startswith("ll_team=")]
    status, cookies, body = _google_callback(hosted, "bad")
    assert b"team=failed&amp;via=google" in body and not [c for c in cookies if c.startswith("ll_team=")]


def test_only_known_sign_in_routes_answer(hosted):
    for path in ("/auth/", "/auth/gitlab", "/auth/google/other", "/auth/google/callback/x", "/auth/googlex"):
        assert _call(hosted["base"], path)[0] == 404, path


def test_an_invite_needs_its_provider_switched_on(hosted):
    base = hosted["base"]
    login = {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"}
    _, headers, _ = _call(base, "/login", "POST", json.dumps({"token": PASSWORD}).encode(), login)
    post = {"Cookie": headers["Set-Cookie"].split(";")[0], **login}
    invite = b'{"action":"invite","login":"priya@example.com"}'
    assert _call(base, "/api/team/people", "POST", invite, post)[0] == 200
    hosted["team"]["google"] = None
    status, _, body = _call(base, "/api/team/people", "POST", invite, post)
    assert status == 400 and b"Google sign-in is off" in body
    # Someone already invited can still be removed: by the invitation's id, never by name.
    people = json.loads(_call(base, "/api/team/people", headers=post)[2])["people"]
    assert _call(base, "/api/team/people", "POST", b'{"action":"remove","login":"priya@example.com"}', post)[0] == 400
    remove = json.dumps({"action": "remove", "id": people[0]["id"]}).encode()
    for removed in (True, False):  # the second time, there is nothing left to remove
        assert json.loads(_call(base, "/api/team/people", "POST", remove, post)[2]) == {"removed": removed}


@pytest.mark.parametrize("email, workspace, ok", [
    ("sam@gmail.com", None, True), ("sam@googlemail.com", None, True), ("sam@corp.test", "corp.test", True),
    ("sam@corp.test", None, False), ("sam@corp.test", "", False), ("sam@corp.test", 1, False),
    ("sam@notgmail.com", None, False), ("sam@gmail.com.evil.test", None, False)])
def test_only_addresses_google_vouches_for_today_are_accepted(email, workspace, ok):
    """QA #337 (R1-F1): a former holder of any other address may still carry it."""
    google = FakeGoogle()
    google.change = {"hd": workspace}
    flow = GoogleSignIn(GOOGLE_CLIENT, "google-secret", google)
    query, binding = _start(flow, google)
    if ok:
        assert flow.finish(f"77~{email}", query["state"], binding, CALLBACK)[0]["login"] == email
    else:
        with pytest.raises(UnprovenEmail):
            flow.finish(f"77~{email}", query["state"], binding, CALLBACK)


def test_an_address_google_does_not_vouch_for_cannot_claim_an_invite(hosted):
    hosted["team"]["invites"].invite("sam@corp.test", "admin", "aj")
    hosted["google"].change = {"hd": None}
    _, cookies, body = _google_callback(hosted, "88~sam@corp.test")
    assert b"team=unproven&amp;as=sam%40corp.test" in body
    assert not [c for c in cookies if c.startswith("ll_team=")]
    assert hosted["team"]["invites"].people()[0]["status"] == "invited"


@pytest.mark.parametrize("provider, first, renamed", [
    ("google", "old@example.com", "new@example.com"), ("github", "sam-old", "sam-new")])
def test_an_invite_never_changes_the_access_of_whoever_claimed_it(tmp_path, provider, first, renamed):
    """QA #337 (R1-F2): the account that claimed an invite moved to another
    address; inviting the old address's new holder must not promote it."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite(first, "member", "aj")
    assert invites.admit("77", first, provider)[0] == "member"
    for name in (first, first.upper()):
        with pytest.raises(TeamError, match="remove them first"):
            invites.invite(name, "admin", "aj")
    assert invites.admit("77", renamed, provider)[0] == "member"
    for name in (first, renamed):
        with pytest.raises(TeamError, match=f"{renamed} already has access"):
            invites.invite(name, "admin", "aj")
    assert invites.role_of("77", provider) == "member"
    # Removed first, the address goes to whoever holds it now.
    assert _remove(invites, renamed, "aj")
    invites.invite(first, "admin", "aj")
    assert invites.role_of("77", provider) is None
    assert invites.admit("99", first, provider)[0] == "admin" and invites.admit("77", renamed, provider) is None


@pytest.mark.parametrize("provider", ["google", "github"])
def test_a_session_from_before_a_removal_never_works_again(hosted, provider):
    """QA #337 (R1-F3, R2-F2): not even after the same account is invited
    again, and not even in the same instant."""
    base, invites = hosted["base"], hosted["team"]["invites"]
    invites.clock = lambda: 1000.0
    login, code = {"google": ("priya@example.com", "77~priya@example.com"),
                   "github": ("sam-ledgerslab", "code-sam")}[provider]

    def sign_in():
        invites.invite(login, "member", "aj")
        _, cookies, _ = _google_callback(hosted, code) if provider == "google" else _call_raw_callback(base, code)
        return {"Cookie": next(c for c in cookies if c.startswith("ll_team=")).split(";")[0]}
    old = sign_in()
    assert _call(base, "/api/team/me", headers=old)[0] == 200
    _remove(invites, login, "aj")
    new = sign_in()
    assert _call(base, "/api/team/me", headers=new)[0] == 200
    assert _call(base, "/api/team/me", headers=old)[0] == 401


@pytest.mark.parametrize("provider, first, second, third", [
    ("google", "a@example.com", "b@example.com", "c@example.com"), ("github", "sam-a", "sam-b", "sam-c")])
def test_removing_one_person_never_removes_another(tmp_path, provider, first, second, third):
    """QA #337 (R2-F1): one person's name now is the name another was invited by."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite(first, "member", "aj")
    invites.invite(second, "member", "aj")
    assert invites.admit("1", first, provider) and invites.admit("2", second, provider)
    assert invites.admit("2", third, provider) and invites.admit("1", second, provider)
    people = {p["login"]: p["id"] for p in invites.people()}
    assert set(people) == {second, third}
    assert invites.remove(people[second], "aj")
    assert invites.role_of("1", provider) is None and invites.role_of("2", provider) == "member"
    assert invites.remove(people[third], "aj") and invites.role_of("2", provider) is None


def test_removing_takes_an_invitation_id(tmp_path):
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("sam", "member", "aj")
    for bad in (None, "", 1, ["x"]):
        with pytest.raises(TeamError):
            invites.remove(bad, "aj")
    assert invites.remove("sam", "aj") is False  # a name is not an id
    # A row someone still has open from before a new invitation changes nothing.
    old = invites.people()[0]["id"]
    invites.invite("sam", "member", "aj")
    assert invites.remove(old, "aj") is False and invites.people()[0]["status"] == "invited"


def test_a_new_invite_does_not_show_the_last_holders_sign_in(tmp_path):
    """QA #337 (R2-F4)."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("priya@example.com", "member", "aj")
    invites.admit("77", "priya@example.com", "google")
    assert invites.people()[0]["last_seen"]
    _remove(invites, "priya@example.com", "aj")
    invites.invite("priya@example.com", "member", "aj")
    assert [(p["status"], p["last_seen"]) for p in invites.people() if p["status"] != "removed"] == [("invited", None)]


def test_two_servers_cannot_both_claim_one_invitation(tmp_path):
    """QA #337 (R3-F1): two processes sharing the database, at the same moment."""
    path = str(tmp_path / "t.db")
    servers = [Invites(path) for _ in range(4)]
    for n in range(15):
        name = f"p{n}@example.com"
        servers[0].invite(name, "member", "aj")
        gate, got = threading.Barrier(4), [None] * 4

        def claim(i):
            gate.wait()
            got[i] = servers[i].admit(f"{n}-{i}", name, "google")
        threads = [threading.Thread(target=claim, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        winners = [i for i in range(4) if got[i]]
        assert len(winners) == 1
        assert [i for i in range(4) if servers[0].role_of(f"{n}-{i}", "google")] == winners


def test_a_claim_reads_the_invitation_under_the_write_lock(tmp_path):
    """QA #337 (R3-F1), without relying on timing: while another connection
    holds the write lock, a claim waits, then sees what that one wrote."""
    path = str(tmp_path / "t.db")
    invites = Invites(path)
    invites.invite("priya@example.com", "member", "aj")
    other = sqlite3.connect(path, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    got = []
    claim = threading.Thread(target=lambda: got.append(invites.admit("99", "priya@example.com", "google")))
    claim.start()
    claim.join(0.3)
    assert claim.is_alive()
    other.execute("UPDATE invites SET google_sub='77'")
    other.commit()
    claim.join(10)
    assert got == [None] and invites.role_of("77", "google") == "member"


@pytest.mark.parametrize("provider, first, second", [
    ("google", "a@example.com", "b@example.com"), ("github", "sam-a", "sam-b")])
def test_the_list_tells_two_people_with_one_name_apart(tmp_path, provider, first, second):
    """QA #337 (R3-F2): the last holder of a name still shows it while its new
    holder does too, until the last holder signs in again."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite(first, "member", "aj")
    invites.invite(second, "member", "aj")
    invites.admit("1", first, provider)
    invites.admit("2", second, provider)
    invites.admit("1", second, provider)  # 2 gave the name up, and 1 has it now
    assert {(p["login"], p["invited_as"]) for p in invites.people()} == {(second, first), (second, second)}


def test_a_gmail_spelling_of_someones_current_address_is_not_a_second_invite(tmp_path):
    """QA #337 (R3-F3)."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("sam@example.com", "member", "aj")
    invites.admit("5", "sam@example.com", "google")
    invites.admit("5", "samdev@gmail.com", "google")
    for name in ("sam.dev+x@googlemail.com", "samdev@gmail.com", "sam@example.com"):
        with pytest.raises(TeamError, match="samdev@gmail.com already has access"):
            invites.invite(name, "admin", "aj")
    assert len(invites.people()) == 1


def test_history_says_which_invitation_each_entry_is_about(tmp_path):
    """QA #337 (R4-F4): also when two people show the same name."""
    path = str(tmp_path / "t.db")
    invites = Invites(path)
    invites.invite("sam-a", "member", "aj")
    invites.invite("sam-b", "member", "aj")
    ids = {p["invited_as"]: p["id"] for p in invites.people()}
    invites.admit(1, "sam-a")
    invites.admit(2, "sam-b")
    invites.admit(1, "sam-b")
    assert invites.remove(ids["sam-a"], "aj") and invites.remove(ids["sam-b"], "aj")
    invites.invite("sam-c", "member", "aj")
    invites.admit(3, "sam-c")
    invites.invite("sam-d", "admin", "aj")
    invites.admit(3, "sam-d")
    ids.update((p["invited_as"], p["id"]) for p in invites.people())
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT action, login, invite_id FROM invite_history ORDER BY seq").fetchall()
    assert rows == [("invite", "sam-a", ids["sam-a"]), ("invite", "sam-b", ids["sam-b"]),
                    ("remove", "sam-b", ids["sam-a"]), ("remove", "sam-b", ids["sam-b"]),
                    ("invite", "sam-c", ids["sam-c"]), ("invite", "sam-d", ids["sam-d"]),
                    ("replaced", "sam-c", ids["sam-c"])]


def test_history_from_before_ids_is_kept_as_it_was(tmp_path):
    path = str(tmp_path / "t.db")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE invite_history (seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,"
                   " action TEXT NOT NULL, login TEXT NOT NULL, role TEXT, actor TEXT NOT NULL)")
        db.execute("INSERT INTO invite_history(ts,action,login,role,actor) VALUES (0,'invite','sam','member','aj')")
    for _ in range(2):
        Invites(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT login, invite_id FROM invite_history").fetchall() == [("sam", None)]


# --------------------------------------------- the review of #337 that passed it ---

def test_letters_that_only_look_ascii_and_empty_gmail_names_are_refused():
    """N5: the Kelvin sign lower-cases to a plain k; "+x" leaves Gmail no name."""
    for bad in ("\u212aim@gmail.com", "sam@\u212ate.com", "+x@gmail.com", ".@gmail.com", "..+y@googlemail.com"):
        with pytest.raises(TeamError):
            clean_name(bad)
    assert clean_name("+x@example.com") == "+x@example.com"  # only Gmail drops tags


def test_a_waiting_invitation_keeps_its_role_until_it_is_removed(tmp_path):
    """N4."""
    invites = Invites(str(tmp_path / "t.db"))
    invites.invite("sam.dev@gmail.com", "admin", "aj")
    with pytest.raises(TeamError, match="already invited as an administrator"):
        invites.invite("samdev@gmail.com", "member", "aj")
    assert [(p["role"], p["status"]) for p in invites.people()] == [("admin", "invited")]
    invites.invite("samdev@gmail.com", "admin", "aj")  # the same access again changes nothing for them
    assert _remove(invites, "samdev@gmail.com", "aj")
    invites.invite("samdev@gmail.com", "member", "aj")
    assert invites.admit("5", "samdev@gmail.com", "google")[0] == "member"


@pytest.mark.parametrize("problem", [urllib.error.URLError("no route"), TimeoutError(), ConnectionResetError(),
                                     http.client.RemoteDisconnected()])
def test_a_provider_that_cannot_be_reached_is_a_failed_sign_in(hosted, problem):
    """N6."""
    def down(*_):
        raise problem
    for provider in ("github", "google"):
        hosted["team"][provider].transport = down
        status, cookies, body = _call_raw_callback(hosted["base"], "code-sam", provider)
        assert status == 200 and f"team=failed&amp;via={provider}".encode() in body
        assert not [c for c in cookies if c.startswith("ll_team=")]


def test_a_crafted_session_cookie_is_refused_not_an_error(hosted):
    """N6."""
    member = _member_cookie(hosted)["Cookie"]
    assert TeamSessions().read("ll_team=abc.\xe9") is None
    assert _call(hosted["base"], "/api/team/me", headers={"Cookie": member + "\xe9"})[0] == 401


def test_one_active_invite_per_google_account_is_enforced(tmp_path):
    """N7: by the database itself."""
    invites = Invites(str(tmp_path / "t.db"))
    for name in ("a@example.com", "b@example.com"):
        invites.invite(name, "member", "aj")
    invites.admit("5", "a@example.com", "google")
    with invites._db() as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE invites SET google_sub='5' WHERE login_key='b@example.com'")


def test_sign_in_secrets_never_follow_a_redirect():
    """N3: the transport hosted mode hands to team sign-in answers with the redirect itself."""
    hits = []

    class Redirecting(BaseHTTPRequestHandler):
        def do_POST(self):
            hits.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Redirecting)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        status, _ = no_redirect_transport("POST", f"http://127.0.0.1:{httpd.server_address[1]}/token", {}, b"a=b", 5)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert status == 302 and hits == ["/token"]
    main = (Path(__file__).resolve().parents[1] / "runtime" / "__main__.py").read_text()
    assert "import no_redirect_transport as _transport" in main and "team_from_env(args.state, _transport)" in main


def test_someone_removed_between_two_checks_never_gets_the_administrators_page(hosted):
    """N10: the first check still sees the member, every later one doesn't."""
    member = _member_cookie(hosted)
    invites = hosted["team"]["invites"]
    access, calls = invites.access, []

    def removed_after_the_gate(*args):
        calls.append(args)
        return access(*args) if len(calls) <= 2 else None  # the gate looks twice: administrator? member?
    invites.access = removed_after_the_gate
    status, _, body = _call(hosted["base"], "/", headers=member)
    assert len(calls) > 2 and status == 200 and b"team.js" in body


class _Watched(threading.Condition):
    """Says when a stream has started to wait. It says so while holding the lock,
    which only the wait itself gives up, so a notification after it isn't missed."""

    def __init__(self):
        super().__init__()
        self.waiting = threading.Event()

    def wait(self, timeout=None):
        self.waiting.set()
        return super().wait(timeout)


@pytest.fixture
def streaming(hosted):
    """The same team, on a host with an event log: (address, events, an administrator's cookie)."""
    events = EventLog()
    events.changed = _Watched()
    hosting = {"session": SessionAuth(), "auth": None, "secure": False, "importer": None, "ingest_secret": SECRET,
               "team": hosted["team"]}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
        Tower(str(hosted["tmp"] / "dash.db"), {}, None), {HOST}, None, hosting, SimpleNamespace(events=events)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", events, _member_cookie(hosted, role="admin")
    httpd.shutdown()
    httpd.server_close()


def test_a_removed_administrators_open_event_stream_ends(hosted, streaming):
    """N10: nothing more is sent on a stream opened before the removal."""
    base, events, admin = streaming
    events.add("one", 1, "note", {"text": "before"})
    req = urllib.request.Request(base + "/api/jarvis/stream", headers={"Host": HOST, **admin})
    with urllib.request.urlopen(req, timeout=10) as stream:
        seen = b""
        while b"before" not in seen:
            chunk = stream.read1(65536)
            assert chunk, "the stream ended before its first event"
            seen += chunk
        assert events.changed.waiting.wait(10)
        assert _remove(hosted["team"]["invites"], "sam-ledgerslab", "aj")
        events.add("two", 2, "note", {"text": "after"})  # wakes the stream
        assert b"after" not in seen + stream.read()  # read to its end


@pytest.mark.parametrize("removed_after", ["nothing", "headers", "retry", "one"])
def test_a_removal_in_the_middle_of_a_batch_stops_the_stream_there(hosted, streaming, removed_after):
    """QA on #347 (R1-F1): access is checked again before every frame, the first one included."""
    base, events, admin = streaming
    for n in ("one", "two", "three"):
        events.add(n, 1, "note", {"text": n + "-sent"})
    access, calls = hosted["team"]["invites"].access, []
    # The request itself is the first check, then the headers, then each frame.
    allowed = {"nothing": 1, "headers": 2, "retry": 3, "one": 4}[removed_after]

    def removed_later(*args):
        calls.append(args)
        return access(*args) if len(calls) <= allowed else None
    hosted["team"]["invites"].access = removed_later
    status, _, body = _call(base, "/api/jarvis/stream", headers=admin)
    assert status == (401 if removed_after == "nothing" else 200)  # refused before a stream is opened (R3-F1)
    assert (b"retry:" in body) == (removed_after in ("retry", "one"))
    assert [n for n in ("one", "two", "three") if f"{n}-sent".encode() in body] == (["one"] if removed_after == "one" else [])


@pytest.mark.parametrize("remover", ["this server", "another process"])
@pytest.mark.parametrize("path, checked", [("/api/jarvis/stream", 2), ("/api/jarvis/stream", 4), ("/", 2)])
def test_a_removal_waits_for_what_was_just_allowed_and_nothing_follows_it(hosted, streaming, path, checked, remover):
    """QA on #347 (R2-F1, R2-F2): a removal that starts between the last check and the
    sending ends after the sending, so nothing is ever sent after a removal. That holds for
    another process sharing the database too (R3-F2)."""
    base, events, admin = streaming
    for n in ("one", "two"):
        events.add(n, 1, "note", {"text": n + "-sent"})
    invites = hosted["team"]["invites"]
    access, people, calls, early = invites.access, invites.people, [], []
    removing = invites if remover == "this server" else Invites(invites.path)
    answered = threading.Event()

    def remove_then_wake_the_stream():
        _remove(removing, "sam-ledgerslab", "aj")
        events.add("later", 2, "note", {"text": "after-sent"})
        while not answered.wait(0.05):  # whenever it starts to wait
            with events.changed:
                events.changed.notify_all()
    removal = threading.Thread(target=remove_then_wake_the_stream)

    def removal_starts_here(*args):
        calls.append(args)
        found = access(*args)
        if len(calls) == checked:  # allowed, but not sent yet
            removal.start()
            removal.join(0.3)
            early.append(people()[0]["status"] == "removed")
        return found
    invites.access = removal_starts_here
    try:
        status, _, body = _call(base, path, headers=admin)
    finally:
        answered.set()
    removal.join(10)
    assert b"after-sent" not in body
    assert status == 200 and early == [False] and invites.people()[0]["status"] == "removed"
    if path == "/":
        assert b"jarvis.js" in body and b"team.js" in _call(base, "/", headers=_member_cookie(hosted))[2]
    else:
        assert checked == 2 or b"one-sent" in body  # it had been allowed; what came later had to ask again
        assert _call(base, path, headers=admin)[0] == 401


def test_a_reader_that_stops_reading_cannot_hold_up_a_removal(hosted, streaming, monkeypatch):
    """QA on #347 (R2-F1): it is cut off instead."""
    monkeypatch.setattr("runtime.tower.HAND_OVER_SECONDS", 0.5)
    base, events, admin = streaming
    invites = hosted["team"]["invites"]
    events.add("big", 1, "note", {"text": "x" * 30_000_000})  # more than the sockets hold
    access, sending = invites.access, threading.Event()

    def noted(*args):
        found = access(*args)
        if invites._lock.locked():
            noted.frames += 1
            if noted.frames == 3:  # the headers, the first frame, the big one
                sending.set()
        return found
    noted.frames = 0
    invites.access = noted
    host, port = base.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=10) as reader:
        reader.sendall(f"GET /api/jarvis/stream HTTP/1.1\r\nHost: {HOST}\r\nCookie: {admin['Cookie']}\r\n\r\n".encode())
        assert sending.wait(10)
        removal = threading.Thread(target=_remove, args=(invites, "sam-ledgerslab", "aj"))
        removal.start()
        removal.join(8)
        assert not removal.is_alive() and invites.people()[0]["status"] == "removed"


def test_the_newest_sign_in_replaces_the_one_before_it_in_that_browser(hosted):
    """Both cookies together would leave it unclear who is asking, and whose memory they get."""
    base, invites = hosted["base"], hosted["team"]["invites"]
    invites.invite("sam-ledgerslab", "admin", "aj")
    _, cookies, _ = _call_raw_callback(base, "code-sam")
    assert any(c.startswith("ll_session=;") and "Max-Age=0" in c for c in cookies)     # Google or GitHub ends the password's
    team = {"Cookie": next(c for c in cookies if c.startswith("ll_team=") and "Max-Age=0" not in c).split(";")[0]}
    assert _call(base, "/api/team/me", headers=team)[0] == 200

    def password(token):
        conn = http.client.HTTPConnection("127.0.0.1", int(base.rpartition(":")[2]), timeout=10)
        conn.request("POST", "/login", json.dumps({"token": token}),
                     {"Host": HOST, **team, "Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin"})
        answer = conn.getresponse()
        conn.close()
        return answer.status, answer.headers.get_all("Set-Cookie") or []
    status, cookies = password(PASSWORD)
    assert status == 200 and any(c.startswith("ll_session=") and "Max-Age=43200" in c for c in cookies)
    assert any(c.startswith("ll_team=;") and "Max-Age=0" in c for c in cookies)
    assert _call(base, "/api/team/me", headers=team)[0] == 401                         # and the session itself is over
    # A wrong password changes nothing.
    _, cookies, _ = _call_raw_callback(base, "code-sam")
    team = {"Cookie": next(c for c in cookies if c.startswith("ll_team=") and "Max-Age=0" not in c).split(";")[0]}
    assert password("wrong password!") == (401, []) and _call(base, "/api/team/me", headers=team)[0] == 200


def _preview_tags(base, path="/", host=HOST):
    """What a link preview reads, signed out: follow the redirect, then the page's tags."""
    status, headers, body = _call(base, path, headers={"Host": host, "User-Agent": "WhatsApp/2.24"})
    if status == 303:
        status, _, body = _call(base, headers["Location"], headers={"Host": host, "User-Agent": "WhatsApp/2.24"})
    assert status == 200
    return dict(re.findall(r'<meta property="(og:[a-z:_]+)" content="([^"]*)">', body.decode()))


def test_a_shared_link_shows_the_logo_without_signing_in(hosted):
    tags = _preview_tags(hosted["base"])
    page = _call(hosted["base"], "/login", headers={"Host": HOST})[2].decode()
    assert f"<title>{tags['og:title']}</title>" in page and "og:description" not in tags   # the page's own words, nothing added
    assert tags["og:image"] == f"http://{HOST}/link-preview.png"
    status, headers, picture = _call(hosted["base"], "/link-preview.png", headers={"Host": HOST})
    assert status == 200 and headers["Content-Type"] == "image/png"
    assert picture[:8] == b"\x89PNG\r\n\x1a\n" and len(picture) < 300_000   # WhatsApp skips large pictures
    size = tuple(int.from_bytes(picture[at:at + 4], "big") for at in (16, 20))
    assert size == (1200, 630) == (int(tags["og:image:width"]), int(tags["og:image:height"]))


def test_the_preview_keeps_todays_words_and_opens_nothing_else(hosted):
    page = _call(hosted["base"], "/login", headers={"Host": HOST})[2].decode()
    assert "<title>Sign in · Quadrahelm · Ledger’s Lab</title>" in page and "description" not in page.partition("</head>")[0]
    for path in ("/admin", "/logos/quadrahelm/link-preview.svg", "/logos/quadrahelm/link-preview.png", "/logos/quadrahelm/make.py"):
        status, headers, _ = _call(hosted["base"], path, headers={"Host": HOST})
        assert (status, headers["Location"]) == (303, "/login"), path


@pytest.mark.parametrize("secure, host, origin", [
    (False, HOST, f"http://{HOST}"), (False, HOST + ":8443", f"http://{HOST}:8443"), (False, "localhost", "http://localhost"),
    (True, HOST, f"https://{HOST}"), (True, HOST + ":8443", f"https://{HOST}"), (True, "localhost", "https://localhost"),
    *((False, f"{HOST}:{port}", f"http://{HOST}") for port in ("\u00b2", "0", "65536", "99999999", "x")),
])
def test_the_preview_and_the_sign_ins_name_the_address_asked_for(hosted, secure, host, origin):
    hosted["hosting"]["secure"] = secure
    tags = _preview_tags(hosted["base"], host=host)
    assert (tags["og:url"], tags["og:image"]) == (origin + "/", origin + "/link-preview.png")
    for provider in ("github", "google"):
        sent = urllib.parse.urlsplit(_call(hosted["base"], f"/auth/{provider}", headers={"Host": host})[1]["Location"])
        assert urllib.parse.parse_qs(sent.query)["redirect_uri"] == [f"{origin}/auth/{provider}/callback"]


def test_the_preview_picture_was_drawn_from_the_logo_as_it_is_now():
    """link-preview.png is drawn by hand from the SVG (see make.py): redraw it, then change this."""
    source = Path(__file__).resolve().parents[1] / "runtime/tower_assets/logos/quadrahelm/link-preview.svg"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == "95750bdd7c1617c3a2cd0ea962b009b519e0840e26cf8103e596d32a1c21e2fc"


def test_the_preview_never_names_a_host_that_is_not_ours(hosted):
    assert _call(hosted["base"], "/login", headers={"Host": "evil.example"})[0] == 403
    page = _call(hosted["base"], "/login", headers={"Host": HOST + ':1"><script>'})[2]
    assert b"{{origin}}" not in page and b'"><script>' not in page
