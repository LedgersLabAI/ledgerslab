"""Starting the agents on a connected repository by asking (docs/multi-tenant.md).

"Work on issue 12 of acme/app", "start the next job on acme/app", "stop the job on acme/app",
"how is the job on acme/app going?". A job is a mission with one issue: the same signed approval,
runner, reviews and caps as *Go* on the Missions page. Asked in words, Quadrahelm finds the
repository, makes every check *Go* makes, and proposes one job with the most it can spend.
Nothing is sent until the operator confirms, and then only exactly what was shown.

Like QA by asking (``jarvis_qa``), this is matched before the language model: it costs nothing,
works when no model answers, and no model is told which repositories are connected. A name that
fits no connected repository returns None, so other sentences are answered as before.
"""
from __future__ import annotations

import logging
import re

from .jarvis_qa import (_FULL, _MONEY, _NUMBERS, _WORD, ACTOR, LEAD, LIMITED, NOT_NOW, _and, _around, _limits, _meant,
                        _plain, _refresh, _said, _shared, _usd)
from .qa_deploy import LEDGERSLAB_REPOS

log = logging.getLogger("ledgerslab.jarvis.jobs")

LOGGED = {"job_start": "Start a job on a connected repository", "job_stop": "Stop a job on a connected repository"}
NEEDS_ISSUE = ("The agents build from an issue that a person wrote on GitHub, and I can't write one on {repo} for you yet. "
               "Add it there, then say “work on issue” with its number and “of {repo}”.")

_THE = r"(?:(?:the|a|an|another|my|our|your|that|this)\s+)*"
_ITEM = r"(?:git ?hub\s+)?(?:issue|task|ticket|job)"
_ISSUE = r"(?:" + _ITEM + r"\s*(?:number\s+)?#?|number\s+|#)\s*(?P<number>[0-9]{1,7})\b" + _MONEY
_PULL = r"(?:pull request|pr)\s*(?:number\s+)?#?\s*(?P<number>[0-9]{1,7})\b"
_ON = r"\s+(?:on|of|in|for|from|at)\s+(?P<name>.+)"
_AGENTS = r"(?:the\s+|your\s+|some\s+|our\s+)?(?:agents?|team|workforce|ais?)\s+"
_DO = (r"(?:(?:have|let|get|ask|tell|put|set|send)\s+" + _AGENTS + r"(?:to\s+|on\s+)?)?"
       r"(?:start(?:ing)?\s+(?:to\s+)?(?:work(?:ing)?\s+on|build(?:ing)?|fix(?:ing)?)|(?:work|get going|get started|start)(?:ing)?\s+on|"
       r"start|build(?:ing)?|do|fix(?:ing)?|implement|pick up|take on|take|tackle|begin|run|kick off|launch)\s+")
_PUT = r"(?:put|set|send|get)\s+" + _AGENTS + r"(?:to\s+work\s+)?(?:on|to)\s+"
ONE = (re.compile(r"\b(?:" + _DO + "|" + _PUT + ")" + _THE + _ISSUE + _ON, re.I),
       re.compile(r"\b(?:" + _DO + "|" + _PUT + ")" + _THE + r"(?P<name>[\w.-]+(?:/[\w.-]+)?(?:\s+[\w.-]+){0,3}?)(?:['’]s)?[\s,]*" + _ISSUE, re.I))
PULL = re.compile(r"\b(?:" + _DO + "|" + _PUT + ")" + _THE + _PULL + _ON, re.I)
_WORKING = r"(?:work(?:ing)?|build(?:ing)?|coding|development|developing)"
NEXT = (re.compile(r"\b(?:" + _DO + "|" + _PUT + ")" + _THE + r"(?:(?:next|first|new|ready)\s+)*(?:" + _ITEM + r"|piece of work|thing)" + _ON, re.I),
        re.compile(r"\b(?:start|begin|continue|carry on|get on with|get|keep)\s+(?:the\s+)?(?:" + _AGENTS + r")?(?:to\s+)?(?:with\s+)?" + _WORKING + r"\s+(?:on|in|for)\s+(?P<name>.+)", re.I),
        re.compile(r"\b(?:have|let|ask|tell|put|set|send|get)\s+" + _AGENTS + r"(?:to\s+)?(?:(?:work|build)(?:ing)?\s+)?(?:on|in|to)\s+(?P<name>.+)", re.I))
_HALT = r"\b(?:stop|cancel|halt|end|abort|pause)\s+"
STOP = (re.compile(_HALT + r"(?:work(?:ing)?\s+on\s+|building\s+)?" + _THE + r"(?:work\s+on\s+)?" + _ISSUE + _ON, re.I),
        re.compile(_HALT + r"(?:(?:the|all|any|every|my|our|your|current|running)\s+)*(?:jobs?|missions?|tasks?|builds?|" + _WORKING + r")" + _ON, re.I))
STATUS = re.compile(r"(?:\bhow(?:['’]s|\s+(?:is|are|far))|\bwhat(?:['’]s|\s+is)|\bwhere(?:['’]s|\s+(?:is|are))|\bcheck(?:\s+(?:on|up on))?|\b(?:is|are|has|have)\b|\bshow me)\s+"
                    r"[^.?!/]{0,40}?\b(?:jobs?|missions?|work|builds?|agents|(?:issue|task)\s*#?(?P<number>[0-9]{1,7}))" + _ON, re.I)
_TAIL = re.compile(r"\s+(?:going|doing|getting on|coming along|progressing|running|finished|done|ready|yet|now|so far|at the moment|along|up to)\b.*$", re.I)
# New work in words. It counts only for a whole name, because "the website" may be about this project.
NEW = (re.compile(r"^(?:create|add|open|raise|file|write|make|give|start|assign)\s+" + _THE + r"(?:new\s+)?(?:" + _ITEM + r"|feature|bug)\s+(?:on|for|in|to)\s+"
                  r"(?P<name>[\w.-]+(?:/[\w.-]*\w)?(?:\s+[\w.-]+){0,3}?)\s*(?:[:,]|\s-|\bto\b)\s*\S", re.I),
       re.compile(r"^(?:build|add|make|create|write|implement|fix|change|improve|update|refactor|redesign)\s+(?!.*:).{3,200}?\s+(?:in|on|to|for|into)\s+" + _THE
                  + r"(?P<name>" + _FULL.pattern + r")(?:\s+repo(?:sitory)?)?\s*[.!?]*$", re.I))
_POLITE = re.compile(r"^(?:(?:please|ok(?:ay)?|hey|now|so|and|then|can|could|would|will|you|i['’]?d|i|want|like|to|let['’]?s)[\s,]+)*", re.I)
_SPELT = re.compile(r"(\b" + _ITEM + r"\s+(?:number\s+)?)(" + "|".join(_NUMBERS) + r")\b(?!(?:[\s,&-]|\band\b)+" + _WORD + r"\b)", re.I)
SEVERAL = re.compile(r"\b(?:" + _DO + "|" + _PUT + ")" + _THE + _ITEM + r"s?\s*#?[0-9]{1,7}(?:[\s,&-]|\band\b|\bor\b|\bto\b)+(?:" + _ITEM + r"\s*)?#?[0-9]{1,7}\b[^.?!]{0,40}?" + _ON, re.I)


def understood(text: str, new_words: bool = False) -> dict | None:
    """What was asked, or None when it isn't about this. No reads. ``new_words`` marks a message that
    carries the words of a new task: only the repository it is for is looked at then."""
    text = _SPELT.sub(lambda m: m[1] + _NUMBERS[m[2].lower()], text.strip())
    bare = text[_POLITE.match(text).end():]
    if new := next((m for p in NEW if (m := p.search(bare))), None):
        return {"do": "new", "name": _said(new["name"]), "text": text, "whole": True}
    order = lambda p: (m := p.search(text)) and LEAD.search(text[:m.start()]) and m  # noqa: E731

    def made(do, m):
        name = _said(_TAIL.sub("", m["name"]) if do == "status" else m["name"])
        asked = {"do": do, "name": name, "text": _around(text, name),
                 "number": int(m["number"]) if m.groupdict().get("number") else None}
        return asked if name and (do == "status" or not NOT_NOW.search(asked["text"])) else None
    if new_words:
        # "Start a task on acme/app", and nothing more: the next one that is ready.
        m = re.fullmatch(r"(?:start|run|begin)\s+" + _THE + r"(?:(?:new|next)\s+)*(?:task|issue)\s+(?:on|for|in)\s+(?P<name>\S+?)[.!?]*", bare, re.I)
        return made("next", m) if m else None
    for do, patterns in (("several", (SEVERAL,)), ("stop", STOP), ("one", ONE), ("pull", (PULL,)), ("next", NEXT)):
        if m := next((m for p in patterns if (m := order(p))), None):
            return made(do, m)
    return made("status", m) if (m := STATUS.search(text)) else None


def answer(jarvis, text: str, can_write: bool, ui, propose, out: dict, new_words: bool = False) -> dict | None:
    """The reply, or None to let the message go on as before."""
    asked = understood(text, new_words)
    missions = getattr(jarvis, "missions", None)
    if asked is None or missions is None or missions.app is None:
        return None
    full = bool(_FULL.fullmatch(asked["name"]))
    if asked["name"].lower() in LEDGERSLAB_REPOS:
        return None                          # its own tasks have their own orders

    def say(reply):
        out["reply"] = reply
        return out
    if not can_write:
        # The same words whether or not it is connected.
        return say("I'm afraid you need to be signed in as the administrator for me to do that.") if full else None
    hits = _meant(asked, _shared(jarvis, None))
    if full and not hits and _refresh(jarvis, None):
        hits = _meant(asked, _shared(jarvis, None))
    if asked.get("whole") and not full:
        hits = [r for r in hits if _plain(r["repository"].split("/", 1)[1]) == _plain(asked["name"])]
    hits = [r for r in hits if r["repository"].lower() not in LEDGERSLAB_REPOS]
    if not hits:
        if not full:
            return None
        ui("section", section="projects")
        return say(f"GitHub doesn't share a repository called {asked['name'][:60]} with me. I've opened Projects: connect it there, then ask me again.")
    if len(hits) > 1:
        names = [r["repository"] for r in hits]
        return say((f"I can see {_and(names, 'and')}. " if len(names) <= 3 else f"{len(names)} repositories fit that name. ")
                   + "Say it again with the full name of the one you mean.")
    repo, iid = hits[0]["repository"], hits[0]["installation"]
    try:
        return _go(jarvis, asked, repo, iid, say, ui, propose)
    except Exception as exc:  # noqa: BLE001
        return say(f"Nothing was started or stopped on {repo}. " + _why(exc, asked, ui))


def _why(exc, asked, ui) -> str:
    """A refusal in words, and the page where it changes."""
    from .github_app import AppAuthError
    from .jarvis_missions import MissionsError, NotReady, TenantError
    if isinstance(exc, NotReady):
        ui("section", section="projects")
        return f"{exc} I've opened Projects, where you can do that."
    if isinstance(exc, (MissionsError, TenantError)):
        return str(exc)
    if isinstance(exc, AppAuthError) and "404" in str(exc) and asked.get("number"):
        return f"I can't find issue {asked['number']} there."
    log.warning("job not read: %s", type(exc).__name__)
    return "GitHub didn't answer just now. Please try again in a minute."


def _go(jarvis, asked, repo, iid, say, ui, propose):
    missions, do, number = jarvis.missions, asked["do"], asked.get("number")
    if do == "new":
        return say(NEEDS_ISSUE.format(repo=repo))
    if do == "several":
        return say(f"I start one job at a time, so each has its own limit. Nothing was started. Say “work on issue” with one number, and “of {repo}”.")
    if do == "pull":
        return say(f"The agents build from issues. To have pull request {number} checked, say “run QA on pull request {number} of {repo}”.")
    if do == "status":
        return say(_status(missions, iid, repo, number))
    if do == "stop":
        busy = missions.running(iid, repo)
        chosen = {m for n, m in busy.items() if number in (None, n)}
        if not chosen:
            return say(f"No job is running on {repo}" + (f" for issue {number}." if number else "."))
        issues = sorted(n for n, m in busy.items() if m in chosen)
        return propose({"kind": "job_stop", "repository": repo, "installation": iid, "missions": sorted(chosen)},
                       f"This stops the work on {repo}, {_issues(issues)}. A stopped job can't be resumed, only started again. "
                       "Pull requests it already opened stay open.")
    if why := _halted(jarvis, ui):
        return say(why)
    try:
        each, week = _limits(asked["text"]) if LIMITED.search(asked["text"]) or re.search(r"[$¢£€]|\b(?:dollars?|cents?)\b", asked["text"], re.I) else (None, None)
    except ValueError as exc:
        return say(f"{exc}, so nothing was started. Say it in dollars, such as “at most $5”.")
    if week is not None:
        ui("section", section="projects")
        return say("A project's weekly budget is set on its page, which I've opened. Here you can give a limit for the one job.")
    if each is not None and each <= 0:
        return say("The limit for a job must be more than $0. How much may it spend?")
    _refresh(jarvis, None)
    offer = missions.offer_job(iid, repo, number, each)
    [task] = offer["agreed"]["tasks"]
    cap, weekly = task["cap_usd"], offer["agreed"]["weekly_usd"]
    title = _title(offer["titles"].get(task["issue"]))
    lower = f" {_usd(each)} is above the most one job may spend, so it stays at {_usd(cap)}." if each and each > cap else ""
    return propose({"kind": "job_start", "offer": offer},
                   (f"This starts one job on {repo}: issue {task['issue']}" if number else
                    f"The next job that is ready on {repo} is issue {task['issue']}") + f", “{title}”. One AI builds it, others "
                   f"check it, and you merge it. It can spend at most {_usd(cap)}, "
                   f"inside the project's {_usd(weekly)} a week.{lower}")


def _issues(numbers) -> str:
    return ("issue " if len(numbers) == 1 else "issues ") + _and([str(n) for n in numbers])


def _title(title) -> str:
    title = re.sub(r"\s+", " ", str(title or "no title")).strip()
    return title if len(title) <= 100 else title[:99].rstrip() + "…"


def _status(missions, iid, repo, number) -> str:
    """Where the jobs on a repository stand, read from GitHub and the runner's own record."""
    rows, seen = [], set()
    for mid in dict.fromkeys(missions.running(iid, repo).values()):
        for p in (missions.get(iid, mid) or {}).get("progress") or []:
            if p["issue"] not in seen and number in (None, p["issue"]):
                seen.add(p["issue"])
                rows.append(p)
    if not rows:
        return f"No job is running on {repo}" + (f" for issue {number}." if number else ".")
    live = [p for p in rows if p["status"] not in ("merged", "closed")]
    if not live:
        return f"Nothing is running on {repo} now. The latest work, {_issues(sorted(p['issue'] for p in rows)[-3:])}, is done."
    parts = []
    for p in live[:3]:
        now = "GitHub couldn't be read just now" if p["status"] == "unknown" else p.get("now") or "no news yet"
        spent = f", {_usd(p['spend_usd'])} spent so far" if p.get("spend_usd") else ""
        pr = f" (pull request {p['pr']['number']})" if p.get("pr") else ""
        parts.append(f"Issue {p['issue']}{pr}: {now}{spent}.")
    more = f" And {len(live) - 3} more, on the Missions page." if len(live) > 3 else ""
    return f"On {repo}. " + " ".join(parts) + more


def _halted(jarvis, ui) -> str:
    if not jarvis.stop_switch()["on"]:
        return ""
    ui("section", section="admin")
    return "The kill switch is on, so no job can start. I've opened the Control Centre: press Resume development there, then ask me again."


def mission_offer(jarvis, planned: dict) -> tuple[dict | None, str]:
    """The start of a mission that was just planned, to propose, or why it can't start yet."""
    from .jarvis_missions import MissionsError, TenantError
    missions = jarvis.missions
    if missions.executor is None or jarvis.stop_switch()["on"]:
        return None, ""
    try:
        offer = missions.offer_mission(planned["installation"], planned["mission"])
    except (MissionsError, TenantError) as exc:
        return None, f"It can't start yet. {exc}"
    except Exception as exc:  # noqa: BLE001  the plan itself stands
        log.warning("mission start not checked: %s", type(exc).__name__)
        return None, ""
    tasks = offer["agreed"]["tasks"]
    left = len(offer["skipped"])
    says = (f"Starting it now builds {_issues([t['issue'] for t in tasks])}, and can spend at most {_usd(sum(t['cap_usd'] for t in tasks))}, "
            f"inside the project's {_usd(offer['agreed']['weekly_usd'])} a week. You merge each pull request."
            + (f" {left} of the plan's tasks can't be built by the agents, so {'it is' if left == 1 else 'they are'} left out." if left else ""))
    return {"kind": "job_start", "offer": offer, "says": says}, ""


def carry_out(jarvis, action: dict) -> dict:
    """The confirmed order: exactly what was shown, or nothing."""
    missions = jarvis.missions
    quiet = lambda *a, **kw: None  # noqa: E731
    try:
        if action["kind"] == "job_start":
            if _halted(jarvis, quiet):
                return {"ok": False, "message": "The kill switch is on, so nothing was started."}
            offer = action["offer"]
            done = missions.start_offered(offer, ACTOR)
            issues, repo = [t["issue"] for t in offer["agreed"]["tasks"]], offer["repository"]
            return {"ok": True, "repository": repo, "mission": done["mission"],
                    "message": f"Approved and sent: {_issues(issues)} on {repo}. The runner looks for approved work every hour, so it "
                               f"usually starts within the hour. Ask “how is the job on {repo} going?” at any time."}
        for at, mission in enumerate(action["missions"]):
            try:
                missions.stop(action["installation"], mission, ACTOR)
            except Exception as exc:  # noqa: BLE001
                if not at:
                    raise
                log.warning("job stop failed: %s", type(exc).__name__)
                return {"ok": False, "message": f"Only some of the work on {action['repository']} was stopped. Ask me again to stop the rest."}
        return {"ok": True, "message": f"Stopped on {action['repository']}. A step that is running now ends at its next check."}
    except Exception as exc:  # noqa: BLE001
        from .jarvis_missions import MissionsError, TenantError
        if isinstance(exc, (MissionsError, TenantError)):
            return {"ok": False, "message": f"Not done. {exc}"}
        log.warning("job order failed: %s", type(exc).__name__)
        return {"ok": False, "message": "I couldn't confirm that with GitHub. Look at the Missions page before you try again."}
