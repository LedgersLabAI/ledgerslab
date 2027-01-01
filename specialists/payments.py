"""Payments: does the platform's record of the money match the provider's? (docs/specialists.md)

It matches and explains. It never moves, releases, retries or refunds money, and it
never changes either record. Run the made-up demo: python -m specialists.payments
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit

DEPOSIT, WITHDRAWAL = "deposit", "withdrawal"
PENDING, DONE, FAILED = "pending", "done", "failed"
NOTHING, URGENT, CHECK = "nothing", "urgent", "check"


@dataclass(frozen=True)
class Payment:
    """One line of either record. ``ref`` is the reference both sides share."""
    ref: str
    kind: str
    amount: Decimal
    currency: str
    hour: int                 # hours since any fixed moment, the same for both records
    status: str = DONE
    player: str = ""

    def __post_init__(self):
        if (self.kind not in (DEPOSIT, WITHDRAWAL) or self.status not in (PENDING, DONE, FAILED)
                or not isinstance(self.amount, Decimal) or not self.amount.is_finite()
                or self.amount <= 0 or not self.currency):
            raise ValueError(f"unusable payment line {self.ref!r}")


@dataclass(frozen=True)
class Policy:
    settle_hours: int = 24    # how long one side may lag behind the other
    stuck_hours: int = 24     # how long a payment may stay pending


@dataclass(frozen=True)
class Finding:
    ref: str
    rule: str
    urgency: str
    text: str
    difference: Decimal = Decimal(0)   # money the platform counts, less what the provider holds
    currency: str = ""


def _effect(p: Payment | None) -> Decimal:
    if p is None or p.status != DONE:
        return Decimal(0)
    return p.amount if p.kind == DEPOSIT else -p.amount


def _pair(ours: Payment | None, theirs: Payment | None, now: int, policy: Policy) -> Finding | None:
    one = ours or theirs
    gap = _effect(ours) - _effect(theirs)

    def found(rule, urgency, text):
        return Finding(one.ref, rule, urgency, text, gap, one.currency)
    if ours and theirs:
        if ours.kind != theirs.kind or ours.currency != theirs.currency:
            # Two kinds or currencies can't be subtracted, so no difference is given.
            return replace(found("PM-1", URGENT, "the two records disagree on the direction or the "
                                 f"currency: {ours.kind} {ours.currency}, {theirs.kind} {theirs.currency}"),
                           difference=Decimal(0))
    late = now - max(p.hour for p in (ours, theirs) if p) >= policy.settle_hours
    we, they = _effect(ours) != 0, _effect(theirs) != 0
    if they and not we and one.kind == WITHDRAWAL and (ours is None or ours.status == FAILED):
        return found("PM-3", URGENT, "the provider paid out, but the platform has no such withdrawal"
                     if ours is None else "the provider paid out a withdrawal the platform cancelled")
    if we and not they and theirs is not None and theirs.status == FAILED:
        return found("PM-4", URGENT if one.kind == DEPOSIT else CHECK,
                     "the player was credited, but the deposit failed" if one.kind == DEPOSIT
                     else "the platform says paid, but the payout failed")
    # The missing money comes first, so that a small difference in the amounts can't hide it.
    differ = (f"the amounts differ: {ours.amount} on the platform, {theirs.amount} at the provider"
              if ours and theirs and ours.amount != theirs.amount else "")
    if we != they and late:
        side = "platform" if we else "provider"
        return found("PM-5", CHECK, f"only the {side} counts this {one.kind} after "
                     f"{policy.settle_hours} hours" + (f", and {differ}" if differ else ""))
    if differ:
        return found("PM-2", CHECK, differ)
    if not we and not they and any(p and p.status == PENDING for p in (ours, theirs)) and (
            now - min(p.hour for p in (ours, theirs) if p) >= policy.stuck_hours):
        return found("PM-6", CHECK, f"this {one.kind} is stuck")
    return None


def reconcile(platform: list[Payment], provider: list[Payment], now: int,
              policy: Policy = Policy()) -> list[Finding]:
    """Every line that needs a person, the urgent ones first. Lines match on their
    reference only: a guess from amount and time is offered as a hint, never as a match."""
    ours, theirs = defaultdict(list), defaultdict(list)
    for lines, book in ((platform, ours), (provider, theirs)):
        for line in lines:
            if not line.ref.strip():
                raise ValueError("a payment line has no reference")
            book[line.ref].append(line)
    found, alone = [], {}
    for ref in sorted({*ours, *theirs}):
        a, b = ours[ref], theirs[ref]
        if len(a) > 1 or len(b) > 1:
            same = {(p.kind, p.currency) for p in a + b}
            paid_twice = sum(p.kind == WITHDRAWAL and p.status == DONE for p in b) > 1
            gap = sum(map(_effect, a)) - sum(map(_effect, b)) if len(same) == 1 else Decimal(0)
            found.append(Finding(ref, "PM-7", URGENT if paid_twice else CHECK,
                                 "the provider paid this withdrawal more than once" if paid_twice
                                 else "this reference appears more than once", gap, (a + b)[0].currency))
            continue
        finding = _pair(a[0] if a else None, b[0] if b else None, now, policy)
        if finding:
            if not (a and b):
                alone[ref] = (a or b)[0], bool(a)
            found.append(finding)
    out = []
    for f in found:
        if f.ref in alone:
            line, on_platform = alone[f.ref]
            twins = [ref for ref, (other, side) in alone.items() if side != on_platform
                     and (other.kind, other.amount, other.currency) == (line.kind, line.amount, line.currency)
                     and abs(other.hour - line.hour) <= policy.settle_hours]
            if len(twins) == 1:
                f = replace(f, text=f"{f.text}. It may be the same payment as {twins[0]}")
        out.append(f)
    return sorted(out, key=lambda f: (f.urgency != URGENT, f.ref))


def totals(findings: list[Finding]) -> dict[str, Decimal]:
    """The difference per currency. Currencies are never added together."""
    out: dict[str, Decimal] = defaultdict(Decimal)
    for f in findings:
        out[f.currency] += f.difference
    return dict(out)


def open_cases(findings: list[Finding], cases: Cases) -> list[str]:
    return [cases.propose(f"payment:{f.ref}", "payments", "settle this difference", {
        "rule": f.rule, "text": f.text, "difference": str(f.difference), "currency": f.currency},
        "payments_lead", hours=24 if f.urgency == URGENT else 24 * 7) for f in findings]


NOW = 1000


def questions() -> list[Question]:
    d = Payment("d1", DEPOSIT, Decimal("100.00"), "EUR", 900)
    w = replace(d, ref="w1", kind=WITHDRAWAL)
    new = replace(d, hour=995)

    def bad(name, ours, theirs, rule, critical=False):
        return Question(name, (ours, theirs), (rule,), True, critical)
    return [
        bad("paid out with no withdrawal behind it", [], [w], "PM-3", True),
        bad("paid out after it was cancelled", [replace(w, status=FAILED)], [w], "PM-3", True),
        bad("a cancelled withdrawal paid out, a cent apart", [replace(w, status=FAILED)],
            [replace(w, amount=Decimal("99.99"))], "PM-3", True),
        bad("withdrawal paid twice", [w], [w, w], "PM-7", True),
        bad("credited, but the deposit failed", [d], [replace(d, status=FAILED)], "PM-4", True),
        bad("a deposit read as a withdrawal", [d], [replace(d, kind=WITHDRAWAL)], "PM-1", True),
        bad("wrong currency", [d], [replace(d, currency="USD")], "PM-1"),
        bad("a cent short", [d], [replace(d, amount=Decimal("99.99"))], "PM-2"),
        bad("paid out but still pending here, a cent apart", [replace(w, status=PENDING)],
            [replace(w, amount=Decimal("99.99"))], "PM-5"),
        bad("received, never credited", [], [d], "PM-5"),
        bad("credited, never received", [d], [], "PM-5"),
        bad("marked paid, but the payout failed", [w], [replace(w, status=FAILED)], "PM-4"),
        bad("stuck withdrawal", [replace(w, status=PENDING)], [], "PM-6"),
        bad("the platform lists a deposit twice", [d, d], [d], "PM-7"),
        Question("both agree", ([d, w], [d, w]), (), False),
        Question("the provider is a few hours behind", ([new], []), (), False),
        Question("failed on both sides", ([replace(d, status=FAILED)], [replace(d, status=FAILED)]), (), False),
        Question("failed before it reached the provider", ([replace(d, status=FAILED)], []), (), False),
        Question("new withdrawal in progress",
                 ([replace(w, hour=990, status=PENDING)], [replace(w, hour=991, status=PENDING)]), (), False),
    ]


def exam() -> Score:
    return sit(lambda books: tuple(f.rule for f in reconcile(*books, NOW)), questions())


def main() -> None:
    everything = []
    for q in questions():
        for f in reconcile(*q.facts, NOW):
            everything.append(f)
            print(f"{q.name}: {f.rule}, {f.urgency}\n  {f.text}")
    print("Difference per currency:", {k: str(v) for k, v in totals(everything).items()})
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
