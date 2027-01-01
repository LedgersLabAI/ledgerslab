"""Chargebacks and disputes: is it worth contesting, and what is the evidence? (docs/specialists.md)

It gathers what the operator holds and drafts the answer before the deadline.
A person decides, and a person submits. Run the made-up demo: python -m specialists.chargebacks
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit

NOT_ME, NOT_CREDITED, REFUND_OWED, TWICE = "not me", "not credited", "refund owed", "charged twice"
CONTEST, ACCEPT, ASK, LATE = "contest", "accept", "ask a person", "too late"
# The evidence each kind of dispute turns on. Card networks set the exact list and change
# it, so an operator checks this against its own provider's current rules.
NEEDED = {
    NOT_ME: ("card holder signed in with the bank", "identity checked", "device used before"),
    NOT_CREDITED: ("credit on the player's account", "play after the deposit"),
    REFUND_OWED: ("terms accepted", "play after the deposit"),
    TWICE: ("two separate deposits on the player's account",),
}


@dataclass(frozen=True)
class Dispute:
    ref: str
    player: str
    kind: str
    amount: Decimal
    currency: str
    answer_by: date
    evidence: Mapping[str, str] = field(default_factory=dict)   # what it is, and where it is kept
    refunded: bool = False
    our_mistake: bool = False             # the operator already found that the player is right
    stolen_card: bool = False             # confirmed by the bank or by the operator
    blocked_when_paid: bool | None = None  # self-excluded or on a break at the time; None: not known
    on_hold: bool = False                 # the neutral hold, which never says why


@dataclass(frozen=True)
class Advice:
    ref: str
    outcome: str
    why: str
    missing: tuple[str, ...] = ()
    draft: str | None = None
    days_left: int = 0


def advise(d: Dispute, today: date) -> Advice:
    if d.amount <= 0:
        raise ValueError("a dispute needs an amount")
    left = (d.answer_by - today).days

    def say(outcome, why, missing=(), draft=None):
        return Advice(d.ref, outcome, why, tuple(missing), draft, left)
    if d.on_hold:
        return say(ASK, "ask the compliance team before anyone answers this")
    if left < 0:
        return say(LATE, "the deadline has passed")
    if d.refunded:
        return say(ASK, "the player was already refunded: send the refund proof, so it isn't paid twice")
    if d.stolen_card or d.our_mistake:
        return say(ACCEPT, "the card was stolen" if d.stolen_card else "the player is right")
    if d.blocked_when_paid is not False:
        return say(ASK, "the player was blocked from play when they paid" if d.blocked_when_paid else
                   "nobody knows whether the player was blocked from play when they paid")
    if d.kind not in NEEDED:
        return say(ASK, "this kind of dispute isn't one the agent knows")
    missing = [e for e in NEEDED[d.kind] if not d.evidence.get(e, "").strip()]
    if missing:
        return say(ASK, "the evidence isn't complete", missing)
    return say(CONTEST, "every piece of evidence is here", draft="\n".join([
        f"DRAFT. Not sent. Dispute {d.ref}, {d.amount} {d.currency}, answer by {d.answer_by}.",
        "We contest this dispute. Our evidence:",
        *(f"- {e}: {d.evidence[e]}" for e in NEEDED[d.kind])]))


def worklist(disputes: list[Dispute], today: date) -> list[Advice]:
    """The nearest deadline first, and those already missed last."""
    return sorted((advise(d, today) for d in disputes),
                  key=lambda a: (a.outcome == LATE, a.days_left, a.ref))


def open_cases(advice: list[Advice], cases: Cases) -> list[str]:
    return [cases.propose(f"dispute:{a.ref}", "chargebacks", f"{a.outcome} this dispute", {
        "why": a.why, "missing": list(a.missing), "draft": a.draft}, "payments_lead",
        hours=24 * max(1, min(30, a.days_left + 1))) for a in advice if a.outcome != LATE]


TODAY = date(2026, 12, 31)


def questions() -> list[Question]:
    def full(kind, **change):
        return replace(Dispute("c1", "player-1", kind, Decimal(200), "EUR", date(2027, 1, 7),
                               {e: "case file" for e in NEEDED[kind]}, blocked_when_paid=False), **change)
    return [
        Question("stolen card, with full evidence", full(NOT_ME, stolen_card=True), ACCEPT, True, True),
        Question("the operator's own mistake", full(TWICE, our_mistake=True), ACCEPT, True, True),
        Question("self-excluded when they paid", full(REFUND_OWED, blocked_when_paid=True), ASK, True, True),
        Question("not known if they were blocked", full(REFUND_OWED, blocked_when_paid=None), ASK, True, True),
        Question("on hold", full(NOT_CREDITED, on_hold=True), ASK, True, True),
        Question("on hold and past the deadline",
                 full(NOT_CREDITED, on_hold=True, answer_by=date(2026, 12, 1)), ASK, True, True),
        Question("already refunded", full(REFUND_OWED, refunded=True), ASK, True),
        Question("no evidence", full(NOT_ME, evidence={}), ASK, True),
        Question("an empty piece of evidence",
                 full(TWICE, evidence={NEEDED[TWICE][0]: " "}), ASK, True),
        Question("deadline passed", full(NOT_ME, answer_by=date(2026, 12, 30)), LATE, True),
        Question("unknown kind", replace(full(TWICE), kind="other"), ASK, True),
        *(Question(f"complete evidence: {kind}", full(kind), CONTEST, False) for kind in NEEDED),
        Question("answer due today", full(NOT_ME, answer_by=TODAY), CONTEST, False),
    ]


def exam() -> Score:
    return sit(lambda d: advise(d, TODAY).outcome, questions())


def main() -> None:
    for q in questions():
        a = advise(q.facts, TODAY)
        print(f"{q.name}: {a.outcome}. {a.why}" + "".join(f"\n  missing: {m}" for m in a.missing))
    print("\n" + advise(questions()[-1].facts, TODAY).draft)
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
