"""Deployed QA as one customer may use it (docs/qa-deploy.md, "Customers").

``CustomerQA`` stands in front of ``QADeployments`` and offers the same calls, so the page
and the conversation work with either. Every read and every change by somebody who isn't the
operator goes through it, and it lets through only:

- the repositories GitHub has proved they administer (``reach``, asked again on each request);
- what their own workspace deployed, which they can always pause or remove, even once that
  proof has run out: stopping is never harder than starting.

Anything else answers as if it weren't there. A customer's QA only reviews: fixing would run
commands that the customer writes, beside keys that aren't theirs.
"""
from __future__ import annotations

import logging
import re
from functools import partial

from .qa_deploy import WATCH_S, WORKSPACE, DeployError, anybody

NOT_YOURS = "That repository isn't connected to your account. Connect it on GitHub, then try again."
NOT_ON = "QA isn't switched on for your account yet, so you can't start it just now."
REVIEW_ONLY = "QA can only review for now. It can't push fixes to your repositories yet."
OTHERS = ("Somebody else set up QA on that repository, so only they can change or resume it. You can pause or remove it. "
          "Once it is removed, you can deploy your own.")
AGAIN_S = 60
ADMIN_S = 3600             # between two questions whether a customer still administers a repository
_REPO_FIRST = re.compile(r"([\w.-]+/[\w.-]+): ")
SHOWN = ("repository", "installation", "state", "mode", "base", "check", "check_app", "only", "per_pr_usd", "weekly_usd",
         "test_command", "setup_command", "issued_at", "problem")


class CustomerQA:
    def __init__(self, qa, workspace: str, repositories, may_spend, again=None, people=None):
        """``may_spend``: whether their agents are switched on. A callable is asked again each time.
        ``again`` gives ``repositories`` as they are now, for the last look before an order is sent.
        ``people`` gives (GitHub id, login) of who is in this workspace, for each run to ask about."""
        self._people = people or (lambda: [])
        if not WORKSPACE.fullmatch(workspace or ""):
            raise ValueError("a customer's QA needs their workspace")
        self._qa, self.workspace = qa, workspace
        self._may = may_spend if callable(may_spend) else lambda: may_spend
        self._again = again or (lambda: repositories)
        self._reaches(repositories)
        self.channel, self.missing, self.missions = qa.channel, [], qa.missions

    def _reaches(self, repositories) -> None:
        self.repositories = frozenset((int(i), str(r).lower()) for i, r in repositories)
        self._names = {r for _, r in self.repositories}

    @property
    def may_spend(self) -> bool:
        return self._may() is True

    # -- what is theirs ----------------------------------------------------------
    def _proved(self, rec: dict) -> bool:
        return (rec["installation"], rec["repository"]) in self.repositories

    def _theirs(self, rec: dict) -> bool:
        return self._proved(rec) or self.set_up(rec)

    def set_up(self, rec: dict) -> bool:
        """Whether their own workspace deployed it, rather than somebody else who has the repository."""
        return rec.get("workspace") == self.workspace

    def _prove(self, installation, repository) -> None:
        try:
            if (int(installation), str(repository or "").lower()) in self.repositories:
                return
        except (TypeError, ValueError):
            pass
        raise DeployError(NOT_YOURS, 404)

    def _ready(self) -> None:
        if self.channel is None:                 # which settings are missing is the operator's business
            raise DeployError("QA isn't available just now. Nothing was changed. Please try again later.", 503)

    def _paid(self) -> None:
        self._ready()
        if not self.may_spend:
            raise DeployError(NOT_ON, 403)

    def records(self, fresh: bool = False) -> dict[str, dict]:
        return {n: r for n, r in self._qa.records(fresh).items() if self._theirs(r)}

    def shared(self) -> list[dict]:
        """Their repositories that GitHub still shares with the app."""
        from .tenancy import TenantError
        out = []
        for iid, repo in sorted(self.repositories, key=lambda x: x[1]):
            try:
                self.missions.registry.authorise(iid, repo)
            except TenantError:
                continue
            out.append({"repository": repo, "installation": iid, "private": None})
        return out

    # -- reading -----------------------------------------------------------------
    def status(self) -> dict:
        out = self._qa.status(self.records() if self.channel is not None else {})
        # Which settings a host is missing is its operator's business.
        out.update(missing=[], may_spend=self.may_spend, customer=True)
        # Who else deployed it, and as whom, isn't shown: only what it does, and whether it's theirs to change.
        out["deployments"] = [{**{k: d.get(k) for k in SHOWN}, "proved": self._proved(d), "yours": self.set_up(d)} for d in out["deployments"]]
        return out

    def installations(self) -> dict:
        """The list the page chooses from: as the operator's, with only their repositories in it."""
        found = self.missions.repositories()
        rows = []
        for i in found.get("installations") or []:
            mine = [r for r in i["repositories"] if (i["installation"], r["repository"].lower()) in self.repositories]
            if mine:
                rows.append({**i, "repositories": mine})
        return {**found, "installations": rows}

    def inspect(self, installation, repository: str) -> dict:
        self._prove(installation, repository)
        return self._qa.inspect(installation, repository)

    def board(self) -> dict:
        """Results name pull requests, so they need the proof itself, not only an old deployment."""
        return self._qa.board({n for n, r in self.records().items() if self._proved(r)})

    def live(self, progress: dict, steps: dict) -> dict:
        """What is running, as the page reads it: their lanes, and the refusals that are theirs or everybody's."""
        on = {n for n, r in self.records().items() if self._proved(r)} if self.channel is not None else set()

        def runs(r):
            return {k: r.get(k) for k in ("run_id", "status", "received", "started")} | {
                "lanes": [x for x in r.get("lanes") or [] if str(x.get("repo")).lower() in on]}

        def visible(s):
            named = _REPO_FIRST.match(s.get("reason") or "")
            if s.get("repo") or named:
                return str(s.get("repo") or named[1]).lower() in on and (not named or named[1].lower() in on)
            return s.get("stage") == "Can’t start"
        out = {"qa_progress": {**progress}, "qa_events": {**steps}}
        if "runs" in progress:
            out["qa_progress"]["runs"] = [runs(r) for r in progress["runs"] if str(r.get("run_id")).endswith("-qa-deployed")]
        if "steps" in steps:
            out["qa_events"]["steps"] = [{k: s.get(k) for k in ("run_id", "stage", "reason", "at")} for s in steps["steps"]
                                         if str(s.get("run_id")).endswith("-qa-deployed") and visible(s)]
        return out

    # -- changing ----------------------------------------------------------------
    def _start(self, send) -> dict:
        """Send an order that spends. Nothing else changes a deployment between the look at their switch
        and the order being in force: a switch-off that comes meanwhile waits for it (``pause_workspace``)
        and then finds it. It is also looked at again afterwards, so nobody is told QA started when it didn't."""
        with self._qa.changing():
            self._paid()
            self._reaches(self._again())            # access that ended since this request began
            done = send()
            if self.may_spend:
                return done
            try:
                left = pause_workspace(self._qa, self.workspace, "administrator")["failed"]
            except DeployError as exc:
                left = [{"error": str(exc)}]
        if left:
            raise DeployError("QA was switched off for your account just now, and pausing it wasn't confirmed: "
                              + left[0]["error"] + ". Press Pause to stop it.", 502)
        raise DeployError(NOT_ON, 403)

    def deploy(self, items, confirm, actor: str = "") -> dict:
        self._paid()
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict):
                raise DeployError("Choose a repository.", 400)
            self._prove(it.get("installation"), it.get("repository"))
            if it.get("mode") != "review":
                raise DeployError(REVIEW_ONLY, 403)

        def send():
            now = self._qa.records(fresh=True)
            for it in items if isinstance(items, list) else []:
                self._prove(it["installation"], it["repository"])
                rec = now.get(str(it["repository"]).lower())
                if rec is not None and rec["state"] != "removed" and not self.set_up(rec):
                    raise DeployError(f"{rec['repository']}: {OTHERS}", 409)
            return self._qa.deploy(items, confirm, self.workspace, workspace=self.workspace, people=self._people())
        return self._start(send)

    def set_state(self, repository, state: str, actor: str = "", seen: float | None = None) -> dict:
        self._ready()
        rec = self.records(fresh=True).get(str(repository or "").lower())
        if rec is None or rec["state"] == "removed":
            raise DeployError("QA isn't deployed on that repository.", 404)
        if state in ("paused", "removed"):
            return self._qa.set_state(rec["repository"], state, self.workspace, seen)

        def send():
            rec = self.records(fresh=True).get(str(repository).lower()) or {"state": "removed"}
            if rec["state"] == "removed":
                raise DeployError("QA isn't deployed on that repository.", 404)
            self._prove(rec["installation"], rec["repository"])
            if not self.set_up(rec):
                raise DeployError(OTHERS, 409)
            if rec["mode"] != "review":
                raise DeployError(REVIEW_ONLY, 403)
            return self._qa.set_state(rec["repository"], state, self.workspace, seen, self._people())
        return self._start(send)

    def run_now(self) -> dict:
        self._paid()
        if not any(r["state"] == "on" and self._proved(r) for r in self.records(fresh=True).values()):
            raise DeployError("QA isn't running on any of your repositories.")
        # It wakes one run for everybody, so one customer can't keep it busy.
        if not self._qa.once_in(AGAIN_S, self.workspace):
            raise DeployError("QA was told to look less than a minute ago. Give it a moment.", 429)
        return self._qa.run_now()


def pause_workspace(qa, workspace: str, actor: str) -> dict:
    """Paid work was switched off for a customer, or they left: everything they deployed stops.
    Raises when a pause can't be sent, so nobody is told it stopped when it didn't."""
    done = {"sent": [], "failed": []}
    if not WORKSPACE.fullmatch(workspace or "") or qa.channel is None:
        if why := qa.cut_off():
            raise DeployError(why, 503)
        return done
    with qa.changing():                          # an order that is being sent now is in force, or refused, first
        for name, rec in qa.records(fresh=True).items():
            if rec.get("workspace") == workspace and rec["state"] == "on":
                one = qa.set_state(name, "paused", actor)
                done["sent"] += one["sent"]
                done["failed"] += one["failed"]
    return done


def stop_lapsed(workspaces, qa, asked: dict) -> list[str]:
    """Pause QA that a customer deployed on a repository nobody in their workspace administers any more.
    GitHub is asked about each deployment at once and then ``ADMIN_S`` after each clear answer. While it gives none,
    nothing is stopped: it is asked again at the next look, and then after longer and longer, up to ``ADMIN_S``. A pause
    that couldn't be sent is tried at every look. ``asked`` remembers when each is next due, and the last wait."""
    stopped, now, live = [], qa.clock(), set()
    for name, rec in qa.records(fresh=True).items():
        if not rec.get("workspace") or rec["state"] != "on":
            continue
        key = (name, rec["workspace"], rec["issued_at"])
        live.add(key)
        due, waited = asked.get(key, (now, None))
        if now < due <= now + ADMIN_S:
            continue
        lost = False
        try:
            since = workspaces.clock()
            here, named = workspaces.github_accounts(rec["workspace"]), {who for who, _ in rec.get("people") or ()}
            ask = partial(qa.administers, rec)
            # Each run asks about the accounts the order names, so the order stands only while one of those does.
            if not anybody(ask, [a for a in here if a[0] in named]):
                others = anybody(ask, [a for a in here if a[0] not in named])      # they may start it again
                lost = True
                with qa.changing():                                 # no order of theirs comes in between
                    if not others and not workspaces.lapsed(rec["workspace"], name, since):     # first, so that it can't be resumed
                        continue                                    # proved again meanwhile: asked again at the next look
                    last = qa.records(fresh=True).get(name) or rec  # they may have changed it while GitHub was asked
                    if last.get("workspace") != rec["workspace"] or last["state"] != "on":
                        continue
                    if others and last["issued_at"] != rec["issued_at"]:
                        continue                                    # a new order, which may name them: asked at the next look
                    qa.barred.add((name, last["issued_at"]))        # never woken for again, even if the pause can't be sent
                    if qa.set_state(name, "paused", "administrator")["failed"]:
                        continue
                stopped.append(name)
            else:
                qa.barred.discard((name, rec["issued_at"]))
            asked[key] = now + ADMIN_S, None
        except Exception as exc:  # noqa: BLE001  one repository's trouble never hides another's
            wait = 0 if lost or waited is None else min(ADMIN_S, max(2 * WATCH_S, 2 * waited))
            asked[key] = now + wait, wait
            logging.getLogger("ledgerslab").warning("who administers a customer's repository couldn't be checked: %s", type(exc).__name__)
    for key in set(asked) - live:
        del asked[key]
    return stopped


def watch(qa, workspaces) -> None:
    """Called once for each host, when it is made: before every look for work it stops what customers may
    no longer start. ``workspaces`` is called each time, because the sign-in is set up after the host."""
    asked: dict = {}

    def look() -> None:
        if workspaces() is not None:
            stop_lapsed(workspaces(), qa, asked)
    qa.before_look.append(look)


def follow(workspaces, qa) -> None:
    """Stop a customer's QA when their agents are switched off or they lose access. ``qa`` is called
    for the host's deployments each time."""
    from .workspaces import WorkspaceError

    def changed(workspace: str, what: str) -> None:
        if qa() is None or what not in ("removed", "agents") or (what == "agents" and workspaces.may_run(workspace)):
            return
        try:
            failed = pause_workspace(qa(), workspace, "administrator")["failed"]
        except DeployError as exc:
            failed = [{"error": str(exc)}]
        if failed:
            raise WorkspaceError("Saved, but this customer's QA may still be running: " + failed[0]["error"])
    workspaces.changed.append(changed)
