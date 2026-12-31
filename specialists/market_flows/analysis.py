"""Share, growth, weekly pattern, sudden changes and missing coverage, from daily totals.

One rule runs through it: when a company's wallets go quiet, assume we lost sight of them, not
that the company lost its customers. Such a company is "not enough", with no number.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, median, stdev

from .flows import Day
from .labels import Book

QUIET = 20          # fewer deposits a day than this and the wallets are not where customers pay
WINDOW = 30
SURE = 3.5          # standard errors before a weekday counts: seven are tried, so three gives false finds
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass(frozen=True)
class Range:
    value: float
    low: float
    high: float


@dataclass(frozen=True)
class Alert:
    id: str
    rule: str
    severity: str       # critical, high or warn
    subject: str        # a company, never a wallet
    text: str
    evidence: tuple[str, ...]
    at: str             # the UTC date


class Series:
    """One company's days, in order. A day that was not read is missing, never zero."""

    def __init__(self, company: str, days: list[Day]):
        self.company = company
        self.days = {d.day: d for d in days}
        if len(self.days) != len(days):
            raise ValueError(f"{company}: the same day appears twice")
        self.last = max(self.days)

    def window(self, end: str, length: int) -> list[Day]:
        stop = date.fromisoformat(end)
        wanted = (str(stop - timedelta(n)) for n in range(length))
        return [self.days[d] for d in wanted if d in self.days]

    def count(self, day: Day) -> int:
        return sum(s.count for s in day.deposits.values())

    def breaks(self) -> list[tuple[str, str]]:
        """Days when the number of deposits stepped down to a fifth or up fivefold, and stayed there."""
        found, order = [], sorted(self.days)
        i = 28
        while i + 7 <= len(order):
            before = median(self.count(self.days[d]) for d in order[i - 28:i])
            after = median(self.count(self.days[d]) for d in order[i:i + 7])
            now = self.count(self.days[order[i]])
            if before >= QUIET and after < before / 5 and now < before / 5:
                found.append((order[i], "lost"))
                i += 28
            elif after >= QUIET and after > before * 5 and now > before * 5:
                found.append((order[i], "gained"))
                i += 28
            else:
                i += 1
        return found

    def visible(self, end: str | None = None) -> bool:
        """Whether customers are paying into the wallets we know, in the two weeks up to a day."""
        recent = self.window(end or self.last, 14)
        return len(recent) >= 10 and median(self.count(d) for d in recent) >= QUIET

    def steady(self, first: str, last: str) -> bool:
        """Whether the whole span can be compared: visible at both ends, and no step inside it."""
        return (self.visible(last) and self.visible(str(date.fromisoformat(first) + timedelta(13)))
                and not any(first <= d <= last for d, _ in self.breaks()))


def unmeasured(s: Series, end: str, window: int = WINDOW) -> str | None:
    """Why a company gets no figure: "days" could not be read, or its wallets are "quiet". None if it gets one."""
    if len(s.window(end, window)) < 0.9 * window or len(s.window(end, 14)) < 10:
        return "days"
    return None if s.visible(end) else "quiet"


def series(days: list[Day]) -> dict[str, Series]:
    grouped: dict[str, list[Day]] = defaultdict(list)
    for d in days:
        grouped[d.company].append(d)
    return {c: Series(c, ds) for c, ds in sorted(grouped.items())}


def total(days: list[Day], side: str) -> Range:
    return Range(*(sum(d.total(side, m) for d in days) for m in ("usd", "low", "high")))


def net(days: list[Day]) -> Range:
    """Deposits less withdrawals. Its range is the widest that the two sides allow."""
    i, o = total(days, "deposits"), total(days, "withdrawals")
    return Range(i.value - o.value, i.low - o.high, i.high - o.low)


def months(s: Series) -> dict[str, list[Day]]:
    """Whole calendar months only."""
    out: dict[str, list[Day]] = defaultdict(list)
    for d in sorted(s.days):
        out[d[:7]].append(s.days[d])
    def length(m: str) -> int:
        first = date.fromisoformat(m + "-01")
        return ((first + timedelta(32)).replace(day=1) - first).days
    return {m: ds for m, ds in out.items() if len(ds) == length(m)}


def growth(s: Series, end: str | None = None, window: int = WINDOW) -> Range | None:
    """This window's deposits against the one before, as a fraction. The range uses each estimate alone."""
    end = end or s.last
    before_end = str(date.fromisoformat(end) - timedelta(window))
    now, before = s.window(end, window), s.window(before_end, window)
    first = str(date.fromisoformat(end) - timedelta(2 * window - 1))
    if min(len(now), len(before)) < 0.9 * window or not s.steady(first, end):
        return None
    a, b = total(now, "deposits"), total(before, "deposits")
    def change(x: float, y: float) -> float:
        return (x / len(now)) / (y / len(before)) - 1
    if min(b.low, b.value, b.high) <= 0:
        return None
    each = [change(a.value, b.value), change(a.low, b.low), change(a.high, b.high)]
    return Range(each[0], min(each), max(each))


def shares(all_series: dict[str, Series], end: str, window: int = WINDOW) -> dict[str, Range]:
    """Each visible company's part of what we can see. It is not a share of the whole market."""
    seen = {c: total(s.window(end, window), "deposits") for c, s in all_series.items()
            if unmeasured(s, end, window) is None}
    out = {}
    for c, r in seen.items():
        others = [o for k, o in seen.items() if k != c]
        def part(mine: float, theirs: float) -> float:
            return mine / (mine + theirs) if mine + theirs else 0.0
        out[c] = Range(part(r.value, sum(o.value for o in others)),
                       part(r.low, sum(o.high for o in others)), part(r.high, sum(o.low for o in others)))
    return out


def weekly_pattern(s: Series) -> dict[str, tuple[float, bool]] | None:
    """Each weekday against the week around it, and whether the gap is more than chance would give."""
    ratios: dict[int, list[float]] = defaultdict(list)
    for d in s.days:
        here = date.fromisoformat(d)
        week = [s.days.get(str(here + timedelta(n))) for n in range(-3, 4)]
        if all(week) and s.visible(d):
            around = mean(w.total("deposits", "low") for w in week)
            if around > 0:
                ratios[here.weekday()].append(s.days[d].total("deposits", "low") / around)
    if len(ratios) < 7 or min(len(r) for r in ratios.values()) < 8:
        return None
    out = {}
    for n, r in sorted(ratios.items()):
        error = stdev(r) / math.sqrt(len(r))
        out[WEEKDAYS[n]] = (mean(r) - 1, abs(mean(r) - 1) > SURE * error)
    return out


def _alert(rule: str, severity: str, company: str, day: str, text: str, *evidence: str) -> Alert:
    return Alert(f"market-flows:{rule}:{company}:{day}", rule, severity, company, text, evidence, day)


def alerts(all_series: dict[str, Series], since: str) -> list[Alert]:
    """Big shifts since a day, worst first."""
    out = []
    for c, s in all_series.items():
        steps = s.breaks()
        for day, kind in steps:
            if day >= since:
                out.append(_alert(
                    f"coverage-{kind}", "high", c, day,
                    f"{c}'s known wallets went quiet. It has probably moved wallets, so check its labels "
                    "before reading this as lost business." if kind == "lost" else
                    f"{c}'s known wallets suddenly became busy. It has probably moved to them, so earlier "
                    "totals were too low."))
        for day in sorted(d for d in s.days if d >= since):
            before = s.window(str(date.fromisoformat(day) - timedelta(1)), 28)
            near = any(abs((date.fromisoformat(day) - date.fromisoformat(b)).days) <= 28 for b, _ in steps)
            if len(before) < 25 or near or not s.visible(day):
                continue
            for side in ("deposits", "withdrawals"):
                usual = [math.log(max(d.total(side), 1)) for d in before]
                mid = median(usual)
                spread = max(1.4826 * median(abs(u - mid) for u in usual), 0.05)
                now = math.log(max(s.days[day].total(side), 1))
                times = math.exp(now - mid)
                if abs(now - mid) > 4 * spread and (times >= 2 or times <= 0.5):
                    calm = median(d.total(side, "low") for d in before)
                    few = times >= 2 and calm and s.days[day].total(side, "low") / calm < 1.5
                    out.append(_alert(
                        f"{side}-shift", "warn", c, day,
                        f"{c}'s {side} were " + (f"{times:.1f} times" if times > 1 else f"down to {100 * times:.0f}% of")
                        + " the usual day"
                        + (", because of a few large transfers." if few else ".")
                        + " A single day can be chance or one customer.",
                        f"day ${s.days[day].total(side):,.0f}", f"usual ${math.exp(mid):,.0f}"))
            week = s.window(day, 7)
            if date.fromisoformat(day).weekday() == 6 and len(week) == 7:
                i, o = total(week, "deposits"), total(week, "withdrawals")
                if i.value and o.low > 1.25 * i.high:
                    out.append(_alert(
                        "net-outflow", "high", c, day,
                        f"{c} paid out over a quarter more than it took in for a week, even on the most "
                        "cautious estimate. It can mean big wins, customers leaving, or a wallet we don't know.",
                        f"in ${i.value:,.0f}", f"out ${o.value:,.0f}"))
    rank = {"critical": 0, "high": 1, "warn": 2}
    return sorted(out, key=lambda a: (rank[a.severity], a.at, a.id))


def compare(s: Series, published: dict[str, float]) -> dict[str, float]:
    """Our whole months over someone else's figure for the same months. Steady is good; near 1 is not expected."""
    ours = months(s)
    return {m: total(ours[m], "deposits").value / usd for m, usd in sorted(published.items())
            if m in ours and usd > 0 and all(s.visible(f"{m}-{n}") for n in (14, 28))}


def confidence(s: Series, book: Book, ratios: dict[str, float], end: str | None = None) -> str:
    """How far to trust a company's totals: visible, well labelled, and in step with published figures."""
    if not s.visible(end):
        return "not enough"
    grades = {w.confidence for w in book.wallets if w.company == s.company}
    r = list(ratios.values())
    if "low" in grades and len(r) < 3:
        return "low"  # some wallets were worked out, not published, and nothing outside backs the total
    if len(r) >= 6 and stdev(r) / mean(r) <= 0.2 and "high" in grades:
        return "high"
    return "medium" if len(r) < 3 or stdev(r) / mean(r) <= 0.35 else "low"


def number(x: float | None, places: int = 0) -> str | None:
    return None if x is None else f"{x:.{places}f}"


def records(all_series: dict[str, Series], book: Book, end: str,
            published: dict[str, dict[str, float]] | None = None, window: int = WINDOW) -> list[dict]:
    """Plain records, shared with the other market agents. A null value means unknown, never zero."""
    first = str(date.fromisoformat(end) - timedelta(window - 1))
    part = shares(all_series, end, window)
    out = []
    for c, s in all_series.items():
        days = s.window(end, window)
        sure = confidence(s, book, compare(s, (published or {}).get(c, {})), end)
        why = unmeasured(s, end, window)
        seen = why is None
        def add(measure: str, r: Range | None, places: int, note: str) -> None:
            out.append({"company": c, "source": "chain", "measure": measure,
                        "value": number(r.value if r else None, places),
                        "low": number(r.low if r else None, places), "high": number(r.high if r else None, places),
                        "confidence": sure if r else "not enough", "from": first, "to": end, "note": note})
        missing = f" Days that could not be read: {window - len(days)}." if len(days) < window else ""
        none = ("Too many days could not be read." + missing if why == "days" else
                "Its labelled wallets are too quiet to be where customers pay.")
        chain = "Labelled Ethereum wallets only. Not revenue or bets." + missing
        add("deposits_usd", total(days, "deposits") if seen else None, 0, chain if seen else none)
        add("withdrawals_usd", total(days, "withdrawals") if seen else None, 0, chain if seen else none)
        add("net_flow_usd", net(days) if seen else None, 0, "Not profit. " + chain if seen else none)
        add("share_of_measured", part.get(c) if seen else None, 4,
            "Share of the companies we can see, on Ethereum, not of the market." if seen else
            "No share, because its deposits could not be measured.")
        g = growth(s, end, window) if seen else None
        add("growth_30d" if window == 30 else f"growth_{window}d", g, 4,
            "Against the same number of days before." if g else "No fair comparison with the days before.")
    return out
