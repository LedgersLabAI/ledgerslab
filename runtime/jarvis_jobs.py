"""Long jobs by asking (docs/long-jobs.md): "watch example.com until it says "sold out"",
"read example.com in your browser", "what jobs are running", "stop job 3", "yes to job 3".

Matched before the language model, like QA by asking (``jarvis_qa.py``): it is free and works
when no model answers. Starting a job is a proposal that the operator confirms. Anything this
isn't sure about returns None and is answered as before.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from .jobs import HOURS, JobError, checked

_LEAD = r"(?:(?:please|now|ok(?:ay)?|and|then|so|(?:can|could|would|will) you|i(?:'d| would) like you to|i want you to)[\s,]+)*"
_SITE = r"(?P<url>(?:https?://)?[a-z0-9-]+(?:(?:\.|\s+dot\s+)[a-z0-9-]+)+(?::\d+)?(?:/\S*?)?)"
_COUNT = r"(?P<{0}>\d{{1,4}}|an?|one|two|three|four|five|six|eight|ten|twelve|fifteen|twenty|thirty)"
_NUMBERS = dict(zip("a an one two three four five six eight ten twelve fifteen twenty thirty".split(), (1, 1, 1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 30)))
_UNIT = {"minute": 1 / 60, "hour": 1, "day": 24, "week": 168}
_EVERY = re.compile(r"[\s,]+every\s+(?:" + _COUNT.format("n") + r"\s+)?(?P<unit>minute|hour|day)s?\b", re.I)
_FOR = re.compile(r"[\s,]+for\s+(?:the\s+next\s+|up to\s+)?" + _COUNT.format("n") + r"\s+(?P<unit>hour|day|week)s?\b", re.I)
WATCH = re.compile(_LEAD + r"(?:watch|monitor|keep an eye on|keep checking|check)\s+" + _SITE
                   + r"[\s,]+(?:until|till|and tell me when|and let me know when|for when)\s+(?:it\s+|the page\s+)?(?P<what>says|shows|mentions|has|changes)\s*(?P<until>.*)", re.I | re.S)
CHANGED = re.compile(_LEAD + r"(?:tell me|let me know)\s+(?:when|if)\s+" + _SITE + r"\s+(?P<what>says|shows|mentions|has|changes)\s*(?P<until>.*)", re.I | re.S)
READ = re.compile(_LEAD + r"(?:read|look at|open)\s+" + _SITE + r"\s+(?:in|with|using)\s+(?:your|its|quadrahelm's)(?:\s+own)?\s+browser[\s.!?]*", re.I)
STEPS = re.compile(_LEAD + r"(?:in|with|using)\s+your(?:\s+own)?\s+browser[\s,:]+(?:open|go to)\s+" + _SITE + r"[\s,;]+(?P<steps>(?:(?:and|then)[\s,]+)*(?:press|click|type|put|enter|choose|open)\b.+)", re.I | re.S)
LIST = re.compile(_LEAD + r"(?:(?:what|which)\s+(?:long\s+|browser\s+)?jobs\s+(?:are|have)\b.*|(?:show|list)\s+(?:me\s+)?(?:my|the|your|all)?\s*(?:long\s+|browser\s+|running\s+)*jobs"
                  r"|(?:how is|how's|what about|show me)\s+job\s+#?(?P<id>\d{1,7}).*)[\s.!?]*", re.I)
STOP = re.compile(_LEAD + r"(?:stop|cancel|end)\s+(?:the\s+)?job\s+(?:number\s+)?#?(?P<id>\d{1,7})[\s.!?]*", re.I)
YES_NO = re.compile(_LEAD + r"(?P<yes>yes|no)\s+(?:to|for)\s+job\s+(?:number\s+)?#?(?P<id>\d{1,7})[\s.!?]*", re.I)
_QUOTED = r"[\"“”']([^\"“”]{1,2000}?)[\"“”']"
_PRESS = re.compile(r"(?:press|click)(?:\s+on)?\s+" + _QUOTED, re.I)
_FILL = re.compile(r"(?:type|put|enter|choose)\s+" + _QUOTED + r"\s+(?:in|into|for|as|under)\s+(?:the\s+)?" + _QUOTED + r"(?:\s+box)?", re.I)
_OPEN = re.compile(r"open\s+(?P<url>https?://[^\s,;]+|[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s,;]*)?)", re.I)
_NEXT = re.compile(r"(?:[\s,;.]|\b(?:and|then)\b)*", re.I)

# For the language model's list of commands it may propose.
COMMANDS = ("watch SITE until it says \"WORDS\" every N minutes for N hours  (or: until it changes. Looks at a public web page in your own browser)",
            "read SITE in your own browser",
            "in your own browser, open SITE, press \"NAME\", type \"WORDS\" in \"BOX\"  (steps on a public website, never signing in or paying)")
OFF = "I can't run long jobs on this host yet. They need their own server, and switching it on is described in docs/long-jobs.md."


def _amount(m):
    n = (m["n"] or "1").lower()
    return _NUMBERS.get(n) or int(n)


def _steps(text):
    """The steps as said, or None when any part isn't understood: a job never leaves out a step quietly."""
    out, at = [], 0
    while True:
        at = _NEXT.match(text, at).end()
        if at >= len(text):
            return out or None
        if m := _PRESS.match(text, at):
            out.append({"do": "press", "label": m[1].strip()})
        elif m := _FILL.match(text, at):
            out.append({"do": "fill", "value": m[1], "label": m[2].strip()})
        elif m := _OPEN.match(text, at):
            out.append({"do": "open", "url": m["url"]})
        else:
            return None
        at = m.end()


def understood(text) -> dict | None:
    text = text.strip()
    for name, pattern in (("list", LIST), ("stop", STOP), ("answer", YES_NO)):
        if m := pattern.fullmatch(text):
            return {"do": name, "id": int(m["id"]) if m["id"] else None, **({"yes": m["yes"].lower() == "yes"} if name == "answer" else {})}
    site = lambda m: re.sub(r"\s+dot\s+", ".", m["url"], flags=re.I).rstrip(".,;")
    if m := READ.fullmatch(text):
        return {"do": "start", "kind": "read", "spec": {"url": site(m)}, "hours": None}
    if m := STEPS.fullmatch(text):
        return {"do": "start", "kind": "steps", "spec": {"url": site(m), "steps": _steps(m["steps"])}, "hours": None}
    if m := WATCH.fullmatch(text) or CHANGED.fullmatch(text):
        rest, spec, hours = " " + m["until"].strip(), {"url": site(m)}, None
        quoted = re.match(r"\s*" + _QUOTED, rest)
        words, after = (quoted[1], rest[quoted.end():]) if quoted else (None, rest)
        if every := _EVERY.search(after):
            spec["every"] = _amount(every) * {"minute": 1, "hour": 60, "day": 1440}[every["unit"].lower()]
        if lasts := _FOR.search(after):
            hours = _amount(lasts) * _UNIT[lasts["unit"].lower()]
        left = _FOR.sub("", _EVERY.sub("", after)).strip(" .!?,")
        if m["what"].lower() == "changes":
            if left or words:
                return None
        else:
            if words is not None and left or not (words or left):
                return None
            spec["until"] = (words or left).strip()
        return {"do": "start", "kind": "watch", "spec": spec, "hours": hours}
    return None


def _hours(n):
    return f"{n:g} hour{'' if n == 1 else 's'}"


def _told(job, now) -> str:
    about = f"Job {job['id']}, {job['title']}: "
    if job["state"] == "queued":
        return about + ("waiting for its server." if not job["started"] else "waiting to carry on after a restart.")
    if job["state"] == "waiting":
        return about + f"it's asking you: {job['question']['text']} Say “yes to job {job['id']}” or “no to job {job['id']}”."
    if job["state"] == "running":
        left = max(0, (job["started"] + job["hours"] * 3600 - now) / 3600)
        return about + ("stopping." if job["stopping"] else f"running. {job['note'] or 'It has just begun'}".rstrip(".") + f". Up to {_hours(round(left, 1))} left.")
    return about + f"{job['state']}. {job['result']}"


def answer(jarvis, text, can_write, propose, out, model=False) -> dict | None:
    """``model``: the words are the language model's, which also reads text written by others. It may only
    propose a job; it never answers a job's question for the operator, or stops one."""
    asked = understood(text)
    if asked is None or model and asked["do"] != "start":
        return None
    jobs = getattr(jarvis, "jobs", None)

    def say(reply):
        out["reply"] = reply
        return out

    if not can_write:                  # results and pictures can hold anything, so reading them is for the operator too
        return say("I'm afraid you need to be signed in as the administrator for me to do that.")
    if jobs is None:
        return say(OFF)
    if asked["do"] == "list":
        if asked["id"]:
            job = jobs.job(asked["id"])
            return say(_told(job, jobs.clock()) if job else f"There is no job {asked['id']}.")
        shown = jobs.jobs(5)
        here = "" if jobs.worker()["here"] else " The server that does them isn't answering just now."
        return say((" ".join(_told({**j, "result": j["result"][:200]}, jobs.clock()) for j in shown) or "There are no long jobs.") + here)
    if asked["do"] == "start":
        try:
            if asked["kind"] == "steps" and asked["spec"]["steps"] is None:
                return say("I didn't follow every step, so I haven't started. Put each name in quotes, such as: press “New invoice”, type “4500” in “Amount”.")
            spec = checked(asked["kind"], asked["spec"])
            usual, most = HOURS[asked["kind"]]
            hours = asked["hours"] or usual
            if hours > most:
                return say(f"That kind of job can take up to {_hours(most)}. Nothing was started.")
        except JobError as exc:
            return say(f"{exc}. Nothing was started.")
        host = urlsplit(spec["url"]).hostname
        if asked["kind"] == "watch":
            what = f"says “{spec['until']}”" if spec["until"] else "changes"
            title, summary = f"watch {host}", (f"This opens {spec['url']} in my own browser every {spec['every']:g} minutes for up to {_hours(hours)}, "
                                               f"and stops when the page {what}.")
        elif asked["kind"] == "read":
            title, summary = f"read {host}", f"This opens {spec['url']} in my own browser and tells you what the page says."
        else:
            told = [f"press “{s['label']}”" if s["do"] == "press" else f"type “{s['value'][:80]}” in “{s['label']}”" if s["do"] == "fill" else f"open {s['url']}"
                    for s in spec["steps"]]
            title, summary = f"{len(told)} steps on {host}", (f"This opens {spec['url']} in my own browser, then: {'; '.join(told)}. "
                                                              "I'll ask you again before I send or submit anything.")
        return propose({"kind": "job_start", "job": asked["kind"], "spec": spec, "hours": hours, "title": title}, summary + " It isn't signed in to anything.")
    job = jobs.job(asked["id"])
    if job is None:
        return say(f"There is no job {asked['id']}.")
    if asked["do"] == "stop":
        # Stopping is at once: it only ends work, and waiting for a yes would let it go on.
        return say(f"Stopping job {job['id']}, {job['title']}." if jobs.stop(job["id"]) else f"Job {job['id']} had already ended.")
    if job["state"] != "waiting":
        return say(f"Job {job['id']} isn't asking you anything.")
    if not jobs.answer(job["id"], job["question"]["id"], asked["yes"]):
        return say("That question has gone. Ask me how the job is.")
    return say(f"Told job {job['id']} {'yes' if asked['yes'] else 'no'}, to: {job['question']['text']}")


def carry_out(jarvis, action) -> dict:
    """The confirmed start. ``Jobs.start`` checks every part again."""
    if jarvis.jobs is None:
        return {"ok": False, "message": OFF}
    try:
        job = jarvis.jobs.start(action["job"], action["spec"], action["hours"], action["title"])
    except JobError as exc:
        return {"ok": False, "message": f"{exc}. Nothing was started."}
    late = "" if jarvis.jobs.worker()["here"] else " Its server isn't answering just now, so it will begin when that is back."
    return {"ok": True, "message": f"Job {job['id']} is on the list. Ask “how is job {job['id']}” at any time, or say “stop job {job['id']}”.{late}"}
