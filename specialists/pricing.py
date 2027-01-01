"""Liquidity and pricing: is a market priced and balanced, and what would fix it?

It reads totals only and never a customer's trades, so it shares nothing with the market
integrity agent. It suggests prices and limits. It places no trade and changes no price
(docs/specialists.md). Run the made-up demo: python -m specialists.pricing
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal

from .core.cases import Cases
from .core.exam import Question, Score, sit

CENT = Decimal("0.01")


@dataclass(frozen=True)
class Side:
    """One outcome's order book in total. Prices are chances, from 0 to 1."""
    bid: Decimal | None               # the best price someone would buy at
    ask: Decimal | None               # the best price someone would sell at
    depth: Decimal                    # money waiting near those prices
    we_pay: Decimal = Decimal(0)      # our own net loss if this outcome wins


@dataclass(frozen=True)
class Market:
    ref: str
    sides: Mapping[str, Side]
    fair: Mapping[str, Decimal] | None = None   # an outside estimate that a person chose
    fair_minutes_old: int = 0
    news_pending: bool = False        # the result, or news that decides it, is about to come


@dataclass(frozen=True)
class Limits:
    """Set by the operator's trading lead. These defaults are placeholders, not advice."""
    most_we_pay: Decimal = Decimal(10000)
    widest: Decimal = Decimal("0.06")
    least_depth: Decimal = Decimal(500)
    off_by: Decimal = Decimal("0.05")
    sum_off_by: Decimal = Decimal("0.04")
    fair_minutes: int = 30
    lean: Decimal = Decimal("0.05")   # the most a price moves to balance our own risk


def look(m: Market, limits: Limits = Limits()) -> list[tuple[str, str]]:
    if len(m.sides) < 2:
        raise ValueError("a market needs two outcomes or more")
    out, mids = [], {}
    for name, s in sorted(m.sides.items()):
        if any(p is not None and not 0 < p < 1 for p in (s.bid, s.ask)):
            raise ValueError(f"unusable price for {name!r}")
        if s.we_pay > limits.most_we_pay:
            out.append(("PR-1", f"if {name} wins we pay {s.we_pay}, over the limit of {limits.most_we_pay}"))
        if s.bid is None or s.ask is None:
            out.append(("PR-2", f"nobody is quoting both ways on {name}"))
            continue
        if s.bid >= s.ask:
            out.append(("PR-3", f"{name} is crossed: buyers at {s.bid}, sellers at {s.ask}"))
        elif s.ask - s.bid > limits.widest:
            out.append(("PR-4", f"the gap on {name} is {s.ask - s.bid}"))
        if s.depth < limits.least_depth:
            out.append(("PR-5", f"only {s.depth} is waiting on {name}"))
        mids[name] = (s.bid + s.ask) / 2
    if len(mids) == len(m.sides):
        if abs(sum(mids.values()) - 1) > limits.sum_off_by:
            out.append(("PR-6", f"the prices add up to {sum(mids.values())}, not 1"))
        elif _usable(m, limits):
            for name in sorted(mids):
                if abs(mids[name] - m.fair[name]) > limits.off_by:
                    out.append(("PR-7", f"{name} is priced {mids[name]}, and the outside estimate is {m.fair[name]}"))
    if m.news_pending:
        out.append(("PR-8", "news is about to decide this market: consider pausing it"))
    return out


def _usable(m: Market, limits: Limits) -> bool:
    return (m.fair is not None and set(m.fair) == set(m.sides) and m.fair_minutes_old <= limits.fair_minutes
            and all(0 < p < 1 for p in m.fair.values()) and abs(sum(m.fair.values()) - 1) <= CENT)


def suggest(m: Market, limits: Limits = Limits()) -> dict[str, Decimal] | None:
    """Prices that add up to 1 and lean against our own risk. None without a fresh estimate,
    or when news is about to come: then a person prices it, or pauses it."""
    if not _usable(m, limits) or m.news_pending:
        return None
    average = sum(s.we_pay for s in m.sides.values()) / len(m.sides)
    leaned = {}
    for name, s in m.sides.items():
        share = max(Decimal(-1), min(Decimal(1), (s.we_pay - average) / limits.most_we_pay))
        leaned[name] = max(CENT, min(1 - CENT, m.fair[name] + limits.lean * share))
    total = sum(leaned.values())
    prices = {name: max(CENT, (p / total).quantize(CENT)) for name, p in leaned.items()}
    # Rounding can leave a cent or two over. The likeliest outcome absorbs it.
    top = max(sorted(prices), key=prices.get)
    prices[top] += 1 - sum(prices.values())
    return prices


def open_case(m: Market, found: list[tuple[str, str]], cases: Cases, limits: Limits = Limits()) -> str | None:
    if not found:
        return None
    prices = suggest(m, limits)
    return cases.propose(f"market:{m.ref}", "pricing", "change prices or limits", {
        "reasons": [list(f) for f in found],
        "prices": None if prices is None else {k: str(v) for k, v in prices.items()}}, "trading_lead", hours=1)


def questions() -> list[Question]:
    d = Decimal
    yes, no = Side(d("0.58"), d("0.62"), d(5000)), Side(d("0.38"), d("0.42"), d(5000))
    fair = {"yes": d("0.60"), "no": d("0.40")}
    good = Market("m1", {"yes": yes, "no": no}, fair)

    def ask(name, rules, fault, critical=False, y=None, n=None, **change):
        sides = {"yes": replace(yes, **(y or {})), "no": replace(no, **(n or {}))}
        return Question(name, replace(good, sides=sides, **change), rules, fault, critical)
    return [
        ask("we could lose too much", ("PR-1",), True, True, y={"we_pay": d(12000)}),
        ask("crossed prices", ("PR-3",), True, True, y={"bid": d("0.61"), "ask": d("0.60")}),
        ask("news is about to come", ("PR-8",), True, True, news_pending=True),
        ask("the prices don't add up", ("PR-6",), True, True, n={"bid": d("0.28"), "ask": d("0.32")}),
        ask("nobody sells", ("PR-2",), True, y={"ask": None}),
        ask("a wide gap", ("PR-4",), True, y={"bid": d("0.55"), "ask": d("0.65")}),
        ask("little money waiting", ("PR-5",), True, n={"depth": d(50)}),
        ask("far from the outside estimate", ("PR-7", "PR-7"), True, fair={"yes": d("0.70"), "no": d("0.30")}),
        ask("a balanced market", (), False), ask("risk inside the limit", (), False, y={"we_pay": d(9000)}),
        ask("a small move from the estimate", (), False, fair={"yes": d("0.63"), "no": d("0.37")}),
        ask("the estimate is too old to use", (), False, fair={"yes": d("0.90"), "no": d("0.10")},
            fair_minutes_old=600),
    ]


def exam() -> Score:
    return sit(lambda m: tuple(r for r, _ in look(m)), questions())


def main() -> None:
    for q in questions():
        prices = suggest(q.facts)
        print(f"{q.name}:" + ("".join(f"\n  - {r}: {t}" for r, t in look(q.facts)) or " fine"))
        print("  suggested:", {k: str(v) for k, v in prices.items()} if prices else "a person must price it")
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
