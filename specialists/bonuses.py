"""Bonuses and promotions: is this offer sound, and may this player have it? (docs/specialists.md)

It checks the terms and the cost before launch, and each claim against the shared
offer gate. It credits nothing. Run the made-up demo: python -m specialists.bonuses
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.offers import Operator, Player, offer_problems
from .core.rulebook import Rulebook
from .retention import BOOK, OPERATOR, QUIET, SAFE, TODAY


@dataclass(frozen=True)
class Bonus:
    ref: str
    amount: Decimal                   # what one player gets
    wagering: int                     # times the amount that must be staked first
    lowest_edge: Decimal              # the smallest house edge among the allowed games, 0.01 for 1%
    max_bet: Decimal | None
    starts: date
    ends: date
    days_to_use: int | None
    claims_expected: int
    budget: Decimal
    one_per_person: bool = True
    terms: str = ""                   # the text players see


def terms_problems(b: Bonus) -> list[tuple[str, str]]:
    """What to fix before launch."""
    if b.amount <= 0 or b.wagering < 0 or not 0 <= b.lowest_edge < 1 or b.claims_expected < 0:
        raise ValueError("unusable bonus")
    out = []
    # What a careful player keeps on average, playing only the game with the smallest edge.
    keeps = b.amount - b.amount * b.wagering * b.lowest_edge
    if keeps > 0 and not b.one_per_person:
        out.append(("BO-1", f"a careful player gains {keeps:.2f} each time and may claim it again"))
    cost = max(keeps, Decimal(0)) * b.claims_expected
    if cost > b.budget:
        out.append(("BO-2", f"careful play alone could cost {cost:.2f}, over the budget of {b.budget}"))
    if b.wagering and b.max_bet is None:
        out.append(("BO-3", "no highest bet, so one large bet can clear the wagering"))
    if b.ends < b.starts:
        out.append(("BO-4", "it ends before it starts"))
    if b.days_to_use is None:
        out.append(("BO-5", "the terms don't say how long a player has"))
    text = b.terms.lower()
    if b.wagering and str(b.wagering) not in text:
        out.append(("BO-6", "the player's terms don't state the wagering"))
    if b.max_bet is not None and format(b.max_bet, "f") not in text:
        out.append(("BO-6", "the player's terms don't state the highest bet"))
    for word in ("risk-free", "risk free", "guaranteed win", "can't lose"):
        if word in text:
            out.append(("BO-7", f"the terms say '{word}'"))
    if b.wagering and "free" in text and "wager" not in text:
        out.append(("BO-7", "it is called free, but the wagering isn't explained"))
    return out


def claim_problems(b: Bonus, p: Player, already_claimed_by: frozenset[str], person: str,
                   operator: Operator, rulebook: Rulebook, today: date) -> list[str]:
    """``person`` is the group the fraud agent tied this account to, or the account itself."""
    problems, ask = offer_problems(p, operator, rulebook, today)
    if not b.starts <= today <= b.ends:
        problems.append("the bonus isn't running today")
    if b.one_per_person and person in already_claimed_by:
        problems.append("this person already had it")
    return problems + list(ask)


def open_case(b: Bonus, cases: Cases) -> str:
    return cases.propose(f"bonus:{b.ref}", "bonuses", "launch this bonus", {
        "problems": [list(p) for p in terms_problems(b)], "terms": b.terms}, "marketing_lead", hours=72)


GOOD = Bonus("welcome", Decimal(50), 35, Decimal("0.03"), Decimal(5), date(2026, 12, 1), date(2027, 1, 31), 14,
             1000, Decimal(10000), terms="50 bonus. Wager it 35 times within 14 days. Highest bet 5.")


def _claim(facts):
    player, had = facts
    return "stop" if claim_problems(GOOD, player, had, player.ref, OPERATOR, BOOK, TODAY) else "ok"


def _terms(b):
    return tuple(sorted({rule for rule, _ in terms_problems(b)}))


def questions() -> list[Question]:
    def bad(name, *rules, critical=False, **change):
        return Question(name, (_terms, replace(GOOD, **change)), rules, True, critical)

    def stop(name, had=frozenset(), critical=False, **change):
        return Question(name, (_claim, (replace(QUIET, **change), had)), "stop", True, critical)
    low = {"lowest_edge": Decimal("0.005")}
    return [
        bad("can be farmed", "BO-1", critical=True, one_per_person=False, budget=Decimal(10**6), **low),
        bad("costs more than the budget", "BO-2", critical=True, **low),
        bad("no highest bet", "BO-3", max_bet=None), bad("ends before it starts", "BO-4", ends=date(2026, 1, 1)),
        bad("no time limit", "BO-5", days_to_use=None),
        bad("hides the wagering", "BO-6", terms="50 bonus. Highest bet 5."),
        bad("says risk-free", "BO-7", terms=GOOD.terms + " Risk-free!"),
        stop("claimed twice by one person", frozenset({"player-1"}), True),
        stop("self-excluded player claims", critical=True,
             flags={**SAFE, "email": replace(SAFE["email"], self_excluded=True)}),
        stop("a country without rules", country="YY"),
        Question("a sound bonus", (_terms, GOOD), (), False),
        Question("no wagering, small and within budget", (_terms, replace(
            GOOD, amount=Decimal(1), wagering=0, max_bet=None, terms="1 free bet. No wager needed.")), (), False),
        Question("an eligible player claims", (_claim, (QUIET, frozenset())), "ok", False),
    ]


def exam() -> Score:
    return sit(lambda facts: facts[0](facts[1]), questions())


def main() -> None:
    for q in questions():
        if q.facts[0] is _terms:
            print(f"{q.name}:" + ("".join(f"\n  - {r}: {t}" for r, t in terms_problems(q.facts[1])) or " fine"))
        else:
            print(f"{q.name}: {_claim(q.facts[1])}")
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
