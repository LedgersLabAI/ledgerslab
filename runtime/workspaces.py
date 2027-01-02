"""Workspaces: what keeps one customer apart from another (#447).

A person who signs up gets a workspace of their own. Everything kept for a
customer is filed under its id, and the id is never reused. Membership is a
table of its own, so that one person can belong to several later.

Which repositories a workspace may use is GitHub's answer, never the
browser's:

- The person authorises Ledger's Lab's GitHub App, and GitHub lists the
  installations and repositories they can reach. Only repositories they
  administer count: GitHub lists an installation to anyone who can merely read
  one of its repositories.
- The tenant registry must still authorise the repository, so removing it from
  the App, or disconnecting the App, ends access at once.
- Each installation is read again, as the App, at most ``RECHECK_SECONDS``
  after the last time. So uninstalling it on GitHub, or taking a repository out
  of it, ends access within a minute without a webhook.
- The answer holds for ``PROOF_SECONDS``. After that GitHub is asked again.
- A repository belongs to one workspace at a time. Another workspace gets it
  only once nobody in the first has proven it for ``CLAIM_SECONDS``.

Agents are off for a workspace (``may_run``) until the operator switches them
on, because their work costs the operator money.
"""
from __future__ import annotations

import contextlib
import itertools
import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass

from .tenancy import HUMAN, REVOKED, SUSPENDED, TenantError

PROOF_SECONDS = 12 * 3600
CLAIM_SECONDS = 30 * 86400
REFRESH_SECONDS = 5      # between two questions to GitHub for one person
RECHECK_SECONDS = 60     # between two looks at one installation
PAGE, MAX_PAGES, MAX_INSTALLATIONS = 100, 50, 100

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY, created REAL NOT NULL, agents INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS members (
  provider TEXT NOT NULL, account_id TEXT NOT NULL, workspace TEXT NOT NULL REFERENCES workspaces(id),
  joined REAL NOT NULL, PRIMARY KEY (provider, account_id, workspace)
);
CREATE TABLE IF NOT EXISTS proofs (
  provider TEXT NOT NULL, account_id TEXT NOT NULL, installation_id INTEGER NOT NULL,
  repository TEXT NOT NULL, private INTEGER NOT NULL, checked_at REAL NOT NULL,
  PRIMARY KEY (provider, account_id, installation_id, repository)
);
CREATE TABLE IF NOT EXISTS claims (
  repository TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id), proven_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS github_accounts (
  provider TEXT NOT NULL, account_id TEXT NOT NULL, github_id INTEGER NOT NULL, login TEXT NOT NULL,
  PRIMARY KEY (provider, account_id)
);
CREATE TABLE IF NOT EXISTS workspace_history (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, workspace TEXT NOT NULL,
  action TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS workspace_history_no_update BEFORE UPDATE ON workspace_history
BEGIN SELECT RAISE(ABORT, 'workspace history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS workspace_history_no_delete BEFORE DELETE ON workspace_history
BEGIN SELECT RAISE(ABORT, 'workspace history is append-only'); END;
"""


TOO_MANY = ("GitHub lists more repositories for you than Quadrahelm can read, so nothing was changed."
            " Ask an administrator for help.")


class WorkspaceError(ValueError):
    """A request was refused. Messages are for the customer and never contain tokens."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Reach:
    """What a signed-in customer may use right now."""
    workspace: str
    repositories: frozenset   # of (installation id, "owner/name" in lower case)


class Workspaces:
    def __init__(self, path: str, clock=time.time):
        self.path, self.clock = path, clock
        self._lock = threading.Lock()
        self._asked: dict[tuple, float] = {}
        self._read: dict[int, float] = {}   # installation -> when it was last read as the App
        # Reads are numbered as they start, so that an older one is never saved
        # over a newer one: of an installation (by its id), and of what a person
        # administers (by provider and account id).
        self._reads, self._applying = itertools.count(1), threading.RLock()
        self._applied: dict = {}
        self._lapsed: dict[tuple, float] = {}   # (workspace, repository) -> when the App asked and found nobody
        self.app = lambda: None             # the GitHub App, set by the Tower
        # Called as f(workspace, what) after "removed" (a person lost access) and "agents" (switched on or off).
        self.changed: list = []
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def _write(self):
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _note(self, db, workspace, action, actor, **detail):
        db.execute("INSERT INTO workspace_history(ts,workspace,action,actor,detail) VALUES (?,?,?,?,?)",
                   (self.clock(), workspace, action, str(actor)[:80], json.dumps(detail, sort_keys=True)))

    def tell(self, workspace, what):
        for hook in list(self.changed):
            hook(workspace, what)

    # -- people --------------------------------------------------------------
    def of(self, person) -> str:
        """The person's workspace id, made the first time they come in."""
        who = (person["via"], str(person["id"]))
        find = "SELECT workspace FROM members WHERE provider=? AND account_id=? ORDER BY joined, workspace"
        with self._db() as db:
            row = db.execute(find, who).fetchone()
        if row:
            return row["workspace"]
        with self._write() as db:
            row = db.execute(find, who).fetchone()
            if row:
                return row["workspace"]
            workspace, now = "ws_" + secrets.token_hex(16), self.clock()
            db.execute("INSERT INTO workspaces(id,created) VALUES (?,?)", (workspace, now))
            db.execute("INSERT INTO members VALUES (?,?,?,?)", (*who, workspace, now))
            self._note(db, workspace, "created", "sign-in")
        return workspace

    def removed(self, provider: str, account_id) -> None:
        for workspace in self.forget(provider, account_id):
            self.tell(workspace, "removed")

    def forget(self, provider: str, account_id) -> list[str]:
        """Someone's access ended: what GitHub said about them is forgotten, and
        their agents are off, also if they are invited again later."""
        who = (provider, str(account_id))
        with self._write() as db:
            found = [r["workspace"] for r in db.execute(
                "SELECT workspace FROM members WHERE provider=? AND account_id=?", who)]
            # What only they proved is free, unless a colleague's proof still gives access.
            for workspace in found:
                db.execute("DELETE FROM claims WHERE workspace=?"
                           " AND repository IN (SELECT repository FROM proofs WHERE provider=? AND account_id=?)"
                           " AND repository NOT IN (SELECT repository FROM proofs JOIN members USING (provider, account_id)"
                           " WHERE members.workspace=? AND checked_at>? AND NOT (provider=? AND account_id=?))",
                           (workspace, *who, workspace, self.clock() - PROOF_SECONDS, *who))
            db.execute("DELETE FROM proofs WHERE provider=? AND account_id=?", who)
            db.execute("DELETE FROM github_accounts WHERE provider=? AND account_id=?", who)
            for workspace in found:
                self._release(db, workspace)
                db.execute("UPDATE workspaces SET agents=0 WHERE id=?", (workspace,))
                self._note(db, workspace, "access_ended", "administrator")
        return found

    @staticmethod
    def _release(db, workspace: str) -> None:
        """What nobody here administers any more is free for whoever does. A
        colleague's older proof counts too: not having looked today doesn't
        lose a claim, CLAIM_SECONDS does."""
        db.execute("DELETE FROM claims WHERE workspace=? AND repository NOT IN (SELECT repository FROM proofs"
                   " JOIN members USING (provider, account_id) WHERE members.workspace=?)", (workspace, workspace))

    # -- agents --------------------------------------------------------------
    def may_run(self, workspace: str) -> bool:
        """Whether paid agent work may be started for this workspace."""
        with self._db() as db:
            row = db.execute("SELECT agents FROM workspaces WHERE id=?", (workspace,)).fetchone()
        return bool(row and row["agents"])

    def running(self) -> set:
        """(provider, account id) of everyone whose workspace may run agents."""
        with self._db() as db:
            return {tuple(r) for r in db.execute("SELECT m.provider, m.account_id FROM members m"
                                                 " JOIN workspaces w ON w.id=m.workspace WHERE w.agents")}

    def set_agents(self, workspace: str, on: bool, actor: str, tell: bool = True) -> None:
        if not isinstance(on, bool):
            raise WorkspaceError("agents are either on or off")
        with self._write() as db:
            if not db.execute("UPDATE workspaces SET agents=? WHERE id=?", (on, workspace)).rowcount:
                raise WorkspaceError("no such workspace", 404)
            self._note(db, workspace, "agents", actor, on=on)
        if tell:
            self.tell(workspace, "agents")

    # -- repositories --------------------------------------------------------
    def _proven(self, person, registry) -> list:
        """(installation, repository, private, checked_at, workspace holding it)
        for every proof that still stands."""
        with self._db() as db:
            rows = db.execute(
                "SELECT p.*, c.workspace FROM proofs p LEFT JOIN claims c USING (repository)"
                " WHERE provider=? AND account_id=? AND checked_at>? ORDER BY repository",
                (person["via"], str(person["id"]), self.clock() - PROOF_SECONDS)).fetchall()
        for iid in {r["installation_id"] for r in rows}:
            self._recheck(registry, iid)
        out = []
        for r in rows:
            try:
                registry.authorise(r["installation_id"], r["repository"])
            except (TenantError, ValueError):
                continue   # taken out of the App, or the App was disconnected
            out.append((r["installation_id"], r["repository"], bool(r["private"]), r["checked_at"], r["workspace"]))
        return out

    def _recheck(self, registry, iid: int) -> None:
        app, now = self.app(), self.clock()
        if app is None or 0 <= now - self._read.get(iid, -RECHECK_SECONDS) < RECHECK_SECONDS:
            return
        self._read[iid] = now
        # If GitHub can't be read, the earlier answer stands: GitHub itself
        # gives no token for an installation that has gone.
        with contextlib.suppress(WorkspaceError):
            self._register(registry, app, iid)

    def _register(self, registry, app, iid: int) -> bool:
        """Bring the registry up to date with one installation, read as the App."""
        if _disconnected(registry, iid):
            return False
        turn = next(self._reads)
        return self._apply(registry, iid, turn, _read_installation(app, iid))

    @contextlib.contextmanager
    def _together(self, registry):
        with self._applying:
            before = dict(self._applied)

            def keep(db):
                db.execute("COMMIT")
                before.update(self._applied)
            try:
                with registry.together() as db:
                    yield lambda: keep(db)
            except BaseException:
                self._applied = before
                raise

    def _apply(self, registry, iid: int, turn: int, read) -> bool:
        """Save what was read, unless a read that started later is saved
        already. Says whether the installation may be used."""
        with self._applying:
            if turn < self._applied.get(iid, 0):
                known = registry.tenant(iid)
                return bool(known and known.active)
            usable = _apply_installation(registry, iid, read)
            self._applied[iid] = turn
            return usable

    def reach(self, person, registry) -> Reach:
        workspace = self.of(person)
        proven = self._proven(person, registry) if registry is not None else []
        return Reach(workspace, frozenset((i, repo) for i, repo, _, _, holder in proven if holder == workspace))

    def view(self, person, registry) -> dict:
        """What the customer's own page shows."""
        workspace = self.of(person)
        proven = self._proven(person, registry) if registry is not None else []
        return {"workspace": workspace, "agents": self.may_run(workspace),
                "checked_at": min((p[3] for p in proven), default=None),
                "repositories": [{"repository": repo, "private": private, "yours": holder == workspace}
                                 for _, repo, private, _, holder in proven]}

    def refresh(self, person, ask, registry, app, standing) -> None:
        """Ask GitHub, as this person, what they administer. ``ask(path)`` gives
        GitHub's answer or raises WorkspaceError; on any failure the earlier
        answer stays as it was. ``with standing() as ok`` says whether the
        person still has the access they asked with, and holds off a removal
        until the block ends: what GitHub said is saved only under that."""
        who, now = (person["via"], str(person["id"])), self.clock()
        with self._lock:
            self._asked = {k: t for k, t in self._asked.items() if now - t < REFRESH_SECONDS}
            if who in self._asked:
                raise WorkspaceError("GitHub was asked a moment ago. Try again in a few seconds.", 429)
            self._asked[who] = now
            asked = next(self._reads)
        workspace, found = self.of(person), {}
        me = ask("/user")
        if not isinstance(me, dict) or type(me.get("id")) is not int or not isinstance(me.get("login"), str) or not me["login"]:
            raise WorkspaceError("GitHub's answer couldn't be read. Please try again.", 502)
        installations = _pages(ask, "/user/installations", "installations")
        if len(installations) > MAX_INSTALLATIONS:
            raise WorkspaceError(TOO_MANY)
        # Fetch outside the invitation lock. Registry and proof updates happen
        # only after the original invitation is checked, still under that lock,
        # so a 409 after removal leaves the tenant registry as it was.
        fetched = []
        for inst in installations:
            iid = int(inst["id"])
            theirs = [r for r in _pages(ask, f"/user/installations/{iid}/repositories", "repositories")
                      if (r.get("permissions") or {}).get("admin") is True]
            if not theirs or _disconnected(registry, iid):
                continue
            turn = next(self._reads)
            fetched.append((iid, turn, _read_installation(app, iid), theirs))
        # No newer read is saved between looking at the registry and saving
        # here, and if anything fails the registry is as it was, too.
        with standing() as ok, self._together(registry) as keep, self._write() as db:
            if not ok:   # removed meanwhile, whether or not they are invited again
                raise WorkspaceError("Your access changed while GitHub was being asked. Please sign in again.", 409)
            if asked < self._applied.get(who, 0):
                return   # they asked again meanwhile, and that newer answer is saved
            for iid, turn, read, theirs in fetched:
                if not self._apply(registry, iid, turn, read):
                    continue
                # A newer read may have taken a repository out meanwhile.
                shared = set(registry.tenant(iid).repositories)
                found.update({(iid, name): bool(r.get("private", True)) for r in theirs
                              if (name := str(r["full_name"]).lower()) in shared
                              # Nor does an answer from before the App found nobody here administers it count.
                              and now >= self._lapsed.get((workspace, name), now)})
            db.execute("DELETE FROM proofs WHERE provider=? AND account_id=?", who)
            db.executemany("INSERT INTO proofs VALUES (?,?,?,?,?,?)",
                           [(*who, iid, repo, private, now) for (iid, repo), private in found.items()])
            # Who they are on GitHub, so that the App can ask later whether that still holds.
            db.execute("INSERT OR REPLACE INTO github_accounts VALUES (?,?,?,?)", (*who, me["id"], me["login"]))
            self._release(db, workspace)
            for repo in {repo for _, repo in found}:
                db.execute("INSERT INTO claims VALUES (?,?,?) ON CONFLICT(repository) DO UPDATE SET"
                           " workspace=excluded.workspace, proven_at=excluded.proven_at"
                           " WHERE workspace=excluded.workspace OR proven_at<?",
                           (repo, workspace, now, now - CLAIM_SECONDS))
            self._note(db, workspace, "github_checked", person["via"], repositories=len(found))
            # The registry first. If that fails, nothing is kept. If this database
            # fails after it, the registry has what the App read, which gives nobody
            # access without a proof.
            keep()
            self._applied[who] = asked

    def github_accounts(self, workspace: str) -> list[tuple[int, str]]:
        """(id, login) on GitHub of everyone in this workspace who connected it."""
        with self._db() as db:
            return [(r["github_id"], r["login"]) for r in db.execute(
                "SELECT github_id, login FROM github_accounts JOIN members USING (provider, account_id)"
                " WHERE workspace=? ORDER BY joined", (workspace,))]

    def lapsed(self, workspace: str, repository: str, since: float) -> bool:
        """GitHub, asked as the App, says nobody here administers this repository any
        more: the earlier answer ends now, not when ``PROOF_SECONDS`` have passed. False, and nothing
        ends, when somebody here proved it again after ``since``, when the App began to ask."""
        with self._write() as db:
            if db.execute("SELECT 1 FROM proofs JOIN members USING (provider, account_id)"
                          " WHERE repository=? AND members.workspace=? AND checked_at>=?",
                          (repository.lower(), workspace, since)).fetchone():
                return False
            self._lapsed[workspace, repository.lower()] = since
            db.execute("DELETE FROM proofs WHERE repository=? AND EXISTS (SELECT 1 FROM members m WHERE m.workspace=?"
                       " AND m.provider=proofs.provider AND m.account_id=proofs.account_id)", (repository.lower(), workspace))
            self._release(db, workspace)
            self._note(db, workspace, "administration_ended", "github", repository=repository.lower())
        return True


def _pages(ask, path: str, key: str) -> list[dict]:
    out = []
    for page in range(1, MAX_PAGES + 1):
        answer = ask(f"{path}?per_page={PAGE}&page={page}")
        batch = answer.get(key) if isinstance(answer, dict) else None
        if not isinstance(batch, list):
            raise WorkspaceError("GitHub's answer couldn't be read. Please try again.", 502)
        out.extend(batch)
        if len(batch) < PAGE:
            return out
    raise WorkspaceError(TOO_MANY)   # never a part of the list as if it were all of it


def _disconnected(registry, iid: int) -> bool:
    """Whether the operator disconnected this installation. It stays that
    way, so GitHub isn't asked about it."""
    known = registry.tenant(iid)
    return bool(known and known.revoked_by == HUMAN)


def _read_installation(app, iid: int):
    """Read one installation as the App, without touching the registry.

    Returns ``("ok", inst, names)``, ``("suspended",)``, ``("gone",)`` or
    raises WorkspaceError. Registry writes stay with ``_apply_installation``.
    """
    try:
        inst = app.installation(iid)
        if inst.get("suspended_at"):
            return ("suspended",)
        names = [r["full_name"] for r in app.installation_repositories(inst)]
        return ("ok", inst, names)
    except Exception as exc:
        if getattr(exc, "status", None) == 404:
            return ("gone",)
        raise WorkspaceError("GitHub couldn't be read just now. Please try again.", 502) from exc


def _apply_installation(registry, iid: int, read) -> bool:
    """Apply a previously fetched installation read. An installation the
    operator disconnected meanwhile stays disconnected."""
    if _disconnected(registry, iid):
        return False
    try:
        if read[0] != "ok":
            if registry.tenant(iid):
                registry.set_status(iid, SUSPENDED if read[0] == "suspended" else REVOKED, actor="customer")
            return False
        _, inst, names = read
        account = inst.get("account") or {}
        return registry.connect(iid, account.get("login"), account.get("type"), names, actor="customer").active
    except Exception as exc:   # no detail of it is for the customer
        raise WorkspaceError("GitHub couldn't be read just now. Please try again.", 502) from exc
