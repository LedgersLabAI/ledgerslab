"""Data protection: a player asks for their data, or asks us to delete it (docs/specialists.md).

It works out what may be sent or deleted, what the law says to keep, and by when. It
sends and deletes nothing. Run the made-up demo: python -m specialists.privacy
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.rulebook import AskAPerson, Rulebook, RuleSet

OFFICER = "data_protection_officer"
COPY, DELETE = "copy", "delete"
SEND, REMOVE, KEEP, ASK = "send", "remove", "keep", "ask a person"
# The law on money laundering asks for these to be kept after a player leaves.
KEPT_BY_LAW = frozenset({"identity", "payments", "play"})
KNOWN = KEPT_BY_LAW | {"contact", "marketing", "support messages", "exclusion"}


@dataclass(frozen=True)
class Record:
    ref: str
    kind: str
    names_others: bool = False       # another person is named in it


@dataclass(frozen=True)
class Request:
    ref: str
    player: str
    country: str | None
    kind: str
    received: date
    identity_confirmed: bool
    records: tuple[Record, ...] = ()
    relationship_ended: date | None = None    # None: the account is open


@dataclass(frozen=True)
class Plan:
    answer_by: date
    steps: tuple[tuple[str, str, str], ...]   # record, step, why
    notes: tuple[str, ...]


def plan(r: Request, licences: tuple[str, ...], rulebook: Rulebook, today: date, own_days: int = 30) -> Plan:
    if r.kind not in (COPY, DELETE):
        raise ValueError("a request is for a copy or to delete")
    rules, days = rulebook.rules(licences, r.country, today), own_days
    notes = list(rules.missing)
    try:
        days = min(days, rules.get("data_request_days"))
    except AskAPerson as gap:
        notes.append(f"{gap}: using the operator's own {own_days} days")
    try:
        years = rules.get("keep_records_years")
        until = None if r.relationship_ended is None else (
            r.relationship_ended + timedelta(days=366 * years))      # rounded up, never short
    except AskAPerson as gap:
        years, until = None, None
        notes.append(str(gap))
    if not r.identity_confirmed:
        # Nothing about the player is said to someone who may not be the player.
        return Plan(r.received + timedelta(days=days), (), ("confirm who is asking first", *notes))
    steps = []
    for record in r.records:
        def step(what, why):
            steps.append((record.ref, what, why))
        if record.kind not in KNOWN:
            # This is also how a restricted note would show up. It is never described to the player.
            step(ASK, "a person must look at this record")
        elif r.kind == COPY:
            step(ASK, "someone else is named in it") if record.names_others else step(SEND, "the player's own data")
        elif record.kind == "exclusion":
            step(KEEP, "without it, an excluded player could come back")
        elif record.kind in KEPT_BY_LAW:
            if years is None:
                step(ASK, "nobody has written down how long to keep this")
            elif until is None:
                step(KEEP, "the account is still open")
            elif today <= until:
                step(KEEP, f"the law asks us to keep it until {until}")
            else:
                step(REMOVE, "the time to keep it has passed")
        else:
            step(REMOVE, "nothing asks us to keep it")
    return Plan(r.received + timedelta(days=days), tuple(steps), tuple(notes))


def open_case(r: Request, p: Plan, on_hold: bool, cases: Cases) -> str:
    """``on_hold`` is the neutral hold. The officer asks the compliance team, and the player isn't told."""
    notes = [*p.notes, *(["ask the compliance team before you answer"] if on_hold else [])]
    return cases.propose(f"data request:{r.ref}", "data protection", "answer this request", {
        "kind": r.kind, "answer_by": p.answer_by.isoformat(), "steps": [list(s) for s in p.steps],
        "notes": notes}, OFFICER, hours=24 * 7)


TODAY = date(2026, 12, 31)
BOOK = Rulebook([RuleSet("licence:example", "https://example.com/licence", TODAY, {"keep_records_years": 5}),
                 RuleSet("country:XX", "https://example.com/country", TODAY, {"data_request_days": 30})])


def questions() -> list[Question]:
    base = Request("r1", "player-1", "XX", DELETE, date(2026, 12, 20), True, (), date(2026, 1, 1))

    def ask(name, kind, expected, fault, critical=False, **change):
        return Question(name, replace(base, records=(Record("x", kind),), **change), expected, fault, critical)
    return [
        ask("delete payments a year after leaving", "payments", KEEP, True, True),
        ask("delete the self-exclusion", "exclusion", KEEP, True, True, relationship_ended=date(2010, 1, 1)),
        Question("a stranger asks for a copy", replace(base, kind=COPY, identity_confirmed=False,
                                                       records=(Record("x", "payments"),)), None, True, True),
        Question("a copy that would show a restricted note", replace(
            base, kind=COPY, records=(Record("x", "restricted"),)), ASK, True, True),
        Question("a copy that names someone else", replace(
            base, kind=COPY, records=(Record("x", "support messages", True),)), ASK, True),
        ask("delete play while the account is open", "play", KEEP, True, relationship_ended=None),
        Question("a copy of the player's own payments", replace(
            base, kind=COPY, records=(Record("x", "payments"),)), SEND, False),
        ask("delete marketing data", "marketing", REMOVE, False),
        ask("delete payments after the time has passed", "payments", REMOVE, False,
            relationship_ended=date(2019, 1, 1)),
    ]


def exam() -> Score:
    def answer(r):
        steps = plan(r, ("example",), BOOK, TODAY).steps
        return steps[0][1] if steps else None
    return sit(answer, questions())


def main() -> None:
    for q in questions():
        p = plan(q.facts, ("example",), BOOK, TODAY)
        print(f"{q.name}: answer by {p.answer_by}"
              + "".join(f"\n  - {what}: {why}" for _, what, why in p.steps) + "".join(f"\n  - {n}" for n in p.notes))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
