"""Follow stolen money forward, wallet by wallet, until it stops, reaches a service or can't be followed.

When a wallet holds stolen and other money, the first money in is taken to be the first out. That is
a convention, not something the chain shows, so every step says what it rests on. Whatever happens,
the shares add up to exactly what was stolen: what can't be followed is reported, with the reason.
"""
from __future__ import annotations

import heapq
from collections import defaultdict, deque
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Callable

from specialists.wallet_screening.records import is_sanctions, is_service

from .records import Move, Place, place

# What a step rests on. Only the first is a plain reading of the chain.
ONLY = "the wallet held nothing else of this kind"
MIXED = "the wallet held other money too, so first in is taken as first out"
SWAP = "one kind of money went out and another came in, in one transaction"
BRIDGE = "a bridge's record joins the two sides"

STILL = "still in the wallet"
FEES = "network fees"
SERVICE = "reached a service"
MIXER = "reached a mixing service"
BURNED = "destroyed on this chain, which is how some bridges move money to another"
NO_ANSWER = "the chain data source gave no answer"
TOO_MANY = "the wallet has too many payments to read them all"
TOO_FAR = "more steps than the limit"
TOO_SMALL = "too small to follow"
TOO_WIDE = "wallet limit reached"
UNCLEAR = "swapped into several things at once"
TANGLED = "payments in one block went round in a circle"
NOT_SEEN = "the wallet's own history doesn't show it arriving"

History = Callable[[str, str], tuple[list[Move], bool]]     # every payment in and out, and if it's all of them
Label = Callable[[str, str], "Owner | None"]                # who a provider says owns it
Bridge = Callable[[Move], Move | None]                       # the same money arriving on the other chain


@dataclass(frozen=True)
class Owner:
    """A provider's claim about a wallet. ``share`` lists who that provider's contract lets the
    operator show it to. Nobody, unless a person has checked the contract and said so."""
    name: str
    kind: str
    source: str
    share: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Step:
    move: Move
    stolen: Fraction  # US dollars, valued when it was stolen
    basis: frozenset[str]  # everything that the link back to the theft rests on
    hop: int


@dataclass(frozen=True)
class Ending:
    chain: str
    address: str
    asset: str
    amount: Fraction
    stolen: Fraction
    reason: str
    basis: frozenset[str]
    tx: str
    at: float
    owner: Owner | None = None


@dataclass
class Trail:
    stolen: Fraction = Fraction()
    steps: list[Step] = field(default_factory=list)
    endings: list[Ending] = field(default_factory=list)
    wallets: dict[Place, int] = field(default_factory=dict)  # each wallet followed, and its distance
    certain: set[Place] = field(default_factory=set)  # reached without any assumption


@dataclass
class _Lot:
    amount: Fraction
    stolen: Fraction
    basis: frozenset[str]
    hop: int
    tx: str
    at: float


class _Wallet:
    def __init__(self):
        self.lots: dict[str, deque[_Lot]] = defaultdict(deque)
        self.known: set[tuple] = set()    # every payment in its history
        self.settled: set[tuple] = set()  # the payments in that have been counted
        self.owner: Owner | None = None

    def take(self, asset: str, amount: Fraction) -> list[_Lot]:
        """The oldest money first. Money that the history can't explain comes last, and is clean."""
        lots, parts = self.lots[asset], []
        mixed = any(x.stolen for x in lots) and any(not x.stolen for x in lots)
        while amount > 0 and lots:
            lot = lots[0]
            used = min(lot.amount, amount)
            share = lot.stolen * used / lot.amount
            basis = lot.basis | {MIXED if mixed else ONLY} if lot.stolen else lot.basis
            parts.append(_Lot(used, share, basis, lot.hop, lot.tx, lot.at))
            amount -= used
            if used == lot.amount:
                lots.popleft()
            else:
                lot.amount -= used
                lot.stolen -= share
        if amount > 0:
            parts.append(_Lot(amount, Fraction(), frozenset(), 0, "", 0.0))
        return parts


class _Run:
    def __init__(self, history, label, bridge, max_hops, max_wallets, min_usd):
        self.history, self.label, self.bridge = history, label, bridge
        self.max_hops, self.max_wallets, self.min_usd = max_hops, max_wallets, min_usd
        self.trail, self.wallets, self.queue = Trail(), {}, []
        self.arriving: dict[tuple, list[_Lot]] = {}

    @staticmethod
    def when(m: Move) -> tuple:
        return m.at, m.chain, m.pos

    def push(self, m: Move, side: int, who: Place) -> None:
        heapq.heappush(self.queue, (self.when(m), repr(m.key), side, who, m))

    def end(self, m: Move, parts: list[_Lot], reason: str, owner=None) -> None:
        for p in parts:
            if p.stolen:
                self.trail.endings.append(Ending(m.chain, m.receiver, m.asset, p.amount, p.stolen, reason,
                                                 p.basis, m.tx, m.at, owner))

    def deliver(self, m: Move, parts: list[_Lot]) -> None:
        """Stolen money has just been sent in ``m``. Decide whether to follow it further."""
        stolen = sum((p.stolen for p in parts), Fraction())
        if not stolen:
            return
        basis, hop = frozenset().union(*(p.basis for p in parts if p.stolen)), max(p.hop for p in parts) + 1
        self.trail.steps.append(Step(m, stolen, basis, hop))
        parts = [_Lot(p.amount, p.stolen, p.basis, hop, m.tx, m.at) for p in parts]
        if not m.receiver:
            return self.end(m, parts, FEES)
        who = place(m.chain, m.receiver)
        try:
            other = self.bridge(m) if hop <= self.max_hops else None
        except Exception:
            other = None
        if other is not None:
            scale = Fraction(other.amount) / sum(p.amount for p in parts)
            return self.deliver(other, [_Lot(p.amount * scale, p.stolen,
                                             p.basis | {BRIDGE} if p.stolen else p.basis, hop, other.tx, other.at)
                                        for p in parts])
        if m.receiver == "0x" + "0" * 40:
            return self.end(m, parts, BURNED)
        if who not in self.wallets:
            try:
                owner = self.label(*who)
            except Exception:
                owner = None
            name, kind = (owner.name, owner.kind) if owner else (None, None)
            said = f"{name or ''} {kind or ''}".lower()
            mixer = any(word in said for word in ("mixer", "mixing", "tumbler", "coinjoin", "tornado"))
            if mixer or is_service(kind) or is_sanctions(name, kind):
                return self.end(m, parts, MIXER if mixer else SERVICE, owner)
            reason = (TOO_FAR if hop > self.max_hops else TOO_SMALL if stolen < self.min_usd
                      else TOO_WIDE if len(self.wallets) >= self.max_wallets else self.load(who, m))
            if reason:
                return self.end(m, parts, reason, owner)
            self.wallets[who].owner = owner
        wallet = self.wallets[who]
        self.trail.wallets[who] = min(hop, self.trail.wallets.get(who, hop))
        if not basis - {ONLY}:
            self.trail.certain.add(who)
        if m.key not in wallet.known:
            return self.end(m, parts, NOT_SEEN)
        if m.key in wallet.settled:
            return self.end(m, parts, TANGLED)
        self.arriving[m.key] = parts

    def load(self, who: Place, first: Move) -> str | None:
        """Read a wallet's history, and replay what happened before the stolen money arrived."""
        try:
            moves, complete = self.history(*who)
            if not complete:
                return TOO_MANY
            moves = sorted({m.key: m for m in moves if m.chain == who[0]
                            and who[1] in (m.sender, m.receiver)}.values(), key=self.when)
        except Exception:
            return NO_ANSWER
        wallet = self.wallets[who] = _Wallet()
        wallet.known = {m.key for m in moves}
        for m in moves:
            if m.key != first.key and self.when(m) < self.when(first):
                if m.sender == m.receiver:
                    continue
                if m.receiver == who[1]:
                    wallet.lots[m.asset].append(_Lot(Fraction(m.amount), Fraction(), frozenset(), 0, m.tx, m.at))
                else:
                    wallet.take(m.asset, Fraction(m.amount))
            elif m.sender != m.receiver:
                self.push(m, 0 if m.sender == who[1] else 1, who)
        return None

    def transaction(self) -> None:
        """Settle everything in one block. Sources don't agree on the order inside it, so each payment
        waits for what it needs."""
        when, todo = self.queue[0][0], []

        def gather():
            while self.queue and self.queue[0][0] <= when:
                _, _, side, who, m = heapq.heappop(self.queue)
                todo.append((side, who, m))

        gather()
        while todo:
            def waits(item):
                side, who, m = item
                if side == 0:  # money can't leave before the same kind has come in
                    return any(s == 1 and w == who and o.asset == m.asset and o.key != m.key for s, w, o in todo)
                sender = place(m.chain, m.sender)  # nor arrive before it left, or before the swap that bought it
                return any(s == 0 and (w == sender and o.key == m.key or w == who and o.tx == m.tx and o.asset != m.asset
                                      and o.receiver)
                           for s, w, o in todo)

            side, who, m = item = next((i for i in todo if not waits(i)), None) or min(
                todo, key=lambda i: i[0])  # a circle inside one block: start with a payment out
            wallet = self.wallets[who]
            if side == 1:
                todo.remove(item)
                wallet.settled.add(m.key)
                parts = self.arriving.pop(m.key, None) or [
                    _Lot(Fraction(m.amount), Fraction(), frozenset(), 0, m.tx, m.at)]
                wallet.lots[m.asset].extend(parts)
            else:
                self.leave(who, wallet, m, todo)
            gather()

    def leave(self, who, wallet, m, todo) -> None:
        outs = [i for i in todo if i[0] == 0 and i[1] == who and i[2].receiver and i[2].tx == m.tx]
        ins = [i for i in todo if i[0] == 1 and i[1] == who and i[2].tx == m.tx and i[2].asset not in {o[2].asset for o in outs}
               and i[2].key not in self.arriving]
        if not (m.receiver and ins):
            todo.remove((0, who, m))
            return self.deliver(m, wallet.take(m.asset, Fraction(m.amount)))
        # A swap: the stolen share of what went out becomes the same share of what came in.
        parts = []
        for out in outs:
            todo.remove(out)
            taken = wallet.take(out[2].asset, Fraction(out[2].amount))
            parts += taken
            stolen = sum((p.stolen for p in taken), Fraction())
            if stolen:
                basis = frozenset().union(*(p.basis for p in taken if p.stolen))
                self.trail.steps.append(Step(out[2], stolen, basis, max(p.hop for p in taken) + 1))
        stolen = sum((p.stolen for p in parts), Fraction())
        if not stolen:
            return
        basis = frozenset().union(*(p.basis for p in parts if p.stolen)) | {SWAP}
        hop = max(p.hop for p in parts)
        if len({i[2].asset for i in ins}) > 1:
            return self.end(m, [_Lot(Fraction(m.amount), stolen, basis, hop, m.tx, m.at)], UNCLEAR)
        # Shares are only comparable by amount when one kind of money went out.
        dirty = (sum(p.amount for p in parts if p.stolen) / sum(p.amount for p in parts)
                 if len({o[2].asset for o in outs}) == 1 else Fraction(1))
        total = sum(Fraction(i[2].amount) for i in ins)
        for i in ins:
            amount = Fraction(i[2].amount)
            share = stolen * amount / total
            lots = [_Lot(amount * dirty, share, basis, hop, i[2].tx, i[2].at)]
            if dirty < 1:
                lots.append(_Lot(amount * (1 - dirty), Fraction(), frozenset(), 0, i[2].tx, i[2].at))
            self.arriving[i[2].key] = lots
            self.trail.steps.append(Step(i[2], share, basis, hop))


def trace(stolen: list[Move], history: History, label: Label = lambda chain, address: None,
          bridge: Bridge = lambda move: None, max_hops: int = 12, max_wallets: int = 60,
          min_usd: Decimal = Decimal(100)) -> Trail:
    """``stolen`` is the payments out of the operator's wallets that a person has confirmed as theft.
    Each needs its value in US dollars, because the trail is measured against it."""
    if not stolen or len({m.key for m in stolen}) != len(stolen):
        raise ValueError("a trace needs the stolen payments, each of them once")
    if any(m.usd is None or not m.receiver for m in stolen):
        raise ValueError("each stolen payment needs a receiver and its value in US dollars")
    run = _Run(history, label, bridge, max_hops, max_wallets, Fraction(min_usd))
    run.trail.stolen = sum((Fraction(m.usd) for m in stolen), Fraction())
    for m in sorted(stolen, key=run.when):
        while run.queue and run.queue[0][0] < run.when(m):
            run.transaction()
        run.deliver(m, [_Lot(Fraction(m.amount), Fraction(m.usd), frozenset(), 0, m.tx, m.at)])
    while run.queue:
        run.transaction()
    for (chain, address), wallet in run.wallets.items():
        for asset, lots in wallet.lots.items():
            for lot in lots:
                if lot.stolen:
                    run.trail.endings.append(Ending(chain, address, asset, lot.amount, lot.stolen, STILL,
                                                    lot.basis, lot.tx, lot.at, wallet.owner))
    # A payment that never settled is still accounted for.
    missing = run.trail.stolen - sum((e.stolen for e in run.trail.endings), Fraction())
    if missing:
        raise RuntimeError(f"{float(missing):.2f} USD of the trail is unaccounted for")
    return run.trail
