"""Collective memory: lessons the team has validated against real outcomes.

A lesson is not an agent's opinion. The runtime records a *candidate* lesson
only when an outcome supports it: an independent reviewer's finding that the
builder corrected, after which independent review, exact-head CI and the
staging merge all passed. A candidate is still model text derived from
untrusted content, so it is never shown to agents until a trusted human
confirms it with a thumbs-up reaction on the lesson's comment. Only then is
it *validated*. Findings that read as standing rules (add dependencies, skip
or weaken tests or CI, change permissions, secrets or budgets) are never
recorded at all: those decisions belong to humans.

Lessons are HMAC-signed comments by the runtime's own App on one issue
labelled ``ll-memory``. Anything else on that issue (other people's
comments, edited or unsigned text) is ignored, so the memory cannot be
poisoned through GitHub comments. Lessons are short, neutralised text and are
given to agents as advisory context below the binding engineering rules; they
can never change those rules, permissions or budgets.

Every lesson has a stable reference (``L-`` and twelve characters), taken from
its signed content, so a lesson recorded before references existed has one too.
A lesson is never edited or deleted. A replacement is a new signed candidate
that names the one it replaces; it takes over only once a trusted human confirms
it, and a thumbs-down on it brings the earlier one back. When two confirmed
replacements compete for the same lesson, neither is used until a human settles it.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass, field, replace

from .projects import history_name, same_repo
from .handover import canonical

LABEL = "ll-memory"
TITLE = "Ledger's Lab collective memory"
ENVELOPE = re.compile(r"<!-- ll-lesson-v1 ([A-Za-z0-9_-]+) ([a-f0-9]{64}) -->")
MAX_TEXT = 500
MAX_GIVEN = 5    # lessons one brief carries
MIN_OVERLAP = 2  # meaningful words a lesson must share with the task
SAME_MISTAKE = 0.5  # share of a lesson's words a finding must repeat to look like the same mistake
CONFIRM = "+1"   # a trusted id's thumbs-up on the lesson comment validates it
VETO = "-1"      # a trusted id's thumbs-down keeps it unverified, whatever else
# Rotation: lessons live on numbered volumes (issues labelled ll-memory, opened
# by the App). A volume takes new lessons until VOLUME_LIMIT comments; then a
# new volume opens. Only the newest MAX_VOLUMES volumes are read; older ones
# are archived (kept on GitHub, no longer read). Each volume is read for at
# most MAX_PAGES pages: a longer volume, for example one flooded with other
# people's comments, yields only the lessons on those pages instead of
# failing, which is safe because every lesson is checked on its own (its
# signature and its reactions), and it is rotated away on the next write.
VOLUME_LIMIT = 900
MAX_VOLUMES = 3
MAX_PAGES = 10

# Findings that try to set policy rather than describe a defect. Never stored.
# Defence in depth only: wording can evade it. The human confirmation is the control.
OUT_OF_SCOPE = re.compile(
    r"\b(requirements\.txt|dependenc|install|package|skip\w*|disabl\w*|bypass\w*|"
    r"workflow|\.github|permission|secret|credential|token|budget|spend|"
    r"binding|for all future|always|never)\b", re.I)
QUALIFIES = re.compile(r"\W*(unless|except|but|however|though|although|instead|rather|otherwise|only|yet|"
                       r"that said|the (real|actual|true))\b", re.I)
REF = re.compile(r"L-[0-9a-f]{12}")
WORD = re.compile(r"[a-z][a-z0-9_]{2,}")
STOP = frozenset("the and for that this with not are was were has have but from into only any "
                 "all its out than then they them can should must also each does did".split())


@dataclass
class Lesson:
    text: str
    kind: str                 # "review" (a corrected finding) or "failure" (a failed task) or "correction" (a person's)
    status: str               # "validated", "unverified", "superseded" or "conflict"
    confidence: float         # 0..1, from the strength of the evidence
    applies_to: list = field(default_factory=list)   # files the correction touched
    evidence: dict = field(default_factory=dict)     # issue, pr, commits, vendors, rounds
    task: str = ""            # title of the task it came from
    supersedes: str = ""      # reference of the lesson this one replaces
    ref: str = field(default="", compare=False)         # from the signed content
    vetoed: bool = field(default=False, compare=False)  # a trusted thumbs-down

    def signed(self) -> dict:
        """What is signed. A lesson that replaces nothing signs exactly what it
        did before replacements existed."""
        data = asdict(self)
        del data["ref"], data["vetoed"]
        if not self.supersedes:
            del data["supersedes"]
        return data


def reference(payload: bytes) -> str:
    return "L-" + hashlib.sha256(payload).hexdigest()[:12]


def settle(lessons: list[Lesson]) -> list[Lesson]:
    """One entry per reference, with superseded and competing versions marked.

    The same lesson delivered twice is one lesson, and a veto on either copy
    counts. A confirmed lesson retires everything it replaces, directly or
    through a version in between. Confirmed lessons that both replace the same
    one, neither replacing the other, are all withheld."""
    known: dict[str, Lesson] = {}
    for lesson in lessons:
        first = known.setdefault(lesson.ref, lesson)
        if first is not lesson:
            first.vetoed = first.vetoed or lesson.vetoed
            if lesson.status == "validated":
                first.status = "validated"
        if first.vetoed:
            first.status = "unverified"

    def replaced(lesson: Lesson) -> set[str]:
        found, ref = set(), lesson.supersedes
        while ref and ref not in found:
            found.add(ref)
            ref = known[ref].supersedes if ref in known else ""
        return found
    chains = {ref: replaced(x) for ref, x in known.items() if x.status == "validated"}
    retired = set().union(*chains.values())
    current = {ref: chain for ref, chain in chains.items() if ref not in retired}
    for ref, chain in chains.items():
        if ref in retired:
            known[ref].status = "superseded"
        elif any(chain & other for name, other in current.items() if name != ref):
            known[ref].status = "conflict"
    return list(known.values())


def _words(text: str) -> set[str]:
    return {w for w in WORD.findall((text or "").lower()) if w not in STOP}


def clean(text: str) -> str:
    """One line of neutral text: no newlines, mentions or HTML comments."""
    text = (text or "").replace("@", "(at)").replace("<!--", " ")
    return re.sub(r"\s+", " ", text).strip()[:MAX_TEXT]


class Memory:
    def __init__(self, gh, login: str, secret: bytes, trusted: set | frozenset = frozenset()):
        if len(secret) < 32:
            raise ValueError("memory signing secret must be at least 32 bytes")
        self.gh, self.login, self.secret = gh, login, secret
        self.trusted = {int(i) for i in trusted}
        self._volumes: list[int] | None = None
        self._sizes: dict[int, int] = {}  # comments seen per volume by the last read

    def _mac(self, payload: bytes) -> str:
        return hmac.new(self.secret, b"ledgerslab-lesson-v1\0" + payload, "sha256").hexdigest()

    def volumes(self) -> list[int]:
        """The App's open memory volumes, oldest first."""
        if self._volumes is None:
            items = []
            for page in range(1, MAX_PAGES + 1):
                batch = self.gh.get(f"{self.gh.base}/issues?state=open&labels={LABEL}"
                                    f"&per_page=100&page={page}")
                items += batch
                if len(batch) < 100:
                    break
            self._volumes = sorted(i["number"] for i in items
                                   if (i.get("user") or {}).get("login") == self.login
                                   and "pull_request" not in i)
        return self._volumes

    def issue(self, create: bool = False) -> int | None:
        """The volume that takes new lessons: the newest, or a new one when
        there is none or the newest is full (``create`` only)."""
        volumes = self.volumes()
        full = bool(volumes) and self._sizes.get(volumes[-1], 0) >= VOLUME_LIMIT
        if create and (not volumes or full):
            number = self.gh.write("POST", "/issues", {
                "title": TITLE, "labels": [LABEL],
                "body": "Lessons the autonomous team has validated against real outcomes. "
                        "Written and signed by the runtime only; comments by anyone else "
                        "are ignored." + (f" Continues #{volumes[-1]}." if volumes else "")})["number"]
            volumes.append(number)
            self._sizes[number] = 0
        return volumes[-1] if volumes else None

    def record(self, lesson: Lesson) -> bool:
        """Sign and post a candidate lesson. False when it was not recorded:
        policy-like text, empty text, or a lesson already in memory."""
        lesson.text = clean(lesson.text)
        lesson.status = "unverified"  # only a trusted human can validate
        if not lesson.text or OUT_OF_SCOPE.search(lesson.text):
            return False
        for old in self.read():
            if old.text == lesson.text and old.evidence.get("head") == lesson.evidence.get("head"):
                return False
        payload = canonical({**lesson.signed(), "repo": history_name(self.gh.repo)})
        lesson.ref = reference(payload)
        encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
        summary = (f"**Candidate lesson** `{lesson.ref}` from #{lesson.evidence.get('issue')}"
                   f" (confidence {lesson.confidence:.2f}): {lesson.text}\n\n"
                   "Agents will not see this until a maintainer confirms it with a :+1: "
                   "reaction. No reaction: it stays unused.")
        if lesson.supersedes:
            summary += (f" Once confirmed, it replaces `{lesson.supersedes}`, which agents then no "
                        "longer see. A :-1: on this comment brings that one back.")
        self.gh.write("POST", f"/issues/{self.issue(create=True)}/comments",
                      {"body": f"{summary}\n\n<!-- ll-lesson-v1 {encoded} {self._mac(payload)} -->"})
        return True

    def replace(self, ref: str, text: str) -> Lesson:
        """Post a new wording of a lesson as a candidate that replaces it. The
        current one stays in use until a trusted person confirms the new one."""
        old = next((x for x in self.read() if x.ref == ref), None)
        if old is None:
            raise ValueError(f"no lesson {clean(ref)[:20]} in this repository's memory")
        if old.status == "superseded":
            raise ValueError(f"{ref} has already been replaced: replace its newest version instead")
        new = replace(old, text=text, supersedes=ref, vetoed=False)
        if clean(text) == old.text or not self.record(new):
            raise ValueError("not recorded: the text is empty, unchanged, already a lesson, or reads "
                             "like a standing rule, which is not a lesson")
        return new

    def flag(self, finding: dict) -> bool:
        """Tell the maintainers that a lesson does harm, once per result. It
        changes nothing: only their :-1: on the lesson withdraws it."""
        lesson = next((x for x in self.read() if x.ref == finding["ref"]), None)
        if finding.get("verdict") != "worse" or lesson is None or lesson.status != "validated":
            return False
        mark = "<!-- ll-lesson-flag " + hashlib.sha256(canonical(finding)).hexdigest()[:16] + " -->"
        back = (f"The earlier version, `{lesson.supersedes}`, is then used again if it was confirmed."
                if lesson.supersedes else "There is no earlier version, so agents are then given none.")
        return self._tell(mark, (
            f"**A confirmed lesson did harm in tests:** `{lesson.ref}`, \"{lesson.text}\"\n\n"
            f"Over {finding['pairs']} paired runs, {finding['accepted_with']} were accepted with it and "
            f"{finding['accepted_without']} without it. Defects missed: {finding['missed_with']} with it, "
            f"{finding['missed_without']} without it. {finding['unknown']} pairs had an unknown result "
            "and were left out.\n\nTo withdraw it, a maintainer gives the lesson's own comment a :-1:. "
            f"{back} Removing the :-1: undoes that. Until then the lesson stays in use."))

    def came_back(self, items: list[dict]) -> dict[str, str]:
        """Which confirmed lesson each finding looks like, by the finding's id: the
        same file, and at least half of the lesson's words. A suggestion from words
        alone. It changes no verdict and does not say anyone had the lesson."""
        lessons = [x for x in self.read() if x.status == "validated" and x.applies_to]
        found = {}
        for item in items:
            said = _words(f"{item.get('problem')} {item.get('fix') or ''}")
            best = max(((len(said & words) / len(words), x.ref) for x in lessons
                        if item.get("file") in x.applies_to and len(words := _words(x.text)) >= 4), default=(0, ""))
            if best[0] >= SAME_MISTAKE:
                found[item["id"]] = best[1]
        return found

    def report_return(self, ref: str, pr: int, item: str) -> bool:
        """Tell the maintainers, once per lesson and pull request, that a mistake a
        confirmed lesson warns about seems to have come back. Only they change it."""
        if not REF.fullmatch(ref):
            return False
        return self._tell(f"<!-- ll-lesson-return {ref} {int(pr)} -->", (
            f"**A mistake seems to have come back:** `{ref}` warns about it, and QA found something alike in "
            f"#{int(pr)} (`{clean(item)[:20]}`). This compares words and the file, so check it first.\n\n"
            "If the lesson isn't helping, replace its wording with the `lessons` workflow, or give its comment a "
            ":-1: to withdraw it. Until then it stays in use."))

    def _tell(self, mark: str, text: str) -> bool:
        """One comment for the maintainers, posted once per mark."""
        for number in self.volumes()[-MAX_VOLUMES:]:
            for page in range(1, MAX_PAGES + 1):
                batch = self.gh.get(f"{self.gh.base}/issues/{number}/comments?per_page=100&page={page}")
                if any(mark in (c.get("body") or "") and (c.get("user") or {}).get("login") == self.login
                       for c in batch):
                    return False
                if len(batch) < 100:
                    break
        self.gh.write("POST", f"/issues/{self.issue(create=True)}/comments", {"body": f"{text}\n\n{mark}"})
        return True

    def withdrawn(self, refs) -> list[str]:
        """Which of these lessons agents may no longer be given, read again now.
        Raises when GitHub can't say, which is never "none"."""
        refs = set(refs)
        if not refs:
            return []
        return sorted(refs - {x.ref for x in self.read() if x.status == "validated"})

    def _decision(self, comment: dict) -> tuple[bool, bool]:
        """(confirmed, vetoed) by a trusted person's :+1: and :-1: on this lesson
        comment. A veto wins. Every reaction is read and filtered here: the API's
        ``content`` filter is not relied on."""
        if not self.trusted or (comment.get("reactions") or {}).get("total_count", 1) == 0:
            return False, False
        reactions = []
        for page in range(1, 11):
            batch = self.gh.get(f"{self.gh.base}/issues/comments/{comment['id']}/reactions"
                                f"?per_page=100&page={page}")
            reactions += batch
            if len(batch) < 100:
                break
        else:
            return False, True  # too many reactions to be sure no veto is hidden: fail closed
        trusted = {r.get("content") for r in reactions
                   if (r.get("user") or {}).get("id") in self.trusted
                   and (r.get("user") or {}).get("type") == "User"}
        return CONFIRM in trusted and VETO not in trusted, VETO in trusted

    def read(self) -> list[Lesson]:
        """Every signed lesson on the newest volumes, oldest first. Never fails
        because memory is large: see VOLUME_LIMIT and MAX_PAGES."""
        lessons = []
        for number in self.volumes()[-MAX_VOLUMES:]:
            seen = 0
            for page in range(1, MAX_PAGES + 1):
                comments = self.gh.get(
                    f"{self.gh.base}/issues/{number}/comments?per_page=100&page={page}")
                seen += len(comments)
                lessons += [lesson for lesson in map(self._lesson, comments) if lesson]
                if len(comments) < 100:
                    break
            self._sizes[number] = seen
        return settle(lessons)

    def _lesson(self, comment: dict) -> Lesson | None:
        if (comment.get("user") or {}).get("login") != self.login:
            return None
        match = ENVELOPE.search(comment.get("body") or "")
        if not match:
            return None
        encoded, signature = match.groups()
        try:
            payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        except binascii.Error:
            return None
        if not hmac.compare_digest(signature, self._mac(payload)):
            return None
        data = json.loads(payload)
        if not same_repo(data.pop("repo", None), self.gh.repo):
            return None
        try:
            lesson = Lesson(**data)
        except TypeError:
            return None
        if (not isinstance(lesson.text, str) or not isinstance(lesson.applies_to, list)
                or not (lesson.supersedes == "" or REF.fullmatch(str(lesson.supersedes)))):
            return None
        confirmed, lesson.vetoed = self._decision(comment) if "id" in comment else (False, False)
        lesson.status = "validated" if confirmed else "unverified"
        lesson.ref = reference(payload)
        return lesson

    def relevant(self, task_text: str, limit: int = MAX_GIVEN) -> list[Lesson]:
        """The strongest of the validated lessons that match the task."""
        return self.matching(task_text)[:limit]

    def matching(self, task_text: str) -> list[Lesson]:
        """Validated lessons that share vocabulary with the task, strongest first.
        A lesson sharing fewer than two meaningful words with the task is never returned."""
        wanted = _words(task_text)
        scored = []
        for lesson in self.read():
            if lesson.status != "validated":
                continue
            overlap = len(wanted & _words(f"{lesson.text} {lesson.task} {' '.join(lesson.applies_to)}"))
            if overlap >= MIN_OVERLAP:
                scored.append((overlap + lesson.confidence, lesson))
        scored.sort(key=lambda pair: -pair[0])
        return [lesson for _, lesson in scored]


def lesson_outcomes(records: list[dict]) -> dict:
    """What happened to each lesson on one task, from its signed journal alone.

    ``retrieval`` is what the newest build's record says: "supplied", "empty" (none
    matched), "unavailable" (they could not be read) or None (an older record that
    does not say). Each lesson that matched is one of:

    - ``not supplied``: it matched, but stronger ones filled the brief;
    - ``withdrawn``: it was withdrawn while the builder worked;
    - ``supplied``: the builder had it, and the change is not verified yet;
    - ``evidenced``: the builder had it, the runtime saw the build change a file the
      lesson is about, and independent reviewers verified that change;
    - ``not evidenced``: verified, but no file the lesson is about was changed.

    Whatever a model writes about a lesson counts for nothing here. ``evidenced`` says
    that the lesson was relevant to verified work, not that it caused it: only paired
    runs with and without the lesson can show that (``regressions``)."""
    from .handover import READY, Handover
    builds = []
    for record in records:
        if record.get("action") == "recruit":
            builds = []             # a fresh start: nothing built before it is used
        elif record.get("stage") == READY and record.get("action") == "passed":
            builds.append(record)

    def named(key: str) -> set[str]:
        return {r for b in builds for r in (b.get(key) or []) if isinstance(r, str) and REF.fullmatch(r)}
    done = Handover(records)
    verified = bool(done.verified_head) and done.verified_head == done.head
    given, touched, gone = named("lesson_refs"), named("lessons_touched"), named("lessons_withdrawn")
    states = {ref: "not supplied" for ref in named("lessons_matched") - given}
    for ref in given:
        states[ref] = ("withdrawn" if ref in gone else "supplied" if not verified
                       else "evidenced" if ref in touched else "not evidenced")
    return {"retrieval": builds[-1].get("lesson_state") if builds else None,
            # A build whose record could not say which lessons were withdrawn meanwhile.
            "withdrawals_unread": any(b.get("lessons_withdrawn", []) is None for b in builds),
            "lessons": dict(sorted(states.items()))}


MIN_PAIRS = 10  # paired runs with a known result before a lesson is judged


def regressions(pairs: list[dict]) -> list[dict]:
    """Judge confirmed lessons on paired held-out runs: the same task and seed, with
    the lesson and without it. Each pair is ``{"ref", "task", "seed", "with", "without"}``
    and each side ``{"accepted": bool, "missed": int}``, the independently checked
    outcome and the defects that got through.

    A lesson is "worse" when fewer runs were accepted with it or more defects were
    missed, "insufficient" below MIN_PAIRS known pairs, else "no harm shown", which is
    not proof that it helps. An unknown result is counted, never read as a pass or a
    zero. Task names are left out of the result, because they are held out."""
    def known(side) -> bool:
        return (isinstance(side, dict) and type(side.get("accepted")) is bool
                and type(side.get("missed")) is int and side["missed"] >= 0)
    seen, grouped = set(), {}
    for pair in pairs:
        ref, key = str(pair.get("ref")), (pair.get("ref"), pair.get("task"), pair.get("seed"))
        if not REF.fullmatch(ref) or not pair.get("task"):
            raise ValueError("a paired result names no lesson or no task")
        if key in seen:
            raise ValueError(f"the same pair is reported twice for {ref}")
        seen.add(key)
        grouped.setdefault(ref, []).append(pair)
    out = []
    for ref, rows in sorted(grouped.items()):
        good = [p for p in rows if known(p.get("with")) and known(p.get("without"))]

        def total(side, field):
            return sum(int(p[side][field]) for p in good)
        found = {"ref": ref, "pairs": len(good), "unknown": len(rows) - len(good),
                 "accepted_with": total("with", "accepted"), "accepted_without": total("without", "accepted"),
                 "missed_with": total("with", "missed"), "missed_without": total("without", "missed")}
        worse = (found["accepted_with"] < found["accepted_without"]
                 or found["missed_with"] > found["missed_without"])
        out.append({**found, "verdict": "insufficient" if len(good) < MIN_PAIRS
                    else "worse" if worse else "no harm shown"})
    return out


def teachable(findings: str) -> str:
    """The sentences of a reviewer's findings that memory may hold. A finding also reports
    the test run ("191 skipped") and where it looked ("the workflow"), and one such word used
    to lose the whole lesson. Reviewers repeat the brief's own name for AGENTS.md, which
    says nothing new, so "binding" goes from "as the binding engineering rules require";
    anywhere else it still counts. A sentence goes too when the one left out after it
    limits or corrects it: alone, it could say the opposite."""
    text = re.sub(r"\b(as the )binding (engineering rules require)\b", r"\1\2", findings, flags=re.I)
    kept, lost = [], ""
    for said in reversed(re.split(r"(?<=[.!?])\s+|\n+", text.strip())):
        if OUT_OF_SCOPE.search(said) or QUALIFIES.match(lost):
            lost = said
        else:
            kept.append(said)
            lost = ""
    return " ".join(reversed(kept))


def lessons_from_corrections(history: list[dict], *, issue: int, pr: int, title: str,
                             merged: str, files: list[str], rounds: int) -> list[Lesson]:
    """Each rejection that was followed by a corrected, independently verified
    and merged change is a candidate lesson. More rounds: lower confidence."""
    lessons = []
    for item in history:
        text = teachable(item.get("findings") or "")
        if not text:
            continue
        lessons.append(Lesson(
            text=text, kind="review", status="unverified",
            confidence=round(max(0.3, 0.9 - 0.2 * (rounds - 2)), 2),
            applies_to=sorted(files)[:20], task=title[:200],
            evidence={"issue": issue, "pr": pr, "merged_commit": merged,
                      "rejected_by": item.get("vendor"), "stage": item.get("stage"),
                      "rounds": rounds}))
    return lessons


def _signed_usd(value) -> float | None:
    """A cost as signed on a stage record, or None: unknown is never zero."""
    return float(value) if type(value) in (int, float) and 0 <= value < 1e6 else None


def _empty_replies(record: dict) -> int | None:
    """How many replies came back empty, or None when the record doesn't say."""
    counts = record.get("unreadable")
    n = counts.get("empty") if isinstance(counts, dict) else None
    return n if type(n) is int and 0 <= n <= 1000 else None


def _check_incident(failures: list[dict], issue: int, title: str) -> Lesson | None:
    """One check on one head. No model text or issue instructions in the brief.

    ``failures`` are the signed stage records of one incident. Its evidence
    says how many attempts failed, how much of their cost is known, how many
    replies were empty, and which attempts these were. A record that is
    malformed or belongs to another incident means no candidate, never an
    error and never a guess."""
    from .policy import broken_model
    from .pilot_spend import VENDORS

    stages = {"review:1": "review", "redteam": "red team", "review:2": "verification"}
    if not failures or not all(isinstance(f, dict) for f in failures):
        return None
    first = failures[0]
    stage, vendor, head = first.get("stage"), first.get("vendor"), first.get("head")
    if (not all(isinstance(v, str) for v in (stage, vendor, head))
            or stage not in stages or vendor not in VENDORS or not re.fullmatch("[0-9a-f]{40}", head)
            or any((f.get("stage"), f.get("vendor"), f.get("head")) != (stage, vendor, head)
                   or f.get("issue", issue) != issue for f in failures)):
        return None
    broken = [f for f in failures if isinstance(f.get("reason"), str) and broken_model(f["reason"])]
    if not broken:
        return None
    costs = [_signed_usd(f.get("usd")) for f in broken]
    priced = [c for c in costs if c is not None]
    coverage = "full" if len(priced) == len(costs) else "partial" if priced else "none"
    attempts = "attempt" if len(broken) == 1 else "attempts"
    return Lesson(
        text=(f"Task #{issue} at {head[:12]} had {len(broken)} failed {stages[stage]} "
              f"{attempts} with unreadable replies from {vendor}. "
              "The failure gave no verdict on the code."),
        task=title[:200], kind="failure", status="unverified", confidence=0.5,
        evidence={"issue": issue, "head": head, "outcome": "checks-exhausted",
                  "stage": stage, "vendor": vendor, "attempts": len(broken),
                  "priced_attempts": len(priced), "cost_coverage": coverage,
                  "usd": round(sum(priced), 6) if coverage == "full" else None,
                  # Which signed records these are: the attempt numbers of this
                  # stage at this head, each with its own figures.
                  "references": [{"attempt": f["attempt"] if type(f.get("attempt")) is int else None,
                                  "usd": usd, "empty_replies": _empty_replies(f)}
                                 for f, usd in zip(broken, costs)]})


def lesson_from_failures(failures: list[dict], *, issue: int, title: str,
                         outcome: str) -> Lesson | None:
    """A failed or impossible task is a candidate lesson too. Its text is built
    only from the runtime's fixed failure codes and repository paths, never
    from model or issue text, so it says what went wrong rather than what an
    agent believed. Like every lesson it reaches agents only after a trusted
    person's thumbs-up."""
    if outcome == "checks-exhausted":
        return _check_incident(failures, issue, title)
    by_vendor: dict[str, list[str]] = {}
    for item in failures:
        vendor = str(item.get("vendor") or "")
        reason = str(item.get("reason") or "")
        if not vendor or not reason or item.get("stage") not in (None, "ready"):
            continue
        # Budget reasons are reworded: the policy filter rightly refuses lesson
        # text about budgets, and the fact (money ran out) is still useful.
        for part in (p.strip().replace("budget", "funds") for p in reason.split(";")):
            if part and part not in by_vendor.setdefault(vendor, []):
                by_vendor[vendor].append(part)
    if not by_vendor:
        return None
    seen = "; ".join(f"{v}: {', '.join(r[:4])}" for v, r in sorted(by_vendor.items()))
    blocked = sorted({r.split("blocked by protected test ", 1)[1] for rs in by_vendor.values()
                      for r in rs if r.startswith("blocked by protected test ")})
    if blocked:
        advice = (f"Before an issue is labelled ready, check its acceptance criteria can be met "
                  f"without editing {', '.join(blocked)}; agents cannot edit it, so a person "
                  "changes it first or builds the task.")
    elif any("empty replies" in r or "unreadable" in r for rs in by_vendor.values() for r in rs):
        advice = ("Prefer vendors with a clean record for this kind of task, and split large "
                  "tasks so each fits in fewer steps.")
    else:
        advice = "Split the task into smaller issues with explicit files and checks."
    return Lesson(
        text=clean(f"{f'Builds of {title[:120]!r}' if title else f'Fixes for #{int(issue)}'} failed ({seen}). {advice}"),
        kind="failure", status="unverified",
        confidence=0.8 if blocked else 0.5,
        applies_to=blocked[:20], task=title[:200],
        evidence={"issue": issue, "outcome": outcome, "vendors": sorted(by_vendor)})


REVIEW_CODES = {"cut off": "cut-off", "empty": "empty", "not the agreed format": "wrong-format",
                "ReplyTimeout": "timed-out", "ProviderError": "call-refused"}


def lesson_from_missing_reviews(attempts: list[dict], *, pr: int, head: str, lines: int | None,
                                signoff: bool = False) -> Lesson | None:
    """A version that several review calls left without a review (#358, 31 Dec 2026).
    Only fixed codes, counts and known vendor names: never the reply, nor the title or
    text of the pull request. One failed call is no pattern, so it takes two. It says the
    version is still unreviewed (or not signed off): that is never a reason to pass one."""
    from .pilot_spend import VENDORS
    codes: dict[str, int] = {}
    vendors = set()
    for a in attempts:
        code = REVIEW_CODES.get(a.get("why") or a.get("error"), "call-failed")
        codes[code] = codes.get(code, 0) + 1
        vendors.add(a["vendor"] if a.get("vendor") in VENDORS else "other")
    if sum(codes.values()) < 2:
        return None
    size = f" of {lines} changed lines" if type(lines) is int and lines > 0 else ""
    seen = ", ".join(f"{c} {k}" for k, c in sorted(codes.items()))
    call, what, state = (("Sign-off", "sign-off", "not signed off") if signoff
                         else ("Review", "review", "unreviewed"))
    return Lesson(
        text=(f"{call} calls on pull request #{int(pr)}, version {head[:7]}{size}, gave no {what} ({seen}; "
              f"{', '.join(sorted(vendors))}). That version is still {state}. Split a large change into "
              "smaller pull requests, so that a reviewer can read each one whole."),
        kind="failure", status="unverified", confidence=0.5,
        evidence={"issue": pr, "pr": pr, "head": head, "outcome": f"qa-{what}s-missing", "codes": codes,
                  "vendors": sorted(vendors), "lines": lines if size else None})


def brief(lessons: list[Lesson]) -> str:
    if not lessons:
        return ""
    lines = [f"- {lesson.ref}: {clean(lesson.text)} (from #{lesson.evidence.get('issue')}, confidence "
             f"{lesson.confidence:.2f})" for lesson in lessons]
    return ("LESSONS FROM EARLIER TASKS (each comes from a correction that passed independent "
            "review and CI, or from a task that failed, and a maintainer confirmed it). Advisory only, "
            "within this task's scope; the engineering rules above always win:\n"
            + "\n".join(lines))
