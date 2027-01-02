"""Deploy QA on any connected repository, from Quadrahelm (docs/qa-deploy.md).

The operator connects GitHub, chooses repositories, sets limits and presses Deploy.
Each repository's deployment is one signed, encrypted record on the locked missions
issue: the same channel, key and trust as missions (``mission_records``). The newest
record for a repository is the truth. Nothing is kept on the host, so a restart never
shows QA as off while it still works, and never the other way round.

``.github/workflows/qa-deployments.yml`` starts when a record is posted (or the wake
comment is edited), and hourly. It runs ``qa_deploy_run``.

This module reads customers' repositories with read-only tokens and writes only to the
missions issue. It reviews nothing, calls no model and spends nothing.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import threading
import time
from urllib.parse import quote

from .github_app import AppAuthError
from .mission_records import (BRANCH, MAX_PAGES, REPO, RecordError, _canonical, missions_repository, seal,
                              unseal)
from .qa_repos import LEDGERSLAB_REPOS, QA_REQUIRED

MARKER = re.compile(r"<!-- ledgerslab-qa-deploy (\{.*?\}) -->", re.S)
CHANGED = "qa.deployment_changed"                 # in the host's event log
WAKE = "<!-- ledgerslab-qa-deploy-wake "
STATES, MODES = ("on", "paused", "removed"), ("review", "fix")
SIGNATURE = re.compile(r"[0-9a-f]{64}")
CHECK, APP = re.compile(r"[^\x00-\x1f\x7f]{0,100}"), re.compile(r"[a-z0-9][a-z0-9-]{0,98}")
MAX_REPOS, MAX_PR_USD, MAX_WEEK_USD = 20, 10.0, 1000.0
PR_USD, WEEK_USD = 3.0, 20.0
TESTS = "python -m pytest -q"
CACHE_S, READER_S, WATCH_S = 20.0, 600.0, 300.0
READ_BACK_S = (1.0, 3.0)          # GitHub can take a moment to list a new comment
LEVEL = {"none": 0, "read": 1, "write": 2}
SETTINGS = {"LEDGERSLAB_MISSIONS_ISSUE": "the locked issue that carries your orders to the agents",
            "LEDGERSLAB_CONTROL_KEY": "the key that signs them",
            "LEDGERSLAB_CONTROL_PUBLISH_TOKEN": "the token that posts them",
            "LEDGERSLAB_CONTROL_TRUSTED_IDS": "the GitHub account they are posted by"}


class DeployError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- the record ---

def sign(payload: dict, key: bytes) -> str:
    if len(key) < 32:
        raise RecordError("deployment records need the administrator control key")
    return hmac.new(key, b"ll-qa-deploy-v1\n" + _canonical(payload), hashlib.sha256).hexdigest()


def _command(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 300 or (value and not value.isprintable()):
        raise RecordError("a command must be one line of at most 300 characters")
    return value.strip()


def whole_cents(value) -> int | None:
    """An amount in USD as cents, or None when it isn't a whole number of them. Adding
    amounts up leaves a trace far below a cent, which is not a different amount."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_REPOS * MAX_WEEK_USD:
        return None                          # NaN, infinity and amounts too large to multiply too
    cents = round(value * 100)
    return cents if abs(value * 100 - cents) < 1e-6 else None


def _usd(value, most: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= most:
        raise RecordError(f"a limit must be more than $0 and at most ${most:g}")
    cents = whole_cents(value)
    if not cents:
        raise RecordError("a limit must be in whole cents")
    return cents / 100


WORKSPACE = re.compile(r"ws_[0-9a-f]{32}")       # the customer a deployment belongs to; none means the operator's own


LOGIN = re.compile(r"[A-Za-z0-9_-]{1,100}")


def _people(value) -> list[list]:
    """(GitHub id, login) of who deployed it for a customer, so that each run can ask whether
    they still administer the repository."""
    if isinstance(value, (list, tuple)) and len(value) > 20:
        raise RecordError("QA can ask about at most 20 connected GitHub accounts; disconnect one first")
    if (not isinstance(value, (list, tuple)) or not value or not all(
            isinstance(x, (list, tuple)) and len(x) == 2 and type(x[0]) is int and x[0] > 0
            and isinstance(x[1], str) and LOGIN.fullmatch(x[1]) for x in value)):
        raise RecordError("connect GitHub again, so that it can say who administers the repository")
    return [list(x) for x in value]


def validate(p: dict) -> dict:
    """Every field checked; nothing added, nothing guessed."""
    try:
        repo, base = str(p["repository"]).lower(), str(p["base"])
        if not REPO.fullmatch(repo) or ".." in repo or not BRANCH.fullmatch(base) or ".." in base:
            raise RecordError("the repository or branch is not valid")
        if p["state"] not in STATES or p["mode"] not in MODES:
            raise RecordError("unknown deployment state or mode")
        check, app, only = p["check"], p["check_app"], p["only"]
        if not isinstance(check, str) or not CHECK.fullmatch(check) or not isinstance(app, str) or not APP.fullmatch(app):
            raise RecordError("the name of the tests is not valid")
        if only is not None and (type(only) is not int or not 0 < only < 10**7):
            raise RecordError("the pull request number is not valid")
        out = {"repository": repo, "installation": int(p["installation"]), "state": p["state"], "mode": p["mode"],
               "base": base, "check": check, "check_app": app, "only": only,
               "per_pr_usd": _usd(p["per_pr_usd"], MAX_PR_USD), "weekly_usd": _usd(p["weekly_usd"], MAX_WEEK_USD),
               "test_command": _command(p["test_command"]), "setup_command": _command(p["setup_command"]),
               "actor": str(p["actor"])[:80], "issued_at": float(p["issued_at"])}
        if out["installation"] <= 0 or not math.isfinite(out["issued_at"]):
            raise RecordError("deployment record out of range")
        if out["per_pr_usd"] > out["weekly_usd"]:
            raise RecordError("the limit for one pull request can't be above the weekly limit")
        if out["mode"] == "fix" and not out["test_command"]:
            raise RecordError("fixing needs the command that runs the tests")
        if p.get("workspace"):                   # left out otherwise, so the operator's records are signed as before
            if not isinstance(p["workspace"], str) or not WORKSPACE.fullmatch(p["workspace"]):
                raise RecordError("the workspace is not valid")
            if out["mode"] != "review" or out["test_command"] or out["setup_command"]:
                raise RecordError("a customer's QA only reviews")      # no command of theirs ever reaches a runner
            out["workspace"] = p["workspace"]
            out["people"] = _people(p.get("people"))
        return out
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, RecordError):
            raise
        raise RecordError("malformed deployment record") from None


def comment(payload: dict, key: bytes) -> str:
    clean = validate(payload)
    record = {"enc": seal(_canonical(clean), key), "sig": sign(clean, key)}
    # Only this is visible: the issue may be public, and the repository private.
    return f"QA deployment updated\n\n<!-- ledgerslab-qa-deploy {json.dumps(record, sort_keys=True)} -->"


def _rank(payload: dict) -> tuple:
    return payload["issued_at"], STATES.index(payload["state"])


def read(comments, key: bytes, trusted: set[int]) -> dict[str, dict]:
    """The newest verified record of each repository, by its signed time: posting an old
    record again never brings it back. Of two with the same time, the one that stops more
    stands. Untrusted authors and bad signatures are ignored."""
    out: dict[str, dict] = {}
    for c in comments:
        if (c.get("user") or {}).get("id") not in trusted:
            continue
        for m in MARKER.finditer(c.get("body") or ""):
            try:
                rec = json.loads(m.group(1))
                payload = validate(json.loads(unseal(str(rec["enc"]), key)))
            except (ValueError, KeyError, TypeError):
                continue
            sig = rec.get("sig")
            if not isinstance(sig, str) or not SIGNATURE.fullmatch(sig) or not hmac.compare_digest(sig, sign(payload, key)):
                continue
            old = out.get(payload["repository"])
            if old is None or _rank(payload) > _rank(old):
                out[payload["repository"]] = payload
    return out


def comments_on(reader, repository: str, issue: int) -> list[dict]:
    """Every comment on the locked missions issue. Fails closed."""
    if (reader.get(f"/repos/{repository}/issues/{issue}") or {}).get("locked") is not True:
        raise RecordError("the missions issue must be locked to collaborators")
    out = []
    for page in range(1, MAX_PAGES + 1):
        batch = reader.get(f"/repos/{repository}/issues/{issue}/comments?per_page=100&page={page}")
        if not isinstance(batch, list):          # an unread page could hold the pause
            raise RecordError("the missions issue could not be read whole")
        out += batch
        if len(batch) < 100:
            return out
    raise RecordError("the missions issue has too many comments; start a new locked one")


class Channel:
    """The locked issue, as the host uses it: reads the records, posts a new one, and
    edits one wake comment so that frequent wakes never fill the issue."""

    def __init__(self, transport, repository: str, issue: int, key: bytes, token: str, trusted: set[int], reader=None):
        from .github_app import InstallationClient
        self.transport, self.repository, self.issue = transport, repository, int(issue)
        self._key, self._token, self.trusted = key, token, trusted
        self.reader = reader or InstallationClient(token, {}, transport)
        self._wake_id = None

    def __repr__(self):
        return "Channel(<redacted>)"

    def records(self) -> dict[str, dict]:
        found = comments_on(self.reader, self.repository, self.issue)
        self._wake_id = next((c.get("id") for c in found if (c.get("user") or {}).get("id") in self.trusted
                              and (c.get("body") or "").startswith("QA wake") and WAKE in c["body"]), None)
        return read(found, self._key, self.trusted)

    def _send(self, body: str, edit: int | None = None) -> None:
        from .control import post_record
        post_record(self.transport, self.repository, self.issue, self._token, body, "ledgerslab-qa-deploy", edit)

    def publish(self, payload: dict) -> None:
        self._send(comment(payload, self._key))

    def wake(self, now: float) -> None:
        body = f"QA wake\n\n{WAKE}{now:.0f} -->"
        self._send(body, self._wake_id)


def said(exc: Exception) -> str:
    """Why a record wasn't sent: our own words for a refusal, otherwise only the kind of failure."""
    from .control import PublishRefused
    return str(exc) if isinstance(exc, PublishRefused) else f"GitHub didn't answer ({type(exc).__name__})"


def missing_settings(env=os.environ) -> list[str]:
    ok = {"LEDGERSLAB_MISSIONS_ISSUE": (env.get("LEDGERSLAB_MISSIONS_ISSUE") or "").isdigit(),
          "LEDGERSLAB_CONTROL_KEY": len(env.get("LEDGERSLAB_CONTROL_KEY") or "") >= 32,
          "LEDGERSLAB_CONTROL_PUBLISH_TOKEN": bool(env.get("LEDGERSLAB_CONTROL_PUBLISH_TOKEN")),
          "LEDGERSLAB_CONTROL_TRUSTED_IDS": bool(re.search(r"\d", env.get("LEDGERSLAB_CONTROL_TRUSTED_IDS") or ""))}
    return [name for name, there in ok.items() if not there]


def channel_from_env(env, transport) -> Channel | None:
    repo = missions_repository(env)
    if missing_settings(env) or not REPO.fullmatch(repo):
        return None
    ids = {int(x) for x in re.findall(r"\d+", env["LEDGERSLAB_CONTROL_TRUSTED_IDS"])}
    return Channel(transport, repo, int(env["LEDGERSLAB_MISSIONS_ISSUE"]), env["LEDGERSLAB_CONTROL_KEY"].encode(),
                   env["LEDGERSLAB_CONTROL_PUBLISH_TOKEN"], ids)


# ------------------------------------------------------------- shared checks ---

def lacks(granted: dict, mode: str, check: str) -> list[str]:
    """The GitHub permissions QA would need on this installation and doesn't have."""
    need = {**QA_REQUIRED, **({"contents": "write"} if mode == "fix" else {})}
    if not check:
        need.pop("checks")
    return [k for k, v in need.items() if LEVEL.get((granted or {}).get(k, "none"), 0) < LEVEL[v]]


PERMISSION = {"contents": "code", "pull_requests": "pull requests", "issues": "issues", "checks": "checks"}


def reviewable(pr: dict, repo: str) -> bool:
    """A pull request QA takes: not a draft, and its branch is in the repository itself,
    so someone with write access pushed it."""
    head = pr.get("head") or {}
    return not pr.get("draft") and ((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower()


class _Repo:
    """What ``qa.ci_state`` needs, over a read-only client."""

    def __init__(self, reader, repo: str):
        self.base, self.get = reader.repo_path(repo), reader.get


def administers(gh, repository: str, github_id: int, login: str) -> bool:
    """Whether this GitHub account administers the repository now, asked as the App. Raises when
    GitHub can't be read or its answer isn't clear, which is never a no. The id decides: a login
    that was given up can be somebody else's."""
    unclear = DeployError("GitHub's answer couldn't be read.", 502)

    def level(name):
        try:
            found = gh.get(f"/repos/{repository}/collaborators/{quote(name, safe='')}/permission")
        except AppAuthError as exc:
            if exc.status != 404:
                raise
            seen = gh.get(f"/repos/{repository}")                   # raises when it is the repository that can't be read
            if not isinstance(seen, dict) or str(seen.get("full_name")).lower() != repository:
                raise unclear from None
            return None, None
        user = found.get("user") if isinstance(found, dict) else None
        who = user.get("id") if isinstance(user, dict) else None
        if type(who) is not int or found.get("permission") not in ("admin", "maintain", "write", "triage", "read", "none"):
            raise unclear
        return who, found["permission"]
    who, may = level(login)
    if who != github_id:                             # renamed since, or gone
        try:
            account = gh.get(f"/user/{int(github_id)}")
        except AppAuthError as exc:
            if exc.status == 404:
                return False
            raise
        if not isinstance(account, dict) or account.get("id") != github_id or not isinstance(account.get("login"), str):
            raise unclear
        who, may = level(account["login"])
        if who not in (github_id, None):
            raise unclear
    return may == "admin"


def anybody(ask, people) -> bool:
    """Whether ``ask(id, login)`` is true for anybody. An unclear answer about one of them only
    counts, and is raised, when it is true for nobody else."""
    unclear = None
    for who in people:
        try:
            if ask(*who):
                return True
        except Exception as exc:  # noqa: BLE001
            unclear = exc
    if unclear is not None:
        raise unclear
    return False


# ------------------------------------------------------------------ the host ---

class QADeployments:
    def __init__(self, missions, channel: Channel | None, missing=(), handover_key: bytes | None = None, events=None,
                 clock=time.time):
        self.missions, self.channel, self.missing = missions, channel, list(missing)
        self.key, self.events, self.clock = handover_key, events, clock
        self._records: tuple[float, dict] | None = None
        self._readers: dict[tuple, tuple[float, object, dict]] = {}
        self._lock, self._seen = threading.RLock(), set()
        self._change = threading.RLock()     # one change at a time: read, give it its time, send
        self._board, self._asked = None, {}
        self._halt, self.sleep = threading.Event(), time.sleep
        self.barred: set[tuple[str, float]] = set()      # (repository, its order's time) that QA is never woken for
        self.before_look: list = []          # called before each look for work, e.g. to stop what may no longer run

    # -- reading ---------------------------------------------------------------
    def _need(self) -> Channel:
        if self.channel is None:
            raise DeployError("This host can't send QA its orders yet. Settings missing: "
                              + (", ".join(self.missing) or "the control repository") + ".", 503)
        return self.channel

    def records(self, fresh: bool = False) -> dict[str, dict]:
        channel = self._need()
        with self._lock:
            if not fresh and self._records and self.clock() - self._records[0] < CACHE_S:
                return self._records[1]
            try:
                found = channel.records()
            except Exception as exc:  # noqa: BLE001  never shown as "nothing deployed"
                raise DeployError(f"QA's deployments couldn't be read from GitHub ({type(exc).__name__}).", 502) from None
            self._records = (self.clock(), found)
            return found

    def _reader(self, iid: int, repo: str):
        """A read-only client for one repository. The registry is asked every time. A token keeps
        the permissions it was made with, so it is used again only while those are still granted."""
        if self.missions._broker is None:
            raise DeployError("The Quadrahelm GitHub app isn't set up on this host yet.", 503)
        self.missions.registry.authorise(iid, repo)
        granted = dict(self._granted(iid))
        with self._lock:
            hit = self._readers.get((iid, repo))
            if hit and self.clock() - hit[0] < READER_S and hit[2] == granted:
                return hit[1]
        reader = self.missions._broker.reader(iid, repo)
        with self._lock:
            self._readers[(iid, repo)] = (self.clock(), reader, granted)
        return reader

    def administers(self, rec: dict, github_id: int, login: str) -> bool:
        return administers(_Repo(self._reader(rec["installation"], rec["repository"]), rec["repository"]),
                           rec["repository"], github_id, login)

    def _granted(self, iid: int) -> dict:
        return self.missions._broker._installation(iid).get("permissions") or {}

    def problem(self, rec: dict) -> dict | None:
        """Why QA can't work on a deployed repository, with the one thing that fixes it."""
        from .tenancy import TenantError
        try:
            self.missions.registry.authorise(rec["installation"], rec["repository"])
            lack = lacks(self._granted(rec["installation"]), rec["mode"], rec["check"])
        except TenantError:
            return {"code": "disconnected", "text": "GitHub is no longer connected for this repository."}
        except Exception:  # noqa: BLE001
            return {"code": "github", "text": "GitHub can't be read just now, so this may be out of date."}
        if lack:
            return {"code": "permission", "text": "QA needs more access on GitHub: "
                    + ", ".join(PERMISSION[k] for k in lack) + "."}
        return None

    def once_in(self, seconds: float, who: str) -> bool:
        with self._lock:
            now = self.clock()
            self._asked = {k: t for k, t in self._asked.items() if 0 <= now - t < seconds}
            if who in self._asked:
                return False
            self._asked[who] = now
            return True

    def status(self, records: dict | None = None) -> dict:
        """Every deployment that isn't removed (or those of ``records``), and whether this host can deploy at all."""
        out = {"ready": self.channel is not None, "missing": [{"name": n, "what": SETTINGS[n]} for n in self.missing],
               "defaults": {"per_pr_usd": PR_USD, "weekly_usd": WEEK_USD, "test_command": TESTS},
               "most": {"per_pr_usd": MAX_PR_USD, "weekly_usd": MAX_WEEK_USD, "repositories": MAX_REPOS},
               "deployments": [], "now": self.clock()}
        if self.channel is None:
            return out
        for repo, rec in sorted((self.records() if records is None else records).items()):
            if rec["state"] != "removed":
                out["deployments"].append({**rec, "problem": self.problem(rec) if rec["state"] == "on" else None})
        return out

    @staticmethod
    def _empty(reader, base: str, exc: AppAuthError) -> bool:
        """Whether a refused read means a repository without a commit. GitHub says so with 409. For a
        branch that isn't there it can answer 404 or 422, as it does for much else, so the commits are asked."""
        if exc.status not in (404, 422):
            return exc.status == 409
        try:
            reader.get(f"{base}/commits?per_page=1")
        except AppAuthError as why:
            return why.status == 409
        return False

    def inspect(self, installation, repository: str) -> dict:
        """What the set-up needs to know about one repository. GitHub reads only."""
        iid, repo = int(installation), str(repository or "").lower()
        if repo in LEDGERSLAB_REPOS:
            return {"repository": repo, "own": True}
        if self.missions._broker is not None:
            self.missions._broker.forget()            # asked again after "Allow it on GitHub": never the answer from before
        reader = self._reader(iid, repo)
        base = reader.repo_path(repo)
        about = reader.get(base) or {}
        branch = about.get("default_branch") or "main"
        pulls = reader.get(f"{base}/pulls?state=open&sort=updated&direction=desc&per_page=100")
        if not isinstance(pulls, list):
            raise DeployError("GitHub didn't list this repository's pull requests. Try again.", 502)
        mine = [p for p in pulls if reviewable(p, repo)]
        bases = [(p.get("base") or {}).get("ref") for p in mine]
        # Where the work goes: the branch most open pull requests are for, else GitHub's default.
        target = max(sorted(set(bases)), key=bases.count) if bases else branch
        heads = [(p.get("head") or {}).get("sha") for p in mine[:5]] or [branch]
        checks: dict[tuple, int] = {}
        granted = self._granted(iid)
        if "checks" in granted:
            for head in heads:
                try:
                    runs = (reader.get(f"{base}/commits/{head}/check-runs?per_page=100") or {}).get("check_runs") or []
                except AppAuthError as exc:
                    if mine or not self._empty(reader, base, exc):
                        raise
                    runs = []                        # no pull request and no commit yet: there is nothing to have checks
                for key in {(r.get("name"), (r.get("app") or {}).get("slug")) for r in runs}:
                    if all(isinstance(x, str) and x for x in key) and CHECK.fullmatch(key[0]) and APP.fullmatch(key[1]):
                        checks[key] = checks.get(key, 0) + 1
        # The one that looks most like the tests first, then the one seen most often.
        order = sorted(checks, key=lambda k: (not re.search(r"\btests?\b", k[0], re.I), not re.search(r"\bci\b", k[0], re.I),
                                              -checks[k], k))
        return {"repository": repo, "installation": iid, "private": about.get("private") is not False,
                "language": about.get("language"), "default_branch": branch, "base": target,
                "branches": sorted({branch, *filter(None, bases)}),
                "checks": [{"name": n, "app": a} for n, a in order][:30],
                "pulls": [{"number": p["number"], "title": str(p.get("title") or "")[:200],
                           "base": (p.get("base") or {}).get("ref")} for p in mine],
                "more": len(pulls) >= 100, "skipped": len(pulls) - len(mine),
                "lacks": {m: [PERMISSION[k] for k in lacks(granted, m, "x")] for m in MODES}}

    def board(self, only: set[str] | None = None) -> dict:
        """QA's results on the open pull requests of every deployed repository, or of those in ``only``."""
        from .qa_board import QABoard
        live = {r["repository"]: r for r in self.records().values() if r["state"] != "removed"}

        def get(name, suffix):
            reader = self._reader(live[name]["installation"], name)
            return reader.get(reader.repo_path(name) + suffix)
        with self._lock:
            if self._board is None:
                self._board = QABoard({}, get, self.key, self.clock)
            self._board.projects, self._board._get = {n: n for n in live}, get
            board = self._board
            views = None if only is None else {n: n for n in live if n in only}
        if views is None:
            return board.board()
        # Only these are read and answered: never another customer's repositories.
        seen = [board.board(n) for n in views]
        return {"projects": [v for b in seen for v in b["projects"]],
                "signatures": "checked" if self.key else "not checked", "now": self.clock()}

    # -- changing --------------------------------------------------------------
    def changing(self):
        """Held while deployments are looked at and then changed, so no other change comes between."""
        return self._change

    def deploy(self, items, confirm, actor: str, workspace: str = "", people=()) -> dict:
        """Deploy, or change, QA on these repositories. ``confirm`` is the weekly total the
        operator was shown and said yes to: anything else is refused, and nothing is sent."""
        with self._change:
            return self._deploy(items, confirm, actor, workspace, people)

    def _deploy(self, items, confirm, actor: str, workspace: str, people) -> dict:
        channel = self._need()
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_REPOS or not all(isinstance(i, dict) for i in items):
            raise DeployError(f"Choose between 1 and {MAX_REPOS} repositories.", 400)
        now, current, planned = self.clock(), self.records(fresh=True), []
        for it in items:
            try:
                rec = validate({**{k: it.get(k) for k in ("repository", "installation", "mode", "base", "check", "only",
                                                          "per_pr_usd", "weekly_usd", "test_command", "setup_command")},
                                "check_app": it.get("check_app") or "github-actions",
                                "state": "on", "actor": actor, "issued_at": now, "workspace": workspace, "people": people})
            except RecordError as exc:
                raise DeployError(f"{str(it.get('repository') or 'A repository')[:120]}: {exc}.", 400) from None
            repo = rec["repository"]
            if repo in LEDGERSLAB_REPOS:
                raise DeployError("Quadrahelm's own repository is already reviewed by QA.", 409)
            if any(p["repository"] == repo for p in planned):
                raise DeployError(f"{repo} is listed twice.", 400)
            self.missions.registry.authorise(rec["installation"], repo)
            lack = lacks(self._granted(rec["installation"]), rec["mode"], rec["check"])
            if lack:
                raise DeployError(f"{repo}: QA needs more access on GitHub: " + ", ".join(PERMISSION[k] for k in lack) + ".")
            # Later than the record it replaces, even if the clock went back.
            rec["issued_at"] = max(now, current.get(repo, {}).get("issued_at", 0) + 0.001)
            planned.append(rec)
        kept = [r for n, r in current.items() if r["state"] != "removed" and r.get("workspace", "") == workspace and n not in {p["repository"] for p in planned}]
        if len(kept) + len(planned) > MAX_REPOS:
            raise DeployError(f"QA can be deployed to at most {MAX_REPOS} repositories.")
        total = round(sum(p["weekly_usd"] for p in planned), 2)
        if whole_cents(confirm) != whole_cents(total):
            raise DeployError(f"The most it can spend in a week is ${total:.2f}. Check it and press Deploy again.")
        return self._send(channel, planned)

    def set_state(self, repository, state: str, actor: str, seen: float | None = None, people=None) -> dict:
        """Pause, resume or remove QA on one repository, or on every one (``repository`` None). With
        ``seen``, only if its record is still the one issued then, so what was shown is what goes on."""
        with self._change:
            return self._set_state(repository, state, actor, seen, people)

    def _set_state(self, repository, state: str, actor: str, seen: float | None, people) -> dict:
        channel, current = self._need(), self.records(fresh=True)
        if state not in STATES:
            raise DeployError("Unknown change.", 400)
        names = [str(repository).lower()] if repository else list(current)
        if repository and current.get(names[0], {"state": "removed"})["state"] == "removed":
            raise DeployError("QA isn't deployed on that repository.", 404)
        if seen is not None and not repository:
            raise DeployError("Name the repository.", 400)
        if seen is not None and current[names[0]]["issued_at"] != seen:
            raise DeployError("QA on that repository was changed since you were asked, so its limits may differ. Ask again.", 409)
        now = self.clock()
        return self._send(channel, [
            {**current[n], **({"people": people} if people else {}), "state": state, "actor": actor, "issued_at": max(now, current[n]["issued_at"] + 0.001)}
            for n in names if current[n]["state"] not in ("removed", state)
            and (repository or state != "on")])           # resuming everything at once is never one press

    def cut_off(self) -> str | None:
        """Why this host can't stop QA that may be running, or None: it can, or it was never
        set up for QA, so nothing was deployed from it. One that lost every setting is told
        from one that never had any by its own event log, which keeps each deployment."""
        never = len(self.missing) == len(SETTINGS) and not (self.events is not None and self.events.ever(CHANGED))
        if self.channel is not None or never:
            return None
        return ("this host can't send QA its orders. Settings missing: "
                + (", ".join(self.missing) or "the control repository") + ".")

    def project_off(self, repository: str, actor: str) -> None:
        """The project was paused, switched off or removed: QA pauses on it too. A pause that
        can't be sent is raised, so the screen never says the agents stopped when QA didn't."""
        from .jarvis_missions import MissionsError
        if self.channel is None:
            if why := self.cut_off():
                raise MissionsError(f"Saved, but QA may still be running on it: {why}", 503)
            return
        try:
            rec = self.records(fresh=True).get(str(repository).lower())
            if rec is not None and rec["state"] == "on":
                self.set_state(repository, "paused", actor)
        except DeployError as exc:
            raise MissionsError(f"Saved, but QA may still be running on it: {exc}", exc.status) from None

    def _send(self, channel, planned: list[dict]) -> dict:
        sent, failed = [], []
        for rec in planned:
            try:
                channel.publish(rec)
                sent.append(rec["repository"])
            except Exception as exc:  # noqa: BLE001  said per repository; the screen re-reads what GitHub holds
                failed.append({"repository": rec["repository"], "error": said(exc)})
        if self.events is not None and sent:       # before the read-back: GitHub has it, so QA may be running
            self.events.add(f"qa-deploy:{time.time_ns()}", self.clock(), CHANGED,
                            {"repositories": len(sent)})          # counts only in the shared stream
        for repo in self._not_in_force([r for r in planned if r["repository"] in sent]):
            sent.remove(repo)
            failed.append({"repository": repo, "error": "GitHub took it, but it isn't in force yet. If this stays so, the "
                           "account that posts it isn't in LEDGERSLAB_CONTROL_TRUSTED_IDS"})
        if failed and not sent:
            raise DeployError(f"The change wasn't confirmed, so it may not have been made: {failed[0]['error']}. Check the "
                              "list, then try again.", 502)
        return {"sent": sent, "failed": failed}

    def _not_in_force(self, posted: list[dict]) -> list[str]:
        """Which of these orders QA would not follow. A posted comment is only an order once it
        is read back as one: GitHub also takes it from an account that QA doesn't trust."""
        left = {r["repository"]: r for r in posted}
        for wait in (*READ_BACK_S, None):
            try:
                found = self.records(fresh=True)
                left = {n: r for n, r in left.items() if n not in found or _rank(found[n]) < _rank(r)}
            except DeployError:
                pass                                  # unread is unconfirmed
            if not left or wait is None:
                break
            self.sleep(wait)
        with self._lock:
            self._records = None
        return list(left)

    def run_now(self) -> dict:
        channel = self._need()
        if not any(r["state"] == "on" for r in self.records(fresh=True).values()):
            raise DeployError("QA isn't running on any repository.")
        try:
            channel.wake(self.clock())
        except Exception as exc:  # noqa: BLE001
            raise DeployError(f"QA wasn't told to start: {said(exc)}. Try again.", 502) from None
        return {"started": True}

    # -- watching for work -----------------------------------------------------
    def due(self) -> set:
        """Versions of pull requests that are ready for QA and that QA hasn't been woken for:
        GitHub starts timed jobs hours late, so the host looks itself. Free: GitHub reads."""
        from . import qa
        found, records = set(), self.records()
        self.barred &= {(r["repository"], r["issued_at"]) for r in records.values()}     # a replaced order never counts again
        for rec in records.values():
            if rec["state"] != "on" or (rec["repository"], rec["issued_at"]) in self.barred:
                continue
            repo = rec["repository"]
            try:
                gh = _Repo(self._reader(rec["installation"], repo), repo)
                pulls = ([gh.get(f"{gh.base}/pulls/{rec['only']}")] if rec["only"] else
                         gh.get(f"{gh.base}/pulls?state=open&sort=updated&direction=desc&per_page=100"))
                for pr in pulls or []:
                    # With the order's own time: a changed deployment is looked at afresh.
                    key = (repo, pr["number"], (pr.get("head") or {}).get("sha"), rec["issued_at"])
                    if (key in self._seen or pr.get("state") != "open" or not reviewable(pr, repo)
                            or (pr.get("base") or {}).get("ref") != rec["base"]):
                        continue
                    if not rec["check"] or qa.ci_state(gh, key[2], rec["check"], rec["check_app"]) in ("passed", "failed"):
                        found.add(key)
            except Exception:  # noqa: BLE001, S112  one repository's trouble never hides another's work
                continue
        return found

    def tick(self) -> bool:
        if self.channel is None:
            return False
        for check in list(self.before_look):
            try:
                check()
            except Exception as exc:  # noqa: BLE001  tried again at the next look
                logging.getLogger("ledgerslab").warning("a check before QA's look failed: %s", type(exc).__name__)
        try:
            found = self.due()
            if not found:
                return False
            self.channel.wake(self.clock())
        except Exception:  # noqa: BLE001  tried again at the next look
            return False
        self._seen |= found
        return True

    def start(self) -> None:
        def loop():
            while not self._halt.wait(WATCH_S):
                self.tick()
        if self.channel is not None:
            threading.Thread(target=loop, name="qa-deploy-watch", daemon=True).start()

    def stop_watching(self) -> None:
        self._halt.set()


def from_env(missions, handover_key=None, events=None, env=os.environ) -> QADeployments | None:
    if missions is None:
        return None
    from .providers import urllib_transport
    return QADeployments(missions, channel_from_env(env, urllib_transport), missing_settings(env), handover_key, events)
