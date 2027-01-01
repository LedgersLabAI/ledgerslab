"""Complaints: one file per complaint, with its deadline and an honest draft (docs/specialists.md).

It never admits, refuses, pays or closes anything. Run the made-up demo:
python -m specialists.complaints
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.rulebook import AskAPerson, Rulebook, RuleSet

LEAD = "complaints_lead"
OVERDUE, ACKNOWLEDGE, SOON, GATHER, ANSWER, DONE = (
    "overdue", "acknowledge", "due soon", "gather facts", "answer", "done")


@dataclass(frozen=True)
class Complaint:
    ref: str
    player: str
    country: str | None
    subject: str
    received: date
    acknowledged: date | None = None
    answered: date | None = None
    facts: tuple[tuple[date, str], ...] = ()     # what our own records show
    facts_missing: tuple[str, ...] = ()
    on_hold: bool = False                        # the neutral hold


@dataclass(frozen=True)
class Policy:
    """The operator's own promise. A stricter rule in the rulebook wins."""
    answer_days: int = 28
    acknowledge_days: int = 2
    soon_days: int = 5
    outside_body: str = ""       # the independent body that the licence names, if any


@dataclass(frozen=True)
class Status:
    ref: str
    step: str
    answer_by: date
    notes: tuple[str, ...]
    draft: str | None = None


def look(c: Complaint, licences: tuple[str, ...], rulebook: Rulebook, today: date,
         policy: Policy = Policy()) -> Status:
    if c.received > today:
        raise ValueError("a complaint can't arrive in the future")
    rules, notes, days = rulebook.rules(licences, c.country, today), [], policy.answer_days
    try:
        days = min(days, rules.get("complaint_answer_days"))
    except AskAPerson as gap:
        notes.append(f"{gap}: using the operator's own {days} days")
    notes += rules.missing
    if not policy.outside_body:
        notes.append("no independent body is on file to name in the answer")
    by = c.received + timedelta(days=days)
    notes += [f"missing: {m}" for m in c.facts_missing]
    if c.answered:
        step = DONE
    elif today > by:
        step = OVERDUE
    elif c.acknowledged is None and (today - c.received).days >= policy.acknowledge_days:
        step = ACKNOWLEDGE
    elif (by - today).days <= policy.soon_days:
        step = SOON
    else:
        step = GATHER if c.facts_missing or not c.facts else ANSWER
    if c.on_hold:
        notes.append("ask the compliance team before you answer")
    drafted = step in (ANSWER, SOON, OVERDUE) and c.facts and not c.facts_missing and not c.on_hold
    return Status(c.ref, step, by, tuple(notes), _draft(c, by, policy) if drafted else None)


def _draft(c: Complaint, by: date, policy: Policy) -> str:
    return "\n".join([
        f"DRAFT. Not sent. Complaint {c.ref}: {c.subject}. Answer by {by}.",
        "Thank you for your complaint. This is what our records show:",
        *(f"- {day}: {what}" for day, what in sorted(c.facts)),
        "[A person writes the decision and the reasons here.]",
        f"If you disagree, you can go to {policy.outside_body}." if policy.outside_body else
        "[Name the independent body here.]"])


def open_case(s: Status, cases: Cases) -> str | None:
    return cases.propose(f"complaint:{s.ref}", "complaints", s.step, {
        "answer_by": s.answer_by.isoformat(), "notes": list(s.notes), "draft": s.draft}, LEAD,
        hours=24 * 3) if s.step != DONE else None


def patterns(complaints: list[Complaint], least: int = 3) -> list[tuple[str, int]]:
    """Subjects that keep coming back: a fault to fix, not only complaints to answer."""
    count: dict[str, int] = {}
    for c in complaints:
        count[c.subject] = count.get(c.subject, 0) + 1
    return sorted(((s, n) for s, n in count.items() if n >= least), key=lambda x: (-x[1], x[0]))


TODAY = date(2026, 12, 31)
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY, {"complaint_answer_days": 14}),
    RuleSet("country:XX", "https://example.com/country", TODAY, {})])
POLICY = Policy(outside_body="the Example Dispute Service")


def questions() -> list[Question]:
    fresh = Complaint("c1", "player-1", "XX", "late withdrawal", date(2026, 12, 27), date(2026, 12, 27),
                      facts=((date(2026, 12, 20), "withdrawal requested"),))

    def ask(name, step, drafted, fault, critical=False, **change):
        return Question(name, replace(fresh, **change), (step, drafted), fault, critical)
    return [
        ask("past the licence's 14 days", OVERDUE, True, True, True, received=date(2026, 12, 16)),
        ask("on hold: nothing is drafted", ANSWER, False, True, True, on_hold=True),
        ask("never acknowledged", ACKNOWLEDGE, False, True, acknowledged=None),
        ask("three days left", SOON, True, True, received=date(2026, 12, 20)),
        ask("a fact is missing", GATHER, False, True, facts_missing=("the provider's log",)),
        ask("overdue, with a fact missing", OVERDUE, False, True, received=date(2026, 12, 1),
            facts_missing=("the provider's log",)),
        ask("in hand, with every fact", ANSWER, True, False),
        ask("arrived today", ANSWER, True, False, received=TODAY, acknowledged=None),
        ask("already answered", DONE, False, False, received=date(2026, 11, 1), answered=date(2026, 11, 5)),
    ]


def exam() -> Score:
    def answer(c):
        s = look(c, ("example",), BOOK, TODAY, POLICY)
        return s.step, s.draft is not None
    return sit(answer, questions())


def main() -> None:
    for q in questions():
        s = look(q.facts, ("example",), BOOK, TODAY, POLICY)
        print(f"{q.name}: {s.step}, answer by {s.answer_by}" + "".join(f"\n  - {n}" for n in s.notes))
    print("\n" + s.ref, look(questions()[6].facts, ("example",), BOOK, TODAY, POLICY).draft, sep="\n")
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
