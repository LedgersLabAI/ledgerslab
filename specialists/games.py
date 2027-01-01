"""Game providers: is each game paying as certified, and is the provider's bill right?

It compares rounds, payouts and invoices. It switches no game off and pays no bill
(docs/specialists.md). Run the made-up demo: python -m specialists.games
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit


@dataclass(frozen=True)
class Game:
    """One game for one month: our own record beside the provider's."""
    ref: str
    provider: str
    staked: Decimal
    won: Decimal
    rounds: int
    provider_rounds: int
    provider_staked: Decimal
    provider_won: Decimal
    certified_rtp: Decimal | None        # the share paid back to players, 0.96 for 96%
    spread: Decimal | None               # standard deviation of one round's payout, in stakes
    version: str = ""
    certified_version: str = ""


@dataclass(frozen=True)
class Policy:
    sure: Decimal = Decimal(4)           # standard errors away before it is worth a look
    least_rounds: int = 10_000


def game_problems(g: Game, policy: Policy = Policy()) -> list[tuple[str, str]]:
    if g.rounds < 0 or g.staked < 0 or g.won < 0:
        raise ValueError(f"unusable figures for {g.ref!r}")
    out = []
    if g.version != g.certified_version or not g.version:
        out.append(("GA-1", "the running version isn't the certified one"))
    if g.rounds != g.provider_rounds:
        out.append(("GA-2", f"we have {g.rounds} rounds and the provider has {g.provider_rounds}"))
    if (g.staked, g.won) != (g.provider_staked, g.provider_won):
        out.append(("GA-3", f"stakes differ by {g.staked - g.provider_staked}, wins by {g.won - g.provider_won}"))
    if g.certified_rtp is None or not g.spread:
        out.append(("GA-4", "no certified payback or spread on file, so its fairness can't be checked"))
    elif g.rounds >= policy.least_rounds and g.staked > 0:
        # Assumes stakes of similar size. A few very large bets widen the true spread.
        away = (g.won / g.staked - g.certified_rtp) / (g.spread / Decimal(g.rounds).sqrt())
        if abs(away) > policy.sure:
            out.append(("GA-5", f"it paid back {g.won / g.staked:.2%} against {g.certified_rtp:.2%} certified, "
                        "too far apart for chance"))
    return out


def bill_problems(provider: str, games: list[Game], share: Decimal, invoiced: Decimal,
                  least_fee: Decimal = Decimal(0)) -> list[tuple[str, str]]:
    """The provider's share is of stakes less wins, over all its games, from our own record."""
    kept = sum((g.staked - g.won for g in games if g.provider == provider), Decimal(0))
    due = max(least_fee, kept * share, Decimal(0)).quantize(Decimal("0.01"))
    return [] if abs(due - invoiced) <= Decimal("0.01") else [
        ("GA-6", f"the bill is {invoiced}, and our own figure is {due}")]


def open_case(ref: str, found: list[tuple[str, str]], cases: Cases) -> str | None:
    return cases.propose(f"game:{ref}", "game providers", "look into this", {
        "reasons": [list(f) for f in found]}, "games_lead", hours=24 * 3) if found else None


def questions() -> list[Question]:
    good = Game("slot-1", "studio", Decimal(100000), Decimal(96200), 100000, 100000, Decimal(100000),
                Decimal(96200), Decimal("0.96"), Decimal(5), "1.2", "1.2")

    def ask(name, rules, fault, critical=False, invoiced="380.00", **change):
        g = replace(good, **change)
        return Question(name, (g, Decimal(invoiced)), rules, fault, critical)

    def paid(value):
        return {"won": Decimal(value), "provider_won": Decimal(value)}
    return [
        ask("the version was changed", ("GA-1",), True, True, version="1.3"),
        ask("pays far too much", ("GA-5",), True, True, invoiced="0", **paid(106000)),
        ask("pays far too little", ("GA-5",), True, True, invoiced="1400", **paid(86000)),
        ask("rounds are missing", ("GA-2",), True, provider_rounds=99990),
        ask("the provider counts other wins", ("GA-3",), True, provider_won=Decimal(95000)),
        ask("no certificate", ("GA-4",), True, certified_rtp=None),
        ask("the bill is too high", ("GA-6",), True, invoiced="500"),
        ask("a normal month", (), False), ask("a lucky month for players", (), False, invoiced="0", **paid(100500)),
        ask("a new game with few rounds", (), False, invoiced="0", rounds=200, provider_rounds=200, **paid(150000)),
    ]


def exam() -> Score:
    def answer(facts):
        g, invoiced = facts
        return tuple(r for r, _ in game_problems(g) + bill_problems("studio", [g], Decimal("0.10"), invoiced))
    return sit(answer, questions())


def main() -> None:
    for q in questions():
        g, invoiced = q.facts
        found = game_problems(g) + bill_problems("studio", [g], Decimal("0.10"), invoiced)
        print(f"{q.name}:" + ("".join(f"\n  - {r}: {t}" for r, t in found) or " fine"))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
