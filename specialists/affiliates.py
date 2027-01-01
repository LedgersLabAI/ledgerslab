"""Affiliates: is the traffic real, is the promotion allowed, is the invoice right?

It checks partners who send players for a commission. It ends no contract and pays
nobody (docs/specialists.md). Run the made-up demo: python -m specialists.affiliates
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit


@dataclass(frozen=True)
class Referred:
    account: str
    person: str                # the group the fraud agent tied it to, or the account itself
    country: str
    deposited: Decimal = Decimal(0)
    staked: Decimal = Decimal(0)
    revenue: Decimal = Decimal(0)   # what the operator kept, after wins and bonuses
    self_excluded_before: bool = False  # already excluded when the affiliate sent them


@dataclass(frozen=True)
class Affiliate:
    ref: str
    person: str
    share: Decimal                 # of revenue, 0.25 for 25%
    fee_per_player: Decimal        # for each new player who really played
    invoiced: Decimal
    players: tuple[Referred, ...] = ()
    promotions: tuple[str, ...] = ()       # texts seen on the affiliate's own pages
    countries: frozenset[str] = frozenset()  # where the affiliate advertises


@dataclass(frozen=True)
class Policy:
    """Placeholders. Each operator's affiliate terms set these."""
    excluded: frozenset[str] = frozenset()
    least_stake: Decimal = Decimal(20)
    hollow_share: Decimal = Decimal("0.5")  # of players who deposited but hardly played
    least_players: int = 10                 # too few to judge below this
    banned_words: tuple[str, ...] = ("risk-free", "risk free", "guaranteed", "get rich", "pay your bills")


def owed(a: Affiliate, policy: Policy) -> Decimal:
    """Commission on real players only: one per person, and nobody who had to be kept out."""
    good, seen = [], set()
    for p in a.players:
        if p.person == a.person or p.self_excluded_before or p.country in policy.excluded:
            continue
        good.append((p, p.person not in seen and p.staked >= policy.least_stake))
        if p.staked >= policy.least_stake:
            seen.add(p.person)
    revenue = max(Decimal(0), sum((p.revenue for p, _ in good), Decimal(0)))
    return (revenue * a.share + a.fee_per_player * sum(new for _, new in good)).quantize(Decimal("0.01"))


def review(a: Affiliate, policy: Policy = Policy()) -> list[tuple[str, str]]:
    if not 0 <= a.share <= 1 or a.fee_per_player < 0 or a.invoiced < 0:
        raise ValueError(f"unusable terms for {a.ref!r}")
    out = []
    if any(p.person == a.person for p in a.players):
        out.append(("AF-1", "the affiliate referred themselves"))
    if any(p.self_excluded_before for p in a.players):
        out.append(("AF-2", "the affiliate sent players who had already excluded themselves"))
    if (a.countries | {p.country for p in a.players}) & policy.excluded:
        out.append(("AF-3", "the affiliate advertises in, or sent players from, an excluded country"))
    if any(not p.country.strip() for p in a.players):
        out.append(("AF-3", "the country of a player they sent is not known"))
    people = {p.person for p in a.players}
    if len(a.players) >= policy.least_players:
        if len(people) <= len(a.players) * (1 - policy.hollow_share):
            out.append(("AF-4", f"{len(a.players)} accounts belong to {len(people)} people"))
        paid = [p for p in a.players if p.deposited > 0]
        hollow = [p for p in paid if p.staked < policy.least_stake]
        if paid and len(hollow) >= policy.hollow_share * len(paid):
            out.append(("AF-5", f"{len(hollow)} of {len(paid)} players who deposited hardly played"))
    for text in a.promotions:
        for word in policy.banned_words:
            if word in text.lower():
                out.append(("AF-6", f"a promotion says '{word}'"))
    due = owed(a, policy)
    if abs(a.invoiced - due) > Decimal("0.01"):
        out.append(("AF-7", f"the invoice is {a.invoiced}, and our own figure is {due}"))
    return out


def open_case(a: Affiliate, found: list[tuple[str, str]], cases: Cases) -> str | None:
    return cases.propose(f"affiliate:{a.ref}", "affiliates", "review this affiliate", {
        "reasons": [list(f) for f in found]}, "affiliate_lead", hours=24 * 7) if found else None


POLICY = Policy(excluded=frozenset({"ZZ"}))


def questions() -> list[Question]:
    def crowd(count=12, **change):
        return tuple(replace(Referred(f"a{n}", f"p{n}", "XX", Decimal(100), Decimal(400), Decimal(20)), **change)
                     for n in range(count))
    # 12 players: 240 revenue at 25% is 60, and 12 fees of 10 make 180.
    good = Affiliate("aff-1", "owner", Decimal("0.25"), Decimal(10), Decimal(180), crowd(), ("Play at Example",),
                     frozenset({"XX"}))

    def bad(name, *rules, critical=False, **change):
        a = replace(good, **change)
        # Invoice the right amount, so that only the planted fault shows.
        a = a if "invoiced" in change else replace(a, invoiced=owed(a, POLICY))
        return Question(name, a, rules, True, critical)
    c = crowd()
    return [
        bad("refers themselves", "AF-1", critical=True, players=(*c, replace(c[0], account="x", person="owner"))),
        bad("sends an excluded player", "AF-2", critical=True,
            players=(*c, replace(c[0], account="x", person="px", self_excluded_before=True))),
        bad("advertises in an excluded country", "AF-3", critical=True, countries=frozenset({"ZZ"})),
        bad("sends a player from nowhere known", "AF-3", players=(*c, replace(c[0], account="x", person="px", country=""))),
        bad("many accounts, few people", "AF-4", players=crowd(person="p1")),
        bad("deposits without play", "AF-5", players=crowd(staked=Decimal(1))),
        bad("promises a guaranteed win", "AF-6", promotions=("Guaranteed wins!",)),
        bad("invoice too high", "AF-7", invoiced=Decimal(400)),
        Question("an honest affiliate", good, (), False),
        Question("a small, new affiliate", replace(good, players=crowd(2), invoiced=Decimal(30)), (), False),
        Question("players won this month", replace(good, players=crowd(revenue=Decimal(-5)),
                                                   invoiced=Decimal(120)), (), False),
    ]


def exam() -> Score:
    return sit(lambda a: tuple(rule for rule, _ in review(a, POLICY)), questions())


def main() -> None:
    for q in questions():
        print(f"{q.name}:" + ("".join(f"\n  - {r}: {t}" for r, t in review(q.facts, POLICY)) or " fine"))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
