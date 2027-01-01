"""Matches a company's own payment records with its provider's, and says what doesn't agree.

Fixed rules, no model. It never moves money and never changes either record.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from .reader import DONE, Ask, Book, Line, Table

MISSING, EXTRA, TWICE_HERE, TWICE_THERE = "missing", "unrecorded", "recorded twice", "listed twice"
AMOUNT, CURRENCY, DIRECTION, STATUS = "amount", "currency", "direction", "status"


@dataclass(frozen=True)
class Finding:
    kind: str
    ref: str
    text: str
    gap: tuple[tuple[str, Decimal], ...]   # per currency: the provider's total less ours
    unsure: str = ""                       # why this may not be a fault


@dataclass
class Result:
    ours: Book
    theirs: Book
    columns: tuple[str, str]
    matched: int = 0                       # references that agree
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def total(self, book: Book) -> dict[str, Decimal]:
        out: dict[str, Decimal] = defaultdict(Decimal)
        for x in book.lines:
            if x.status == DONE:
                out[x.currency] += x.amount
        return dict(out)

    def differences(self) -> dict[str, Decimal]:
        ours, theirs = self.total(self.ours), self.total(self.theirs)
        return {c: theirs.get(c, Decimal(0)) - ours.get(c, Decimal(0)) for c in sorted({*ours, *theirs})}


def _pair(ours: Table, theirs: Table) -> tuple[str, str]:
    """The two columns that hold the same references, judged by how many values they share."""
    a, b = ours.references(), theirs.references()
    scores = sorted(((len(x & y) / min(len(x), len(y)), h, k) for h, x in a.items() for k, y in b.items()),
                    reverse=True)
    if "reference" in ours.settings.get("columns", {}) and "reference" in theirs.settings.get("columns", {}):
        return next(iter(a)), next(iter(b))
    if not scores or scores[0][0] < 0.5 or len(scores) > 1 and scores[1][0] == scores[0][0]:
        raise Ask([f"Which column holds the payment reference that both files share? {t.name} has: "
                   f"{', '.join(h for h in t.heads if h)}." for t in (ours, theirs)])
    return scores[0][1], scores[0][2]


def match(ours: Table, theirs: Table, settle_days: int = 1) -> Result:
    if type(settle_days) is not int or settle_days < 0:
        raise ValueError("settle_days is a whole number of days")
    columns = _pair(ours, theirs)
    notes, asks, books = [], [], []
    for table, other, ref in ((ours, theirs, columns[0]), (theirs, ours, columns[1])):
        lent = ""
        if table.column("currency") is None and "currency" not in table.settings:
            head = other.column("currency")
            seen = {r.get(head, "").upper() for _, r, _ in other.rows} - {""} if head else set()
            lent = other.settings.get("currency", next(iter(seen)) if len(seen) == 1 else "").upper()
            if len(seen) > 1:
                asks.append(f"Which currency is {table.name} in?")
            notes.append(f"{table.name} doesn't say its currency, so I took it to be {lent}." if lent
                         else f"{table.name} doesn't say its currency.")
        try:
            books.append(table.book(ref, lent))
        except Ask as exc:
            asks += exc.questions
    if asks:
        raise Ask(asks)
    a, b = books
    if a.directed != b.directed:
        plain = b if a.directed else a
        raise Ask([f"Nothing in {plain.name} says which payments are money out. Which column shows it, "
                   "or is everything in it money in?"])
    if not a.directed:
        notes.append("Neither file says which payments are money out, so I only compared amounts.")
    result = compare(a, b, settle_days)
    result.columns, result.notes = columns, notes + result.notes
    return result


def _by_ref(book: Book):
    done, other = defaultdict(list), defaultdict(list)
    for x in book.lines:
        (done if x.status == DONE else other)[x.ref].append(x)
    return done, other


def _leftover(a: list[Line], b: list[Line]) -> tuple[list[Line], list[Line], Counter]:
    """What is left once equal payments are paired off, and the payments that were paired."""
    def key(x):
        return x.amount, x.currency
    common = Counter(map(key, a)) & Counter(map(key, b))

    def rest(lines):
        left, out = Counter(common), []
        for x in lines:
            if left[key(x)]:
                left[key(x)] -= 1
            else:
                out.append(x)
        return out
    return rest(a), rest(b), common


def _sum(lines) -> dict[str, Decimal]:
    out: dict[str, Decimal] = defaultdict(Decimal)
    for x in lines:
        out[x.currency] += x.amount
    return out


def _classify(a: list[Line], b: list[Line], common: Counter, other_a, other_b) -> tuple[str, str]:
    if a and b:
        if {x.currency for x in a} != {x.currency for x in b}:
            return CURRENCY, "the two records give different currencies"
        if {x.amount > 0 for x in a} != {x.amount > 0 for x in b}:
            return DIRECTION, "one record says money in and the other says money out"
        return AMOUNT, "the amounts differ"
    here, there = ("we", "the provider") if a else ("the provider", "we")
    lines, other = (a, other_b) if a else (b, other_a)
    if all((x.amount, x.currency) in common for x in lines):
        return (TWICE_HERE, "we recorded it more than once") if a else \
            (TWICE_THERE, "the provider lists it more than once")
    if other:
        verb = "count" if here == "we" else "counts"
        has = "have" if there == "we" else "has"
        return STATUS, f"{here} {verb} it as done, but {there} {has} it as {other[0].status}"
    return (MISSING, "we recorded it, but the provider doesn't list it") if a else \
        (EXTRA, "the provider lists it, but we didn't record it")


def compare(ours: Book, theirs: Book, settle_days: int) -> Result:
    result = Result(ours, theirs, ("", ""))
    (a, wait_a), (b, wait_b) = _by_ref(ours), _by_ref(theirs)
    both = [r for r in a if r in b]
    if both:
        agree = sum(bool(_leftover(a[r], b[r])[2]) for r in both)
        if agree * 2 < len(both):
            raise Ask([f"Only {agree} of the {len(both)} payments in both files have the same amount. Are these "
                       "the right two files, and the right amount and reference columns?"])
    elif a and b:
        raise Ask(["No payment is in both files. Are they for the same provider and the same days?"])
    unread = [{ref for _, ref, _ in book.unread if ref} for book in (ours, theirs)]
    days = [[x.day for x in book.lines if x.day] for book in (ours, theirs)]
    margin = timedelta(days=settle_days)
    for ref in sorted({*a, *b}):
        left, right, common = _leftover(a.get(ref, []), b.get(ref, []))
        gap = _sum(right)
        for currency, amount in _sum(left).items():
            gap[currency] -= amount
        gap = {c: v for c, v in gap.items() if v}
        if not left and not right or left and right and not gap:    # equal, or split differently
            result.matched += 1
            continue
        kind, text = _classify(left, right, common, wait_a.get(ref), wait_b.get(ref))
        unsure = ""
        if ref in unread[0] | unread[1]:
            unsure = "a row with this reference couldn't be read"
        elif kind in (MISSING, EXTRA) and days[0] and days[1]:
            there = days[1] if kind == MISSING else days[0]
            when = [x.day for x in left or right if x.day]
            if not when or min(when) - margin < min(there) or max(when) + margin > max(there):
                unsure = "it is at the edge of the days the other file covers"
        result.findings.append(Finding(kind, ref, text, tuple(sorted(gap.items())), unsure))
    if not (days[0] and days[1]):
        result.notes.append("Without dates in both files, a payment that is only late looks the same as a missing one.")
    return result
