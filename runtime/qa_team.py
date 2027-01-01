"""Quadrahelm QA as a team: a large change is split into parts, and models from
several vendors review the parts at the same time.

Off unless ``LEDGERSLAB_QA_TEAM=on`` (``Context.team``). A change whose diff is
no longer than ``TEAM_FROM`` characters is still read whole by one reviewer.

Nothing is left unread: every line of the diff is in exactly one part, and one
more reviewer checks how the parts fit together, from an outline of what changed
in all of them. The result passes only when every part and that check pass. What
the parts report is joined by fixed rules, not by a model.

The single review's rules hold for every part: no author or fixer of the change
reviews it, the stop switches and administrator controls are read before every
request, and all parts together stay inside the pull request's one limit (what a
request in flight could cost is held until its answer is counted). A vendor that
fails is left out and only its part goes to another; until a vendor has answered
once it gets one part at a time, so one that is down or slow costs one request, not
several. One failure puts it behind the others; ``MISSES`` end its part in this
review. At most ``MAX_VENDORS`` take part and one independent vendor is left free to
fix what they find, unless a part could otherwise not be read at all.

When not every part could be read, no verdict is given. The parts that were read
are signed, so a later pass on the same head goes on from them.
"""
from __future__ import annotations

import hashlib
import re
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, replace

from . import qa, qa_progress

TEAM_FROM = 30_000          # a diff longer than this is reviewed by a team
PART_CHARS = 25_000         # the diff one reviewer reads; one hunk is never cut in two
MAX_PARTS = 8               # beyond it the parts grow instead, so all are always read
MAX_VENDORS = 3
MISSES = 2                  # outages after which a vendor is not asked again in this review
PART_CONTEXT = 40_000       # changed files shown whole to the reviewer of a part
OUTLINE_CHARS = 12_000
FIT = "fit"                 # the part that checks how the others fit together
HUNK = re.compile(r"(?m)^(?=@@ )")
# The changed lines other files can depend on: what is defined, exported or imported.
OUTWARD = re.compile(r"^[+-]\s*(?:@\w|(?:async\s+)?def\s|class\s|(?:export\s+)?(?:default\s+)?(?:async\s+)?function\b|"
                     r"export\s|import\s|from\s+\S+\s+import\s|(?:const|let|var)\s+\w+\s*=|[A-Z][A-Z0-9_]{2,}\s*[:=])")

PART_NOTE = """YOU ARE ONE OF SEVERAL REVIEWERS. This change is large, so its diff was split between independent reviewers who work at the same time. You have part {key} of {count}. Review every line of the diff you are given. The outline at the end shows what changed in the other parts: use it to check that your part fits them, but do not report that their code is missing or was not shown to you.
- Acceptance criteria: answer "met" or "not met" only from what you can see in your part; otherwise answer "unclear", which counts as "another reviewer answers this" and is no reason for "changes".
- Previous findings: leave out any that your part cannot settle."""

FIT_NOTE = """YOU ARE ONE OF SEVERAL REVIEWERS. This change is large, so its diff was split between independent reviewers who work at the same time and read every line of it. You do not have the diff. You have the outline of the whole change: every changed file, and the changed lines that define, export or import something. Look only for problems BETWEEN files: a caller that does not match what it calls, a name removed or renamed in one place only, two parts that do the same thing differently, a stated requirement that no file seems to cover, code with no test file. Do not report that code was not shown to you.
- Acceptance criteria: answer "not met" only when the outline shows it; otherwise "unclear", which counts as "another reviewer answers this" and is no reason for "changes".
- Previous findings: leave out any that the outline cannot settle."""


def wanted(ctx, m: dict) -> bool:
    """A one-off round compares single reviewers, so it never uses a team."""
    return bool(ctx.team) and not ctx.once and len(m["diff"]) > TEAM_FROM


# ------------------------------------------------------------------ parts ---

def _pieces(f: dict, size: int) -> list[str]:
    """One file's patch, cut between hunks when it is longer than ``size``. Each hunk
    keeps its own header, so line numbers stay those of the new version."""
    pieces: list[str] = []
    for hunk in [h for h in HUNK.split(f["patch"]) if h]:
        if pieces and len(pieces[-1]) + len(hunk) <= size:
            pieces[-1] += hunk
        else:
            pieces.append(hunk)
    return pieces


def _family(name: str) -> str:
    """Puts a file next to its test: ``runtime/qa.py`` and ``tests/test_qa.py``."""
    stem = name.rsplit("/", 1)[-1].split(".")[0].lower()
    return re.sub(r"^test_|_test$", "", stem)


def split(files: list) -> list[dict]:
    """The diff in parts, every hunk of every file in exactly one."""
    shown = [f for f in files if f.get("patch")]
    total = sum(len(f["patch"]) for f in shown)
    size = max(PART_CHARS, -(-total // MAX_PARTS))
    while True:
        parts: list[dict] = []
        for f in sorted(shown, key=lambda f: (_family(f["filename"]), f["filename"])):
            pieces = _pieces(f, size)
            for i, piece in enumerate(pieces, 1):
                of = f", piece {i} of {len(pieces)}" if len(pieces) > 1 else ""
                text = f"--- {f['filename']} ({f.get('status')}{of})\n{piece}"
                if not parts or parts[-1]["size"] + len(piece) > size:
                    parts.append({"names": [], "texts": [], "size": 0})
                part = parts[-1]
                part["texts"].append(text)
                part["size"] += len(piece)
                if f["filename"] not in part["names"]:
                    part["names"].append(f["filename"])
        if len(parts) <= MAX_PARTS:
            break
        size = size * 5 // 4         # uneven files left gaps: larger parts, never fewer lines
    return [{"key": str(i), "names": p["names"], "diff": "\n\n".join(p["texts"])}
            for i, p in enumerate(parts, 1)]


def outline(files: list, parts: list) -> str:
    """What changed in every file, for a reviewer who does not have its diff."""
    head, body, cut = [], [], False
    for f in files:
        where = [p["key"] for p in parts if f["filename"] in p["names"]]
        head.append(f"{f['filename']} ({f.get('status')}, +{f.get('additions', '?')} -{f.get('deletions', '?')}"
                    + (f", part {', '.join(where)}" if where else ", no text diff") + ")")
    room = OUTLINE_CHARS - len("\n".join(head))
    for f in files:
        lines = [ln[:160] for ln in (f.get("patch") or "").splitlines() if OUTWARD.match(ln)]
        if not lines:
            continue
        text = f"--- {f['filename']}\n" + "\n".join(lines)
        if len(text) > room:
            text, cut = text[:max(room, 0)], True
        room -= len(text) + 2
        if text:
            body.append(text)
    return ("FILES:\n" + "\n".join(head) + "\n\nCHANGED LINES THAT DEFINE, EXPORT OR IMPORT SOMETHING"
            + (" (cut short: not all are listed)" if cut else "") + ":\n" + "\n\n".join(body))


def plan(ctx, m: dict, head: str, previous: list) -> list[dict]:
    """Every part with what its reviewer is given, the check across the parts last."""
    parts = split(m["files"])
    shape = outline(m["files"], parts)
    contexts = dict(m.get("contexts") or {})
    named = {name for p in parts for name in p["names"]}
    for p in parts:
        shown, used = [], 0
        for name in p["names"]:
            if name not in contexts:
                contexts[name] = qa._content(ctx.gh, name, head)
            text = contexts[name]
            if text is None or used + len(text) > PART_CONTEXT:
                continue
            used += len(text)
            shown.append(f"=== {name} at {head[:7]} ===\n{text}")
        p["m"] = {**m, "names": p["names"], "diff": p["diff"] + "\n\nOUTLINE OF THE WHOLE CHANGE\n" + shape,
                  "context": "\n\n".join(shown)}
        # An item about a file goes to whoever reads that file, any other to everyone.
        p["previous"] = [i for i in previous if i.get("file") in p["names"] or i.get("file") not in named]
        p["note"] = PART_NOTE.format(key=p["key"], count=len(parts))
    if len(parts) > 1:
        parts.append({"key": FIT, "names": [], "note": FIT_NOTE,
                      "previous": [i for i in previous if i.get("file") not in named],
                      "m": {**m, "diff": "OUTLINE OF THE WHOLE CHANGE (not its diff)\n" + shape, "context": ""}})
    for p in parts:
        # What this part's answer is about; a saved answer counts only for exactly this.
        about = "\0".join([p["m"]["diff"], m["title"], m["body"], str(m["criteria"]),
                           *(str(i.get("id")) for i in p["previous"])])
        p["digest"] = hashlib.sha256(about.encode()).hexdigest()[:16]
    return parts


# ------------------------------------------------------------------ money ---

class _Purse:
    """The step's ``Spend``, shared by requests in flight at the same time."""

    def __init__(self, ctx, before: float, spend):
        self.limit, self.before, self.spend = ctx.per_pr_usd, before, spend
        self.held: dict = {}         # part -> the most its request in flight can cost
        self.lock = threading.RLock()

    def afford(self, key: str, reserve: float) -> None:
        with self.lock:
            self.held.pop(key, None)
            counted = self.before + self.spend.counted + sum(self.held.values())
            if counted >= self.limit or counted + reserve > self.limit + 1e-9:
                raise qa.LimitReached(f"${counted:.2f} already counts against or is held under the limit of "
                                      f"${self.limit:.2f}, and the next request could add up to ${reserve:.2f}")
            self.held[key] = reserve

    def drop(self, key: str) -> None:
        with self.lock:
            self.held.pop(key, None)


class _PartSpend:
    """One part's view of the shared spend, with the parts of ``qa.Spend`` a review uses."""

    def __init__(self, purse: _Purse, key: str):
        self.purse, self.key, self.last, self.sent = purse, key, 0.0, False

    @property
    def counted(self) -> float:
        with self.purse.lock:
            return self.purse.spend.counted + sum(v for k, v in self.purse.held.items() if k != self.key)

    def reserve(self, worst) -> float:
        return self.purse.spend.reserve(worst)

    def add(self, cost, worst=None) -> None:
        with self.purse.lock:
            self.purse.spend.add(cost, worst)
            self.last, self.sent = self.purse.spend.last, True
            self.purse.held.pop(self.key, None)

    def note(self, record: dict, remainder: bool = False) -> dict:
        with self.purse.lock:
            spend = self.purse.spend
            spend.posted = round(spend.posted + self.last, 4)
            record.update(reserve=spend.nonce, counted_usd=self.last, part=self.key)
        return record


# ------------------------------------------------------------------ answer ---

def _saved(history: list, head: str, parts: list, allowed: set) -> dict:
    """Parts read in an earlier pass on this very head, by a vendor still independent."""
    known = {(p["key"], p["digest"]): p["key"] for p in parts}
    out = {}
    for r in history:
        key = known.get((r.get("part"), r.get("digest")))
        if r.get("kind") != "part" or r.get("head") != head or key is None or r.get("qa_vendor") not in allowed:
            continue
        try:
            out[key] = qa.Review(**r["result"])
        except (KeyError, TypeError):
            continue
    return out


def _save(ctx, n: int, head: str, parts: list, answers: dict, spends: dict) -> None:
    """No verdict came of this step: sign what was read, so it is not paid for again."""
    for p in parts:
        if (key := p["key"]) not in spends or key not in answers:
            continue
        r = answers[key]
        result = asdict(r)
        for item in [*result["findings"], *result["previous"]]:
            for name in ("problem", "fix", "note"):
                if name in item:
                    item[name] = item[name][:qa.ITEM_TEXT]
        record = spends[key].note({"repo": ctx.gh.repo.lower(), "pr": n, "head": head, "kind": "part",
                                   "digest": p["digest"], "qa_vendor": r.vendor, "qa_model": r.model,
                                   "cost_usd": r.cost_usd, "result": result, "at": ctx.clock()})
        ctx.say(n, qa.fit(_part_lines(key, r), ["", qa.seal(ctx.secret, record)]))


def _part_lines(key: str, r: qa.Review) -> list:
    """What one part's reviewer said, for a person: without a verdict nothing else shows it."""
    safe = qa.safe
    lines = [f"**Quadrahelm QA: part {key} read.** `{safe(r.vendor)}` finished this part, but not every part could be "
             "read, so there is no verdict. A later pass on this head goes on from here."]
    if r.findings:
        lines += ["", "What this reviewer reported, not yet joined with the other parts:", "",
                  "| Severity | Where | Problem | Fix |", "|---|---|---|---|"]
        lines += [f"| {f['severity']} | " + (f"`{safe(f['file'])}`" + (f":{f['line']}" if f.get("line") else "")
                                             if f["file"] else "—")
                  + f" | {safe(f['problem'])} | {safe(f['fix'])} |" for f in r.findings]
    still = [f"- {safe(c['criterion'])}: {c['status']}. {safe(c['evidence'])}" for c in r.criteria if c["status"] == "not met"]
    still += [f"- `{i['id']}` still open: {safe(i['note'])}" for i in r.previous
              if i["status"] != "resolved" and i.get("note")]
    if still:
        lines += ["", "Not met or still open, as this reviewer sees it:", "", *still]
    if r.asked_for_changes and not _reasoned(r):
        lines += ["", "It asked for changes but gave no reason that blocks."]
    elif not r.findings and not still:
        lines += ["", "It reported no problems in this part."]
    return lines


def _reasoned(r: qa.Review) -> bool:
    """Whether this answer gives a reason that blocks: a finding, an unmet criterion, or an
    earlier blocking item it judged still open. An item it left to the others is no reason."""
    return (any(f["severity"] in qa.BLOCKING for f in r.findings)
            or any(c["status"] == "not met" for c in r.criteria)
            or any(i["status"] != "resolved" and i.get("note") and i["severity"] in qa.BLOCKING for i in r.previous))


def _objects(r: qa.Review) -> bool:
    """Whether this reviewer itself objects, with a reason or without."""
    return r.asked_for_changes or _reasoned(r)


def combine(m: dict, parts: list, answers: dict, previous: list, fresh: set) -> qa.Review:
    """One review from the parts' answers. It passes only if all of them pass; a criterion
    nobody confirmed and an earlier finding nobody closed both count against it."""
    reviews = [(p, answers[p["key"]]) for p in parts]
    findings, seen = [], set()
    for _, r in reviews:
        for f in r.findings:
            key = (f["file"], f["line"], f["problem"])
            if key not in seen:
                seen.add(key)
                findings.append({**f, "by": r.vendor})
    criteria, unmet = [], False
    for i, cid in enumerate(m.get("criteria_ids") or []):
        given = [r.criteria[i] for _, r in reviews]
        best = (next((c for c in given if c["status"] == "not met"), None)
                or next((c for c in given if c["status"] == "met"), None))
        if best is None:
            best = {**given[0], "status": "not met", "evidence": "No reviewer could confirm this from the change."}
        unmet = unmet or best["status"] == "not met"
        criteria.append(best)
    met = {c["criterion"] for c in criteria if c["status"] == "met"}
    checklist = []
    for item in previous:
        said = [i for _, r in reviews for i in r.previous if i["id"] == item["id"]]
        # An item left out comes back "unresolved" with no note: that reviewer did not judge it.
        against = [i for i in said if i["status"] != "resolved" and i.get("note")]
        closed = [i for i in said if i["status"] == "resolved"]
        checklist.append((against or closed or [{**item, "status": "unresolved", "note": "No reviewer settled it."}])[0])
    findings.sort(key=lambda f: qa.SEVERITIES.index(f["severity"]))
    blocking = (unmet or any(f["severity"] in qa.BLOCKING for f in findings)
                or any(i["status"] == "unresolved" and i["severity"] in qa.BLOCKING for i in checklist)
                or any(r.asked_for_changes for _, r in reviews))
    lead = reviews[-1][1]
    costs = [answers[k].cost_usd for k in fresh]
    out = qa.Review("changes" if blocking else "pass",
                    " ".join(f"[{'Across the parts' if p['key'] == FIT else 'Part ' + p['key']}] {r.summary}"
                             for p, r in reviews)[:3000],
                    findings[:qa.MAX_FINDINGS], checklist, criteria, lead.vendor, lead.model,
                    None if any(c is None for c in costs) else sum(costs))
    out.unexplained = any(r.asked_for_changes and not _reasoned(r) for _, r in reviews)
    out.team = [{"part": p["key"], "vendor": r.vendor, "model": r.model, "files": len(p["names"]), "digest": p.get("digest"),
                 "verdict": "changes" if _objects(r) else "pass"} for p, r in reviews]
    return out


def ask(ctx, pr: dict, m: dict, ci: str, lessons, known: bool, previous: list, excluded: set,
        prefer: str | None, head: str, counted: float, spend, history: list = ()):
    """``qa._ask`` for a large change: the same answer, limits and errors, from a team.
    None when some part could not be read by any vendor that may read it."""
    n = pr["number"]
    parts = plan(ctx, m, head, previous)
    allowed = [p for p in ctx.providers if p.vendor not in excluded]
    allowed.sort(key=lambda p: p.vendor != prefer)          # a stable sort: the rest keep their order
    if not allowed:
        return None
    most = max(1, min(MAX_VENDORS, len(allowed) - 1))
    answers = _saved(history, head, parts, {p.vendor for p in allowed})
    asked = {p["key"]: [r for r in history if r.get("head") == head and r.get("part") == p["key"]] for p in parts}
    tried = {key: qa._silent(ctx, seen) for key, seen in asked.items()}
    # Parts a vendor was only refused payment for: it may be asked again later, so they wait.
    owed = {key for key, seen in asked.items() if any(qa._refused_lately(ctx, r) for r in seen)}
    purse, spends, missed, given, proven, parked = _Purse(ctx, counted, spend), {}, {}, {}, set(), []
    unasked = set()                  # parts whose request was refused before it was sent
    waiting, running, stop = [p for p in parts if p["key"] not in answers], {}, None
    ended = 0                        # requests that have ended, each giving back what it held
    seats = {p["key"]: i for i, p in enumerate(parts)}

    def choose(part):
        """The next vendor for a part: one that has not failed here, then the least busy."""
        busy = [p.vendor for _, p, _ in running.values()]
        team = {r.vendor for r in answers.values()} | set(busy)
        able = [p for p in allowed if p.vendor not in tried[part["key"]] and missed.get(p.vendor, 0) < MISSES
                and (p.vendor in team or len(team) < most or not busy)
                and (p.vendor in proven or p.vendor not in busy)]
        return min(able, default=None, key=lambda p: (
            missed.get(p.vendor, 0), p.vendor not in team and len(team) >= most,
            busy.count(p.vendor), given.get(p.vendor, 0)))

    def one(part, provider, lane, purse_view):
        with qa_progress.lane(ctx.gh.repo, pr["number"], part["key"]) as shown:
            result = None
            try:
                result = qa._ask(lane, pr, part["m"], ci,
                                 lambda: "\n\n".join(t for t in (part["note"], lessons()) if t), known,
                                 part["previous"], set(), None, head, counted, purse_view)
                return result
            finally:                                 # one part is never a verdict on the pull request
                shown.end("not_finished" if result is None else "part_done")

    def dead(key) -> bool:
        """Every vendor that may read this part was asked, and none could be read."""
        return key not in answers and key not in unasked and all(p.vendor in tried[key] for p in allowed)

    failed = any(dead(key) for key in seats)       # known from an earlier pass: nothing is paid for
    qa_progress.update("Review", "Several models are reading its parts")
    with ThreadPoolExecutor(MAX_PARTS + 1, thread_name_prefix="qa-part") as pool:
        while True:
            held_back = []
            while waiting and stop is None and not failed:
                part = waiting.pop(0)
                provider = choose(part)
                if provider is None:
                    held_back.append(part)
                    continue
                key = part["key"]
                given[provider.vendor] = given.get(provider.vendor, 0) + 1
                lane = replace(ctx, providers=[provider], events=[])
                lane.afford = lambda _counted, reserve, key=key: purse.afford(key, reserve)
                view = _PartSpend(purse, key)
                running[pool.submit(one, part, provider, lane, view)] = (part, provider, (lane, view, ended))
            waiting = held_back + waiting
            if not running:
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                part, provider, (lane, view, before) = running.pop(future)
                key = part["key"]
                purse.drop(key)
                ctx.events.extend(lane.events)
                try:
                    result = future.result()
                except qa.LimitReached as exc:
                    # What the others held may be back already, or comes back when one of them ends.
                    # Only a request that ended adds to ``ended``, so a refused part is never retried for nothing.
                    if ended > before:
                        waiting.append(part)
                    elif running:
                        parked.append(part)
                    else:
                        stop = stop or exc
                    continue
                except qa.Deferred as exc:
                    if isinstance(exc, qa.NoCredit) or not lane.events:   # the key's limit, a stop, a budget, the end
                        stop = stop or exc
                        continue
                    missed[provider.vendor] = missed.get(provider.vendor, 0) + 1
                    if not view.sent:
                        unasked.add(key)
                    if any(e.get("payment") for e in lane.events):
                        owed.add(key)
                    result = None
                except Exception as exc:  # noqa: BLE001  the others are finished and signed first
                    stop = stop or exc
                    continue
                ended += 1
                waiting, parked = waiting + parked, []       # this one's money is counted: room again
                if result is None:
                    tried[key].add(provider.vendor)
                    if all(p.vendor in tried[key] or missed.get(p.vendor, 0) >= MISSES for p in allowed):
                        failed = True                        # no verdict can come of it: nothing more is paid for
                    waiting.append(part)
                else:
                    answers[key], spends[key] = result, view
                    proven.add(provider.vendor)
            waiting.sort(key=lambda p: seats[p["key"]])
    if stop is None and len(answers) == len(parts):
        return combine(m, parts, answers, previous, set(spends))
    _save(ctx, n, head, parts, answers, spends)
    if stop is not None:
        raise stop
    if any(dead(key) and key not in owed for key in seats):
        return None
    raise qa.Deferred("not every part could be read now; a later pass goes on with the rest")
