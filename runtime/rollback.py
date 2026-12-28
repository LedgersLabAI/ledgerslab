"""Agent versions in use: tag each one, watch it, and undo one that does worse (RSI-6).

``python -m runtime rsi watch`` makes no model call. It tags the version this
checkout runs, compares the signed results of the tasks done with it against
the version before it, and on a regression opens a pull request that restores
the earlier version. ``rsi rollback`` opens the same pull request at once,
because a person asked. Either way a person merges it.
"""
from __future__ import annotations

import os
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from .agent_definition import FILES, ROOT, Definition, DefinitionError, at_commit, git, policy
from .economics import SETTLED, _usd, read_records
from .improve import BASE, BRANCH, LABEL, Skipped, _number, check_room, commit, files_at, open_pulls
from .policy import REVIEW2, STAGE_ORDER, broken_model
from .rsi import EPSILON, Refused, require_enabled

TASK_PAGES = 5                     # pages of 100 tasks read, newest first, to find enough of each version
LABELS = [LABEL, "needs-human"]


class Release(NamedTuple):
    commit: str                    # where this version came into use
    definition: Definition


class NoRoom(Exception):
    """A regression was found and its pull request cannot be opened yet."""


# -- versions ------------------------------------------------------------------------

def releases(repo: Path = ROOT) -> list[Release]:
    """Every version this branch has run, oldest first. One that was restored
    appears again."""
    out: list[Release] = []
    for sha in git(repo, "log", "--first-parent", "--reverse", "--format=%H", "HEAD", "--",
                   "agents/").decode().split():
        try:
            found = at_commit(repo, sha)
        except DefinitionError:
            continue               # from before the definition had this shape
        if not out or out[-1].definition.digest != found.digest:
            out.append(Release(sha, found))
    return out


def before(history: list[Release]) -> Release | None:
    """The version in use when the current one first arrived. Looking from its
    first arrival means a restored version is never swapped back for the one
    that failed."""
    current = history[-1].definition.digest
    first = next(i for i, r in enumerate(history) if r.definition.digest == current)
    return history[first - 1] if first else None


def tag(gh, repo: Path, release: Release) -> bool:
    """Tag the version where it came into use. A tag that names another
    definition is refused, never moved. True if the tag is new."""
    name = release.definition.version
    refs = gh.get(f"{gh.base}/git/matching-refs/tags/{name}")
    held = next((r for r in refs if r.get("ref") == f"refs/tags/{name}"), None)
    if held is None:
        gh.write("POST", "/git/refs", {"ref": f"refs/tags/{name}", "sha": release.commit})
        return True
    if at_commit(repo, held["object"]["sha"]).digest != release.definition.digest:
        raise Refused("RSI-6", f"the tag {name} names another definition")
    return False


# -- results in real work ----------------------------------------------------------------

def measure(tasks: dict[int, list[dict]], version: str) -> dict:
    """How the tasks done wholly with one version went. An attempt that a
    spending limit or a dead model ended says nothing about the version. A cost
    nobody measured makes the cost unknown, never lower (QH-5)."""
    attempts = failed = seen = judged = passed = 0
    spent: float | None = 0.0
    for records in tasks.values():
        settled = [r for r in records if r.get("action") in SETTLED and r.get("stage") in STAGE_ORDER]
        if not settled or {r.get("agents") for r in settled} != {version}:
            continue
        seen += 1
        fair = [r for r in settled if r["action"] != "broken" and not r.get("budget")
                and not broken_model(r.get("reason"))]
        judged += bool(fair)
        attempts += len(fair)
        failed += sum(r["action"] == "failed" for r in fair)
        if any(r["stage"] == REVIEW2 and r["action"] == "passed" for r in settled):
            passed += 1
            costs = [_usd(r) for r in settled]
            spent = None if spent is None or None in costs else spent + sum(costs)
    return {"version": version, "tasks": seen, "judged": judged, "passed": passed,
            "attempts": attempts, "failed": failed,
            "success_rate": 1 - failed / attempts if attempts else None,
            "usd_per_passed_task": spent / passed if passed and spent is not None else None}


def compare(old: dict, new: dict, rule: dict) -> tuple[str, list[str]]:
    """``worse`` with its reasons, ``fine``, or ``unknown`` when there is too
    little to go on. Never ``fine`` on a missing number."""
    least = rule["regression_min_tasks"]
    reasons, unknown = [], False
    a, b = old["success_rate"], new["success_rate"]
    if min(old["judged"], new["judged"]) < least or a is None or b is None:
        unknown = True
    elif (Fraction(new["failed"], new["attempts"]) - Fraction(old["failed"], old["attempts"])
          > Fraction(str(rule["regression_success_drop"]))):          # exact: a drop of just the limit is allowed
        reasons.append(f"successful attempts fell from {a:.0%} to {b:.0%}")
    a, b = old["usd_per_passed_task"], new["usd_per_passed_task"]
    if min(old["passed"], new["passed"]) < least or a is None or b is None:
        unknown = True
    elif b > a * (1 + rule["regression_cost_rise"]) + EPSILON:
        reasons.append(f"the cost of a finished task rose from ${a:.2f} to ${b:.2f}")
    return ("worse" if reasons else "unknown" if unknown else "fine"), reasons


# -- the pull request --------------------------------------------------------------------------

def _body(old: Release, new: Release, reasons: list[str], numbers: tuple[dict, dict] | None) -> str:
    why = ("The agents' signed results got worse: " + "; ".join(reasons) + "." if reasons
           else "A person asked for this rollback.")
    text = (f"## What and why\n\nPart of #265. This restores `{old.definition.version}` in place of "
            f"`{new.definition.version}`. {why}\n\nEvery file of the definition is exactly as it was in "
            f"`{old.definition.version}` (`{old.commit[:12]}`). It takes effect once it reaches `main`.\n\n"
            "**A person merges this, never an agent.**\n\n## Founding Bible principles\n\n"
            "FB-C2 (recursive self-improvement through validated experiments), under RSI-6.\n\n## Evidence\n\n")
    if numbers is None:
        return text + "None was needed: a person asked.\n"
    rows = "\n".join(f"| {label} | {_number(numbers[0][key])} | {_number(numbers[1][key])} |" for key, label in (
        ("tasks", "Tasks"), ("attempts", "Attempts"), ("success_rate", "Successful attempts (share)"),
        ("passed", "Finished tasks"), ("usd_per_passed_task", "Cost of a finished task ($)")))
    return text + (f"From the agents' signed records:\n\n| | {old.definition.version} | "
                   f"{new.definition.version} |\n|---|---|---|\n{rows}\n")


def _staging(gh, repo: Path, fetch) -> str:
    """The commit on staging that the rollback goes on top of, so its pull request
    holds nothing else. It must have the agent version this checkout has."""
    base = gh.get(f"{gh.base}/git/ref/heads/{BASE}")["object"]["sha"]
    fetch(gh, base)
    if git(repo, "rev-parse", f"{base}:agents") != git(repo, "rev-parse", "HEAD:agents"):
        raise Skipped(f"{BASE} has another agent version than this checkout: promote it first")
    return base


def restore(gh, repo: Path, old: Release, new: Release, push, fetch, reasons: list[str] = (),
            numbers: tuple[dict, dict] | None = None) -> dict:
    """Open the pull request that puts ``old`` back, byte for byte."""
    a, b = new.definition.version, old.definition.version
    start = f"{BRANCH}rollback-{a}-to-{b}-"
    for pull in open_pulls(gh):
        if (pull.get("head") or {}).get("ref", "").startswith(start):
            if not set(LABELS) <= {lb.get("name") for lb in pull.get("labels") or []}:
                gh.write("POST", f"/issues/{pull['number']}/labels", {"labels": LABELS})   # an earlier run stopped here
            raise Skipped(f"pull request #{pull['number']} for this rollback is already waiting for a person")
    check_room(gh)
    base = _staging(gh, repo, fetch)
    now, then = files_at(repo, base), files_at(repo, old.commit)
    sha = commit(repo, {n: then[n] for n in sorted(FILES) if then[n] != now[n]},
                 f"Agent definition: go back from {a} to {b}\n", base)
    if at_commit(repo, sha).digest != old.definition.digest:
        raise Refused("RSI-6", "the restored definition is not the earlier version")
    branch = start + sha[:8]
    push(gh, sha, branch)
    pull = gh.write("POST", "/pulls", {"title": f"Roll the agents back from {a} to {b}", "head": branch,
                                       "base": BASE, "body": _body(old, new, list(reasons), numbers)})
    gh.write("POST", f"/issues/{pull['number']}/labels", {"labels": LABELS})
    return {"opened": pull["number"], "from": a, "to": b}


def roll_back(gh, *, push, fetch, repo: Path = ROOT, env=os.environ) -> dict:
    """A person's rollback, in one step."""
    require_enabled(env)
    history = releases(repo)
    old = before(history) if history else None
    if old is None:
        raise Refused("RSI-6", "there is no earlier version to go back to")
    return restore(gh, repo, old, history[-1], push, fetch)


def gather(gh, login: str, secret: bytes, old: str, new: str, least: int) -> tuple[dict, dict]:
    """How both versions did in recent tasks. Older pages are read only until each
    version has enough, so a baseline isn't lost once newer tasks fill a page."""
    tasks: dict[int, list[dict]] = {}
    for page in range(1, TASK_PAGES + 1):
        found = gh.get(f"{gh.base}/issues?state=all&labels=agent-task&sort=updated&direction=desc"
                       f"&per_page=100&page={page}")
        tasks |= {i["number"]: read_records(gh, i["number"], login, secret)
                  for i in found if "pull_request" not in i}
        numbers = measure(tasks, old), measure(tasks, new)
        if len(found) < 100 or min(min(n["judged"], n["passed"]) for n in numbers) >= least:
            break
    return numbers


def watch(gh, login: str, secret: bytes, *, push, fetch, repo: Path = ROOT,
          env=os.environ) -> dict:
    """Tag the version in use and undo it if it does worse than the one before."""
    require_enabled(env)
    history = releases(repo)
    if not history:
        raise Refused("RSI-6", "this checkout has no agent version")
    new, old = history[-1], before(history)
    out = {"version": new.definition.version, "tagged": tag(gh, repo, new)}
    if old is None:
        return {**out, "verdict": "first version"}
    rule = policy("evaluation")
    numbers = gather(gh, login, secret, old.definition.version, new.definition.version,
                     rule["regression_min_tasks"])
    verdict, reasons = compare(*numbers, rule)
    out |= {"verdict": verdict, "reasons": reasons, "before": numbers[0], "after": numbers[1]}
    if verdict != "worse":
        return out
    try:
        return {**out, **restore(gh, repo, old, new, push, fetch, reasons, numbers)}
    except Skipped as exc:
        raise NoRoom(f"{new.definition.version} does worse than {old.definition.version} "
                     f"({'; '.join(reasons)}), and no pull request could be opened: {exc}") from None
