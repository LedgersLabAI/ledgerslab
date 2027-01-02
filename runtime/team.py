"""Invite-only team sign-in with GitHub or Google for Quadrahelm (#166, #336).

AJ, 19 Dec 2026: people at Ledger's Lab sign in with their GitHub account,
by invitation only, with no billing for now.

- An administrator invites people by GitHub login or by the email address of
  their Google account (``Invites``). Only an invited person can finish
  signing in. Removing an invite ends that person's sessions at their next
  request, because every request checks the invite.
- Sign-in uses the existing Ledger's Lab GitHub App's user authorisation
  (OAuth web flow with ``state`` and PKCE, ``GitHubSignIn``). GitHub only says
  who the person is. Their repositories are shared separately, one by one,
  when they install the App on them.
- Google sign-in (``GoogleSignIn``, OpenID Connect) also only says who the
  person is: their account id and verified email address. Its tokens are
  dropped as soon as that is read.
- A member's session (``TeamSessions``) carries their account id and login
  (or email address), signed with a secret held only by this process. The
  user's GitHub token stays in this process's memory: it is never sent to the
  browser, logged, or written to a database or ledger.
- Members can reach only the routes in ``MEMBER_PATHS``. Every other route
  stays administrator-only, so a new route cannot open to members by
  accident (deny by default).

- With ``LEDGERSLAB_SIGNUP=open`` (#447) anyone with a Google or GitHub account
  may sign up, as a member with a workspace of their own (``workspaces.py``).
  Someone an administrator removed can't sign up again.

The feature is off unless ``LEDGERSLAB_TEAM_SIGNIN=on`` and at least one
provider's client ID and secret are set: ``LEDGERSLAB_GITHUB_CLIENT_ID`` and
``LEDGERSLAB_GITHUB_CLIENT_SECRET``, or ``LEDGERSLAB_GOOGLE_CLIENT_ID`` and
``LEDGERSLAB_GOOGLE_CLIENT_SECRET`` (``team_from_env``).
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse

TEAM_COOKIE = "ll_team"
STATE_COOKIE = "ll_oauth"
SESSION_TTL = 12 * 3600
STATE_TTL = 10 * 60
ROLES = ("member", "admin")
LOGIN_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
API = "https://api.github.com"
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
LATEST_EXPIRY = 10**11  # seconds: a later expiry is not a real one
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")
# Where each provider's stable account id is kept in the invites table.
ID_COLUMN = {"github": "github_id", "google": "google_sub"}

# The only routes a member may reach. Everything else needs an administrator.
MEMBER_PATHS = frozenset({"/", "/team.js", "/team.css", "/api/team/me", "/api/workspace", "/api/workspace/refresh",
                          "/auth/github/link", "/logout",
                          # QA on their own repositories: each answers from CustomerQA (qa_customers.py), never the operator's.
                          "/team-qa.js", "/team-qa.css", "/qa-deploy.js", "/qa-deploy.css", "/api/jarvis/github/repositories",
                          "/api/jarvis/qa/deployments", "/api/jarvis/qa/deployments/results",
                          "/api/jarvis/qa/deployments/repository", "/api/jarvis/qa/deployments/live"})
SIGNUPS_A_DAY = 200  # with open sign-up: a flood of new accounts stops here


class TeamError(ValueError):
    """A team request was refused. Messages never contain tokens."""


class UnprovenEmail(TeamError):
    """Google can't vouch that the account still owns its email address."""

    def __init__(self, email: str):
        super().__init__("Google does not vouch for who owns that email address now")
        self.email = email


def clean_login(value) -> str:
    login = str(value or "").strip().lstrip("@")
    if not LOGIN_RE.fullmatch(login):
        raise TeamError("not a GitHub username")
    return login


def clean_email(value) -> str:
    text = str(value or "").strip()
    email = text.lower()  # a few other letters turn into ASCII ones here, so the text itself is checked
    if not text.isascii() or len(email) > 254 or not EMAIL_RE.fullmatch(email) or invite_key(email).startswith("@"):
        raise TeamError("not an email address")
    return email


def clean_name(value) -> str:
    """A GitHub username, or the email address of a Google account."""
    text = str(value or "").strip()
    return clean_email(text) if "@" in text.lstrip("@") else clean_login(text)


def invite_key(name: str) -> str:
    """What an invite is matched on. Gmail ignores dots, +tags and whether the
    domain is written gmail.com or googlemail.com, so those are one account."""
    key = name.lower()
    local, at, domain = key.partition("@")
    if at and domain in ("gmail.com", "googlemail.com"):
        return local.partition("+")[0].replace(".", "") + "@gmail.com"
    return key


def _cookie(header: str | None, name: str) -> str | None:
    for part in (header or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


# ------------------------------------------------------------------ invites ---

SCHEMA = """
CREATE TABLE IF NOT EXISTS invites (
  login_key TEXT PRIMARY KEY, login TEXT NOT NULL, github_id INTEGER, role TEXT NOT NULL,
  active INTEGER NOT NULL, invited_by TEXT NOT NULL, invited_at REAL NOT NULL,
  last_seen REAL, removed_at REAL, google_sub TEXT, invite_id TEXT, invited_as TEXT
);
CREATE TABLE IF NOT EXISTS invite_history (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, action TEXT NOT NULL,
  login TEXT NOT NULL, role TEXT, actor TEXT NOT NULL, invite_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS invites_one_active_per_person ON invites(github_id)
  WHERE active=1 AND github_id IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS invite_history_no_update BEFORE UPDATE ON invite_history
BEGIN SELECT RAISE(ABORT, 'invite history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS invite_history_no_delete BEFORE DELETE ON invite_history
BEGIN SELECT RAISE(ABORT, 'invite history is append-only'); END;
"""


class Invites:
    """Who may sign in. Matched by the provider's account id once known (a
    login or address can be given up and then reused by someone else), else by
    login or email address. A GitHub login never contains "@", so an invite
    for one provider can't admit an account of the other."""

    def __init__(self, path: str, clock=time.time):
        self.path, self.clock = path, clock
        self._lock = threading.Lock()
        with self._db() as db:
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(invites)")}
            for column in ("google_sub", "invite_id", "invited_as"):  # missing before #336
                if column not in columns:
                    db.execute(f"ALTER TABLE invites ADD COLUMN {column} TEXT")
            db.execute("UPDATE invites SET invite_id=lower(hex(randomblob(16))) WHERE invite_id IS NULL")
            db.execute("UPDATE invites SET invited_as=CASE WHEN lower(login)=login_key THEN login ELSE login_key END"
                       " WHERE invited_as IS NULL")
            if "invite_id" not in {row[1] for row in db.execute("PRAGMA table_info(invite_history)")}:
                # Older entries keep no id: which invitation they were about isn't known.
                db.execute("ALTER TABLE invite_history ADD COLUMN invite_id TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS invites_one_row_per_id ON invites(invite_id)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS invites_one_active_per_google_account"
                       " ON invites(google_sub) WHERE active=1 AND google_sub IS NOT NULL")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @contextlib.contextmanager
    def _write(self):
        """One write at a time, also across processes sharing the database:
        the write lock is taken before anything is read."""
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def held(self):
        """While this is held, nobody is invited, admitted or removed, also not
        by another process sharing the database. What is sent under it, after
        checking ``access``, was sent before any later removal. Keep it short:
        a removal waits for it."""
        return self._write()

    def invite(self, login, role: str, actor: str) -> dict:
        """Every invitation gets its own random id, also when the same name is
        invited again. Removing people and checking sessions both go by it.
        An invitation still waiting for its person keeps the role it was given:
        changing that takes an explicit removal first."""
        login = clean_name(login)
        if role not in ROLES:
            raise TeamError("role must be member or admin")
        now, key, invite_id = self.clock(), invite_key(login), secrets.token_hex(16)
        with self._write() as db:
            # Once someone has signed in, the invite is theirs, whoever holds
            # the name now: changing it takes an explicit removal first.
            for row in db.execute("SELECT login, login_key FROM invites WHERE active=1"
                                  " AND (github_id IS NOT NULL OR google_sub IS NOT NULL)"):
                if key in (row["login_key"], invite_key(row["login"])):
                    raise TeamError(f"{row['login']} already has access: remove them first, then invite again")
            waiting = db.execute("SELECT login, role FROM invites WHERE active=1 AND login_key=?", (key,)).fetchone()
            if waiting and waiting["role"] != role:
                as_role = {"admin": "an administrator", "member": "a member"}[waiting["role"]]
                raise TeamError(f"{waiting['login']} is already invited as {as_role}:"
                                " remove that invitation first, then invite again")
            # A removed person's row keeps their account id, whoever is invited by that name next.
            db.execute("UPDATE invites SET login_key=login_key || '#' || invite_id WHERE login_key=? AND active=0"
                       " AND (github_id IS NOT NULL OR google_sub IS NOT NULL)", (key,))
            db.execute(
                "INSERT INTO invites(login_key,login,github_id,role,active,invited_by,invited_at,invite_id,invited_as)"
                " VALUES (?,?,NULL,?,1,?,?,?,?) ON CONFLICT(login_key) DO UPDATE SET login=excluded.login,"
                " role=excluded.role, active=1, invited_by=excluded.invited_by,"
                " invited_at=excluded.invited_at, removed_at=NULL, github_id=NULL, google_sub=NULL,"
                " last_seen=NULL, invite_id=excluded.invite_id, invited_as=excluded.invited_as",
                (key, login, role, actor[:80], now, invite_id, login))
            db.execute("INSERT INTO invite_history(ts,action,login,role,actor,invite_id) VALUES (?,?,?,?,?,?)",
                       (now, "invite", login, role, actor[:80], invite_id))
        return {"login": login, "role": role}

    def remove(self, invite_id, actor: str, also=None) -> bool:
        """End exactly one invitation, by its id. A name won't do: after a
        rename, one person's name can be the one another was invited by.

        ``also(provider, account id)`` ends what else the person had, before
        the removal is saved: if it fails, they aren't removed either, so
        removing them again finishes both."""
        if not isinstance(invite_id, str) or not invite_id:
            raise TeamError("say which invitation to remove, by its id")
        now = self.clock()
        with self._write() as db:
            row = db.execute("SELECT login, github_id, google_sub FROM invites WHERE active=1 AND invite_id=?",
                             (invite_id,)).fetchone()
            if row is None:
                return False
            for provider, column in ID_COLUMN.items():
                if also and row[column] is not None:
                    also(provider, row[column])
            db.execute("UPDATE invites SET active=0, removed_at=? WHERE invite_id=?", (now, invite_id))
            db.execute("INSERT INTO invite_history(ts,action,login,role,actor,invite_id) VALUES (?,?,?,NULL,?,?)",
                       (now, "remove", row["login"], actor[:80], invite_id))
        return True

    def _sign_up(self, db, account_id, login: str, column: str) -> None:
        """Let a person nobody invited in as a member, unless an administrator
        removed them, or withdrew an invitation for this name."""
        key, now = invite_key(login), self.clock()
        if db.execute(f"SELECT 1 FROM invites WHERE active=0 AND ({column}=? OR (login_key=? AND github_id IS NULL"
                      " AND google_sub IS NULL))", (account_id, key)).fetchone():
            return
        if db.execute("SELECT count(*) FROM invite_history WHERE action='sign-up' AND ts>?",
                      (now - 86400,)).fetchone()[0] >= SIGNUPS_A_DAY:
            return
        # A name can pass from one account to another. The earlier person's row
        # keeps their account id, so what was decided about them still holds.
        db.execute("UPDATE invites SET login_key=login_key || '#' || invite_id WHERE login_key=?", (key,))
        invite_id = secrets.token_hex(16)
        db.execute(f"INSERT INTO invites(login_key,login,{column},role,active,invited_by,invited_at,invite_id,invited_as)"
                   " VALUES (?,?,?,'member',1,'sign-up',?,?,?)", (key, login, account_id, now, invite_id, login))
        db.execute("INSERT INTO invite_history(ts,action,login,role,actor,invite_id) VALUES (?,'sign-up',?,'member',?,?)",
                   (now, login, login[:80], invite_id))

    def admit(self, account_id, login: str, provider: str = "github", signup: bool = False) -> tuple[str, str] | None:
        """(role, invitation id) of an invited person signing in, or None.
        With ``signup``, someone nobody invited becomes a member.

        The invite for the login (or address) they sign in with comes first (so
        a new invite for a renamed account, with a new role, takes effect); an
        unclaimed one is tied to their account id, so a later rename cannot
        pass it to whoever takes the old login. One person keeps one active
        invite: any older one for the same account id is retired."""
        column = ID_COLUMN[provider]
        key, now = invite_key(str(login)), self.clock()
        with self._write() as db:
            row = db.execute("SELECT * FROM invites WHERE active=1 AND login_key=?"
                             f" AND ({column} IS NULL OR {column}=?)", (key, account_id)).fetchone()
            if row is None:
                mine = f"SELECT * FROM invites WHERE active=1 AND {column}=?"
                row = db.execute(mine, (account_id,)).fetchone()
                if row is None and signup:
                    self._sign_up(db, account_id, str(login), column)
                    row = db.execute(mine, (account_id,)).fetchone()
                if row is None:
                    return None
            older = db.execute(f"SELECT login, invite_id FROM invites WHERE active=1 AND {column}=? AND login_key<>?",
                               (account_id, row["login_key"])).fetchall()
            for old in older:
                db.execute("INSERT INTO invite_history(ts,action,login,role,actor,invite_id) VALUES (?,?,?,NULL,?,?)",
                           (now, "replaced", old["login"], "sign-in", old["invite_id"]))
            db.execute(f"UPDATE invites SET active=0, removed_at=? WHERE active=1 AND {column}=? AND login_key<>?",
                       (now, account_id, row["login_key"]))
            # The list shows the account's current name beside the one it was invited as.
            db.execute(f"UPDATE invites SET {column}=?, login=?, last_seen=? WHERE invite_id=?",
                       (account_id, str(login), now, row["invite_id"]))
            return row["role"], row["invite_id"]

    def access(self, account_id, provider: str = "github") -> tuple[str, str] | None:
        """(role, invitation id) of a signed-in person, checked on
        every request. A session belongs to one invitation, so removing
        someone ends their sessions for good, even if they are invited again."""
        with self._db() as db:
            row = db.execute("SELECT role, invite_id FROM invites WHERE active=1"
                             f" AND {ID_COLUMN[provider]}=?", (account_id,)).fetchone()
        return (row["role"], row["invite_id"]) if row else None

    def role_of(self, account_id, provider: str = "github") -> str | None:
        access = self.access(account_id, provider)
        return access[0] if access else None

    def customers(self) -> dict:
        """{invitation id: (provider, account id)} of the members who have signed in and still may."""
        with self._db() as db:
            rows = db.execute("SELECT invite_id, github_id, google_sub FROM invites WHERE active=1 AND role='member'").fetchall()
        return {r["invite_id"]: (p, str(r[c])) for r in rows for p, c in ID_COLUMN.items() if r[c] is not None}

    def people(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT invite_id, invited_as, login, role, active, invited_by, invited_at, last_seen, removed_at,"
                              " (github_id IS NOT NULL OR google_sub IS NOT NULL) AS signed_in_once FROM invites ORDER BY active DESC,"
                              " login_key").fetchall()
        return [{"id": r["invite_id"], "login": r["login"], "invited_as": r["invited_as"], "role": r["role"],
                 "via": "google" if "@" in r["login"] else "github", "status": (
            "removed" if not r["active"] else "active" if r["signed_in_once"] else "invited"),
            "invited_by": r["invited_by"], "invited_at": r["invited_at"], "last_seen": r["last_seen"],
            "removed_at": r["removed_at"]} for r in rows]


# ----------------------------------------------------------------- sessions ---

class TeamSessions:
    """Signed cookies naming a signed-in person. The GitHub token is kept here,
    in memory, under a random session id; the cookie never carries it."""

    def __init__(self, clock=time.time, secret: bytes | None = None):
        self.clock = clock
        self._secret = secret or secrets.token_bytes(32)
        self._tokens: dict[str, tuple[str | None, float, str | None]] = {}  # sid -> (token, expiry, its GitHub login)
        self._links: dict[str, str] = {}  # sid -> the state of a "Connect GitHub" it started
        self._lock = threading.Lock()

    def _mac(self, payload: str) -> str:
        return hmac.new(self._secret, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self, account_id, login: str, token: str | None = None, provider: str = "github",
              invitation: str | None = None) -> str:
        sid = secrets.token_urlsafe(18)
        expiry = int(self.clock()) + SESSION_TTL
        body = base64.urlsafe_b64encode(json.dumps(
            {"sid": sid, "id": account_id, "login": login, "via": provider, "inv": invitation,
             "exp": expiry},
            separators=(",", ":")).encode()).decode().rstrip("=")
        with self._lock:
            # Every session is listed here, so signing out (``end``) revokes it.
            self._tokens = {k: v for k, v in self._tokens.items() if v[1] > self.clock()}
            self._links = {k: v for k, v in self._links.items() if k in self._tokens}
            self._tokens[sid] = (token, expiry, login if token else None)
        return f"{body}.{self._mac(body)}"

    def read(self, cookie_header: str | None) -> dict | None:
        value = _cookie(cookie_header, TEAM_COOKIE)
        if not value or value.count(".") != 1:
            return None
        body, mac = value.split(".")
        if not hmac.compare_digest(mac.encode(), self._mac(body).encode()):  # bytes: a crafted cookie must fail, not raise
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        except (ValueError, TypeError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("exp"), int) or data["exp"] <= self.clock():
            return None
        with self._lock:
            live = self._tokens.get(str(data.get("sid")))
        if live is None or live[1] <= self.clock():
            return None  # signed out, or issued before a restart
        return {"sid": data.get("sid"), "id": data.get("id"), "login": data.get("login"),
                "via": data.get("via"), "invitation": data.get("inv")}

    def token(self, sid: str) -> str | None:
        with self._lock:
            entry = self._tokens.get(sid)
        return entry[0] if entry and entry[1] > self.clock() else None

    def github(self, sid: str) -> str | None:
        """The GitHub login this session may ask GitHub as, or None."""
        with self._lock:
            entry = self._tokens.get(sid)
        return entry[2] if entry and entry[0] and entry[1] > self.clock() else None

    def expect_link(self, sid: str, state: str) -> None:
        """This session went to GitHub to connect it. Coming back, the session
        cookie is missing (SameSite=Strict), so the one-time state names it."""
        with self._lock:
            if sid in self._tokens:
                self._links[sid] = state

    def linking(self, state: str) -> str | None:
        with self._lock:
            return next((sid for sid, s in self._links.items() if s == state), None) if state else None

    def link(self, sid: str, token: str | None, login: str | None, state: str | None = None) -> bool:
        """Keep (or, with None, drop) the GitHub token of a session. With
        ``state``, only if that is still the newest "Connect GitHub" it started."""
        with self._lock:
            if state is not None and self._links.get(sid) != state:
                return False
            self._links.pop(sid, None)
            entry = self._tokens.get(sid)
            if entry is None or entry[1] <= self.clock():
                return False
            self._tokens[sid] = (token, entry[1], login)
            return True

    def end(self, sid: str | None) -> None:
        with self._lock:
            self._tokens.pop(sid or "", None)
            self._links.pop(sid or "", None)


# ------------------------------------------------------------ OAuth sign-in ---

LINK = "link~"   # starts the state of a "Connect GitHub"; never part of a random state


class _SignIn:
    """The OAuth web flow both providers share, with a ``state`` bound to this
    browser and a PKCE verifier.

    Nothing is stored before the person comes back: the state, the verifier
    and the expiry travel in a signed HttpOnly cookie on this browser only,
    so anonymous visitors cannot fill a server-side table and lock others
    out. A state is accepted once (``_used``, pruned as entries expire). Each
    provider signs with its own secret, so one's state can't finish the
    other's sign-in."""

    name = ""

    def __init__(self, client_id: str, client_secret: str, transport, clock=time.time,
                 secret: bytes | None = None):
        if not client_id or not client_secret:
            raise TeamError(f"{self.name} sign-in is not configured")
        self.client_id, self._client_secret = client_id, client_secret
        self.transport, self.clock = transport, clock
        self._secret = secret or secrets.token_bytes(32)
        self._used: dict[str, float] = {}
        self._lock = threading.Lock()

    def _sign(self, body: str, purpose: bytes = b"oauth-state:") -> str:
        return hmac.new(self._secret, purpose + body.encode(), hashlib.sha256).hexdigest()

    def _begin(self, prefix: str = "") -> tuple[str, dict, str]:
        """(state, the query every provider needs, the browser-binding cookie)."""
        state, verifier = prefix + secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        body = f"{state}.{verifier}.{int(self.clock()) + STATE_TTL}"
        return state, {"client_id": self.client_id, "state": state, "code_challenge": challenge,
                       "code_challenge_method": "S256"}, f"{body}.{self._sign(body)}"

    def _call(self, method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
        try:
            return self.transport(method, url, headers, body, 20)
        except (OSError, http.client.HTTPException):
            raise TeamError(f"{self.name} could not be reached") from None

    def _exchange(self, url: str, code: str, state: str, binding: str | None, redirect_uri: str,
                  **extra) -> dict:
        """Check the state (this browser only, in time, once), then exchange
        the code with the PKCE verifier for the provider's token response."""
        now = self.clock()
        parts = (binding or "").split(".")
        refused = TeamError("sign-in expired or was not started here; please start again")
        if len(parts) != 4 or not parts[2].isdigit():
            raise refused
        body = ".".join(parts[:3])
        if (not hmac.compare_digest(parts[3].encode(), self._sign(body).encode()) or int(parts[2]) <= now
                or not state or not hmac.compare_digest(parts[0].encode(), state.encode())):
            raise refused
        with self._lock:
            self._used = {k: v for k, v in self._used.items() if v > now}
            if state in self._used:
                raise refused
            self._used[state] = int(parts[2])
        if not code or len(code) > 512:
            raise TeamError(f"{self.name} did not return a sign-in code")
        form = urllib.parse.urlencode({
            "client_id": self.client_id, "client_secret": self._client_secret, "code": code,
            "redirect_uri": redirect_uri, "code_verifier": parts[1], **extra}).encode()
        status, raw = self._call("POST", url, {
            "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "ledgerslab-quadrahelm"}, form)
        try:
            answer = json.loads(raw) if status == 200 else None
        except ValueError:
            answer = None
        return answer if isinstance(answer, dict) else {}


class GitHubSignIn(_SignIn):
    """The GitHub App's user authorisation."""

    name = "GitHub"

    def start(self, redirect_uri: str, link: bool = False) -> tuple[str, str]:
        """(GitHub's authorise URL, value for the browser-binding cookie).
        With ``link``, the state itself says it is for "Connect GitHub"."""
        _, query, binding = self._begin(LINK if link else "")
        query.update(redirect_uri=redirect_uri, allow_signup="false")
        return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(query)}", binding

    def finish(self, code: str, state: str, binding: str | None, redirect_uri: str) -> tuple[dict, str]:
        """(GitHub user, token)."""
        token = self._exchange(TOKEN_URL, code, state, binding, redirect_uri).get("access_token")
        if not isinstance(token, str) or not token:
            raise TeamError("GitHub did not accept the sign-in")
        status, raw = self._call("GET", f"{API}/user", {
            "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "ledgerslab-quadrahelm"}, None)
        try:
            user = json.loads(raw) if status == 200 else None
            github_id, login = int(user["id"]), clean_login(user["login"])
        except (ValueError, TypeError, KeyError, TeamError):
            raise TeamError("GitHub did not say who signed in") from None
        return {"id": github_id, "login": login}, token


    def ask(self, token: str, path: str):
        """GitHub's answer to a read made as the person, or (status, None)."""
        status, raw = self._call("GET", API + path, {
            "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "ledgerslab-quadrahelm"}, None)
        try:
            return status, json.loads(raw) if status == 200 else None
        except ValueError:
            return 502, None


class GoogleSignIn(_SignIn):
    """Sign in with Google (OpenID Connect): who the person is, nothing else.

    The ID token comes straight from Google's token endpoint over TLS, in
    answer to our client secret, so its claims are checked but not its
    signature (OpenID Connect Core, 3.1.3.7, item 6). The transport must
    therefore never follow a redirect to another address.

    Google vouches for who owns an address now only for its own: Gmail, and
    Google Workspace (the ``hd`` claim). It checked any other address when the
    account was made, so a former owner could still carry it: those are refused."""

    name = "Google"

    def start(self, redirect_uri: str) -> tuple[str, str]:
        """(Google's authorise URL, value for the browser-binding cookie)."""
        state, query, binding = self._begin()
        query.update(redirect_uri=redirect_uri, response_type="code", scope="openid email",
                     nonce=self._sign(state, b"oidc-nonce:"), prompt="select_account")
        return f"{GOOGLE_AUTHORIZE_URL}?{urllib.parse.urlencode(query)}", binding

    def finish(self, code: str, state: str, binding: str | None, redirect_uri: str) -> tuple[dict, None]:
        """(Google account, None): Google's tokens are not kept."""
        answer = self._exchange(GOOGLE_TOKEN_URL, code, state, binding, redirect_uri,
                                grant_type="authorization_code")
        unknown = TeamError("Google did not say who signed in")
        try:
            payload = answer["id_token"].split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            valid = (claims["iss"] in GOOGLE_ISSUERS and claims["aud"] == self.client_id
                     and claims.get("azp", self.client_id) == self.client_id
                     and type(claims["exp"]) in (int, float)
                     and self.clock() < claims["exp"] < LATEST_EXPIRY
                     and hmac.compare_digest(claims["nonce"].encode(),
                                             self._sign(state, b"oidc-nonce:").encode()))
            account, email = claims["sub"], clean_email(claims["email"])
            verified = claims.get("email_verified") is True
            workspace = claims.get("hd")
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise unknown from None
        if not valid or not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,255}", account):
            raise unknown
        if not verified:
            raise TeamError("Google has not verified that email address")
        if not email.endswith(("@gmail.com", "@googlemail.com")) and not (isinstance(workspace, str) and workspace):
            raise UnprovenEmail(email)
        return {"id": account, "login": email}, None


def team_from_env(state_path: str, transport, env=os.environ) -> dict | None:
    """The team sign-in parts for hosted mode, or None while it is off."""
    if env.get("LEDGERSLAB_TEAM_SIGNIN", "").strip().lower() != "on":
        return None
    flows = {}
    for provider, flow in (("github", GitHubSignIn), ("google", GoogleSignIn)):
        names = [f"LEDGERSLAB_{provider.upper()}_CLIENT_{part}" for part in ("ID", "SECRET")]
        client_id, client_secret = (env.get(name, "").strip() for name in names)
        if bool(client_id) != bool(client_secret):
            raise TeamError(f"{flow.name} sign-in needs both {names[0]} and {names[1]}")
        flows[provider] = flow(client_id, client_secret, transport) if client_id else None
    if not any(flows.values()):
        raise TeamError("team sign-in needs a GitHub or Google client ID and client secret")
    base = state_path if state_path != ":memory:" else "ledgerslab"
    signup = env.get("LEDGERSLAB_SIGNUP", "").strip().lower()
    if signup not in ("", "off", "open"):
        raise TeamError("LEDGERSLAB_SIGNUP must be open or off")
    from .workspaces import Workspaces
    return {"invites": Invites(f"{base}-team.db"), "sessions": TeamSessions(), "signup": signup == "open",
            "workspaces": Workspaces(f"{base}-workspaces.db"), **flows}
