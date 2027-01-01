"""Made-up wallets and stand-ins for the three providers' HTTP replies.

Every name, address and amount is invented: addresses are hashes of a label.
The real clients read these replies, so the demo runs the same code as live use.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from urllib.parse import parse_qs, unquote, urlsplit

from .cases import Cases
from .engine import Screener, case_note
from .policy import Policy
from .providers import TRM, Arkham, Chainalysis
from .records import Payout


def wallet(label: str) -> str:
    return "0x" + hashlib.sha256(f"made-up wallet {label}".encode()).hexdigest()[:40]


class World:
    """What the providers know, by wallet. Anything not listed is an unknown, quiet wallet."""

    def __init__(self):
        self.down: set[str] = set()
        self.risk: dict[str, dict] = {}       # address -> {provider: reply fields}
        self.owners: dict[str, tuple[str, str]] = {}
        self.clusters: dict[str, list[str]] = {}
        self.paid: dict[tuple[str, str], list[dict]] = {}
        self.bridges: dict[str, list[dict]] = {}
        self.calls: list[tuple[str, str, bytes | None]] = []

    def own(self, address, name, kind):
        self.owners[address] = (name, kind)

    def pay(self, chain, sender, receiver, usd, tx=None):
        tx = tx or hashlib.sha256(f"{chain}{sender}{receiver}{usd}".encode()).hexdigest()
        self.paid.setdefault((chain, receiver), []).append(
            {"transactionHash": tx, "chain": chain, "historicalUSD": usd, "from": sender})
        return tx

    def _who(self, address):
        name, kind = self.owners.get(address, (None, None))
        return {"address": address,
                "arkhamEntity": {"name": name, "type": kind} if name else None}

    def transport(self, method, url, headers, body, timeout):
        self.calls.append((method, url, body))
        parts = urlsplit(url)
        path, query = unquote(parts.path), parse_qs(parts.query)
        if parts.hostname in self.down:
            return 503, b"down for maintenance"
        answer = getattr(self, "_" + parts.hostname.split(".")[1])(method, path, query, body)
        return 200, json.dumps(answer).encode()

    def _chainalysis(self, method, path, query, body):
        if method == "POST":
            return json.loads(body)
        address = path.rsplit("/", 1)[1]
        name, kind = self.owners.get(address, (None, None))
        return {"address": address, "risk": "Low", "status": "COMPLETE",
                "cluster": {"name": name, "category": kind} if name else None,
                "addressIdentifications": [],
                "exposures": [{"category": "sanctioned entity", "value": 0},
                              {"category": "exchange", "value": 1200.5}],
                **self.risk.get(address, {}).get("chainalysis", {})}

    def _arkm(self, method, path, query, body):
        if path.startswith("/risk/"):
            address = path.rsplit("/", 1)[1]
            return {"address": address, "status": "SCORED", "risk_level": "NONE", "exposure": [],
                    **self.risk.get(address, {}).get("arkham", {})}
        if path.startswith("/intelligence/"):
            address = path.rsplit("/", 1)[1]
            return {**self._who(address), "clusterIds": self.clusters.get(address, [])}
        if path.startswith("/tx/"):
            return {"any": {"bridges": self.bridges.get(path.rsplit("/", 1)[1], [])}}
        found = self.paid.get((query["chains"][0], query["base"][0]), [])
        found = sorted(found, key=lambda row: -(row["historicalUSD"] or 0))[:int(query["limit"][0])]
        return {"transfers": [{**{k: v for k, v in row.items() if k != "from"},
                               "fromAddress": self._who(row["from"]),
                               "toAddress": self._who(query["base"][0])} for row in found]}

    def _trmlabs(self, method, path, query, body):
        address = json.loads(body)[0]["address"]
        return [{"address": address, "entities": [], "addressRiskIndicators": [],
                 **self.risk.get(address, {}).get("trm", {})}]

    def screener(self, cases=None, **settings) -> Screener:
        clients = [Chainalysis("made-up-key", self.transport),
                   Arkham("made-up-key", self.transport, sleep=lambda seconds: None),
                   TRM("made-up-key", self.transport)]
        return Screener(clients, cases or Cases(), incoming=clients[1].incoming, **settings)

    def chainalysis_only(self) -> Screener:
        return Screener([Chainalysis("made-up-key", self.transport)], Cases(),
                        Policy(providers=("chainalysis",)))


def story() -> tuple[World, list[Payout]]:
    """Five invented withdrawals: ordinary, sanctioned, linked, bridged, and one provider down."""
    w = World()
    w.own(wallet("exchange"), "Example Exchange", "cex")
    w.own(wallet("bridge"), "Example Bridge", "bridge")
    w.own(wallet("mixer"), "Example Mixer", "mixer")
    for name in ("ann", "sam", "lee"):
        w.pay("ethereum", wallet("exchange"), wallet(name), 25000)
    w.risk[wallet("sam out")] = {"chainalysis": {
        "risk": "Severe", "riskReason": "Direct exposure to a sanctioned entity",
        "exposures": [{"category": "sanctioned entity", "value": 18250}]}}
    for name in ("pat", "kim"):
        w.pay("ethereum", wallet("private funder"), wallet(name), 9000)
    w.pay("ethereum", wallet("exchange"), wallet("private funder"), 40000)
    tx = w.pay("ethereum", wallet("bridge"), wallet("max"), 30000)
    w.bridges[tx] = [{"status": "success",
                      "source": {"chain": "polygon", "address": wallet("max before")},
                      "destination": {"chain": "ethereum", "address": wallet("max")}}]
    w.pay("polygon", wallet("mixer"), wallet("max before"), 24000)
    w.pay("polygon", wallet("nobody"), wallet("max before"), 6000)

    def payout(n, who, usd, out=None):
        return Payout(f"W-{n}", f"customer-{who}", "ethereum", "USDT", wallet(out or f"{who} out"),
                      Decimal(usd), (wallet(who),))
    return w, [payout(1, "ann", 12000), payout(2, "sam", 4000), payout(3, "pat", 500),
               payout(4, "kim", 700), payout(5, "max", 20000)]


def main() -> None:
    world, payouts = story()
    screener = world.screener()
    for payout in payouts:
        print(case_note(screener.screen(payout)))
    world.down.add("api.trmlabs.com")
    last = Payout("W-6", "customer-lee", "ethereum", "USDT", wallet("lee out"), Decimal(100),
                  (wallet("lee"),))
    print(case_note(screener.screen(last)))
