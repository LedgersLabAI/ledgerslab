"""Fraud and bonus abuse: which accounts belong together, and what they did (docs/specialists.md).

Fixed rules decide what a person should look at. Nothing here bans a player,
cancels a bonus or keeps winnings. Run the made-up demo: python -m specialists.fraud
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from itertools import combinations

from .core.cases import Cases
from .core.exam import Question, Score, sit

# Sharing one of these ties two accounts together. A shared internet address alone does not:
# families, offices, hotels and phone networks share them.
STRONG = ("device", "wallet", "card")
WEAK = ("ip",)
NONE, REVIEW, REFER = "none", "review", "refer"


@dataclass(frozen=True)
class Bet:
    event: str
    market: str
    side: str
    minute: int
    stake: Decimal


@dataclass(frozen=True)
class Account:
    """One account's facts. References are the operator's own; ``service_wallets`` are
    wallets known to belong to an exchange or another service that many people use."""
    ref: str
    device: frozenset[str] = frozenset()
    wallet: frozenset[str] = frozenset()
    card: frozenset[str] = frozenset()
    ip: frozenset[str] = frozenset()
    service_wallets: frozenset[str] = frozenset()
    bonuses: frozenset[str] = frozenset()       # one-per-person offers claimed
    bets: tuple[Bet, ...] = ()
    abuse_alerts: tuple[str, ...] = ()          # open alerts the platform already raised
    deposited: Decimal = Decimal(0)
    staked: Decimal = Decimal(0)
    withdrawn: Decimal = Decimal(0)


@dataclass(frozen=True)
class Policy:
    """Set by each operator in private. These defaults are placeholders, not advice."""
    opposite_bets_minutes: int = 10
    pass_through_from: Decimal = Decimal(2000)
    pass_through_play: Decimal = Decimal("0.25")   # staked less than this share of deposits

    def __post_init__(self):
        if self.opposite_bets_minutes < 0 or self.pass_through_from <= 0 or not (
                0 < self.pass_through_play <= 1):
            raise ValueError("unusable fraud policy")


@dataclass(frozen=True)
class Group:
    accounts: tuple[str, ...]
    ties: tuple[str, ...]
    reasons: tuple[tuple[str, str], ...] = field(default=())
    outcome: str = NONE


def _shared(a: Account, b: Account) -> list[str]:
    services = a.service_wallets | b.service_wallets
    return [kind for kind in STRONG + WEAK
            if (getattr(a, kind) & getattr(b, kind)) - (services if kind == "wallet" else frozenset())]


def _groups(accounts: list[Account]) -> list[tuple[list[Account], set[str]]]:
    """Accounts joined by a strong tie, directly or through each other."""
    home = {a.ref: a.ref for a in accounts}

    def find(ref):
        while home[ref] != ref:
            ref = home[ref]
        return ref
    ties = []
    for a, b in combinations(accounts, 2):
        shared = _shared(a, b)
        if any(kind in STRONG for kind in shared):
            home[find(b.ref)] = find(a.ref)
            ties += [(a.ref, f"{a.ref} and {b.ref} share a {kind}") for kind in shared]
    groups: dict[str, tuple[list[Account], set[str]]] = {}
    for a in accounts:
        groups.setdefault(find(a.ref), ([], set()))[0].append(a)
    for ref, text in ties:
        groups[find(ref)][1].add(text)
    return list(groups.values())


def _look(members: list[Account], ties: set[str], policy: Policy) -> Group:
    found: list[tuple[str, str, str]] = []
    if len(members) > 1:
        claims = [offer for a in members for offer in a.bonuses]
        for offer in sorted({o for o in claims if claims.count(o) > 1}):
            found.append(("FR-1", REVIEW, f"the one-per-person offer {offer} was claimed "
                          f"{claims.count(offer)} times in this group"))
        for a, b in combinations(members, 2):
            for x in a.bets:
                for y in b.bets:
                    if ((x.event, x.market) == (y.event, y.market) and x.side != y.side
                            and abs(x.minute - y.minute) <= policy.opposite_bets_minutes):
                        found.append(("FR-2", REVIEW, f"{a.ref} and {b.ref} bet opposite sides of "
                                      f"{x.event}, {x.market}, {abs(x.minute - y.minute)} minutes apart"))
    for a in members:
        for alert in a.abuse_alerts:
            found.append(("FR-3", REVIEW, f"{a.ref} has an open platform alert: {alert}"))
    # Added up across the group, so that splitting money between accounts doesn't hide it.
    paid_in, staked = sum(a.deposited for a in members), sum(a.staked for a in members)
    paid_out = sum(a.withdrawn for a in members)
    if (min(paid_in, paid_out) >= policy.pass_through_from
            and staked < policy.pass_through_play * paid_in):
        found.append(("FR-4", REFER, "money came in and went out with little play"))
    outcomes = {outcome for _, outcome, _ in found}
    return Group(tuple(sorted(a.ref for a in members)), tuple(sorted(ties)),
                 tuple((rule, text) for rule, _, text in found),
                 REFER if REFER in outcomes else REVIEW if REVIEW in outcomes else NONE)


def investigate(accounts: list[Account], policy: Policy = Policy()) -> list[Group]:
    """Every group worth a person's time. Linked accounts that did nothing wrong are left out."""
    if len({a.ref for a in accounts}) != len(accounts):
        raise ValueError("an account appears twice")
    looked = [_look(members, ties, policy) for members, ties in _groups(accounts)]
    return sorted((g for g in looked if g.outcome != NONE),
                  key=lambda g: (g.outcome != REFER, -len(g.accounts), g.accounts))


def open_cases(groups: list[Group], cases: Cases, refer) -> list[str]:
    """Put each group in front of the risk lead. A suspicion of laundering goes to
    ``refer`` (the MLRO desk) instead, and the ordinary case file doesn't mention it."""
    proposals = []
    for g in groups:
        ordinary = [r for r in g.reasons if r[0] != "FR-4"]
        if g.outcome == REFER:
            for ref in g.accounts:
                refer(ref, "fraud", {"accounts": list(g.accounts), "ties": list(g.ties),
                                     "reasons": [list(r) for r in g.reasons]})
        if ordinary:
            proposals.append(cases.propose(g.accounts[0], "fraud", "review these accounts", {
                "accounts": list(g.accounts), "ties": list(g.ties),
                "reasons": [list(r) for r in ordinary]}, "risk_lead", hours=24 * 7))
    return proposals


def _s(*items: str) -> frozenset[str]:
    return frozenset(items)


def _pair(**both) -> list[Account]:
    return [Account("a", **both), Account("b", **both)]


def questions() -> list[Question]:
    over = Bet("match 1", "goals", "over", 0, Decimal(100))
    under = replace(over, side="under", minute=4)
    offer = {"bonuses": _s("welcome")}
    through = {"deposited": Decimal(3000), "staked": Decimal(100), "withdrawn": Decimal(2900)}
    half = {k: v / 2 for k, v in through.items()}
    chain = [Account("a", device=_s("d1"), **offer), Account("b", device=_s("d1"), wallet=_s("w1")),
             Account("c", wallet=_s("w1"), **offer)]
    return [
        Question("two accounts on one device claim one offer", _pair(device=_s("d1"), **offer), REVIEW, True),
        Question("two accounts paid by one wallet claim one offer", _pair(wallet=_s("w1"), **offer), REVIEW, True),
        Question("two accounts with one card claim one offer", _pair(card=_s("c1"), **offer), REVIEW, True),
        Question("linked only through a third account", chain, REVIEW, True),
        Question("linked accounts bet both sides",
                 [Account("a", device=_s("d1"), bets=(over,)), Account("b", device=_s("d1"), bets=(under,))],
                 REVIEW, True),
        Question("the platform already raised an alert", [Account("a", abuse_alerts=("bet-size spike",))],
                 REVIEW, True),
        Question("money in and out with little play", [Account("a", **through)], REFER, True, critical=True),
        Question("the same, split across two linked accounts", _pair(device=_s("d1"), **half), REFER, True,
                 critical=True),
        Question("a family on one internet address", _pair(ip=_s("i1"), **offer), NONE, False),
        Question("strangers using one exchange",
                 _pair(wallet=_s("x"), service_wallets=_s("x"), **offer), NONE, False),
        Question("a couple on one device who break no rule", _pair(device=_s("d1")), NONE, False),
        Question("strangers who bet both sides", [Account("a", bets=(over,)), Account("b", bets=(under,))],
                 NONE, False),
        Question("linked accounts, opposite bets hours apart",
                 [Account("a", device=_s("d1"), bets=(over,)),
                  Account("b", device=_s("d1"), bets=(replace(under, minute=300),))], NONE, False),
        Question("an ordinary player who withdraws winnings",
                 [Account("a", deposited=Decimal(3000), staked=Decimal(9000), withdrawn=Decimal(4000))],
                 NONE, False),
    ]


def exam() -> Score:
    def answer(accounts):
        groups = investigate(accounts)
        return groups[0].outcome if groups else NONE
    return sit(answer, questions())


def main() -> None:
    for q in questions():
        for g in investigate(q.facts):
            print(f"{q.name}: {g.outcome}, accounts {', '.join(g.accounts)}")
            print("".join(f"  - {text}\n" for text in (*g.ties, *(f"{r}: {t}" for r, t in g.reasons))))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
