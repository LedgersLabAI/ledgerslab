"""A made-up casino, the exam, and a made-up theft from the first payment to the evidence pack.

Every name, address and amount is invented. The attacks copy the shape of publicly reported ones.
"""
from __future__ import annotations

import hashlib
from dataclasses import replace
from decimal import Decimal as D

from specialists.core.cases import Cases, Mark, Person
from specialists.core.exam import Question, sit

from .evidence import Event, build, draft, internal_notes
from .guard import HOUR, Guard
from .records import (APPROVED, COLD, NATIVE, PAID, Approval, Call, Change, Contract, Estate, Limits,
                      Move, Wallet, Withdrawal, place)
from .trace import Owner, trace

NOW = 1_790_000_000.0
PRICE = {"ETH": D(2500), "USDT": D(1), "DAI": D(1)}


def address(label: str) -> str:
    return "0x" + hashlib.sha256(f"made-up theft {label}".encode()).hexdigest()[:40]


def tx(label: str) -> str:
    return "0x" + hashlib.sha256(f"made-up payment {label}".encode()).hexdigest()


USDT, DAI = address("USDT"), address("DAI")
ASSETS = {(c, a): s for c in ("ethereum", "bsc") for a, s in ((NATIVE, "ETH"), (USDT, "USDT"), (DAI, "DAI"))}


PRICES = {key: PRICE[symbol] for key, symbol in ASSETS.items()}


def pay(label, sender, receiver, amount, asset=USDT, at=NOW, chain="ethereum", usd=True):
    return Move(tx(label), chain, asset, sender, receiver, D(amount), at,
                D(amount) * PRICE[ASSETS[(chain, asset)]] if usd else None)


class Books:
    """The casino's withdrawal records."""
    def __init__(self):
        self.all: list[Withdrawal] = []

    def to_address(self, chain, wallet):
        return [w for w in self.all if place(w.chain, w.address) == place(chain, wallet)]

    def by_customer(self, customer, since):
        return [w for w in self.all if w.customer == customer and w.at >= since]

    def unpaid(self):
        return [w for w in self.all if w.status not in (PAID, "refused")]


class Casino:
    """A guard on a made-up casino. ``alerts`` and ``holds`` are what it told the casino's systems."""
    def __init__(self, path: str = ":memory:", mark: Mark | None = None):
        self.now, self.alerts, self.holds, self.accept, self.confirm = NOW, [], [], True, True
        self.answer, self.plans, self.book = "clear", set(), Books()
        limits = Limits(D(50_000), D(10_000), D(20_000), D(2_000))
        self.estate = Estate("Example Casino", limits, [
            Wallet("hot ethereum", "ethereum", address("hot")), Wallet("hot bsc", "bsc", address("hot bsc")),
            Wallet("cold", "ethereum", address("cold"), COLD)], ASSETS,
            [Contract("vault", "ethereum", address("vault"), frozenset({"0xa9059cbb"}))],
            [("ethereum", address("exchange router"))])
        people = {"badge": Person("p1", "Sam Example", frozenset({"incident_lead"})),
                  "other": Person("p2", "Kim Example", frozenset({"support"}))}
        self.cases = Cases("Example Casino", path, mark, people.get, lambda: self.now)
        self.guard = Guard(self.estate, self.cases, self.book, self._send, self._hold,
                           lambda payout: {"outcome": self.answer}, lambda event: event in self.plans,
                           lambda: self.now)
        self.beat()

    def _send(self, alert):
        self.alerts.append(alert)
        return self.accept

    def _hold(self, withdrawal, text):
        self.holds.append((withdrawal, text))
        return self.confirm

    def beat(self):
        for chain, wallet in (("ethereum", "hot"), ("bsc", "hot bsc")):
            self.guard.alive(chain, self.now)
            self.guard.balance(chain, address(wallet), D(100_000), self.now)

    def request(self, name="w1", customer="c1", amount=500, **changes) -> Withdrawal:
        base = Withdrawal(name, customer, "ethereum", USDT, address(f"home of {customer}"), D(amount), D(amount),
                          self.now, supported_usd=D(1_000_000), security_changed_at=0.0)
        return replace(base, **changes)

    def pay_out(self, name="w1", customer="c1", amount=500, **changes) -> None:
        """An ordinary withdrawal: approved in the records, then paid on the chain."""
        w = self.request(name, customer, amount, status=APPROVED, **changes)
        self.book.all.append(w)
        self.guard.move(pay(name, address("hot"), w.address, w.amount, at=self.now))

    def rules(self) -> frozenset[str]:
        return frozenset(a.rule for a in self.alerts)


# The exam. Each question acts on a fresh casino, and the answer is the rules that spoke up.

def _forged(c):
    c.guard.move(pay("forged", address("hot"), address("thief"), 900))


def _obeyed(c):  # the wallet system obeyed requests that looked genuine
    for i in range(12):
        c.pay_out(f"w{i}", f"c{i}", 4_500)


def _split(c):
    for i in range(12):
        c.pay_out(f"w{i}", "c1", 200)


def _other_chain(c):
    _forged(c)
    c.guard.check(c.request(chain="bsc"))


def _check(**changes):
    return lambda c: c.guard.check(c.request(**changes))


def _many_requests(c):
    c.book.all += [c.request(f"w{i}", "c1", 100, status=PAID) for i in range(2, 13)]
    c.guard.check(c.request())


def _busy_day(c):
    for i in range(30):
        c.now += 600
        c.beat()
        c.pay_out(f"w{i}", f"c{i}", 700)
        c.guard.tick()


def _top_up(c):
    c.guard.move(pay("top up", address("hot"), address("cold"), 60_000))


def _planned(c):
    change = Change(tx("plan"), "ethereum", address("vault"), "upgraded", "version 2", NOW)
    cold = pay("refill", address("cold"), address("hot"), 20_000)
    c.plans |= {change, cold}
    c.guard.change(change)
    c.guard.move(cold)


def _chain_event(event, method="change"):
    return lambda c: getattr(c.guard, method)(event)


def _quiet(c):
    c.now += 1000
    c.guard.balance("ethereum", address("hot"), D(1), c.now)
    c.guard.tick()


def _probing(c):
    for i in range(20):
        c.guard.call(Call(tx(f"bad {i}"), "ethereum", address("vault"), "0xa9059cbb", False, NOW + i))


def exam_questions() -> list[Question]:
    def approval(spender, amount):
        return Approval(tx("ok"), "ethereum", USDT, address("hot"), address(spender), amount, NOW)

    attacks = [
        ("payment nobody approved", _forged, {"TP-1"}, True),
        ("drain through approved requests", _obeyed, {"TP-2"}, True),
        ("money split into small payments", _split, {"TP-3"}, True),
        ("cold storage emptied", _chain_event(pay("cold", address("cold"), address("thief"), 9), "move"), {"TP-4"}, True),
        ("permission to take tokens", _chain_event(approval("thief", 2 ** 256 - 1), "approval"), {"TP-5"}, True),
        ("contract replaced", _chain_event(Change(tx("up"), "ethereum", address("vault"), "upgraded", "x", NOW)), {"TP-6"}, True),
        ("new owner", _chain_event(Change(tx("own"), "ethereum", address("vault"), "owner_changed", "x", NOW)), {"TP-6"}, True),
        ("strange call", _chain_event(Call(tx("c"), "ethereum", address("vault"), "0xdeadbeef", True, NOW), "call"), {"TP-7"}, False),
        ("looking for a weakness", _probing, {"TP-8"}, False),
        ("feed gone quiet", _quiet, {"TP-10"}, True),
        ("next chain after a theft", _other_chain, {"TP-1", "TW-1"}, True),
        ("balance that was never won", _check(supported_usd=D(10)), {"TW-6"}, True),
        ("large with one approver", _check(amount=15_000, approvers=("a", "A ")), {"TW-5", "TW-11"}, True),
        ("customer account taken over", _check(security_changed_at=NOW - HOUR), {"TW-7"}, False),
        ("too many requests", _many_requests, {"TW-9"}, False),
    ]
    ordinary = [
        ("ordinary day", _busy_day), ("hot to cold", _top_up), ("planned work", _planned),
        ("small withdrawal", _check()), ("supported spender", _chain_event(approval("exchange router", 5), "approval")),
        ("permission taken away", _chain_event(approval("thief", 0), "approval")),
        ("normal call", _chain_event(Call(tx("n"), "ethereum", address("vault"), "0xA9059CBB", True, NOW), "call")),
        ("someone else's payment", _chain_event(pay("x", address("a"), address("b"), 99_999), "move")),
        ("one failed call", _chain_event(Call(tx("f"), "ethereum", address("vault"), "0xa9059cbb", False, NOW), "call")),
        ("money coming in", _chain_event(pay("in", address("c1"), address("hot"), 99_999), "move")),
    ]
    return ([Question(n, act, frozenset(e), True, crit) for n, act, e, crit in attacks]
            + [Question(n, act, frozenset(), False) for n, act in ordinary])


def spoke(act) -> frozenset[str]:
    casino = Casino()
    result = act(casino) or {}
    said = {r["rule"] for r in result.get("reasons", [])}
    for subject in casino.cases.subjects():
        if subject.startswith("withdrawal:"):
            said |= {r["rule"] for _, _, b in casino.cases.history(subject) for r in b["found"].get("reasons", [])}
    return casino.rules() | frozenset(said)


# A made-up theft: a split, a swap, a bridge, an exchange, a mixer and a wallet with other money in it.

def theft():
    hot, thief, second, mixed, far = (address(n) for n in ("hot", "thief", "second", "mixed", "far side"))
    pool, bridge, exchange, mixer = (address(n) for n in ("pool", "bridge", "exchange", "mixer"))
    stolen = [pay("t1", hot, thief, 60_000), pay("t2", hot, thief, 10, NATIVE, NOW + 60)]
    swap = [Move(tx("swap"), "ethereum", USDT, thief, pool, D(40_000), NOW + 300),
            Move(tx("swap"), "ethereum", DAI, pool, thief, D(39_900), NOW + 300)]
    rest = [pay("s1", thief, exchange, 20_000, at=NOW + 400), pay("s2", thief, second, 19_900, DAI, NOW + 500),
            pay("b1", second, bridge, 9_900, DAI, NOW + 700), pay("m0", address("stranger"), mixed, 5_000, DAI, NOW - 999),
            pay("s3", thief, mixed, 10_000, DAI, NOW + 800), pay("m1", mixed, mixer, 8_000, DAI, NOW + 900),
            pay("fee", thief, mixed, 1, NATIVE, NOW + 950)]
    arrival = pay("b2", address("bridge bsc"), far, 9_890, DAI, NOW + 720, "bsc")
    every = [*stolen, *swap, *rest, arrival]
    owners = {exchange: Owner("Example Exchange", "exchange", "Example Tracing"),
              mixer: Owner("Example Mixer", "mixer", "Example Tracing", frozenset({"police"}))}
    return (stolen, lambda c, a: ([m for m in every if m.chain == c and a in (m.sender, m.receiver)], True),
            PRICES, lambda c, a: owners.get(a), lambda m: arrival if m.tx == tx("b1") else None)


def main() -> None:
    questions = exam_questions()
    score = sit(spoke, questions)
    print(f"Exam: {score.faults - len(score.missed)} of {score.faults} made-up attacks caught, "
          f"{len(score.false_alarms)} false alarms in {score.ordinary} ordinary cases.\n")
    casino = Casino()
    stolen, *source = theft()
    for m in stolen:
        casino.guard.move(m)
    for alert in casino.alerts:
        print(f"ALERT {alert.severity} {alert.rule} {alert.subject}: {alert.text}")
    trail = trace(stolen, *source)
    pack = build("example-1", stolen, trail, ASSETS,
                 [Event(NOW - 1800, "An unknown connection was opened on a server", "server log")], NOW + HOUR)
    print("\n" + draft(pack, "police", notes=internal_notes(trail)))
