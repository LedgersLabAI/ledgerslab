"""Public chain data in Etherscan's format, turned into the records that the rest reads.

One fixed HTTPS host, no redirects, and only public addresses are sent. Off until a person
switches it on where the agent runs. Anything unreadable is a fault, never an empty history.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from urllib.parse import urlencode

from runtime.providers import Transport, no_redirect_transport
from specialists.wallet_screening.providers import Client, Unavailable, rows
from specialists.wallet_screening.records import wallet_key

from .records import NATIVE, Approval, Call, Change, Move

CHAIN_IDS = {"ethereum": 1, "optimism": 10, "bsc": 56, "polygon": 137, "base": 8453,
             "arbitrum": 42161, "avalanche": 43114}
PAGE = 1000
EMPTY = ("No transactions found", "No internal transactions found", "No token transfers found")
APPROVAL = "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925"
EVENTS = {  # the hash that each contract event is filed under
    "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b": "upgraded",
    "0x1cf3b03a6cf19fa2baba4df148e9dcabedea7f8a5c07840e207e5c089be95d3e": "upgraded",  # a beacon
    "0x75e41bc35ff1bf14d81d1d2f649c0084a0f974f9289c803ec9898eeec4c8d0b8": "upgraded",  # an older Safe
    "0x7e644d79422f17c01e4894b5f4f588d331ebfa28653d42ae832dc59e38c9798f": "admin_changed",
    "0x8be0079c531659141344cd1fd0a4f28419497f9722a3daafe3b4186f6b6457e0": "owner_changed",
    "0x2f8788117e7eff1d82e926ec794901d17c78024a50270940304540a733656f0d": "role_granted",
    "0xf6391f5c32d9c69d2a47ea670b442974b53935d1edc7fd64eb21e047a839171b": "role_revoked",
    "0x9465fa0c962cc76958e6373a993326400c1c94f8be2fe3a952adfa7f60b2ea26": "signer_added",
    "0xf8d49fc529812e9a7c5c50e69c20f0dccc0db8fa95c98bc58cc9a4f1c1299eaf": "signer_removed",
    "0x610f7ff2b304ae8903c3de74c60c6ab1f7d6226b3f52c5161905bb5ad4039c93": "threshold_changed",
    "0xecdf3a3effea5783a3c4c2140e677577666428d44ed9d474a0b3a4c9943f8440": "module_enabled",
    "0xaab4fa2b463f581b2b32cb3b7e3b704b9ce37cc209b5fb4d77e593ace4054276": "module_disabled",
    "0x1151116914515bc0891ff9047a6cb32cf902546f83066499bcf8ba33d2353fa2": "guard_changed",
    "0x62e78cea01bee320cd4e420270b5ea74000d11b0c9f74754ebdbfc544b05a258": "paused",
    "0x5db9ee0a495bf2e6ff9c91a7834c1ba4fdd244a5e8aa4e537bd38aeae4b073aa": "unpaused",
}


def _whole(value) -> int:
    """A count or an amount in the smallest unit. Logs use hex, everything else decimal."""
    try:
        number = int(str(value), 16 if str(value).startswith("0x") else 10) if str(value) != "0x" else 0
    except ValueError:
        raise Unavailable("unreadable number") from None
    if number < 0:
        raise Unavailable("unreadable number")
    return number


def _worked(row: dict) -> bool:
    if row.get("isError") not in ("0", "1"):
        raise Unavailable("a transaction that doesn't say whether it worked")
    return row["isError"] == "0"


def _field(row: dict, name: str) -> str:
    value = row.get(name)
    if not isinstance(value, str) or not value:
        raise Unavailable("unreadable reply")
    return value


def moves(chain: str, normal: list[dict], internal: list[dict], tokens: list[dict]) -> list[Move]:
    """Every payment in three lists for one wallet: its own transactions, payments made by contracts
    along the way, and tokens. A fee counts even when the transaction failed."""
    raw = []
    for row in normal:
        raw.append((row, NATIVE, 18, _whole(row.get("value")) if _worked(row) else 0,
                    row.get("to") or row.get("contractAddress")))
        raw.append((row, NATIVE, 18, _whole(row.get("gasUsed")) * _whole(row.get("gasPrice")), None))
    for row in internal:
        raw.append((row, NATIVE, 18, _whole(row.get("value")) if _worked(row) else 0,
                    row.get("to") or row.get("contractAddress")))
    for row in tokens:
        raw.append((row, _field(row, "contractAddress"), _whole(row.get("tokenDecimal")),
                    _whole(row.get("value")), row.get("to")))
    out, seen = [], Counter()
    for row, asset, decimals, amount, to in raw:
        if not amount:
            continue  # anyone can make a token report a payment of nothing from any wallet
        if to == "":
            raise Unavailable("a payment with no receiver")
        tx = _field(row, "hash")
        value = Decimal(amount).scaleb(-decimals)
        same = (tx, asset, wallet_key(_field(row, "from")), to and wallet_key(to), value)
        out.append(Move(tx, chain, asset, row["from"], to or "", value, float(_whole(row.get("timeStamp"))),
                        pos=_whole(row.get("blockNumber")), n=seen[same]))
        seen[same] += 1
    return out


def _word(topic: str) -> str:
    return "0x" + topic[-40:]


def from_logs(chain: str, logs: list[dict]) -> list[Approval | Change]:
    out = []
    for log in logs:
        topics, at, tx = log.get("topics") or [], float(_whole(log.get("timeStamp"))), _field(log, "transactionHash")
        if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):
            raise Unavailable("unreadable reply")
        kind = EVENTS.get(topics[0].lower()) if topics else None
        if kind:
            said = [*topics[1:], log.get("data") or ""]
            out.append(Change(tx, chain, _field(log, "address"), kind, " ".join(s for s in said if s != "0x")[:400]
                              or "no details", at))
        elif len(topics) == 3 and topics[0].lower() == APPROVAL:  # four topics is a collectible, not money
            out.append(Approval(tx, chain, _field(log, "address"), _word(topics[1]), _word(topics[2]),
                                _whole(log.get("data")), at))
    return out


def calls(chain: str, contract: str, normal: list[dict]) -> list[Call]:
    return [Call(_field(r, "hash"), chain, contract, (r.get("input") or "0x")[:10], _worked(r),
                 float(_whole(r.get("timeStamp")))) for r in normal
            if r.get("to") and wallet_key(r["to"]) == wallet_key(contract)]


class Etherscan(Client):
    name, host = "etherscan", "api.etherscan.io"
    chains = {c: str(i) for c, i in CHAIN_IDS.items()}

    def headers(self):
        return {}

    def screen(self, chain, address):
        raise NotImplementedError("Etherscan has no risk ratings. Use the wallet screener.")

    def _list(self, action: str, chain: str, address: str) -> tuple[list[dict], bool]:
        data = self.call("GET", "/v2/api?" + urlencode({
            "chainid": self.chains[chain], "module": "account", "action": action, "address": address,
            "page": 1, "offset": PAGE, "sort": "asc", "apikey": self._key}))
        if not isinstance(data, dict):
            raise Unavailable("unreadable reply")
        if data.get("status") != "1" and not (
                data.get("result") == [] and data.get("message") in EMPTY):
            raise Unavailable("the request was refused")
        found = rows(data, "result")
        return found, len(found) < PAGE

    def history(self, chain: str, address: str) -> tuple[list[Move], bool]:
        if chain not in self.chains:
            raise Unavailable("chain not covered")
        lists = [self._list(a, chain, address) for a in ("txlist", "txlistinternal", "tokentx")]
        return moves(chain, *(found for found, _ in lists)), all(whole for _, whole in lists)


def live_source(env: dict, transport: Transport = no_redirect_transport) -> Etherscan:
    if env.get("THEFT_PROTECTION_LIVE") != "on":
        raise RuntimeError("live chain data is off")
    if not env.get("THEFT_PROTECTION_ETHERSCAN_KEY"):
        raise RuntimeError("missing THEFT_PROTECTION_ETHERSCAN_KEY")
    return Etherscan(env["THEFT_PROTECTION_ETHERSCAN_KEY"], transport)
