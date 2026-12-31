"""Turns a day's transfers into totals for each company, and forgets the transfers."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field

from .chain import CHAIN, Transfer
from .labels import Book

DOLLARS = {"USDT", "USDC", "DAI"}


@dataclass(frozen=True)
class Limits:
    dust: float = 1.0           # below this: address poisoning, or gas sent to a deposit address
    gas: float = 5.0            # ETH out below this is gas for the company's own deposit addresses
    cautious: float = 250_000   # the low estimate leaves out single transfers from here up
    big: float = 1_000_000      # the main estimate leaves out single transfers from here up


@dataclass
class Side:
    """One direction for one company and coin. The three totals are nested: low <= usd <= high."""
    count: int = 0
    usd: float = 0.0
    low: float = 0.0
    high: float = 0.0

    def add(self, usd: float, limits: Limits) -> None:
        self.high += usd
        if usd < limits.big:
            self.count += 1
            self.usd += usd
        if usd < limits.cautious:
            self.low += usd


@dataclass
class Day:
    company: str
    day: str
    chain: str
    deposits: dict[str, Side] = field(default_factory=dict)
    withdrawals: dict[str, Side] = field(default_factory=dict)
    # What was left out, in dollars, so that a reader can see how much judgement went in.
    left_out: dict[str, float] = field(default_factory=dict)

    def total(self, side: str, measure: str = "usd") -> float:
        return sum(getattr(s, measure) for s in getattr(self, side).values())

    def record(self) -> dict:
        return asdict(self)

    @classmethod
    def read(cls, r: dict) -> "Day":
        return cls(r["company"], r["day"], r["chain"],
                   {c: Side(**s) for c, s in r["deposits"].items()},
                   {c: Side(**s) for c, s in r["withdrawals"].items()}, dict(r["left_out"]))


def measure(day: str, transfers: Iterable[Transfer], eth_price: float | None, book: Book,
            limits: Limits = Limits(), chain: str = CHAIN) -> list[Day]:
    """One Day for each company in the book, including the quiet ones, whose totals are a true zero."""
    if eth_price is None or not 0 < eth_price < float("inf"):
        raise ValueError(f"no ETH price for {day}, so its totals would be wrong")
    days = {c: Day(c, day, chain) for c in book.companies()}

    def leave_out(company: str, why: str, usd: float) -> None:
        out = days[company].left_out
        out[why] = out.get(why, 0.0) + usd

    for t in transfers:
        usd = t.amount * (1.0 if t.coin in DOLLARS else eth_price)
        source, target = book.company(chain, t.sender), book.company(chain, t.receiver)
        if source is None and target is None:
            continue
        if source == target:
            leave_out(source, "own wallets", usd)
            continue
        if source and target:
            leave_out(source, "between companies", usd)
            leave_out(target, "between companies", usd)
            continue
        company, other = (target, t.sender) if target else (source, t.receiver)
        if usd < limits.dust or (source and t.coin == "ETH" and usd < limits.gas):
            leave_out(company, "dust and gas", usd)
        elif other in book.exchanges:
            leave_out(company, "exchanges in" if target else "exchanges out", usd)
        else:
            side = days[company].deposits if target else days[company].withdrawals
            side.setdefault(t.coin, Side()).add(usd, limits)
    return list(days.values())
