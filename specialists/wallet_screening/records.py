"""The records every part of wallet screening shares."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

LEVELS = ("none", "low", "medium", "high", "severe")
OK, PENDING, UNAVAILABLE = "ok", "pending", "unavailable"
EVM = re.compile(r"0x[0-9a-fA-F]{40}")
BECH32 = re.compile(r"(?:bc1|ltc1)[0-9a-z]+|(?:BC1|LTC1)[0-9A-Z]+")
ADDRESS = re.compile(r"[A-Za-z0-9]{20,120}")
CHAINS = ("arbitrum", "avalanche", "base", "bitcoin", "bsc", "ethereum", "litecoin",
          "optimism", "polygon", "solana", "tron")
# Owners that serve many unrelated people: sharing one says nothing about two customers.
SERVICES = ("exchange", "cex", "dex", "bridge", "custod", "payment", "hosted", "defi",
            "service", "mining", "gambling")


def wallet_key(address: str) -> str:
    """One spelling per wallet. An EVM address is the same wallet on every EVM
    chain and in any letter case, and a Bitcoin or Litecoin "bc1" address may be
    written in capitals. Other addresses are case-sensitive."""
    if not isinstance(address, str) or not ADDRESS.fullmatch(address):
        raise ValueError("not a wallet address")
    any_case = EVM.fullmatch(address) or BECH32.fullmatch(address)
    return address.lower() if any_case else address


def is_service(owner_type: str | None) -> bool:
    return any(word in (owner_type or "").lower() for word in SERVICES)


def is_sanctions(*names: str | None) -> bool:
    """Whether any of these names or categories points to sanctions. One test for
    every rule, so that no path is looser than another."""
    said = " ".join(name or "" for name in names).lower()
    return "sanction" in said or "ofac" in said


@dataclass(frozen=True)
class Payout:
    """A withdrawal waiting to be paid. ``customer`` is the caller's own
    reference: it stays in the case store and is never sent to a provider."""
    id: str
    customer: str
    chain: str
    asset: str
    address: str
    usd: Decimal
    funding_wallets: tuple[str, ...] = ()  # wallets the customer deposited from, same chain

    def __post_init__(self):
        if not (self.id and self.customer and self.asset):
            raise ValueError("a payout needs an id, a customer reference and an asset")
        if self.chain not in CHAINS:
            raise ValueError("unsupported chain")
        if not isinstance(self.usd, Decimal) or not self.usd.is_finite() or self.usd <= 0:
            raise ValueError("a payout needs a positive value in US dollars")
        for address in (self.address, *self.funding_wallets):
            wallet_key(address)


@dataclass(frozen=True)
class Exposure:
    """Contact with a risk category. ``direct`` and ``usd`` are None when the
    provider does not say, which is never read as "no" or as zero."""
    category: str
    direct: bool | None = None
    usd: Decimal | None = None
    direction: str | None = None  # whether money was sent or received, in the provider's words

    @property
    def sanctions(self) -> bool:
        return is_sanctions(self.category)


@dataclass(frozen=True)
class Report:
    """What one provider said about one wallet."""
    provider: str
    status: str
    level: str | None = None
    owner: str | None = None
    owner_type: str | None = None
    clusters: tuple[str, ...] = ()
    exposures: tuple[Exposure, ...] = ()
    detail: str = ""

    def __post_init__(self):
        if self.status not in (OK, PENDING, UNAVAILABLE):
            raise ValueError("unknown report status")
        if self.status == OK and self.level not in LEVELS:
            raise ValueError("a finished report needs a known risk level")


@dataclass(frozen=True)
class Transfer:
    """One payment into a wallet. For a bridge payout, ``sender`` and ``chain``
    are the wallet and chain the money left on the other side. ``usd`` is None when
    the provider has no price or no payer for it."""
    tx: str
    chain: str
    sender: str
    usd: Decimal | None
    owner: str | None = None
    owner_type: str | None = None

    def __post_init__(self):
        if self.usd is not None and not (self.usd.is_finite() and self.usd > 0):
            raise ValueError("a payment's value is positive, or None when it isn't known")
