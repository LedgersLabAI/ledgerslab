"""Where a wallet's money came from, across chains, as shares that add up to one.

Each wallet's money is split across the payments into it by dollar value, and
each payer is followed the same way until an owner is known or a limit is met.
This is an estimate: coins mix in a wallet, so no method can say which came
from whom. What could not be followed is reported as unexplained, with the reason.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable

from .records import Transfer, is_service, wallet_key

FAILED = "provider did not answer"
Incoming = Callable[[str, str], tuple[list[Transfer], bool]]


@dataclass
class Trace:
    address: str
    origins: dict[tuple[str, str], Fraction] = field(default_factory=lambda: defaultdict(Fraction))
    unexplained: dict[str, Fraction] = field(default_factory=lambda: defaultdict(Fraction))
    # Direct payers, and whether every payment from each came from a known service.
    payers: dict[str, bool] = field(default_factory=dict)
    chains: set[str] = field(default_factory=set)
    unpriced: int = 0  # payments with no known value or payer, so outside the shares
    cut_short: bool = False  # some wallet had more payments than were read
    failed: bool = False  # a lookup got no answer

    @property
    def explained(self) -> Fraction:
        return sum(self.origins.values(), Fraction())


def percentages(shares: list[Fraction]) -> list[float]:
    """Shares of one as percentages to one decimal place that still total 100."""
    tenths = [int(s * 1000) for s in shares]
    by_loss = sorted(range(len(shares)), key=lambda i: (tenths[i] - shares[i] * 1000, i))
    for i in by_loss[:1000 - sum(tenths)]:
        tenths[i] += 1
    return [t / 10 for t in tenths]


def trace(incoming: Incoming, chain: str, address: str, max_hops: int = 4,
          max_lookups: int = 40, min_share: Fraction = Fraction(1, 100)) -> Trace:
    result, lookups = Trace(address, chains={chain}), 0
    queue = [(chain, address, Fraction(1), 0, frozenset({wallet_key(address)}))]
    while queue:
        queue.sort(key=lambda step: (-step[2], step[0], step[1]))  # the largest first, in any order given
        on, wallet, share, hops, path = queue.pop(0)
        reason = ("more steps than the limit" if hops >= max_hops else
                  "too small to follow" if share < min_share else
                  "lookup limit reached" if lookups >= max_lookups else None)
        if reason is None:
            lookups += 1
            try:
                transfers, complete = incoming(on, wallet)
            except Exception:  # any fault leaves this share unexplained, and holds the withdrawal
                transfers, complete, reason = [], True, FAILED
                result.failed = True
            result.cut_short |= not complete
            result.unpriced += sum(t.usd is None for t in transfers)
            transfers = [t for t in transfers if t.usd is not None]
            reason = reason or (None if transfers else "no payments found")
        if reason:
            result.unexplained[reason] += share
            continue
        total = sum(Fraction(t.usd) for t in transfers)
        for t in transfers:
            part, result.chains = share * Fraction(t.usd) / total, result.chains | {t.chain}
            try:
                payer = wallet_key(t.sender)
            except ValueError:
                result.unexplained["payer not known"] += part
                continue
            if hops == 0:
                result.payers[payer] = result.payers.get(payer, True) and is_service(t.owner_type)
            if t.owner:
                result.origins[(t.owner, t.owner_type or "unknown type")] += part
            elif payer in path:
                result.unexplained["money moving in a circle"] += part
            else:
                queue.append((t.chain, t.sender, part, hops + 1, path | {payer}))
    return result
