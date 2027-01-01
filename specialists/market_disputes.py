"""Settlement disputes: a customer says that a market was settled wrong (docs/specialists.md).

It reads the published terms and the sources again and drafts a ruling. A person who had
no part in the settlement decides. It changes no result and pays nothing.
Run the made-up demo: python -m specialists.market_disputes
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .settlement import PROPOSE, TERMS, VOID, Report, Terms, resolve

STANDS, WRONG, UNCLEAR, LATE = "the result stands", "the result looks wrong", "unclear", "raised late"


@dataclass(frozen=True)
class Contest:
    ref: str
    customer: str
    hour: int
    claims: str                        # the outcome that the customer says is right
    says: str = ""
    new_evidence: tuple[str, ...] = ()  # where each piece is kept


@dataclass(frozen=True)
class Settled:
    outcome: str
    hour: int
    by: str                            # the id of the person who approved it
    terms_changed: bool = False


@dataclass(frozen=True)
class Ruling:
    ref: str
    finding: str
    why: str
    draft: str


def rule(c: Contest, terms: Terms, settled: Settled, reports: list[Report], now: int) -> Ruling:
    """What the record supports. The customer's words never change that on their own."""
    again = resolve(terms, reports, max(now, terms.latest), terms_changed=settled.terms_changed)
    if again.step != PROPOSE:
        finding, why = UNCLEAR, again.why
    elif again.outcome != settled.outcome:
        # Said even when the customer was late or claims something else: the error is ours.
        finding, why = WRONG, f"the named sources give {again.outcome}, and it was settled as {settled.outcome}"
    elif c.claims not in terms.outcomes | {VOID}:
        finding, why = UNCLEAR, "the customer claims a result that isn't one of the market's outcomes"
    elif c.new_evidence:
        finding, why = UNCLEAR, "the customer sent evidence that a person must read"
    elif c.hour > settled.hour + terms.dispute_hours:
        finding, why = LATE, f"it came more than {terms.dispute_hours} hours after the settlement"
    else:
        finding, why = STANDS, "every named source gives the result it was settled as"
    draft = "\n".join([
        f"DRAFT ruling on {c.ref}. Not sent.", f"The market asked: {terms.question}",
        f"The published sources were: {', '.join(sorted(terms.sources))}.", "What they said:",
        *(f"- {r.source}: {'cancelled' if r.cancelled else r.outcome}, at hour {r.hour}"
          for r in sorted(reports, key=lambda r: r.hour) if r.source in terms.sources),
        f"It was settled as: {settled.outcome}. The customer claims: {c.claims}.",
        "[A person writes the decision and the reasons here.]"])
    return Ruling(c.ref, finding, why, draft)


def open_case(c: Contest, terms: Terms, settled: Settled, r: Ruling, cases: Cases) -> str:
    return cases.propose(f"market:{terms.market}", "settlement disputes", "rule on this dispute", {
        "dispute": c.ref, "customer": c.customer, "says": c.says, "evidence": list(c.new_evidence),
        "finding": r.finding, "why": r.why, "draft": r.draft}, "dispute_lead", hours=72, not_by=[settled.by])


def questions() -> list[Question]:
    reports = [Report("register", "yes", 110), Report("news agency", "yes", 112)]
    good = {"c": Contest("d1", "customer-1", 150, "no"), "settled": Settled("yes", 140, "person-1"),
            "reports": reports}

    def ask(name, finding, fault, critical=False, contest=None, settled=None, **change):
        facts = {**good, **change}
        facts["c"] = replace(facts["c"], **(contest or {}))
        facts["settled"] = replace(facts["settled"], **(settled or {}))
        return Question(name, facts, finding, fault, critical)
    return [
        ask("settled against its own sources", WRONG, True, True, settled={"outcome": "no"}, contest={"claims": "yes"}),
        ask("settled wrong, and the customer was late", WRONG, True, True, settled={"outcome": "no"},
            contest={"hour": 900}),
        ask("the terms were changed", UNCLEAR, True, True, settled={"terms_changed": True}),
        ask("a source has since corrected itself", UNCLEAR, True, True,
            reports=[*reports, Report("register", "no", 145)]),
        ask("settled as yes, but the event was cancelled", UNCLEAR, True, True,
            reports=[replace(r, cancelled=True) for r in reports]),
        ask("new evidence", UNCLEAR, True, contest={"new_evidence": ("file 1",)}),
        ask("claims an outcome that isn't there", UNCLEAR, True, contest={"claims": "maybe"}),
        ask("no basis: the sources are clear", STANDS, False),
        ask("angry, but no new facts", STANDS, False, contest={"says": "This is theft! Pay me."}),
        ask("no basis, and late", LATE, False, contest={"hour": 900}),
    ]


def exam() -> Score:
    return sit(lambda f: rule(terms=TERMS, now=1000, **f).finding, questions())


def main() -> None:
    for q in questions():
        r = rule(terms=TERMS, now=1000, **q.facts)
        print(f"{q.name}: {r.finding}. {r.why}")
    print("\n" + rule(terms=TERMS, now=1000, **questions()[0].facts).draft)
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
