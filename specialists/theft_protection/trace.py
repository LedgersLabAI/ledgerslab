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
MAYBE = "something else came back in the same transaction, so this may have been a swap"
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
UNCLEAR = "something came back in the same transaction, and it isn't clear what for"
PAYMENT = "a payment, not a swap"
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
    def __init__(self, history, prices, label, bridge, max_hops, max_wallets, min_usd):
        self.history, self.prices, self.label, self.bridge = history, prices, label, bridge
        self.swapped: set[tuple[Place, str]] = set()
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
                return any(s == 0 and (w == sender and o.key == m.key
                                      or w == who and o.tx == m.tx and o.asset != m.asset and o.receiver)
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
        ins = [i[2] for i in todo if i[0] == 1 and i[1] == who and i[2].tx == m.tx and i[2].receiver
               and i[2].asset not in {o[2].asset for o in outs} and i[2].key not in self.arriving]
        back = [i for i in ins if self.worth(i) is not None]
        if not m.receiver or (who, m.tx) in self.swapped or not ins:
            todo.remove((0, who, m))
            return self.deliver(m, wallet.take(m.asset, Fraction(m.amount)))
        legs, verdict = self.swap(outs, back)
        if verdict == PAYMENT:
            todo.remove((0, who, m))
            return self.deliver(m, [_Lot(p.amount, p.stolen, p.basis | {MAYBE} if p.stolen else p.basis, p.hop, p.tx,
                                         p.at) for p in wallet.take(m.asset, Fraction(m.amount))])
        self.swapped.add((who, m.tx))  # what else left in this transaction is an ordinary payment
        taken = []
        for leg in legs:
            todo.remove(leg)
            parts = wallet.take(leg[2].asset, Fraction(leg[2].amount))
            stolen = sum((p.stolen for p in parts), Fraction())
            if stolen:
                basis, hop = frozenset().union(*(p.basis for p in parts if p.stolen)), max(p.hop for p in parts)
                self.trail.steps.append(Step(leg[2], stolen, basis, hop + 1))
                if verdict == UNCLEAR:
                    self.end(leg[2], parts, UNCLEAR)
            if verdict == SWAP:
                value = self.worth(leg[2]) / Fraction(leg[2].amount)
                taken += [(p, value * p.amount) for p in parts]
        stolen = sum((p.stolen for p, _ in taken), Fraction())
        if not stolen:
            return
        # A swap: the stolen share of what went out, by value, becomes the same share of what came in.
        basis = frozenset().union(*(p.basis for p, _ in taken if p.stolen)) | {SWAP}
        hop = max(p.hop for p, _ in taken)
        dirty = sum(value for p, value in taken if p.stolen) / sum(value for _, value in taken)
        total = sum(self.worth(i) for i in back)
        for i in back:
            amount, share = Fraction(i.amount), stolen * self.worth(i) / total
            lots = [_Lot(amount * dirty, share, basis, hop, i.tx, i.at)]
            if dirty < 1:
                lots.append(_Lot(amount * (1 - dirty), Fraction(), frozenset(), 0, i.tx, i.at))
            self.arriving[i.key] = lots
            self.trail.steps.append(Step(i, share, basis, hop))

    def worth(self, m: Move) -> Fraction | None:
        price = self.prices.get((m.chain, m.asset))
        return None if price is None else Fraction(price) * Fraction(m.amount)

    def swap(self, outs, back) -> tuple[list, str]:
        """Which payments out bought what came back. Only the money's rough value can tell: anyone can
        send a fake token, or a little real money, back in the same transaction."""
        if not back:
            return [], PAYMENT
        if any(self.worth(o[2]) is None for o in outs):
            return outs, UNCLEAR
        got = sum(self.worth(i) for i in back)
        senders = {i.sender for i in back}
        direct = [o for o in outs if o[2].receiver in senders]
        alike = [o for o in outs if abs(self.worth(o[2]) - got) * 10 <= got]
        legs = (direct or (outs if len({o[2].receiver for o in outs}) == 1 else None)
                or (alike if len(alike) == 1 else None))
        if legs is None:
            return outs, PAYMENT if got * 5 < min(self.worth(o[2]) for o in outs) else UNCLEAR
        gave = sum(self.worth(o[2]) for o in legs)
        if got * 5 < gave:
            return [], PAYMENT
        return legs, SWAP if gave * 4 <= got * 5 and got * 4 <= gave * 5 else UNCLEAR


def trace(stolen: list[Move], history: History, prices: dict[tuple[str, str], Decimal],
          label: Label = lambda chain, address: None,
          bridge: Bridge = lambda move: None, max_hops: int = 12, max_wallets: int = 60,
          min_usd: Decimal = Decimal(100)) -> Trail:
    """``stolen`` is the payments out of the operator's wallets that a person has confirmed as theft.
    Each needs its value in US dollars, because the trail is measured against it.

    ``prices`` holds a rough US dollar price for each real token, by chain and asset. It is how a swap is
    told from a payment, so a token without a price never counts as what a swap bought."""
    if not stolen or len({m.key for m in stolen}) != len(stolen):
        raise ValueError("a trace needs the stolen payments, each of them once")
    if any(m.usd is None or not m.receiver for m in stolen):
        raise ValueError("each stolen payment needs a receiver and its value in US dollars")
    run = _Run(history, prices, label, bridge, max_hops, max_wallets, Fraction(min_usd))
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
