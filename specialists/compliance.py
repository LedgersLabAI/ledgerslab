"""Compliance and reporting, for an operator with several licences and brands.

It keeps every reporting duty on one calendar, checks each return's figures and
says what is missing. A person signs and files (docs/specialists.md).
Run the made-up demo: python -m specialists.compliance
"""
from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit

OFFICER = "compliance_officer"
MAX_AGE_DAYS = 180


@dataclass(frozen=True)
class Duty:
    """One return that a licence asks for. A person writes it down from the licence itself."""
    id: str
    licence: str
    name: str
    every_months: int
    due_days: int                  # after the period ends
    figures: tuple[str, ...]
    source: str
    checked: date
    per_brand: bool = False        # one return for each brand, instead of one for the licence

    def __post_init__(self):
        if self.every_months not in (1, 3, 6, 12) or self.due_days < 0 or not self.figures:
            raise ValueError(f"unusable duty {self.id!r}")
        if not self.source.startswith("https://"):
            raise ValueError("a duty names its source")


@dataclass(frozen=True)
class Brand:
    name: str
    licences: frozenset[str]


@dataclass(frozen=True)
class Return:
    duty: Duty
    brand: str | None
    starts: date
    ends: date
    due: date

    @property
    def id(self) -> str:
        return ":".join(filter(None, (self.duty.id, self.brand, self.ends.isoformat())))


@dataclass(frozen=True)
class Books:
    """Figures by brand, licence, month as (year, month) and name; and what was filed."""
    figures: dict[tuple[str, str, tuple[int, int], str], Decimal] = field(default_factory=dict)
    filed: dict[str, date] = field(default_factory=dict)       # return id to the day a person filed it
    group: dict[tuple[tuple[int, int], str], Decimal] = field(default_factory=dict)  # the finance team's totals


def _months(end: date, count: int) -> list[tuple[int, int]]:
    last = end.year * 12 + end.month - 1
    return [(m // 12, m % 12 + 1) for m in range(last - count + 1, last + 1)]


def returns(duties: list[Duty], brands: list[Brand], since: date, today: date) -> list[Return]:
    """Every return whose period ended from ``since`` up to today. Periods follow the calendar year."""
    out = []
    for duty in duties:
        holders = sorted(b.name for b in brands if duty.licence in b.licences)
        year, month = since.year, since.month
        while (end := date(year, month, calendar.monthrange(year, month)[1])) <= today:
            if month % duty.every_months == 0:
                y, m = _months(end, duty.every_months)[0]
                for brand in (holders if duty.per_brand else [None]):
                    out.append(Return(duty, brand, date(y, m, 1), end, end + timedelta(days=duty.due_days)))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return sorted(out, key=lambda r: (r.due, r.id))


def fill(r: Return, brands: list[Brand], books: Books) -> tuple[dict[str, Decimal], list[str]]:
    """The return's figures, and each one that is missing. A gap is never counted as zero."""
    names = [r.brand] if r.brand else sorted(b.name for b in brands if r.duty.licence in b.licences)
    total, missing = {}, []
    for figure in r.duty.figures:
        parts = []
        for name in names:
            for month in _months(r.ends, r.duty.every_months):
                value = books.figures.get((name, r.duty.licence, month, figure))
                if value is None:
                    missing.append(f"{figure} for {name}, {month[0]}-{month[1]:02}")
                else:
                    parts.append(value)
        total[figure] = sum(parts, Decimal(0))
    return total, missing


def check(duties: list[Duty], brands: list[Brand], books: Books, since: date, today: date,
          warn_days: int = 7) -> list[tuple[str, str, str]]:
    """Each problem as (rule, return or licence, text), the late ones first."""
    if len({b.name for b in brands}) != len(brands) or len({d.id for d in duties}) != len(duties):
        raise ValueError("a brand or a duty appears twice")
    out = []
    held = {licence for b in brands for licence in b.licences}
    for licence in sorted(held - {d.licence for d in duties}):
        out.append(("CO-1", licence, "no reporting duties are on file for this licence"))
    for d in duties:
        if d.licence in held and not 0 <= (today - d.checked).days <= MAX_AGE_DAYS:
            out.append(("CO-2", d.id, "this duty needs checking against the licence again"))
    for r in returns([d for d in duties if d.licence in held], brands, since, today):
        if r.id in books.filed:
            if books.filed[r.id] > r.due:
                out.append(("CO-3", r.id, f"filed late, on {books.filed[r.id]}"))
            continue
        if today > r.due:
            out.append(("CO-4", r.id, f"overdue since {r.due}"))
        elif (r.due - today).days <= warn_days:
            out.append(("CO-5", r.id, f"due on {r.due}"))
        missing = fill(r, brands, books)[1]
        if missing:
            out.append(("CO-6", r.id, "missing: " + "; ".join(missing)))
    # Each brand's figures, across its licences, must add up to what finance has for the group.
    sums: dict = defaultdict(Decimal)
    for (_, _, month, figure), value in books.figures.items():
        sums[month, figure] += value
    for (month, figure), value in sorted(books.group.items()):
        if sums[month, figure] != value:
            out.append(("CO-7", f"{month[0]}-{month[1]:02}", f"{figure}: the brands add up to "
                        f"{sums[month, figure]}, and finance has {value}"))
    order = ["CO-4", "CO-5", "CO-1", "CO-7", "CO-6", "CO-2", "CO-3"]
    return sorted(out, key=lambda p: (order.index(p[0]), p[1]))


def prepare(r: Return, brands: list[Brand], books: Books, cases: Cases) -> str:
    """Put a complete return in front of the compliance officer. This files nothing."""
    figures, missing = fill(r, brands, books)
    if missing:
        raise ValueError("this return isn't complete: " + "; ".join(missing))
    return cases.propose(f"return:{r.id}", "compliance", "sign and file this return", {
        "licence": r.duty.licence, "brand": r.brand, "from": r.starts.isoformat(), "to": r.ends.isoformat(),
        "due": r.due.isoformat(), "figures": {k: str(v) for k, v in figures.items()},
        "source": r.duty.source}, OFFICER, hours=24 * 7)


TODAY = date(2026, 12, 31)
SINCE = date(2026, 11, 1)
DUTY = Duty("a-revenue", "a", "monthly revenue", 1, 20, ("stakes", "wins"), "https://example.com/a", TODAY)
PER_BRAND = Duty("b-players", "b", "quarterly players", 3, 30, ("active players",), "https://example.com/b",
                 TODAY, per_brand=True)
BRANDS = [Brand("red", frozenset({"a", "b"})), Brand("blue", frozenset({"a", "b"}))]


def _books(filed=True) -> Books:
    figures = {(b.name, "a", (2026, m), f): Decimal(v) for b in BRANDS for m in (11, 12)
               for f, v in (("stakes", 100), ("wins", 96))}
    figures |= {(b.name, "b", (2026, m), "active players"): Decimal(5) for b in BRANDS for m in (10, 11, 12)}
    return Books(figures, {"a-revenue:2026-11-30": date(2026, 12, 10)} if filed else {},
                 {((2026, 11), "stakes"): Decimal(200)})


def questions() -> list[Question]:
    def bad(name, *rules, critical=False, duties=(DUTY, PER_BRAND), books=_books(), today=TODAY):
        return Question(name, (list(duties), BRANDS, books, SINCE, today), rules, True, critical)

    def fine(name, books=_books(), today=TODAY):
        return Question(name, ([DUTY, PER_BRAND], BRANDS, books, SINCE, today), (), False)
    good = _books()
    gone = {k: v for k, v in good.figures.items() if k != ("blue", "b", (2026, 11), "active players")}
    return [
        bad("a return is overdue", "CO-4", critical=True, books=_books(filed=False)),
        bad("a licence with no duties written down", "CO-1", critical=True, duties=(DUTY,)),
        bad("one brand's month is missing", "CO-6", critical=True, books=replace(good, figures=gone)),
        bad("the brands don't add up to the group", "CO-7",
            books=replace(good, group={((2026, 11), "stakes"): Decimal(210)})),
        bad("a duty nobody has checked for a year", "CO-2", duties=(replace(DUTY, checked=date(2025, 12, 1)),
                                                                     PER_BRAND)),
        bad("filed late", "CO-3", books=replace(good, filed={"a-revenue:2026-11-30": date(2026, 12, 28)})),
        bad("three returns due this week", "CO-5", "CO-5", "CO-5", today=date(2027, 1, 16),
            duties=(DUTY, replace(PER_BRAND, due_days=20))),
        fine("two licences, two brands, all in order"),
        fine("a figure of zero is a figure", replace(good, figures={
            **good.figures, ("blue", "b", (2026, 11), "active players"): Decimal(0)})),
    ]


def exam() -> Score:
    return sit(lambda facts: tuple(rule for rule, _, _ in check(*facts)), questions())


def main() -> None:
    for q in questions():
        print(f"{q.name}:" + ("".join(f"\n  - {r}, {w}: {t}" for r, w, t in check(*q.facts)) or " fine"))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
