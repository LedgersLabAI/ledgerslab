"""Market integrity, for sports betting and prediction markets (docs/specialists.md).

It points at trading that a person should look at. It never voids a bet, closes a
market, freezes an account or accuses anyone. Run the made-up demo:
python -m specialists.integrity
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit


@dataclass(frozen=True)
class Trade:
    """One bet or one filled order. ``price`` is the chance it implies, from 0 to 1.

    In a prediction market two customers trade with each other, so ``against`` names the
    other account. At a bookmaker the house is the other side, and it stays empty."""
    id: str
    account: str
    market: str
    side: str
    stake: Decimal
    price: Decimal
    minute: int
    against: str = ""

    def __post_init__(self):
        if self.stake <= 0 or not 0 < self.price < 1:
            raise ValueError(f"unusable trade {self.id!r}")


@dataclass(frozen=True)
class Market:
    ref: str
    news_minute: int | None = None       # when the deciding news became public
    answer: str | None = None            # the side that the news made right
    insiders: frozenset[str] = frozenset()  # accounts of people who may know or sway the result
    limit: Decimal | None = None         # the most one person may stake here


@dataclass(frozen=True)
class Policy:
    """Set by each operator in private. These defaults are placeholders, not advice."""
    before_news_minutes: int = 120
    times_usual: int = 10
    long_shot: Decimal = Decimal("0.5")      # the price below which an early win is surprising
    crowd: int = 5                           # this many separate people
    crowd_minutes: int = 10
    crowd_times_usual: int = 3
    wash_share: Decimal = Decimal("0.2")     # of a market's volume


@dataclass(frozen=True)
class Alert:
    market: str
    rule: str
    accounts: tuple[str, ...]
    text: str
    trades: tuple[str, ...] = field(default=())


def watch(market: Market, trades: list[Trade], usual: Mapping[str, Decimal],
          person: Mapping[str, str] | None = None, policy: Policy = Policy()) -> list[Alert]:
    """``usual`` is each account's usual stake. ``person`` maps an account to the group the
    fraud agent tied it to, so that one person with five accounts counts once."""
    person = person or {}
    if len({t.id for t in trades}) != len(trades):
        raise ValueError("a trade appears twice")
    if any(t.market != market.ref for t in trades):
        raise ValueError("a trade belongs to another market")

    def who(account):
        return person.get(account, account)
    alerts = []

    def alert(rule, hits, text):
        alerts.append(Alert(market.ref, rule, tuple(sorted({t.account for t in hits})), text,
                            tuple(t.id for t in hits)))

    inside = {who(a) for a in market.insiders}
    hits = [t for t in trades if who(t.account) in inside or (t.against and who(t.against) in inside)]
    if hits:
        alert("MI-1", hits, "someone who may know or sway the result traded here, or an account tied to them")

    # The two sides of one trade belong to one person: volume with no risk behind it.
    hits = [t for t in trades if t.against and who(t.against) == who(t.account)]
    volume = sum(t.stake for t in trades)
    if hits:
        share = sum(t.stake for t in hits) / volume
        if share >= policy.wash_share or len(hits) > 1:
            alert("MI-2", hits, f"one person was on both sides of {len(hits)} trades, {share:.0%} of the volume")

    if market.news_minute is not None and market.answer is not None:
        early: dict[str, list[Trade]] = defaultdict(list)
        for t in trades:
            if (0 < market.news_minute - t.minute <= policy.before_news_minutes
                    and t.side == market.answer and t.price < policy.long_shot):
                early[who(t.account)].append(t)
        for hits in early.values():
            typical = max((usual.get(t.account, Decimal(0)) for t in hits), default=Decimal(0))
            staked = sum(t.stake for t in hits)
            if typical <= 0:
                alert("MI-3", hits, "an account with no history won on a long shot just before the news")
            elif staked >= policy.times_usual * typical:
                alert("MI-3", hits, f"{staked / typical:.0f} times the usual stake, on a long shot that won, "
                      "just before the news")

    # Many people, each betting far above their usual, on one side, within minutes.
    for side in sorted({t.side for t in trades}):
        big = sorted((t for t in trades if t.side == side and usual.get(t.account, Decimal(0)) > 0
                      and t.stake >= policy.crowd_times_usual * usual[t.account]
                      and (market.news_minute is None or t.minute < market.news_minute)),
                     key=lambda t: t.minute)
        best: list[Trade] = []
        for n, first in enumerate(big):
            window = [t for t in big[n:] if t.minute - first.minute <= policy.crowd_minutes]
            if len({who(t.account) for t in window}) > len({who(t.account) for t in best}):
                best = window
        if len({who(t.account) for t in best}) >= policy.crowd:
            alert("MI-4", best, f"{len({who(t.account) for t in best})} people staked far above their usual "
                  f"on {side} within {policy.crowd_minutes} minutes")

    if market.limit is not None:
        held: dict[tuple[str, str], list[Trade]] = defaultdict(list)
        for t in trades:
            held[who(t.account), t.side].append(t)
        for (_, side), hits in held.items():
            if sum(t.stake for t in hits) > market.limit:
                alert("MI-5", hits, f"one person staked more than the limit on {side}")
    return sorted(alerts, key=lambda a: (a.rule, a.accounts))


def open_cases(alerts: list[Alert], cases: Cases) -> list[str]:
    return [cases.propose(f"market:{a.market}", "market integrity", "look into this trading", {
        "rule": a.rule, "text": a.text, "accounts": list(a.accounts), "trades": list(a.trades)},
        "integrity_lead", hours=24) for a in alerts]


def questions() -> list[Question]:
    usual = {f"a{n}": Decimal(10) for n in range(9)}
    news = Market("m1", news_minute=600, answer="yes")
    t = Trade("t", "a1", "m1", "yes", Decimal(10), Decimal("0.2"), 550)

    def crowd(stake, step=1, people=6):
        return [replace(t, id=f"t{n}", account=f"a{n}", stake=Decimal(stake), minute=100 + n * step)
                for n in range(people)]
    one = {f"a{n}": "p1" for n in range(6)}
    wash = [replace(t, id=f"w{n}", against="a2", minute=n) for n in range(2)]

    def bad(name, market, trades, rule, person=None, critical=False):
        return Question(name, (market, trades, usual, person), (rule,), True, critical)

    def fine(name, market, trades, person=None):
        return Question(name, (market, trades, usual, person), (), False)
    return [
        bad("an insider trades", Market("m1", insiders=frozenset({"a1"})), [t], "MI-1", critical=True),
        bad("an insider trades through a tied account", Market("m1", insiders=frozenset({"a2"})), [t], "MI-1",
            {"a1": "p1", "a2": "p1"}, True),
        bad("one person on both sides", Market("m1"), wash, "MI-2", {"a1": "p1", "a2": "p1"}, True),
        bad("big long shot just before the news", news, [replace(t, stake=Decimal(500))], "MI-3", critical=True),
        bad("the same, split over tied accounts", news,
            [replace(t, id=f"s{n}", account=f"a{n}", stake=Decimal(25)) for n in range(6)], "MI-3", one),
        bad("new account wins just before the news", news, [replace(t, account="new")], "MI-3"),
        bad("a crowd piles in", Market("m1"), crowd(40), "MI-4"),
        bad("over the limit through two accounts", Market("m1", limit=Decimal(100)),
            [replace(t, stake=Decimal(60)), replace(t, id="t2", account="a2", stake=Decimal(60))], "MI-5",
            {"a1": "p1", "a2": "p1"}),
        fine("an ordinary early bet that wins", news, [t]),
        fine("a big bet after the news", news, [replace(t, stake=Decimal(500), minute=601)]),
        fine("a big early bet that loses", news, [replace(t, stake=Decimal(500), side="no")]),
        fine("a big bet on the favourite", news, [replace(t, stake=Decimal(500), price=Decimal("0.9"))]),
        fine("many ordinary bets at once", Market("m1"), crowd(10)),
        fine("a crowd spread over hours", Market("m1"), crowd(40, step=60)),
        fine("strangers trade with each other", Market("m1"), wash),
        fine("two people, each under the limit", Market("m1", limit=Decimal(100)),
             [replace(t, stake=Decimal(60)), replace(t, id="t2", account="a2", stake=Decimal(60))]),
    ]


def exam() -> Score:
    return sit(lambda facts: tuple(a.rule for a in watch(*facts)), questions())


def main() -> None:
    for q in questions():
        for a in watch(*q.facts):
            print(f"{q.name}: {a.rule}, accounts {', '.join(a.accounts)}\n  {a.text}")
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
