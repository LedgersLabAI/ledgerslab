"""Run QA on every repository it is deployed to (``runtime/qa_deploy.py``).

``.github/workflows/qa-deployments.yml``, on ``main`` only, calls this. For each
deployment that is on, it runs the same QA as everywhere else (``qa.run``), with:

* a token for that one repository, which can read and comment; a separate one that can
  push is made only where the operator chose "review and fix";
* models only through the AJ LLM Layer, one pinned vendor per reviewer, as private code;
* the pull request and weekly limits the operator said yes to, read from QA's own signed
  records, and all deployments together inside ``deployments_weekly_usd`` in ``LEDGERSLAB``;
* a stop that reaches it while it works: a pause, removal or any change to the
  deployment, ``team:stop`` on the repository, ``LEDGERSLAB_STOP`` and the master stop.

It never merges. Nothing it prints names a repository: this project's logs are public.
"""
from __future__ import annotations

import dataclasses
import logging
import os
import time
from functools import partial

from . import qa, qa_progress, qa_repos
from .github_app import AppAuthError, select_installation
from .mission_records import RecordError
from .mission_run import MissionConfig
from .qa_deploy import administers, anybody, comments_on, lacks, read, reviewable

WORKFLOW = "qa-deployments.yml"
EVENTS = frozenset({"workflow_dispatch", "schedule", "issue_comment"})
# The same image the workflow builds from; a repository's own packages are added to it.
PYTHON_IMAGE = "python:3.12-bookworm@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
AUTHOR_PAGES = 2             # as many as qa.run reads
PASS_USD = 6.0
CANT = "Can’t start"
NO_SHARE = "deployed QA has no weekly amount yet (deployments_weekly_usd in LEDGERSLAB)"
SHARE_FULL = "the week’s amount for all deployed QA is used up"
NOT_THEIRS = "nobody in this account administers it on GitHub any more"
LAYER_FULL = "the AJ LLM Layer’s own limit for this week is used up"


def verify_context(env) -> None:
    repo = env.get("LEDGERSLAB_REPOSITORY", "")
    workflow = f"{repo}/.github/workflows/{WORKFLOW}@refs/heads/main"
    if (env.get("GITHUB_ACTIONS") != "true" or env.get("GITHUB_EVENT_NAME") not in EVENTS
            or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_REPOSITORY", "").lower() != repo.lower()
            or env.get("GITHUB_WORKFLOW_REF", "").lower() != workflow.lower()):
        raise AppAuthError("deployed QA runs only from its own workflow on main")


class Orders:
    """The deployments as they are now: read from GitHub every time, because this is asked
    before each paid step and a pause must stop the very next one."""

    def __init__(self, cfg: MissionConfig, reader):
        self.cfg, self.reader = cfg, reader

    def now(self) -> dict[str, dict]:
        try:
            return self._read()
        except Exception:  # noqa: BLE001  one more try for a hiccup, then unreadable is a stop
            return self._read()

    def _read(self) -> dict[str, dict]:
        return read(comments_on(self.reader, self.cfg.repository, self.cfg.issue), self.cfg.key, self.cfg.trusted)

    def unchanged(self, rec: dict) -> bool:
        try:
            return self.now().get(rec["repository"]) == rec
        except Exception:  # noqa: BLE001  unreadable orders are a stop
            return False


def installation_for(app, rec: dict) -> dict:
    installation = select_installation(app, str(rec["installation"]))
    if lacks(installation.get("permissions") or {}, rec["mode"], rec["check"]):
        raise AppAuthError("the App lacks a permission QA needs on this repository")
    names = {r.get("full_name", "").lower() for r in app.installation_repositories(installation)}
    if rec["repository"] not in names:
        raise AppAuthError("the installation no longer includes this repository")
    return installation


def trusted_authors(gh, repo: str, base: str, only: int | None = None) -> set[int]:
    """Who opened the pull requests QA may take: GitHub says they belong to the repository,
    and the branch is in the repository itself, which needs write access."""
    if only:
        prs = [gh.get(f"{gh.base}/pulls/{only}") or {}]
    else:
        prs = qa._pages(gh, f"/pulls?state=open&base={qa.quote(base, safe='')}", AUTHOR_PAGES)
    return {int((p.get("user") or {}).get("id") or 0) for p in prs
            if p.get("author_association") in TRUSTED and reviewable(p, repo)} - {0}


def spent_this_week(app, records, login: str, secret: bytes, now: float) -> tuple[dict, dict]:
    """(each repository's signed spend this week, a client for each that is on). One that
    can't be read counts as all of its weekly limit, so it never makes room for more. A run
    lost between a charge and its result can't hide the charge: ``qa._reserve`` posts a signed
    reservation before every paid step, or the step isn't made, and ``qa.weekly_spent`` counts
    it in full until a signed result replaces it."""
    spent, clients = {}, {}
    for rec in records:
        repo = rec["repository"]
        if rec["state"] != "on" and now - rec["issued_at"] > qa.WEEK:
            continue                                     # off for the whole week: it spent nothing in it
        try:
            installation = installation_for(app, rec)
            gh = qa_repos.review_client(app, installation, repo)
            spent[repo] = qa.weekly_spent(gh, login, secret, now)
            clients[repo] = (installation, gh)
        except Exception:  # noqa: BLE001
            spent[repo] = rec["weekly_usd"]
    return spent, clients


def week_share(policy) -> float:
    """What every deployment together may spend in a week: a share of their own, stated in
    ``LEDGERSLAB``. QA's other work keeps clear of all of it (``qa_carry``), so neither can use
    the other's, even when both run at once. Not stated means nothing."""
    return policy.deployments_weekly_usd or 0.0


def refuse(repo: str, why: str) -> list[dict]:
    """Said to Quadrahelm, in fixed words; the operator sees it on the deployment's page."""
    qa_progress.update(CANT, f"{repo}: {why}"[:160])
    return [{"status": "error", "detail": why}]


def not_theirs(gh, rec: dict) -> str | None:
    """A customer's QA reviews only while somebody who deployed it administers the repository. The
    host pauses it too, but this holds also when that pause couldn't be sent."""
    if not rec.get("workspace"):
        return None
    try:
        return None if anybody(partial(administers, gh, rec["repository"]), rec["people"]) else NOT_THEIRS
    except Exception:  # noqa: BLE001  unclear: nothing is paid for, and the next run asks again
        return "GitHub didn’t say who administers it. QA asks again on its next run"


def run_all(env, orders: Orders, app, *, policy, secret: bytes, state: str, halted, redact=None, transport=None,
            max_steps: int = 40, ends: float | None = None, now: float | None = None, qa_run=None) -> dict:
    """One pass over every deployment that is on. One repository's trouble never stops the rest."""
    from .budget import Budget
    from .store import Store
    now = time.time() if now is None else now
    records = list(orders.now().values())
    on = sorted((r for r in records if r["state"] == "on"), key=lambda r: r["repository"])
    if not on:
        return {}
    turn = int(now // 3600) % len(on)                    # when time runs out, it isn't always the same one that waits
    on = on[turn:] + on[:turn]
    elsewhere = {t.repo.lower() for t in qa_repos.parse_targets(env.get("LEDGERSLAB_QA_REPOS", ""),
                                                                env.get("LEDGERSLAB_REPOSITORY"))}
    try:
        qa_repos.require_layer(env)
    except ValueError:
        return {r["repository"]: refuse(r["repository"], "the AJ LLM Layer isn’t set up for deployed QA") for r in on}
    if not week_share(policy):
        return {r["repository"]: refuse(r["repository"], NO_SHARE) for r in on}
    login = app.app()["slug"] + "[bot]"
    spent, clients = spent_this_week(app, records, login, secret, now)
    out, full = {}, False                                # full: the Layer itself has no room left this week
    for i, rec in enumerate(on):
        repo = rec["repository"]
        if halted():
            out[repo] = [{"status": "stopped"}]
            break
        if full:
            out[repo] = refuse(repo, LAYER_FULL)
            continue
        if repo in elsewhere or repo in qa_repos.LEDGERSLAB_REPOS:
            out[repo] = refuse(repo, "QA already reviews it from GitHub’s settings")
            continue
        if repo not in clients:
            out[repo] = refuse(repo, "GitHub access is missing or incomplete")
            continue
        room = min(rec["weekly_usd"], spent[repo] + week_share(policy) - sum(spent.values()))
        if room <= spent[repo]:
            out[repo] = refuse(repo, "its weekly limit is reached" if spent[repo] >= rec["weekly_usd"] else SHARE_FULL)
            continue
        if why := not_theirs(clients[repo][1], rec):
            out[repo] = refuse(repo, why)
            continue
        try:
            installation, gh = clients[repo]
            if redact is not None:
                redact(gh.secret_values())
            own = dataclasses.replace(policy, weekly_usd=round(room, 4), total_usd=None, agents_weekly_usd=None,
                                      missions_weekly_usd=None, deployments_weekly_usd=None)
            budget = Budget(Store(f"{state}.{i}"), own, prices={})
            budget.carry(spent[repo], f"qa:{repo}")
            out[repo] = (qa_run or qa.run)(
                context(env, rec, app, installation, gh, login, secret, budget, halted=halted, orders=orders,
                        redact=redact, transport=transport, max_steps=max_steps, ends=ends), only=rec["only"],
                base=rec["base"])
            spent[repo] = max(spent[repo], budget.spent())
            if any(r.get("status") == f"deferred: {qa.LAYER_WEEK}" for r in out[repo]):
                full = True
                refuse(repo, LAYER_FULL)                 # the results already there are kept
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("ledgerslab").warning("a deployed repository's pass failed: %s", type(exc).__name__)
            spent[repo] = rec["weekly_usd"]              # what it spent isn't known: no room is made from it
            out[repo] = refuse(repo, "something went wrong before a review could start")
    return out


def context(env, rec, app, installation, gh, login, secret, budget, *, halted, orders, redact, transport, max_steps,
            ends) -> qa.Context:
    from .caliber import open_flag
    repo = rec["repository"]
    default = gh.get(gh.base).get("default_branch") or "main"
    tools = {}
    if rec["mode"] == "fix":
        setup = rec["setup_command"]
        fix = qa_repos.Fix(rec["test_command"], PYTHON_IMAGE if setup else "", setup)
        tools = qa_repos.fix_tools(app, installation, repo, fix, env.get("LEDGERSLAB_TEST_IMAGE") or "",
                                   redact=redact, max_steps=max_steps, base=rec["base"])
    return qa.Context(
        gh, login, secret, qa_repos.layer_providers(env, budget, "code", transport), trusted_authors(gh, repo, rec["base"], rec["only"]),
        stopped=lambda: halted() or not orders.unchanged(rec) or open_flag(gh, "team:stop"), gate=budget.control,
        per_pr_usd=rec["per_pr_usd"], required_check=rec["check"], check_app=rec["check_app"], private=True,
        pass_usd=max(PASS_USD, rec["per_pr_usd"]), lanes=qa.LANES, protected=frozenset({rec["base"], default}), ends=ends,
        chain=qa.MAX_CHAIN, fix_fallbacks=qa.FIX_FALLBACKS_PER_PASS if tools else 0, **tools)


def summary(out: dict) -> dict:
    """What may be printed: counts, never a name."""
    codes: dict[str, int] = {}
    for rows in out.values():
        for r in rows:
            code = qa_progress.lane_outcome(r)
            codes[code] = codes.get(code, 0) + 1
    return {"deployed": len(out), "results": codes}


def command(args, env=os.environ) -> tuple[dict, int]:
    """``python -m runtime qa-deployed``: what to print, and the exit status."""
    from .autonomous import SettingsError, apply, settings
    from .budget import BudgetPolicy
    from .control import gate_from_env
    from .github_app import InstallationClient
    from .providers import Redactor, urllib_transport
    ends = time.time() + qa.PASS_S
    with qa_progress.reporting(env, run_timeout=qa.PASS_S) as progress:
        def no(why: str, code: str = "error") -> tuple[dict, int]:
            qa_progress.outcome(code)
            progress.failed = code == "error"
            if code == "error":
                qa_progress.update(CANT, why[:160])
            return {code: why[:160]}, 2 if code == "error" else 0
        try:
            control = settings(env)
            cfg = MissionConfig(env)
            reader = InstallationClient(env.get("GITHUB_TOKEN", ""), {}, urllib_transport)

            def halted() -> bool:
                if not control["on"] or (env.get("LEDGERSLAB_STOP") or "").strip().lower() in ("1", "true", "yes", "on"):
                    return True
                gate = gate_from_env(env, reader)
                return gate is not None and gate.execution_block() is not None
            if halted():
                return no("switched off", "stopped")
            if env.get("LEDGERSLAB_PAID_CALLS") != "enabled":
                return no("paid calls are disabled")
            if args.state == ":memory:":
                return no("deployed QA needs a ledger file")
            verify_context(env)
            apply(control)
            policy = BudgetPolicy.from_env()
            if policy is None or not policy.weekly_cap:
                return no("QA needs weekly_usd in LEDGERSLAB")
            secret = env.get("LEDGERSLAB_PILOT_HANDOVER_KEY", "").encode()
            if len(secret) < 32:
                return no("the key that signs QA’s results isn’t set")
            out = run_all(env, Orders(cfg, reader), cfg.app(), policy=policy, secret=secret, state=args.state, halted=halted,
                          redact=lambda values: logging.getLogger().handlers[0].addFilter(Redactor(values)),
                          max_steps=args.max_steps, ends=ends)
        except (SettingsError, RecordError, AppAuthError, ValueError, OSError, RuntimeError) as exc:
            logging.getLogger("ledgerslab").error("deployed QA could not start: %s", type(exc).__name__)
            return no("a setting or GitHub couldn’t be read")
        bad = any(r.get("status") == "error" for rows in out.values() for r in rows)
        qa_progress.outcome("error" if bad else qa_progress.run_outcome([], out))
        progress.failed = bad
        return summary(out), 2 if bad else 0
