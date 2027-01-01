"""What the watcher and the investigator read: public chain data and the operator's own setup."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal

from specialists.wallet_screening.records import CHAINS, wallet_key

NATIVE = "native"  # a chain's own coin, such as ETH. Every other asset is its contract address.
HOT, COLD = "hot", "cold"
WAITING, APPROVED, PAID, REFUSED = "waiting", "approved", "paid", "refused"
Place = tuple[str, str]  # a chain, and one spelling of an address on it


def place(chain: str, address: str) -> Place:
    if chain not in CHAINS:
        raise ValueError("unsupported chain")
    return chain, wallet_key(address)


def asset_key(asset: str) -> str:
    return NATIVE if asset == NATIVE else wallet_key(asset)


def _positive(value, what: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise ValueError(f"{what} must be more than zero")


def written(amount: Decimal) -> str:
    """One way to write an amount, without rounding it."""
    whole, _, part = f"{amount:f}".partition(".")
    part = part.rstrip("0")
    return f"{whole}.{part}" if part else whole


@dataclass(frozen=True)
class Move:
    """One payment on a chain. ``usd`` is None when there is no price, which is never read as zero.
    ``receiver`` is empty for a network fee. ``pos`` is the block, which orders payments made in the same second, and
    ``n`` tells apart identical payments inside one transaction."""
    tx: str
    chain: str
    asset: str
    sender: str
    receiver: str
    amount: Decimal
    at: float
    usd: Decimal | None = None
    pos: int = 0
    n: int = 0

    def __post_init__(self):
        _positive(self.amount, "a payment")
        if self.usd is not None:
            _positive(self.usd, "a payment's value")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.tx):
            raise ValueError("a payment needs its transaction")
        if not math.isfinite(self.at):
            raise ValueError("a payment needs its time")
        object.__setattr__(self, "sender", place(self.chain, self.sender)[1])
        if self.receiver:
            object.__setattr__(self, "receiver", place(self.chain, self.receiver)[1])
        object.__setattr__(self, "asset", asset_key(self.asset))

    @property
    def key(self) -> tuple:
        return (self.chain, self.tx, self.asset, self.sender, self.receiver, self.amount, self.n)

    @property
    def name(self) -> str:
        """``key`` as text, the same however the amount was written: 500 and 500.00 are one payment."""
        return "|".join(str(p) for p in (*self.key[:5], written(self.amount), self.n))


@dataclass(frozen=True)
class Approval:
    """A wallet letting someone else take a token from it."""
    tx: str
    chain: str
    asset: str
    owner: str
    spender: str
    amount: int  # in the token's smallest unit; zero takes the permission away
    at: float


@dataclass(frozen=True)
class Change:
    """A contract reporting that who controls it, or what it runs, has changed."""
    tx: str
    chain: str
    contract: str
    kind: str
    detail: str
    at: float


@dataclass(frozen=True)
class Call:
    """Someone calling a contract. ``method`` is the first four bytes, such as 0xa9059cbb."""
    tx: str
    chain: str
    contract: str
    method: str
    ok: bool
    at: float


@dataclass(frozen=True)
class Withdrawal:
    """A customer's withdrawal in the operator's own system. Unknown facts are None, and hold it.
    ``supported_usd`` is the balance that the game and deposit records support, worked out
    separately from the balance the withdrawal system shows. ``security_changed_at`` is when the
    customer's password, email or second factor last changed, and 0 if never."""
    id: str
    customer: str
    chain: str
    asset: str
    address: str
    amount: Decimal
    usd: Decimal
    at: float
    status: str = WAITING
    approvers: tuple[str, ...] = ()
    supported_usd: Decimal | None = None
    security_changed_at: float | None = None
    tx: str = ""  # the transaction that paid it

    def __post_init__(self):
        if not self.id or not self.customer:
            raise ValueError("a withdrawal needs an id and a customer reference")
        if self.status not in (WAITING, APPROVED, PAID, REFUSED):
            raise ValueError("unknown withdrawal status")
        _positive(self.amount, "a withdrawal")
        _positive(self.usd, "a withdrawal's value")
        place(self.chain, self.address)
        object.__setattr__(self, "asset", asset_key(self.asset))


@dataclass(frozen=True)
class Wallet:
    name: str
    chain: str
    address: str
    kind: str = HOT

    def __post_init__(self):
        if self.kind not in (HOT, COLD):
            raise ValueError("a wallet is hot or cold")


@dataclass(frozen=True)
class Contract:
    name: str
    chain: str
    address: str
    methods: frozenset[str] = frozenset()  # the calls that are normal for it


@dataclass(frozen=True)
class Limits:
    """The operator sets the four amounts, because no default would suit everyone."""
    hour_usd: Decimal          # the most a hot wallet should pay out in an hour
    large_usd: Decimal         # from here a withdrawal needs several approvers
    customer_day_usd: Decimal  # the most one customer should take out in a day
    new_address_usd: Decimal   # from here an address the customer never used is held
    drain_pct: int = 30        # the share of a hot wallet that leaving in an hour is a drain
    approvers: int = 2
    customer_day_count: int = 10
    same_wallet_count: int = 10  # payments in an hour from one wallet to one address
    failed_calls: int = 20
    quiet_minutes: int = 15
    security_change_hours: int = 24

    def __post_init__(self):
        for name in ("hour_usd", "large_usd", "customer_day_usd", "new_address_usd"):
            _positive(getattr(self, name), name)
        for name in ("drain_pct", "approvers", "customer_day_count", "same_wallet_count",
                     "failed_calls", "quiet_minutes", "security_change_hours"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a whole number, 1 or more")
        if self.drain_pct > 100 or self.approvers < 2:
            raise ValueError("drain_pct is at most 100, and large withdrawals need at least 2 approvers")


class Estate:
    """One operator's wallets, contracts, tokens and limits. Private: never in this repository."""

    def __init__(self, operator: str, limits: Limits, wallets: list[Wallet],
                 assets: dict[tuple[str, str], str], contracts: list[Contract] = (),
                 spenders: list[tuple[str, str]] = ()):
        if not operator.strip() or not any(w.kind == HOT for w in wallets):
            raise ValueError("an estate needs an operator and at least one hot wallet")
        names = [x.name for x in (*wallets, *contracts)]
        if len(set(names)) != len(names):
            raise ValueError("each wallet and contract needs its own name")
        self.operator, self.limits = operator, limits
        self.wallets = {place(w.chain, w.address): w for w in wallets}
        self.contracts = {place(c.chain, c.address): c for c in contracts}
        self.assets = {(chain, asset_key(asset)): symbol for (chain, asset), symbol in assets.items()}
        self.spenders = {place(*s) for s in spenders}
        self.chains = {chain for chain, _ in (*self.wallets, *self.contracts)}
