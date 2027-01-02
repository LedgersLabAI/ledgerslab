"""Quadrahelm → Work → QA reviews: where independent QA stands on each open pull request.

QA (runtime/qa.py) posts its results as signed comments on the pull request,
on Ledger's Lab and on the other repositories it reviews (runtime/qa_repos.py).
This module reads those comments with the Tower's own read token and turns them
into one row per open pull request. It is read-only: it starts no review, calls
no model and writes nothing, to GitHub or to disk.

What it may show is a fixed list, because a reviewed repository can be private
and its code must not be kept here: number, title, link,
draft, verdict, round, reviewer, time, cost, how many findings are open, whether
it goes to staging or to the live version, and whether GitHub would merge it.
Finding text, file names, code, branches and commit ids never leave this
module. Rows live in memory only and are re-read when a pull request changes.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import qa
from .jarvis import _iso, _safe
from .projects import same_repo

MAX_PULL_PAGES = 3        # open pull requests listed per project: at most 300
MAX_COMMENT_PAGES = 10
MAX_READS = 60            # pull requests whose comments one request reads; the rest say so
WORKERS = 6
REFRESH_SECONDS = 60.0
RETRY_SECONDS = 10.0      # a failed read is tried again sooner
REVIEWING_SECONDS = 3600  # a reservation with no result is "reviewing" for one QA job at most
VERDICTS = ("review", "signoff")
STATES = ("passed", "changes", "advisory", "person", "reviewing", "unfinished", "outdated",
          "not_reviewed", "unknown")
DECIDE = ("passed", "advisory", "person")     # QA has finished: a person's decision is next
MERGES = {"clean": "ready", "unstable": "ready", "has_hooks": "ready", "blocked": "blocked", "behind": "behind",
          "dirty": "conflict", "draft": "draft"}   # GitHub's own word for whether it can merge
MAX_MERGE_READS = 20
NAME = re.compile(r"[A-Za-z0-9_./:@+-]{1,120}")


def read_records(comments, repos, number: int, key: bytes | None) -> list[dict]:
    """QA's records in these comments, oldest first. With the hand-over key
    each signature is checked and a failure is dropped; without it only a bot's
    records are kept, and the caller must say they are unchecked."""
    out, seen = [], set()
    for comment in comments or []:
        if not isinstance(comment, dict):
            continue
        user = comment.get("user") or {}
        if user.get("type") != "Bot" and not str(user.get("login") or "").endswith("[bot]"):
            continue
        for encoded, signature in qa.MARK.findall(comment.get("body") or ""):
            try:
                payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
                data = json.loads(payload)
            except (binascii.Error, ValueError, RecursionError):
                continue
            if not isinstance(data, dict) or data.get("pr") != number or signature in seen:
                continue
            if not any(same_repo(str(data.get("repo") or ""), r) for r in repos if r):
                continue
            if key and not hmac.compare_digest(signature, qa._mac(key, payload)):
                continue
            seen.add(signature)
            out.append(data)
    return out


def _name(value) -> str | None:
    return value if isinstance(value, str) and NAME.fullmatch(value) else None


def _money(value) -> float | None:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return round(float(value), 4)


def _spent(history) -> float | None:
    """QA's measured cost on this pull request; None as soon as one is unknown."""
    try:
        return _money(qa._measured(history))
    except (TypeError, ValueError, OverflowError):
        return None


def _at(record) -> float | None:
    value = record.get("at")
    return float(value) if type(value) in (int, float) and math.isfinite(value) else None


def standing(history: list[dict], head: str, now: float) -> dict:
    """Where QA stands on this exact head. A verdict on an earlier version is
    never shown as a verdict on this one."""
    verdicts = [r for r in history if r.get("kind") in VERDICTS]
    here = [r for r in verdicts if head and r.get("head") == head]
    last = here[-1] if here else verdicts[-1] if verdicts else None
    stops = [r for r in history if r.get("kind") == "stop" and head and r.get("head") == head]
    found = {"pass": "passed", "changes": "changes", "advisory": "advisory"}.get(
        str((last or {}).get("verdict")), "unknown")
    waiting = False           # paid work was begun on this version and its result isn't recorded
    if here:
        state = found
    elif stops:
        state = "person"
    else:
        steps = [r for r in history if head and r.get("head") == head
                 and r.get("kind") in ("reserve", "attempt", "release", "skip", "superseded")]
        waiting = bool(steps) and steps[-1].get("kind") in ("reserve", "attempt")
        if waiting and now - (_at(steps[-1]) or 0) < REVIEWING_SECONDS:
            state = "reviewing"
        elif verdicts:
            state = "outdated"
        else:
            state = "unfinished" if steps else "not_reviewed"
    items = (last or {}).get("items")
    items = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    blocking = sum(1 for i in items if i.get("severity") in qa.BLOCKING)
    return {"state": state, "last_verdict": found if last else None,
            "rounds": sum(1 for r in history if r.get("kind") == "review"),
            "vendor": _name((last or {}).get("qa_vendor")), "model": _name((last or {}).get("qa_model")),
            "reviewed_at": _at(last) if last else None,
            "findings": {"blocking": blocking, "other": len(items) - blocking} if last else None,
            "person_decides": bool(stops),
            "limit_usd": _money(stops[-1].get("limit_usd")) if stops and stops[-1].get("reason") == "limit" else None, "cost_usd": None if waiting else _spent(history)}


class QABoard:
    """QA's standing on the open pull requests of the Tower's own projects."""

    def __init__(self, projects: dict, get, key: bytes | None = None, clock=time.time):
        self.projects, self._get, self.key, self.clock = projects, get, key, clock
        self._lock = threading.Lock()
        self._views: dict[str, tuple[float, dict]] = {}
        self._rows: dict[tuple, tuple[str, list | None]] = {}

    def board(self, project: str | None = None) -> dict:
        names = [n for n in self.projects if project in (None, "", n)]
        with self._lock:              # one reader at a time: a second page waits for the same answer
            views = [self._view(name) for name in names]
        return {"projects": views, "signatures": "checked" if self.key else "not checked",
                "now": self.clock()}

    def _view(self, name: str) -> dict:
        repo, now = self.projects[name], self.clock()
        if not repo:
            return {"project": name, "status": "not authorised", "read_at": None, "pulls": []}
        cached = self._views.get(name)
        if cached and now - cached[0] < (
                REFRESH_SECONDS if cached[1]["status"] == "connected" else RETRY_SECONDS):
            return cached[1]
        try:
            pulls, complete = self._pages(name, "/pulls?state=open&sort=updated&direction=desc", MAX_PULL_PAGES)
            rows, waiting = self._read(name, repo, pulls, now)
            view = {"project": name, "status": "connected", "read_at": now, "complete": complete,
                    "waiting": waiting, "unread": sum(r["state"] == "unknown" and r["rounds"] is None
                                                      for r in rows) - waiting, "pulls": rows}
        except Exception as exc:  # noqa: BLE001  one project's failure never hides the others
            # Never an empty list that reads as "nothing open", nor old rows shown as current.
            view = {"project": name, "status": "unavailable", "error": type(exc).__name__,
                    "read_at": None, "pulls": []}
        self._views[name] = (now, view)
        return view

    def _read(self, name, repo, pulls, now) -> tuple[list[dict], int]:
        """The rows, and how many were left for the next read by ``MAX_READS``."""
        fresh = {}
        for pr in pulls:
            hit = self._rows.get((name, pr["number"]))
            if hit and hit[0] == pr.get("updated_at"):
                fresh[pr["number"]] = hit[1]
        todo = [pr for pr in pulls if pr["number"] not in fresh]
        waiting, todo = max(0, len(todo) - MAX_READS), todo[:MAX_READS]
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for pr, history in zip(todo, pool.map(lambda p: self._history(name, repo, p), todo)):
                fresh[pr["number"]] = history
        # Closed pull requests, and those not read, are forgotten.
        self._rows = {k: v for k, v in self._rows.items() if k[0] != name}
        for pr in pulls:
            if fresh.get(pr["number"]) is not None and pr.get("updated_at"):
                self._rows[(name, pr["number"])] = (pr["updated_at"], fresh[pr["number"]])
        rows = [self._row(repo, pr, fresh.get(pr["number"]), now) for pr in pulls]
        ask = [r for r in rows if r["state"] in DECIDE][:MAX_MERGE_READS]
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for row, can in zip(ask, pool.map(lambda r: self._can_merge(name, r["number"]), ask)):
                row["merge"] = can
        return rows, waiting

    def _can_merge(self, name, number) -> str:
        """Whether GitHub would merge it now: its required checks, approvals and conflicts in one word."""
        try:
            return MERGES.get(str(self._get(name, f"/pulls/{int(number)}").get("mergeable_state")), "unknown")
        except Exception:  # noqa: BLE001  unknown is said as unknown
            return "unknown"

    def _history(self, name, repo, pr) -> list[dict] | None:
        """This pull request's records, or None when they can't be read whole."""
        try:
            comments, complete = self._pages(name, f"/issues/{int(pr['number'])}/comments", MAX_COMMENT_PAGES)
            if not complete:
                return None
            # GitHub's own current name too: the configured one may be from before a move.
            named = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
            found = read_records(comments, (repo, named), pr["number"], self.key)
            # Only what ``standing`` counts is kept in memory: never the findings' text.
            return [{**{k: r.get(k) for k in ("kind", "head", "verdict", "qa_vendor", "qa_model", "at", "cost_usd", "reason", "limit_usd")},
                     "items": [{"severity": i.get("severity")} for i in r.get("items") or [] if isinstance(i, dict)]
                     if isinstance(r.get("items"), list) else []} for r in found]
        except Exception:  # noqa: BLE001  one pull request's failure never hides the others
            return None

    @staticmethod
    def _row(repo, pr, history, now) -> dict:
        row = {"number": pr["number"], "title": _safe(pr.get("title"), 200), "draft": bool(pr.get("draft")),
               "url": f"https://github.com/{repo}/pull/{int(pr['number'])}",
               "updated_at": _iso(pr.get("updated_at")), "merge": None,
               "goes_to": {"staging": "staging", "main": "live", "master": "live"}.get(
                   str((pr.get("base") or {}).get("ref")), "other")}
        if history is None:
            return {**row, "state": "unknown", "last_verdict": None, "rounds": None, "vendor": None, "model": None,
                    "reviewed_at": None, "findings": None, "person_decides": False, "cost_usd": None}
        return {**row, **standing(history, str((pr.get("head") or {}).get("sha") or ""), now)}

    def _pages(self, name, suffix, limit) -> tuple[list, bool]:
        items = []
        for page in range(1, limit + 1):
            batch = self._get(name, f"{suffix}{'&' if '?' in suffix else '?'}per_page=100&page={page}")
            if not isinstance(batch, list):
                raise LookupError("GitHub gave no list")
            items += batch
            if len(batch) < 100:
                return items, True
        return items, False
