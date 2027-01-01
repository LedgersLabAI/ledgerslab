"""Settlement, for bets and prediction markets: what was the result, and was it paid right?

It proposes a result only when the market's own named sources agree, and it checks
payouts to the cent. It never settles a market and never pays (docs/specialists.md).
Run the made-up demo: python -m specialists.settlement
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit

PROPOSE, WAIT, ASK = "propose", "wait", "ask a person"
VOID = "void"


@dataclass(frozen=True)
class Terms:
    """What customers were told when they traded. Nothing here may change afterwards."""
    market: str
    question: str
    outcomes: frozenset[str]
    sources: frozenset[str]           # who decides, as published
    earliest: int                     # hours since any fixed moment; no result counts before it
    latest: int                       # with no result by now, a person decides
    dispute_hours: int = 24           # how long a result stands before it is final
    void_if_cancelled: bool | None = None   # None: the terms don't say


@dataclass(frozen=True)
class Report:
    source: str
    outcome: str
    hour: int
    final: bool = True
    cancelled: bool = False


@dataclass(frozen=True)
class Proposal:
    outcome: str | None
    step: str
    why: str


def resolve(terms: Terms, reports: list[Report], now: int, disputes: int = 0,
            terms_changed: bool = False) -> Proposal:
    if len(terms.outcomes) < 2 or not terms.sources or terms.latest < terms.earliest:
        return Proposal(None, ASK, "the published terms don't say how this market is settled")
    if terms_changed:
        return Proposal(None, ASK, "the terms changed after trading began")
    newest: dict[str, Report] = {}
    for r in sorted(reports, key=lambda r: r.hour):
        if r.source in terms.sources and r.hour <= now:
            newest[r.source] = r
    if any(r.cancelled for r in newest.values()):
        if terms.void_if_cancelled and set(newest) == terms.sources and all(
                r.cancelled and r.final for r in newest.values()):
            return Proposal(VOID, PROPOSE, "every named source says it was cancelled, and the terms void it")
        return Proposal(None, ASK, "a source says it was cancelled")
    unknown = {r.outcome for r in newest.values()} - terms.outcomes
    if unknown:
        return Proposal(None, ASK, "a source gives a result that isn't one of the market's outcomes")
    if len({r.outcome for r in newest.values() if r.final}) > 1:
        return Proposal(None, ASK, "the named sources disagree")
    if disputes:
        return Proposal(None, ASK, "customers dispute the result")
    if any(r.hour < terms.earliest and r.final for r in newest.values()):
        return Proposal(None, ASK, "a source gave a final result before the event could be over")
    ready = set(newest) == terms.sources and all(r.final for r in newest.values())
    if not ready:
        return Proposal(None, ASK if now > terms.latest else WAIT,
                        "there is no final result from every named source")
    stood = now - max(r.hour for r in newest.values())
    if stood < terms.dispute_hours:
        return Proposal(None, WAIT, f"customers have {terms.dispute_hours - stood} more hours to dispute it")
    return Proposal(next(iter(newest.values())).outcome, PROPOSE, "every named source agrees, and nobody disputes it")


def open_case(terms: Terms, p: Proposal, cases: Cases) -> str | None:
    if p.step == WAIT:
        return None
    action = f"settle as {p.outcome}" if p.step == PROPOSE else "decide how to settle this"
    return cases.propose(f"market:{terms.market}", "settlement", action,
                         {"question": terms.question, "why": p.why}, "settlement_lead", hours=48)


@dataclass(frozen=True)
class Ticket:
    """A settled bet. ``price`` is decimal odds at a bookmaker. In a prediction market a share
    that pays 1 and cost 0.40 has a price of 1 / 0.40, so both kinds are checked the same way."""
    ref: str
    side: str
    stake: Decimal
    price: Decimal
    paid: Decimal
    fee: Decimal = Decimal(0)    # as published, taken from winnings only
    cent: Decimal = Decimal("0.01")


def owed(t: Ticket, outcome: str) -> Decimal:
    if t.stake <= 0 or t.price < 1 or not 0 <= t.fee < 1:
        raise ValueError(f"unusable ticket {t.ref!r}")
    if outcome == VOID:
        return t.stake
    if t.side != outcome:
        return Decimal(0)
    winnings = t.stake * (t.price - 1)
    return (t.stake + winnings * (1 - t.fee)).quantize(t.cent, ROUND_DOWN)


def check_paid(tickets: list[Ticket], outcome: str) -> list[tuple[str, Decimal]]:
    """Every ticket paid wrong, with what is still owed (or, below zero, was overpaid).

    One cent either way is rounding, so it isn't reported."""
    gaps = [(t.ref, owed(t, outcome) - t.paid, t.cent) for t in tickets]
    return [(ref, gap) for ref, gap, cent in gaps if abs(gap) > cent]


TERMS = Terms("m1", "Will the example bill pass?", frozenset({"yes", "no"}),
              frozenset({"register", "news agency"}), 100, 300)


def _step(facts) -> str:
    p = resolve(**facts)
    return p.outcome or p.step


def questions() -> list[Question]:
    both = [Report("register", "yes", 110), Report("news agency", "yes", 112)]
    good = {"terms": TERMS, "reports": both, "now": 200}

    def bad(name, expected, critical=False, **change):
        return Question(name, (_step, {**good, **change}), expected, True, critical)

    def paid(name, expected, fault, outcome="yes", **change):
        t = replace(Ticket("t1", "yes", Decimal(10), Decimal("2.5"), Decimal(25)), **change)
        return Question(name, (lambda f: tuple(check_paid(*f)), ([t], outcome)), expected, fault)
    gone = [replace(r, cancelled=True) for r in both]
    voids = replace(TERMS, void_if_cancelled=True)
    return [
        bad("the sources disagree", ASK, True, reports=[both[0], replace(both[1], outcome="no")]),
        bad("a source nobody named", WAIT, True, reports=[both[0], Report("a blog", "yes", 110)]),
        bad("a source changed its mind", ASK, True, reports=[*both, Report("register", "no", 150)]),
        bad("customers dispute it", ASK, True, disputes=1),
        bad("the terms changed after trading began", ASK, True, terms_changed=True),
        bad("a final result before the event", ASK, True, reports=[replace(r, hour=50) for r in both]),
        bad("cancelled, and the terms don't say", ASK, True, reports=gone),
        bad("only one source has reported", WAIT, reports=both[:1]),
        bad("a provisional result", WAIT, reports=[both[0], replace(both[1], final=False)]),
        bad("still inside the dispute period", WAIT, now=120),
        bad("nothing by the last date", ASK, reports=[], now=301),
        bad("an outcome that isn't in the market", ASK, reports=[replace(r, outcome="maybe") for r in both]),
        bad("no named source", ASK, terms=replace(TERMS, sources=frozenset())),
        paid("underpaid winner", (("t1", Decimal(5)),), True, paid=Decimal(20)),
        paid("underpaid by two cents", (("t1", Decimal("0.02")),), True, paid=Decimal("24.98")),
        paid("a loser was paid", (("t1", Decimal(-25)),), True, outcome="no"),
        paid("a void bet kept the stake", (("t1", Decimal(10)),), True, outcome=VOID, paid=Decimal(0)),
        Question("both sources agree and nobody disputes", (_step, good), "yes", False),
        Question("cancelled, and the terms void it", (_step, {**good, "terms": voids, "reports": gone}),
                 VOID, False),
        paid("winner paid right", (), False),
        paid("winner paid right after the fee", (), False, fee=Decimal("0.1"), paid=Decimal("23.50")),
        paid("a cent of rounding", (), False, price=Decimal("2.3333"), paid=Decimal("23.34")),
        paid("a loser paid nothing", (), False, outcome="no", paid=Decimal(0)),
    ]


def exam() -> Score:
    return sit(lambda facts: facts[0](facts[1]), questions())


def main() -> None:
    for q in questions():
        if q.facts[0] is _step:
            p = resolve(**q.facts[1])
            print(f"{q.name}: {p.outcome or p.step}. {p.why}")
        else:
            print(f"{q.name}: {[(r, str(gap)) for r, gap in q.facts[0](q.facts[1])] or 'paid right'}")
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
