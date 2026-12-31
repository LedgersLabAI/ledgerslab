"""The wallets we may count, each with where its label came from and how sure we are of it."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

ADDRESS = re.compile(r"0x[0-9a-f]{40}")
CONFIDENCE = ("high", "medium", "low")


@dataclass(frozen=True)
class Wallet:
    company: str
    chain: str
    address: str
    label: str
    source: str        # who published the label
    url: str           # where it can be checked
    confidence: str    # high: two independent public labels; medium: one; low: worked out, not published
    checked: str       # the UTC date we last saw the label


class Book:
    """Labelled wallets, plus the exchange wallets whose direct transfers are not player money."""

    def __init__(self, wallets: list[Wallet], exchanges: dict[str, str] | None = None):
        self.wallets = tuple(wallets)
        self.owner: dict[tuple[str, str], Wallet] = {}
        for w in wallets:
            if not ADDRESS.fullmatch(w.address):
                raise ValueError(f"{w.label}: not a lower-case address")
            if w.confidence not in CONFIDENCE:
                raise ValueError(f"{w.label}: unknown confidence {w.confidence!r}")
            if not (w.company and w.source and w.url.startswith("https://") and w.checked):
                raise ValueError(f"{w.label}: a label needs a company, a source, a link and a date")
            if self.owner.setdefault((w.chain, w.address), w).company != w.company:
                raise ValueError(f"{w.label}: two companies claim this wallet")
        self.exchanges = {k.lower(): v for k, v in (exchanges or {}).items()}
        both = {a for _, a in self.owner} & set(self.exchanges)
        if both:
            raise ValueError(f"{len(both)} wallets are labelled as both a company's and an exchange's")

    def company(self, chain: str, address: str) -> str | None:
        w = self.owner.get((chain, address))
        return w.company if w else None

    def companies(self) -> list[str]:
        return sorted({w.company for w in self.wallets})

    def addresses(self, chain: str) -> set[str]:
        return {a for c, a in self.owner if c == chain}


def load(labels: str | Path, exchanges: str | Path | None = None) -> Book:
    wallets = [Wallet(**row) for row in json.loads(Path(labels).read_text(encoding="utf-8"))]
    return Book(wallets, json.loads(Path(exchanges).read_text(encoding="utf-8")) if exchanges else None)
