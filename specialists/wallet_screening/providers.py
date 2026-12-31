"""Chainalysis, Arkham and TRM, each turned into the same ``Report``.

Every client has one fixed HTTPS host, never follows a redirect, and sends only
public chain data: the wallet, the chain and, to follow a bridge, the hash of the
transaction. It never sends a customer reference, an amount or a case. An answer
it can't read is ``unavailable``, never a low risk. The sources for each request
shape, and which are still unconfirmed, are in docs/wallet-screening.md.
"""
from __future__ import annotations

import base64
import json
import time
from decimal import Decimal, InvalidOperation
from threading import Lock
from urllib.parse import quote, urlencode

from runtime.providers import Transport, no_redirect_transport

from .records import EVM, OK, PENDING, UNAVAILABLE, Exposure, Report, Transfer, wallet_key

TIMEOUT = 20.0
TRANSFER_GAP = 1.1  # seconds
MAX_TRANSFERS = 100  # the largest payments into a wallet that a trace looks at


class Unavailable(Exception):
    """The provider could not answer. The text never holds a key, a wallet or the reply."""


def money(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise Unavailable("unreadable amount") from None
    if not number.is_finite() or number < 0:
        raise Unavailable("unreadable amount")
    return number


def level(value) -> str:
    name = str(value or "").strip().lower()
    if name not in ("none", "low", "medium", "high", "severe"):
        raise Unavailable("unreadable risk level")
    return name


def text(value) -> str | None:
    if value is not None and not isinstance(value, str):
        raise Unavailable("unreadable reply")
    return value or None


def obj(value) -> dict:
    """A missing object is empty; anything else that isn't an object is unreadable."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise Unavailable("unreadable reply")
    return value


def rows(data: dict, field: str, optional: bool = False) -> list[dict]:
    """A list the reply must have. Missing is not the same as empty."""
    value = data.get(field)
    if value is None and optional:
        return []
    if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
        raise Unavailable("unreadable reply")
    return value


def same_wallet(reply: dict, address: str, chain: str | None = None) -> None:
    """Refuse a reply that doesn't name the wallet asked about, or names another chain."""
    named = text(reply.get("address"))
    if not named or wallet_key(named) != wallet_key(address):
        raise Unavailable("the reply is not about this wallet")
    if chain and reply.get("chain") not in (None, chain):
        raise Unavailable("the reply is about another chain")


def refuse(*request):
    """What a client has instead of a network until ``live_clients`` gives it one."""
    raise Unavailable("live screening is off")


class Client:
    name = host = ""
    chains: dict[str, str] = {}

    def __init__(self, key: str, transport: Transport | None = None):
        if not key or any(c.isspace() for c in key):
            raise ValueError(f"{self.name} needs its API key")
        self._key, self._send = key, transport or refuse

    def headers(self) -> dict:
        raise NotImplementedError

    def fetch(self, chain: str, address: str) -> Report:
        raise NotImplementedError

    def call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        try:
            status, raw = self._send(method, f"https://{self.host}{path}",
                                     {"Accept": "application/json",
                                      "Content-Type": "application/json", **self.headers()},
                                     data, TIMEOUT)
        except Unavailable:
            raise
        except Exception:  # a transport error can quote the address it was calling
            raise Unavailable("no connection") from None
        if status not in (200, 201):
            raise Unavailable(f"HTTP {int(status)}")
        try:
            answer = json.loads(raw)
        except ValueError:
            raise Unavailable("unreadable reply") from None
        said = json.dumps(answer, ensure_ascii=False)
        # The last word of a header is the credential itself, without a scheme such as "Basic".
        secrets = (self._key, *(value.split()[-1] for value in self.headers().values()))
        if any(json.dumps(secret, ensure_ascii=False)[1:-1] in said for secret in secrets):
            raise Unavailable("the reply repeats the key")  # so it can't reach a case record
        return answer

    def screen(self, chain: str, address: str) -> Report:
        if chain not in self.chains:
            return Report(self.name, UNAVAILABLE, detail="chain not covered")
        try:
            return self.fetch(chain, address)
        except ValueError:
            return Report(self.name, UNAVAILABLE, detail="unreadable reply")
        except Unavailable as exc:
            return Report(self.name, UNAVAILABLE, detail=str(exc))


class Chainalysis(Client):
    """Address Screening. It does not register withdrawals with KYT: a payment
    system that already does so would then count every withdrawal twice."""
    name, host = "chainalysis", "api.chainalysis.com"
    chains = dict.fromkeys(("arbitrum", "avalanche", "base", "bitcoin", "bsc", "ethereum",
                            "litecoin", "optimism", "polygon", "solana", "tron"), "")

    def headers(self):
        return {"Token": self._key}

    def fetch(self, chain, address):
        self.call("POST", "/api/risk/v2/entities", {"address": address})
        data = obj(self.call("GET", f"/api/risk/v2/entities/{quote(address, safe='')}"))
        same_wallet(data, address)
        cluster = obj(data.get("cluster"))
        # Every category is listed, most with no value: only real contact counts.
        # Contact counts as indirect only when the reply says exactly that.
        near = {"direct": True, "indirect": False}
        found = [Exposure(str(e.get("category") or "unknown"),
                          near.get((text(e.get("exposureType")) or "").lower()),
                          money(e.get("value")), text(e.get("direction")))
                 for e in rows(data, "exposures") if money(e.get("value")) != 0]
        found += [Exposure(str(i.get("category") or "unknown"), True)
                  for i in rows(data, "addressIdentifications")]
        # An unfinished assessment can't clear anything, but what it found still counts.
        done = data.get("status") == "COMPLETE"
        return Report(self.name, OK if done else PENDING, level(data.get("risk")) if done else None,
                      text(cluster.get("name")), text(cluster.get("category")), exposures=tuple(found),
                      detail="" if done else "the assessment is not complete")


class Arkham(Client):
    """Risk scores (a paid add-on), owner labels, and the transfers and bridge
    records that tracing uses."""
    name, host = "arkham", "api.arkm.com"
    chains = {"arbitrum": "arbitrum_one", "avalanche": "avalanche", "base": "base",
              "bitcoin": "bitcoin", "bsc": "bsc", "ethereum": "ethereum",
              "optimism": "optimism", "polygon": "polygon", "solana": "solana", "tron": "tron"}

    def __init__(self, key, transport=None, clock=time.monotonic, sleep=time.sleep):
        super().__init__(key, transport)
        self._clock, self._sleep, self._next, self._lock = clock, sleep, 0.0, Lock()

    def headers(self):
        return {"API-Key": self._key}

    def fetch(self, chain, address):
        path = quote(address, safe="")
        risk = obj(self.call("GET", f"/risk/address/{path}"))
        same_wallet(risk, address)
        if risk.get("status") == "UNPROCESSED":
            return Report(self.name, PENDING, detail="not scored yet")
        if risk.get("status") not in ("SCORED", "NO_ACTIVITY"):
            raise Unavailable("unreadable risk status")
        who = obj(self.call("GET", f"/intelligence/address_enriched/{path}?"
                                   + urlencode({"chain": self.chains[chain]})))
        same_wallet(who, address, self.chains[chain])
        entity, label = obj(who.get("arkhamEntity")), obj(who.get("arkhamLabel"))
        clusters = who.get("clusterIds") or []
        if not isinstance(clusters, list):
            raise Unavailable("unreadable reply")
        return Report(self.name, OK, level(risk.get("risk_level") or
                                           ("none" if risk["status"] == "NO_ACTIVITY" else None)),
                      text(entity.get("name")) or text(label.get("name")), text(entity.get("type")),
                      tuple(str(c) for c in clusters), tuple(self._exposures(risk)))

    @staticmethod
    def _exposures(risk):
        named = False
        for row in rows(risk, "exposure", optional=risk["status"] == "NO_ACTIVITY"):
            total, direct = money(row.get("attributed_usd")), money(row.get("direct_usd"))
            hop = row.get("nearest_hop")
            if total != 0 or direct or hop == 1:  # one step away is contact, whatever the amount
                # Only a real count of two or more steps shows that contact is indirect.
                near = True if direct else hop == 1 if type(hop) is int and hop >= 1 else None
                found = Exposure(str(row.get("category") or "unknown"), near, total)
                named |= found.sanctions
                yield found
        if money(risk.get("sanctioned_1hop_score")):
            yield Exposure("sanctions", True)
        elif money(risk.get("sanctions_score")) and not named:
            yield Exposure("sanctions")  # scored, with nothing that says how close

    def incoming(self, chain: str, address: str) -> tuple[list[Transfer], bool]:
        """The largest payments into a wallet, and whether the list is complete."""
        if chain not in self.chains:
            raise Unavailable("chain not covered")
        self._pace()
        data = obj(self.call("GET", "/transfers?" + urlencode(
            {"base": address, "flow": "in", "chains": self.chains[chain], "sortKey": "usd",
             "sortDir": "desc", "limit": MAX_TRANSFERS})))
        listed = rows(data, "transfers")
        found = []
        for row in listed:
            usd, sender = money(row.get("historicalUSD")), obj(row.get("fromAddress"))
            receiver = obj(row.get("toAddress"))
            if receiver.get("address") is not None:  # a payment to someone else is not this trace
                same_wallet(receiver, address)
            entity, label = obj(sender.get("arkhamEntity")), obj(sender.get("arkhamLabel"))
            tx, start, on = text(row.get("transactionHash")) or "", text(sender.get("address")), chain
            owner, kind = text(entity.get("name")) or text(label.get("name")), text(entity.get("type"))
            if not usd or not start:  # a known value with no payer still counts, as unexplained
                found.append(Transfer(tx, chain, start or "", usd or None))
                continue
            if "bridge" in (kind or "").lower() and tx:
                other = self._other_side(tx, address)
                if other:
                    (on, start), owner, kind = other, None, None
            found.append(Transfer(tx, on, start, usd, owner, kind))
        return found, len(listed) < MAX_TRANSFERS  # a full page may have more behind it

    def _pace(self) -> None:
        """Arkham allows one transfer lookup a second, and refuses the rest."""
        with self._lock:
            wait = self._next - self._clock()
            if wait > 0:
                self._sleep(wait)
            self._next = self._clock() + TRANSFER_GAP

    def _other_side(self, tx: str, receiver: str) -> tuple[str, str] | None:
        names = {theirs: ours for ours, theirs in self.chains.items()}
        same = (lambda a, b: a.lower() == b.lower()) if EVM.fullmatch(receiver) else str.__eq__
        by_chain = obj(self.call("GET", f"/tx/{quote(tx, safe='')}"))
        for record in by_chain.values():
            for bridge in rows(obj(record), "bridges", optional=True):
                source, end = obj(bridge.get("source")), obj(bridge.get("destination"))
                if (bridge.get("status") == "success" and source.get("chain") in names
                        and source.get("address") and same(str(end.get("address")), receiver)):
                    return names[source["chain"]], source["address"]
        return None  # an empty record does not prove there was no bridge


class TRM(Client):
    name, host = "trm", "api.trmlabs.com"
    chains = {"arbitrum": "arbitrum", "avalanche": "avalanche_c_chain", "base": "base",
              "bitcoin": "bitcoin", "bsc": "binance_smart_chain", "ethereum": "ethereum",
              "litecoin": "litecoin", "optimism": "optimism", "polygon": "polygon",
              "solana": "solana", "tron": "tron"}

    def headers(self):
        return {"Authorization": "Basic "
                + base64.b64encode(f"{self._key}:{self._key}".encode()).decode()}

    def fetch(self, chain, address):
        answer = rows({"all": self.call("POST", "/public/v2/screening/addresses",
                                        [{"address": address, "chain": self.chains[chain]}])}, "all")
        if len(answer) != 1:
            raise Unavailable("unreadable reply")
        same_wallet(answer[0], address, self.chains[chain])
        entities, found, worst = rows(answer[0], "entities"), [], "none"
        for entity in entities:  # any of the wallet's owners being sanctioned is direct contact
            owner = Exposure(text(entity.get("category")) or "unknown", True)
            found += [owner] if owner.sanctions else []
        labels = [e.get("riskScoreLevelLabel") for e in entities]
        for row in rows(answer[0], "addressRiskIndicators"):
            total = money(row.get("totalVolumeUsd"))
            owned = row.get("riskType") == "OWNERSHIP"  # the wallet itself, whatever it moved
            if total == 0 and not owned:
                continue
            kind = {"OWNERSHIP": True, "COUNTERPARTY": True, "INDIRECT": False}
            found.append(Exposure(str(row.get("category") or "unknown"),
                                  kind.get(row.get("riskType")), total))
            labels.append(row.get("categoryRiskScoreLevelLabel"))
        order = ("none", "low", "medium", "high", "severe")
        for label in labels:
            worst = max(worst, level(label), key=order.index)
        first = entities[0] if entities else {}
        return Report(self.name, OK, worst, text(first.get("entity")),
                      text(first.get("category")),
                      exposures=tuple(found))


CLIENTS = {"chainalysis": (Chainalysis, "WALLET_SCREENING_CHAINALYSIS_KEY"),
           "arkham": (Arkham, "WALLET_SCREENING_ARKHAM_KEY"),
           "trm": (TRM, "WALLET_SCREENING_TRM_KEY")}


def live_clients(env: dict, transport: Transport = no_redirect_transport,
                 providers: tuple[str, ...] = tuple(CLIENTS)) -> list[Client]:
    """Real clients for the policy's providers, only when a person has switched
    them on where the bot runs. A key for any other provider is not used."""
    if env.get("WALLET_SCREENING_LIVE") != "on":
        raise RuntimeError("live screening is off")
    wanted = [CLIENTS[name] for name in providers]
    missing = [name for _, name in wanted if not env.get(name)]
    if missing:
        raise RuntimeError("missing " + ", ".join(missing))
    return [client(env[name], transport) for client, name in wanted]
