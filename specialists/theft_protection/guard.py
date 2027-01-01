"""The watcher: what leaves the operator's wallets, what changes in its contracts, and each
withdrawal before it is paid. It alerts, and asks the operator's own system to hold. That is all.
"""
from __future__ import annotations

import math
import time
from bisect import insort
from collections import defaultdict, deque
from decimal import Decimal
from typing import Callable, Protocol

from specialists.core.cases import Cases
from specialists.wallet_screening.engine import plain
from specialists.wallet_screening.policy import CLEAR, ESCALATE, HOLD
from specialists.wallet_screening.records import Payout

from .alerts import AGENT, CRITICAL, HIGH, WARN, Desk, Send
from .records import (APPROVED, COLD, HOT, PAID, REFUSED, WAITING, Approval, Call, Change, Estate,
                      Move, Withdrawal, place, written)

HOUR = 3600.0
KEEP = 48 * HOUR  # how long payments and balances are remembered, so that a late one still counts
AHEAD = 120.0     # how far a feed's clock may run ahead of ours
HOLD_TEXT = "Routine review. Please hold this withdrawal until it is finished."  # says nothing to tip anyone off
# A change of who controls a contract or what it runs. Taking power away is reported too: a thief
# who removes the real owners is as dangerous as one who adds a new one.
CHANGES = {
    "upgraded": "now runs different code", "admin_changed": "has a new administrator",
    "owner_changed": "has a new owner", "role_granted": "gave someone a role",
    "role_revoked": "took a role from someone", "signer_added": "has a new signer",
    "signer_removed": "lost a signer", "threshold_changed": "needs a different number of signers",
    "module_enabled": "lets a new module move its money", "module_disabled": "removed a module",
    "guard_changed": "has a different safety check", "paused": "was paused", "unpaused": "was unpaused"}


class Book(Protocol):
    """The operator's withdrawal records, read only and read fresh each time."""
    def to_address(self, chain: str, address: str) -> list[Withdrawal]: ...
    def by_customer(self, customer: str, since: float) -> list[Withdrawal]: ...
    def unpaid(self) -> list[Withdrawal]: ...


class Guard:
    def __init__(self, estate: Estate, cases: Cases, book: Book, send: Send,
                 ask_hold: Callable[[str, str], bool], screen: Callable[[Payout], dict],
                 planned: Callable[[object], bool] = lambda event: False, clock=time.time,
                 closer: str = "incident_lead"):
        """``ask_hold(withdrawal id, neutral text)`` returns True once the operator's system confirms.
        ``planned(event)`` says whether a person approved exactly this change or cold wallet payment.
        ``closer`` is the role that may close an incident."""
        self.estate, self.cases, self.book = estate, cases, book
        self._ask_hold, self._screen, self._planned, self._clock = ask_hold, screen, planned, clock
        self.desk = Desk(cases, send, clock, self._hold_everything, closer)
        self.known_theft: set[tuple[str, str]] = set()  # from the investigator's trace
        self._seen: set[str] = set()
        self._judged: set[str] = set()  # payments judged in this run, and not only replayed
        self._out: dict[tuple, list[Move]] = defaultdict(list)  # by time
        self._balance: dict[tuple, list[tuple[float, Decimal]]] = defaultdict(list)
        self._failed: dict[tuple, deque[float]] = defaultdict(deque)
        self._matched: dict[str, str] = {}
        self._heard: dict[str, float] = {}

    # What the chain feed reports

    def alive(self, chain: str, at: float) -> None:
        """The time of the newest block that the feed has read in full. An impossible time is ignored,
        so the chain soon counts as quiet."""
        if not math.isfinite(at) or at > float(self._clock()) + AHEAD:
            return
        self._heard[chain] = max(at, self._heard.get(chain, at))

    def balance(self, chain: str, address: str, usd: Decimal, at: float) -> None:
        where = place(chain, address)
        if where not in self.estate.wallets or not usd.is_finite() or usd < 0 or not math.isfinite(at):
            raise ValueError("a balance needs one of the operator's wallets and a real value")
        known = self._balance[where]
        insort(known, (at, usd))
        while len(known) > 1 and known[1][0] < float(self._clock()) - KEEP:
            known.pop(0)

    def move(self, m: Move) -> None:
        """A payment seen on a chain. Feeds overlap, so the same one twice counts once, even if the
        agent restarted in between. It is written down last, so a crash can repeat an alert but not lose one."""
        wallet = self.estate.wallets.get((m.chain, m.sender))
        if wallet is None or not m.receiver or m.name in self._seen:
            return
        self._seen.add(m.name)
        hourly = wallet.kind == HOT and (m.chain, m.asset) in self.estate.assets \
            and (m.chain, m.receiver) not in self.estate.wallets
        if self._dealt_with(m):
            if hourly:  # it still counts towards the hour of any payment that nobody had judged
                self._drain(wallet, m)
            return
        self._judged.add(m.name)
        self._judge(wallet, m)
        self.desk.record(f"payment:{m.name}", {"seen": m.at})

    def _dealt_with(self, m: Move) -> bool:
        try:
            return bool(self.cases.history(f"payment:{m.name}"))
        except Exception:
            return False

    def _judge(self, wallet, m: Move) -> None:
        if (m.chain, m.asset) not in self.estate.assets:
            # Anyone can create a token that claims to have left a wallet, so this can't be critical.
            self.desk.raise_alert("TP-9", WARN, wallet.name, "A token that isn't on the operator's list "
                                  "left this wallet. It may be a fake token, or one missing from the list.", m.tx)
            return
        inside = (m.chain, m.receiver) in self.estate.wallets
        if wallet.kind == COLD:
            if not self._is_planned(m):
                self.desk.raise_alert("TP-4", CRITICAL, wallet.name, f"{self._said(m)} left cold storage "
                                      "and nobody had planned it.", m.tx)
            return
        if inside:
            return
        if not self._match(m):
            self.desk.raise_alert("TP-1", CRITICAL, wallet.name, f"{self._said(m)} left this wallet for "
                                  f"{m.receiver}, and no approved withdrawal matches it. Stop payouts, and "
                                  "move what is left to cold storage.", m.tx)
        self._drain(wallet, m)

    def approval(self, a: Approval) -> None:
        wallet = self.estate.wallets.get(place(a.chain, a.owner))
        if wallet is None or a.amount == 0 or place(a.chain, a.spender) in self.estate.spenders:
            return
        if not self._is_planned(a):
            much = "any amount" if a.amount >= 2 ** 128 else "an amount"
            self.desk.raise_alert("TP-5", CRITICAL, wallet.name, f"This wallet now lets {a.spender} take "
                                  f"{much} of a token from it, and that address isn't on the operator's "
                                  "list. Cancel the permission.", a.tx)

    def change(self, c: Change) -> None:
        where = place(c.chain, c.contract)
        owned = self.estate.contracts.get(where) or self.estate.wallets.get(where)
        if owned is None or self._is_planned(c):
            return
        said = CHANGES.get(c.kind, "changed in a way this agent doesn't know")
        self.desk.raise_alert("TP-6", CRITICAL, owned.name, f"This contract {said} ({plain(c.detail)}), and "
                              "nobody had planned it.", c.tx)

    def call(self, c: Call) -> None:
        where = place(c.chain, c.contract)
        contract = self.estate.contracts.get(where)
        if contract is None:
            return
        if c.ok:
            if c.method.lower() not in {m.lower() for m in contract.methods} and not self._is_planned(c):
                self.desk.raise_alert("TP-7", HIGH, contract.name, f"Someone used {plain(c.method)} on this "
                                      "contract, which isn't one of its normal calls.", c.tx)
            return
        failed = self._failed[where]
        failed.append(c.at)
        while failed and failed[0] <= c.at - HOUR:
            failed.popleft()
        if len(failed) >= self.estate.limits.failed_calls:
            self.desk.raise_alert("TP-8", WARN, contract.name, f"{len(failed)} calls to this contract "
                                  "failed within an hour. Someone may be looking for a weakness.", c.tx)

    def tick(self) -> None:
        """Call this every minute. Silence from a feed is a fault, not good news."""
        for chain in sorted(self.estate.chains):
            if self._quiet(chain):
                self.desk.raise_alert("TP-10", HIGH, chain, "Nothing current has been heard from this chain, so "
                                      "its wallets aren't being watched. Its withdrawals are held.")
        now = float(self._clock())
        for where, wallet in self.estate.wallets.items():
            known = self._balance[where]
            if wallet.kind == HOT and (not known or now - known[-1][0] > HOUR):
                self.desk.raise_alert("TP-11", WARN, wallet.name, "No balance has been read for an hour, so "
                                      "only the hourly limit guards against a drain.")
        self.desk.tick()

    def _is_planned(self, event) -> bool:
        try:
            return self._planned(event) is True
        except Exception:
            return False

    def _said(self, m: Move) -> str:
        value = "an unknown value" if m.usd is None else f"{m.usd:,.0f} USD"
        return f"{m.amount.normalize():f} {self.estate.assets.get((m.chain, m.asset), 'of a token')} ({value})"

    def _match(self, m: Move) -> bool:
        """Whether an approved withdrawal stands behind this payment. Each one counts once. The
        smallest that covers the payment is used, because a network fee may have been taken off.
        One already paid covers only the transaction its record names, so it can't hide a second, and
        one asked for after the payment left can't be the reason for it."""
        paid = m.name
        try:
            behind = [w for w in self.book.to_address(m.chain, m.receiver)
                      if (w.status == APPROVED or w.status == PAID and w.tx) and w.asset == m.asset
                      and w.amount >= m.amount and place(w.chain, w.address) == (m.chain, m.receiver)
                      and w.at <= m.at + AHEAD and w.tx in ("", m.tx) and self._paid_by(w.id) in (None, paid)]
        except Exception:
            return False
        if not behind:
            return False
        # The payment it already covered comes first, so that hearing of one again uses nothing new.
        used = min(behind, key=lambda w: (self._paid_by(w.id) is None, w.tx != m.tx, w.amount, w.at)).id
        if self._paid_by(used) is None:
            self._matched[used] = paid
            self.desk.record(f"withdrawal:{used}", {"paid_by": paid})
        return True

    def _paid_by(self, withdrawal: str) -> str | None:
        """The payment this withdrawal has already covered, from the case file after a restart."""
        if withdrawal not in self._matched:
            for _, _, body in self.cases.history(f"withdrawal:{withdrawal}"):
                if "paid_by" in body.get("found", {}):
                    *front, amount, n = body["found"]["paid_by"].split("|")
                    # The first version kept the amount as the feed had written it.
                    self._matched[withdrawal] = "|".join([*front, written(Decimal(amount)), n])
        return self._matched.get(withdrawal)

    def _drain(self, wallet, m: Move) -> None:
        """Payments can arrive late or out of order, so this looks at every hour that ``m`` falls in. An
        hour in which every payment is a replay was dealt with before the restart, so it says nothing."""
        where, limits = (m.chain, m.sender), self.estate.limits
        out = self._out[where]
        insort(out, m, key=lambda x: x.at)
        near = [x for x in out if m.at - HOUR < x.at < m.at + HOUR]
        hours = [[x for x in near if end - HOUR < x.at <= end] for end in sorted({x.at for x in near if x.at >= m.at})]
        hours = [hour for hour in hours if any(x.name in self._judged for x in hour)]
        oldest = float(self._clock()) - KEEP
        while out and out[0].at < oldest:
            out.pop(0)
        if m.usd is None and m.name in self._judged:
            self.desk.raise_alert("TP-12", HIGH, wallet.name, "Payments with no known price left this wallet, "
                                  "so the hourly total is too low.", m.tx)
        for hour in hours:
            total = sum((x.usd for x in hour if x.usd is not None), Decimal(0))
            share = self._share(where, total, hour[-1].at)
            if total > limits.hour_usd or share is not None and share >= limits.drain_pct:
                part = "" if share is None else f", {share:.0f}% of what it held"
                self.desk.raise_alert("TP-2", CRITICAL, wallet.name, f"{total:,.0f} USD has left this wallet within "
                                      f"an hour{part}. Stop payouts, and move what is left to cold storage.",
                                      *dict.fromkeys(x.tx for x in hour))
                break
        same = max(([x for x in hour if x.receiver == m.receiver] for hour in hours), key=len, default=[])
        if len(same) >= limits.same_wallet_count:
            self.desk.raise_alert("TP-3", HIGH, wallet.name, f"{len(same)} payments went to {m.receiver} within "
                                  "an hour. A thief may be splitting the money to stay under a limit.",
                                  *dict.fromkeys(x.tx for x in same))

    def _share(self, where, total: Decimal, end: float) -> Decimal | None:
        """The hour's payments as a share of the most the wallet held in that time."""
        known = [(at, usd) for at, usd in self._balance[where] if at <= end]
        before = [usd for at, usd in known if at <= end - HOUR][-1:]
        held = max([usd for at, usd in known if at > end - HOUR] + before, default=Decimal(0))
        return total * 100 / held if held > 0 else None

    def _quiet(self, chain: str) -> bool:
        heard = self._heard.get(chain)
        return heard is None or float(self._clock()) - heard > self.estate.limits.quiet_minutes * 60

    # Each withdrawal, before it is paid

    def check(self, w: Withdrawal) -> dict:
        """``clear`` means that no rule was met. It isn't an approval, and it pays nothing."""
        limits, now, found = self.estate.limits, float(self._clock()), []

        def add(rule, text, outcome=HOLD):
            found.append({"rule": rule, "outcome": outcome, "text": text})

        where = place(w.chain, w.address)
        if self.desk.open:
            add("TW-1", "a theft incident is open")
        if self.desk.unsaved:
            add("TW-14", "the case file can't be written")
        if self._quiet(w.chain):
            add("TW-2", "nothing current has been heard from this chain")
        if where in self.known_theft:
            add("TW-3", "the address received stolen money", ESCALATE)
        if (w.chain, w.asset) not in self.estate.assets:
            add("TW-4", "the token isn't on the operator's list")
        people = len({a.strip().lower() for a in w.approvers if a.strip()})
        if w.usd >= limits.large_usd and people < limits.approvers:
            add("TW-5", f"{people} of the {limits.approvers} approvers it needs have agreed")
        if w.supported_usd is None or not w.supported_usd.is_finite():
            add("TW-6", "the game and deposit records haven't confirmed the balance")
        elif w.usd > w.supported_usd:
            add("TW-6", "it is more than the game and deposit records support")
        if w.security_changed_at is None or not math.isfinite(w.security_changed_at):
            add("TW-7", "it isn't known when the customer's sign-in details last changed")
        elif now - w.security_changed_at < limits.security_change_hours * HOUR:
            add("TW-7", "the customer's sign-in details changed recently")
        try:
            self._history(w, now, add)
        except Exception:
            add("TW-8", "the withdrawal records can't be read")
        try:
            answer = self._screen(Payout(w.id, w.customer, w.chain, w.asset, w.address, w.usd))["outcome"]
        except Exception:
            answer = None
        if answer == ESCALATE:
            add("TW-12", "the wallet screener says a person must decide", ESCALATE)
        elif answer != CLEAR:
            add("TW-12", "the wallet screener holds it" if answer == HOLD else "the wallet screener gave no answer")
        wallets = [k for k, v in self.estate.wallets.items() if k[0] == w.chain and v.kind == HOT]
        gone = sum((m.usd for k in wallets for m in self._out[k] if m.usd and m.at > now - HOUR), w.usd)
        if gone > limits.hour_usd * len(wallets):
            add("TW-13", "paying it would take the hot wallets past their hourly limit")
        outcomes = {f["outcome"] for f in found}
        outcome = ESCALATE if ESCALATE in outcomes else HOLD if found else CLEAR
        confirmed = self._hold(w.id) if outcome != CLEAR else None
        result = {"withdrawal": w.id, "outcome": outcome, "reasons": found, "hold_confirmed": confirmed}
        self.cases.note(f"withdrawal:{w.id}", AGENT, result)
        return result

    def _history(self, w: Withdrawal, now: float, add) -> None:
        limits = self.estate.limits
        real = [o for o in self.book.by_customer(w.customer, now - 24 * HOUR)
                if o.id != w.id and o.status != REFUSED and o.customer == w.customer]
        if len(real) + 1 > limits.customer_day_count:
            add("TW-9", f"the customer has asked for {len(real) + 1} withdrawals in a day")
        total = sum((o.usd for o in real), w.usd)
        if total > limits.customer_day_usd:
            add("TW-9", f"the customer has asked for {total:,.0f} USD in a day")
        earlier = [o for o in self.book.to_address(w.chain, w.address) if o.id != w.id]
        if len({o.customer for o in earlier} - {w.customer}):
            add("TW-10", "other customers use the same address")
        if w.usd >= limits.new_address_usd and not any(
                o.customer == w.customer and o.status == PAID for o in earlier):
            add("TW-11", "the customer has never been paid at this address")

    def _hold(self, withdrawal: str) -> bool:
        try:
            confirmed = self._ask_hold(withdrawal, HOLD_TEXT) is True
        except Exception:
            confirmed = False
        if not confirmed:
            self.desk.raise_alert("TP-13", HIGH, "payout system", f"The payout system hasn't confirmed the hold on "
                                  f"withdrawal {plain(withdrawal)}. Check it by hand now.")
        return confirmed

    def _hold_everything(self) -> None:
        """A thief who has one wallet often takes the others next, so an incident holds them all."""
        try:
            waiting = self.book.unpaid()
        except Exception:
            self.desk.raise_alert("TP-13", HIGH, "payout system", "The withdrawal records can't be read, so waiting "
                                  "withdrawals weren't held. Stop payouts by hand now.")
            return
        for w in waiting:
            if w.status in (WAITING, APPROVED):
                self._hold(w.id)
