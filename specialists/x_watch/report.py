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
COPIES = 3          # the same text from this many accounts counts as one voice
WINDOW = 6 * HOUR   # how far back a problem alert looks
AGAIN = DAY         # the same alert is repeated within this time only if it has doubled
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
        if s.copy:
            accounts.setdefault(s.copy, set()).add(s.author)
    copied = {c for c, who in accounts.items() if len(who) >= COPIES}
    people: dict[str, Seen] = {}
    for s in rest:      # newest first, so a person's latest post speaks for them
        people.setdefault("copy:" + s.copy if s.copy in copied else s.author, s)
    about = tuple(sorted({p for s in rest if s.copy in copied for p in s.reading.problems}))
    return Voices(list(people.values()), len(set().union(*(accounts[c] for c in copied))), about, len(paid), official)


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


COMMON = frozenset(
    "about after again also been before being could does done down even every from going have here into just like "
    "made make many more most much need never only other over really same some still such than that their them then "
    "there these they this those today very want well were what when where which while will with would your "
    "para como pero este esta todo mais muito para isso voce nicht eine sind auch noch".split())


def rising(store: Store, day_start: float) -> list[tuple[str, int]] | None:
    """Words that suddenly many separate people use. None until there are three earlier days to compare.

    Call it once a day has ended. It also stores that day's common words, as totals."""
    if day_start % DAY or day_start + DAY > store.now():
        raise ValueError("this needs one full day that has ended")
    used = Counter(w for s in voices(store.seen(None, day_start, day_start + DAY)).people for w in s.words)
    names = {w for t in store.topics.values() for n in t.names for w in n.casefold().lstrip("@#").split()}
    used = {w: n for w, n in used.items() if n >= FEW and w not in COMMON and w.lstrip("#") not in names}
    day = int(day_start // DAY)
    earlier = store.word_days(day)
    store.close_words(day, used)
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
                found.append(Alert(topic, problem, n, f"{n} separate people report {TROUBLE[problem]} in the last "
                                   f"6 hours. This is what people say, and it isn't confirmed."))
        if v.copied >= 10:
            about = f" about {' and '.join(TROUBLE[p] for p in v.copied_about)}" if v.copied_about else ""
            found.append(Alert(topic, "copied", v.copied, f"{v.copied} accounts posted copied text{about} in the last "
                               "6 hours. It may be organised, so check it before reading it as public opinion."))
    return [a for a in found if _due(store, a)]


def _due(store: Store, alert: Alert) -> bool:
    last = store.last_alert(alert.topic, alert.kind)
    return last is None or store.now() - last[0] >= AGAIN or alert.size >= 2 * last[1]


def watch(store: Store, cases: Cases, tell: Callable[[str], None]) -> int:
    """Send each new alert to the customer's own team. One that fails to send is tried again next time.

    Case entries can't be deleted and posts must be, so an entry holds totals and never a post or its id."""
    new = alerts(store)
    for alert in new:
        tell(f"{alert.topic}: {alert.text}")
        store.set_alerted(alert.topic, alert.kind, alert.size)
        cases.note("x:" + alert.topic, AGENT, {"alert": alert.kind, "size": alert.size, "text": alert.text})
    return len(new)


TROUBLE = {"payouts": "payout trouble", "accounts": "locked or closed accounts", "fairness": "unfair games or odds",
           "hack": "a hack or stolen funds", "outage": "the site or app being down", "support": "no help from support",
           "bonuses": "bonus trouble", "settlement": "bets or markets settled wrongly"}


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
        out.append(line(name, *((x.value, x.low, x.high) if x else (None,)), note=f"{s.people} people"))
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
            lines.append(f"  Mood: not enough to say ({s.people} people read).")
        else:
            lines.append(f"  Mood: {s.negative.value:.0%} negative (likely {s.negative.low:.0%} to {s.negative.high:.0%}), "
                         f"{s.positive.value:.0%} positive. Confidence: {s.confidence}. "
                         f"{s.people} people read, {s.unclear} of them hard to tell.")
        if s.problems:
            lines.append("  Complaints: " + ", ".join(f"{TROUBLE[p]} ({n} people)" for p, n in s.problems) + ".")
        lines += [f"  New {a}, according to {who}." for a, who in s.activity]
        if s.copied or s.paid:
            lines.append(f"  Left out of the mood: {s.paid} adverts. Copied text from {s.copied} accounts, counted once per text.")
        out.append("\n".join(lines))
    out.append("Rising words: " + ("not enough days to compare yet." if new_words is None else
               ", ".join(f"{w} ({n} people)" for w, n in new_words) + "." if new_words else "none."))
    return "\n\n".join(out)
