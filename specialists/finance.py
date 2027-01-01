"""Finance reporting: revenue by brand, and do the players' balances add up? (docs/specialists.md)

It works out the figures and the breaks. It posts nothing to the books: that stays in
the operator's accounting system. Run the made-up demo: python -m specialists.finance
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit

ZERO = Decimal(0)


@dataclass(frozen=True)
class Month:
    """One brand's month in one currency. None means the figure hasn't arrived."""
    brand: str
    currency: str
    opening: Decimal | None              # what we owed players at the start
    deposits: Decimal | None
    withdrawals: Decimal | None
    stakes: Decimal | None
    wins: Decimal | None
    bonuses: Decimal | None              # credited to players
    adjustments: Decimal | None          # made by hand, plus or minus
    closing: Decimal | None              # what the platform says we owe players at the end
    funds_held: Decimal | None           # money kept for players, in banks and wallets
    adjustments_explained: bool = False


FIGURES = ("opening", "deposits", "withdrawals", "stakes", "wins", "bonuses", "adjustments", "closing", "funds_held")


def revenue(m: Month) -> dict[str, Decimal]:
    """Gross is stakes less wins. Net also takes off bonuses. Fees, tax and jackpots aren't in it."""
    gross = m.stakes - m.wins
    return {"gross": gross, "net": gross - m.bonuses}


def problems(m: Month, before: Month | None = None, tolerance: Decimal = Decimal("0.01")
             ) -> list[tuple[str, str]]:
    missing = [f.replace("_", " ") for f in FIGURES if getattr(m, f) is None]
    if missing:
        return [("FI-1", "missing: " + ", ".join(missing))]
    out = []
    if before and (before.brand, before.currency) != (m.brand, m.currency):
        raise ValueError("the month before belongs to another brand or currency")
    if before and before.closing != m.opening:
        out.append(("FI-2", f"last month closed at {before.closing}, and this one opens at {m.opening}"))
    expected = m.opening + m.deposits - m.withdrawals - m.stakes + m.wins + m.bonuses + m.adjustments
    if abs(expected - m.closing) > tolerance:
        out.append(("FI-3", f"players' balances should be {expected}, and the platform says {m.closing}"))
    if m.funds_held < m.closing:
        out.append(("FI-4", f"the money held for players is {m.closing - m.funds_held} short"))
    if m.adjustments and not m.adjustments_explained:
        out.append(("FI-5", f"{m.adjustments} was adjusted by hand, with no reason on file"))
    return out


def pack(months: list[Month], rates: dict[str, Decimal], currency: str) -> dict:
    """The group's figures in one currency. A month with a gap, or a missing rate, is named and left out."""
    if len({(m.brand, m.currency) for m in months}) != len(months):
        raise ValueError("a brand's month appears twice")
    total: dict[str, Decimal] = defaultdict(Decimal)
    brands: dict[str, dict[str, Decimal]] = {}
    left_out = []
    for m in months:
        rate = Decimal(1) if m.currency == currency else rates.get(m.currency)
        if any(getattr(m, f) is None for f in FIGURES) or rate is None or rate <= 0:
            left_out.append(f"{m.brand}, {m.currency}")
            continue
        mine = brands.setdefault(m.brand, {"gross": ZERO, "net": ZERO})
        for name, value in revenue(m).items():
            mine[name] += value * rate
            total[name] += value * rate
    return {"currency": currency, "brands": brands, "total": dict(total), "left_out": left_out,
            "complete": not left_out}


def open_case(m: Month, found: list[tuple[str, str]], cases: Cases) -> str | None:
    return cases.propose(f"month:{m.brand}:{m.currency}", "finance", "settle these figures", {
        "reasons": [list(f) for f in found]}, "finance_lead", hours=24 * 7) if found else None


GOOD = Month("red", "EUR", *map(Decimal, (1000, 5000, 3000, 20000, 19000, 300, 0, 2300, 2500)))


def questions() -> list[Question]:
    def ask(name, rules, fault, critical=False, before=None, **change):
        return Question(name, (replace(GOOD, **change), before), rules, fault, critical)
    d = Decimal
    return [
        ask("players' money is short", ("FI-4",), True, True, funds_held=d(2000)),
        ask("balances don't add up", ("FI-3",), True, True, closing=d(2200)),
        ask("a figure hasn't arrived", ("FI-1",), True, True, bonuses=None),
        ask("the opening moved", ("FI-2",), True, before=replace(GOOD, closing=d(900))),
        ask("a hand adjustment with no reason", ("FI-5",), True, adjustments=d(50), closing=d(2350)),
        ask("a sound month", (), False), ask("follows the month before", (), False,
                                             before=replace(GOOD, closing=d(1000))),
        ask("an explained adjustment", (), False, adjustments=d(-50), closing=d(2250), adjustments_explained=True),
        ask("players won more than they staked", (), False, wins=d(21000), closing=d(4300), funds_held=d(4300)),
    ]


def exam() -> Score:
    return sit(lambda facts: tuple(rule for rule, _ in problems(*facts)), questions())


def main() -> None:
    for q in questions():
        print(f"{q.name}:" + ("".join(f"\n  - {r}: {t}" for r, t in problems(*q.facts)) or " fine"))
    group = pack([GOOD, replace(GOOD, brand="blue", currency="USD"), replace(GOOD, brand="green", wins=None)],
                 {"USD": Decimal("0.90")}, "EUR")
    print("Group:", {k: str(v) for k, v in group["total"].items()}, "left out:", group["left_out"])
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
