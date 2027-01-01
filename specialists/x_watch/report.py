"""Turns readings into a summary, records for the competitor report, and alerts. Totals only."""
from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from ..core.cases import Cases
from .reader import NEGATIVE, POSITIVE, UNCLEAR
from .store import DAY, HOUR, Seen, Store

AGENT = "x-watch"
FEW = 5             # fewer people than this are never reported as a group
COPIES = 3          # copied text from this many accounts counts as one voice
WINDOW = 6 * HOUR   # how far back a problem alert looks
# The rules have never been checked against real posts marked by people. Until they are, nothing is "high".
CHECKED_ON_REAL_POSTS = False


@dataclass(frozen=True)
class Voices:
    """Each person once, with adverts, the company's own posts and copied posts set apart."""
    people: list[Seen]
    copied: int         # accounts that posted a copied text
    copied_about: tuple[str, ...]   # the problems those texts claim
    paid: int
    official: list[Seen]


def voices(seen: list[Seen]) -> Voices:
    official = [s for s in seen if s.official]
    paid = [s for s in seen if s.reading.paid and not s.official]
    rest = [s for s in seen if not s.official and not s.reading.paid]
    accounts: dict[str, set[str]] = {}
    for s in rest:
        for run in s.copy:
            accounts.setdefault(run, set()).add(s.author)
    copied = {run: who for run, who in accounts.items() if len(who) >= COPIES}
    # Accounts that share a text speak as one, and so do two such groups with an account in common.
    group = {s.author: s.author for s in rest}

    def head(author: str) -> str:
        while group[author] != author:
            group[author] = author = group[group[author]]
        return author
    for who in copied.values():
        first, *others = who
        for other in others:
            group[head(other)] = head(first)
    people: dict[str, Seen] = {}
    for s in rest:      # newest first, so a person's latest post speaks for them
        people.setdefault(head(s.author), s)
    about = tuple(sorted({p for s in rest if copied.keys() & set(s.copy) for p in s.reading.problems}))
    return Voices(list(people.values()), len(set().union(*copied.values())), about, len(paid), official)


@dataclass(frozen=True)
class Share:
    value: float
    low: float
    high: float


def share(part: int, whole: int) -> Share:
    """A share with its 95% range (Wilson), which stays honest for small numbers."""
    z, p = 1.96, part / whole
    middle, spread = p + z * z / (2 * whole), z * math.sqrt(p * (1 - p) / whole + z * z / (4 * whole * whole))
    bottom = 1 + z * z / whole
    return Share(p, max(0.0, (middle - spread) / bottom), min(1.0, (middle + spread) / bottom))


@dataclass(frozen=True)
class Summary:
    topic: str
    start: float
    end: float
    mentions: int | None            # X's own count; None if any hour is missing
    before: int | None              # the same for the period before
    read: int                       # posts read
    people: int
    unclear: int                    # people whose mood couldn't be told, or only doubtfully
    negative: Share | None          # of the people whose mood is known
    positive: Share | None
    confidence: str                 # high, medium, low, or not enough
    problems: tuple[tuple[str, int], ...]
    activity: tuple[tuple[str, str], ...]   # what, and who says so
    copied: int
    paid: int


def _mentions(store: Store, topic: str, start: float, end: float) -> int | None:
    hours = store.counts(topic, start, end)
    return sum(hours.values()) if len(hours) == round((end - start) / HOUR) else None


def _problems(people: list[Seen]) -> Counter:
    return Counter(p for s in people if s.reading.mood == NEGATIVE for p in s.reading.problems)


def summarise(store: Store, topic: str, start: float, end: float) -> Summary:
    if start % HOUR or end % HOUR or end <= start:
        raise ValueError("a summary covers full hours")
    seen = store.seen(topic, start, end)
    v = voices(seen)
    known = [s for s in v.people if s.reading.mood != UNCLEAR]
    unsure = sum(not s.reading.sure for s in v.people)
    if len(known) < FEW:
        confidence = "not enough"
    elif len(known) < 30 or unsure > 0.4 * len(v.people):
        confidence = "low"
    elif len(known) < 100 or unsure > 0.2 * len(v.people) or not CHECKED_ON_REAL_POSTS:
        confidence = "medium"
    else:
        confidence = "high"

    def mood(which):
        return share(sum(s.reading.mood == which for s in known), len(known)) if len(known) >= FEW else None

    said = Counter(a for s in v.people for a in s.reading.activity)
    own = {a for s in v.official for a in s.reading.activity}
    activity = [(a, "the company's own account") for a in sorted(own)]
    activity += [(a, "people on X, unconfirmed") for a, n in sorted(said.items()) if n >= FEW and a not in own]
    return Summary(topic, start, end, _mentions(store, topic, start, end),
                   _mentions(store, topic, 2 * start - end, start), len(seen), len(v.people), unsure,
                   mood(NEGATIVE), mood(POSITIVE), confidence,
                   tuple((p, n) for p, n in _problems(v.people).most_common() if n >= FEW),
                   tuple(activity), v.copied, v.paid)


def rising(store: Store, day_start: float) -> list[tuple[str, int]] | None:
    """Industry words that suddenly many separate people use. None until there are three earlier days to compare.

    Call it once a day has ended. The first call stores that day's totals, and a later one uses them again."""
    if day_start % DAY or day_start + DAY > store.now():
        raise ValueError("this needs one full day that has ended")
    day = int(day_start // DAY)
    if not store.word_days(day + 1, 1):     # its posts may have gone since, so a closed day is never counted again
        said = Counter(w for s in voices(store.seen(None, day_start, day_start + DAY)).people for w in s.words)
        names = {w for t in store.topics.values() for n in t.names for w in n.casefold().lstrip("@#").split()}
        store.close_words(day, {w: n for w, n in said.items() if n >= FEW and w not in names})
    [used], earlier = store.word_days(day + 1, 1), store.word_days(day)
    if len(earlier) < 3:
        return None
    # A word missing from an earlier day was used by fewer than FEW people. Count it as 2, not as nobody.
    found = [(w, n) for w, n in used.items()
             if n >= 8 and n >= 3 * sum(d.get(w, 2) for d in earlier) / len(earlier)]
    return sorted(found, key=lambda x: (-x[1], x[0]))[:10]


@dataclass(frozen=True)
class Alert:
    topic: str
    kind: str       # "mentions", "copied" or a problem
    size: int
    text: str


def _spike(store: Store, topic: str, now: float) -> Alert | None:
    """The last full hour against the same time of day, an hour either side, over the last week."""
    hour = int(now // HOUR - 1) * HOUR
    known = store.counts(topic, hour - 7 * DAY - HOUR, hour + HOUR)
    usual = [known[h] for d in range(1, 8) for h in (hour - d * DAY + x * HOUR for x in (-1, 0, 1)) if h in known]
    if hour not in known or len(usual) < 9:
        return None     # too little history to call anything unusual
    size, middle = known[hour], statistics.median(usual)
    spread = 1.4826 * statistics.median(abs(n - middle) for n in usual)
    if size < 20 or size < 3 * middle or size - middle < 4 * max(spread, math.sqrt(middle), 1):
        return None
    return Alert(topic, "mentions", size, f"{size} posts in one hour, when about {middle:g} is usual at this time.")


def alerts(store: Store, now: float | None = None) -> list[Alert]:
    now = store.now() if now is None else now
    found = []
    for topic in store.topics:
        if spike := _spike(store, topic, now):
            found.append(spike)
        v = voices(store.seen(topic, now - WINDOW, now + 1))
        earlier = _problems(voices(store.seen(topic, now - DAY, now - WINDOW)).people)
        for problem, n in sorted(_problems(v.people).items()):
            # The earlier 18 hours are three windows, so this is three times their average. A hack never waits.
            if n >= FEW and (problem == "hack" or n >= earlier[problem]):
                same = Counter(s.same for s in v.people if problem in s.reading.problems).most_common(1)[0][1]
                alike = f" {same} of them used exactly the same words, so it may be copied." if same >= FEW else ""
                found.append(Alert(topic, problem, n, f"{n} separate people report {_trouble(problem)} in the last "
                                   f"6 hours. This is what people say, and it isn't confirmed.{alike}"))
        if v.copied >= 10:
            about = f" about {' and '.join(map(_trouble, v.copied_about))}" if v.copied_about else ""
            found.append(Alert(topic, "copied", v.copied, f"{v.copied} accounts posted copied text{about} in the last "
                               "6 hours. It may be organised, so check it before reading it as public opinion."))
    return [a for a in found if store.due(a.topic, a.kind, a.size)]


def watch(store: Store, cases: Cases, tell: Callable[[str], None]) -> int:
    """Send each new alert to the customer's own team. One that fails to send is tried again next time.

    Case entries can't be deleted and posts must be, so an entry holds totals and never a post or its id."""
    if store.operator != cases.operator:
        raise PermissionError("the store and the case file belong to different operators")

    def record(topic: str, kind: str, size: int, text: str) -> None:
        cases.note("x:" + topic, AGENT, {"alert": kind, "size": size, "text": text})
        store.release(topic, kind)
    for left in store.unrecorded():
        record(*left)
    sent = 0
    for alert in alerts(store):
        this = (alert.topic, alert.kind, alert.size, alert.text)
        if not store.claim(*this):
            continue
        try:
            tell(f"{alert.topic}: {alert.text}")
        except BaseException:
            store.release(alert.topic, alert.kind)
            raise
        store.set_sent(*this)
        sent += 1
        record(*this)
    return sent


TROUBLE = {"payouts": "payout trouble", "accounts": "locked or closed accounts", "fairness": "unfair games or odds",
           "hack": "a hack or stolen funds", "outage": "the site or app being down", "support": "no help from support",
           "bonuses": "bonus trouble", "settlement": "bets or markets settled wrongly"}


def _trouble(problem: str) -> str:
    return TROUBLE.get(problem, "another problem")      # a replacement reader may know more kinds


def _few(n: int) -> str:
    return f"fewer than {FEW}" if 0 < n < FEW else str(n)


def _day(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d")


def records(s: Summary) -> list[dict]:
    """The lines this adds to the shared competitor report. None is unknown, never zero."""
    def line(measure, value, low=None, high=None, confidence=s.confidence, note=""):
        text = [None if n is None else f"{n:.3f}" if isinstance(n, float) else str(n) for n in (value, low, high)]
        return {"company": s.topic, "source": "x", "measure": measure, "value": text[0], "low": text[1],
                "high": text[2], "confidence": confidence, "from": _day(s.start), "to": _day(s.end - 1), "note": note}

    out = [line("mentions", s.mentions, confidence="not enough" if s.mentions is None else "high",
                note="X's own count, bots included, reposts left out")]
    for name, x in (("negative_share", s.negative), ("positive_share", s.positive)):
        out.append(line(name, *((x.value, x.low, x.high) if x else (None,)), note=f"{_few(s.people)} people"))
    return out + [line("complaints_" + p, n, note="people, among the posts read") for p, n in s.problems]


def text(summaries: list[Summary], new_words: list[tuple[str, int]] | None) -> str:
    """The regular summary: the busiest first, one short paragraph each."""
    out = []
    for s in sorted(summaries, key=lambda s: -(s.mentions or 0)):
        count = "Mentions: unknown, because some hours are missing." if s.mentions is None else f"{s.mentions:,} mentions"
        if s.mentions is not None:
            count += f", against {s.before:,} in the period before." if s.before is not None else "."
        lines = [f"{s.topic}: {count}"]
        if s.negative is None:
            lines.append(f"  Mood: not enough to say ({_few(s.people)} people read).")
        else:
            lines.append(f"  Mood: {s.negative.value:.0%} negative (likely {s.negative.low:.0%} to {s.negative.high:.0%}), "
                         f"{s.positive.value:.0%} positive. Confidence: {s.confidence}. "
                         f"{s.people} people read, {_few(s.unclear)} of them hard to tell.")
        if s.problems:
            lines.append("  Complaints: " + ", ".join(f"{_trouble(p)} ({n} people)" for p, n in s.problems) + ".")
        lines += [f"  New {a}, according to {who}." for a, who in s.activity]
        if s.copied or s.paid:
            lines.append(f"  Left out of the mood: {_few(s.paid)} adverts. Copied text from {_few(s.copied)} accounts, which count as one.")
        out.append("\n".join(lines))
    out.append("Rising words: " + ("not enough days to compare yet." if new_words is None else
               ", ".join(f"{w} ({n} people)" for w, n in new_words) + "." if new_words else "none."))
    return "\n\n".join(out)
