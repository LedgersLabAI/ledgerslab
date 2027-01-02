"""The evidence pack: what the chain shows, what is only inferred, and drafts for a person to send.

The pack holds public chain data and the operator's own records only. What a tracing provider says
about an owner is kept apart, in ``internal_notes``, because providers' terms limit who may see it.
Nothing here says who the thief is. A wallet is not a person, and a provider's label for a private
person is left out of both.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction

from specialists.core.cases import Cases
from specialists.wallet_screening.engine import plain

from .alerts import AGENT
from .records import NATIVE, Move
from .trace import MIXER, ONLY, SERVICE, STILL, UNCLEAR, Ending, Owner, Trail

ISSUERS = {"USDT": "Tether", "USDC": "Circle"}  # companies that can freeze their own coin
AUDIENCES = {
    "exchange": "Please hold these funds and keep the account records. The police will contact you for them.",
    "issuer": "Please consider freezing the balances below while they are still there.",
    "analytics": "Please label these addresses as stolen funds, and tell us if you can follow them further.",
    "police": "We are reporting a theft. The transactions are below, and we can supply our system logs.",
    "insurer": "We are giving notice of a loss. The amounts are below, valued when the money was taken.",
}


# The only kinds of owner that are ever named. Sanctioned owners aren't here, because they can be people.
ORGANISATIONS = {"exchange", "centralized exchange", "centralised exchange", "cex", "decentralized exchange",
                 "decentralised exchange", "dex", "bridge", "custodian", "custody", "payment processor",
                 "payment service", "merchant services", "hosted wallet", "defi", "lending", "mining pool",
                 "gambling", "casino", "stablecoin issuer", "mixer", "mixing", "tumbler"}
NOT_FOLLOWED = "not followed further"


@dataclass(frozen=True)
class Event:
    """Something that happened, from the operator's own records. ``source`` says where it is written down."""
    at: float
    text: str
    source: str


def utc(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _usd(value: Fraction) -> str:
    return f"{float(value):,.2f}"


def _amount(value) -> str:
    return f"{float(value):,.6f}".rstrip("0").rstrip(".")


def _private(owner: Owner) -> bool:
    """Anything but an exact match may be a person: "individual, exchange user" is one."""
    return " ".join(owner.kind.lower().split()) not in ORGANISATIONS


def _row(e: Ending) -> str:
    return hashlib.sha256(repr((e.chain, e.address, e.asset, e.tx, e.at, e.amount, e.reason)).encode()).hexdigest()[:12]


def internal_notes(trail: Trail) -> list[dict]:
    """What providers said about the owners, for the operator's own team. Not part of the pack, never
    written to the case file, and shown to others only as each row's ``share`` allows."""
    return [{"row": _row(e), "address": e.address, "chain": e.chain, "source": plain(e.owner.source),
             "owner": "left out, because it may be a private person" if _private(e.owner)
             else f"{plain(e.owner.name)} ({plain(e.owner.kind)})",
             "contact": plain(e.owner.name) if e.reason == SERVICE and not _private(e.owner) else None,
             "share": [] if _private(e.owner) else sorted(e.owner.share)} for e in trail.endings if e.owner]


def build(incident: str, stolen: list[Move], trail: Trail, assets: dict[tuple[str, str], str],
          events: list[Event] = (), written_at: float = 0.0) -> dict:
    """``assets`` is the operator's own list of real tokens, because anyone can name a fake token USDT."""
    def coin(chain, asset):
        listed = assets.get((chain, asset))
        return listed or (f"the {chain} coin" if asset == NATIVE else f"unlisted token {asset}")

    timeline = [(e.at, plain(e.text), plain(e.source)) for e in events]
    timeline += [(m.at, f"{_amount(m.amount)} {coin(m.chain, m.asset)} left {m.sender} for {m.receiver}",
                  f"{m.chain} {m.tx}") for m in stolen]
    ends = [{"chain": e.chain, "address": e.address, "asset": coin(e.chain, e.asset), "amount": _amount(e.amount),
             "stolen_usd": _usd(e.stolen), "row": _row(e),
             # That a wallet belongs to a service or a mixer is the provider's knowledge, not the chain's.
             "where": NOT_FOLLOWED if e.reason in (SERVICE, MIXER) else e.reason,
             "issuer": ISSUERS.get(assets.get((e.chain, e.asset), "")) if e.reason == STILL else None,
             "tx": e.tx, "at": utc(e.at), "certain": not e.basis - {ONLY}, "basis": sorted(e.basis - {ONLY})}
            for e in sorted(trail.endings, key=lambda e: (-e.stolen, e.chain, e.address, e.tx))]
    reasons = defaultdict(Fraction)
    for e in trail.endings:
        reasons[NOT_FOLLOWED if e.reason in (SERVICE, MIXER) else e.reason] += e.stolen
    pack = {
        "incident": plain(incident), "written_at": utc(written_at), "stolen_usd": _usd(trail.stolen),
        "timeline": [{"at": utc(at), "what": what, "source": source} for at, what, source in sorted(timeline)],
        "steps": [{"at": utc(s.move.at), "chain": s.move.chain, "tx": s.move.tx, "from": s.move.sender,
                   "to": s.move.receiver or "network fee", "asset": coin(s.move.chain, s.move.asset),
                   "amount": _amount(s.move.amount), "stolen_usd": _usd(s.stolen),
                   "certain": not s.basis - {ONLY}, "basis": sorted(s.basis - {ONLY})} for s in trail.steps],
        "endings": ends,
        "totals": {reason: _usd(value) for reason, value in sorted(reasons.items(), key=lambda r: -r[1])},
        "issuers": sorted({e["issuer"] for e in ends if e["issuer"]}),
    }
    pack["digest"] = digest(pack)
    return pack


def digest(pack: dict) -> str:
    body = {k: v for k, v in pack.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def draft(pack: dict, audience: str, to: str = "", notes: list[dict] = ()) -> str:
    """One recipient's version. An exchange or an issuer sees only what concerns it. ``notes`` picks out
    an exchange's own rows, and a provider's words appear only where its terms allow this audience."""
    owners = {n["row"]: n for n in notes}
    ends = pack["endings"]
    if audience not in AUDIENCES:
        raise ValueError("unknown audience")
    if audience in ("exchange", "issuer"):
        ends = [e for e in ends if to and to == (owners.get(e["row"], {}).get("contact")
                                                 if audience == "exchange" else e["issuer"])]
        if not ends:
            raise ValueError("the trail has nothing for this recipient")
    whole = audience in ("police", "insurer", "analytics")
    out = [f"# Theft report {pack['incident']}: draft for {plain(to) or 'the ' + audience}", "",
           "DRAFT. A person must check this and send it.", "", AUDIENCES[audience], "",
           f"Total taken: {pack['stolen_usd']} USD, valued when it was taken. Written {pack['written_at']}.", ""]
    if whole:
        out += ["## What happened", "", "From the blockchain and the operator's own records.", ""]
        out += [f"- {t['at']}: {t['what']} [{t['source']}]" for t in pack["timeline"]]
        out += ["", "## Where the money went", "", "Each payment is on the public blockchain. The stolen value is "
                "certain only where the wallet held nothing else.", ""]
        out += [f"- {s['at']}: {s['amount']} {s['asset']} from {s['from']} to {s['to']} on {s['chain']} [{s['tx']}]. "
                f"Stolen value {s['stolen_usd']} USD" + _resting(s) for s in pack["steps"]]
        out.append("")
    out += ["## Where it is now, as far as it can be followed", ""]
    out += [f"- {e['stolen_usd']} USD ({e['amount']} {e['asset']}): {e['where']}, {e['address'] or 'no address'} on "
            f"{e['chain']}, {e['at']} [{e['tx']}]" + _label(owners.get(e["row"]), audience) + _resting(e) for e in ends]
    out += ["", "## What this does not show", "",
            "- Who took the money. A wallet is not a person, and nothing here names one.",
            "- Anything marked as an inference is our reading, not a fact on the blockchain.",
            "- Any owner named is a provider's claim. Balances can have moved since this was written.",
            f"- Reference for this pack: {pack['digest']}"]
    return "\n".join(out) + "\n"


def _label(note: dict | None, audience: str) -> str:
    return f". {note['owner']}, according to {note['source']}" if note and audience in note["share"] else ""


def _resting(row: dict) -> str:
    if row["certain"] and row.get("where") == UNCLEAR:
        return ". The payment to this address is certain. What came back for it is not."
    return ". No assumption needed." if row["certain"] else f". Inference: {'; '.join(row['basis'])}."


def ask_to_send(cases: Cases, pack: dict, audience: str, to: str, role: str, notes: list[dict] = ()) -> str:
    """Ask a person to check one draft and send it themselves. Nothing here can send it."""
    text = draft(pack, audience, to, notes)
    return cases.propose(f"pack:{pack['incident']}", AGENT, "send_evidence", {
        "audience": audience, "to": to, "pack": pack["digest"],
        "draft": hashlib.sha256(text.encode()).hexdigest()}, role)


def unchanged(pack: dict, notes: list[dict] = ()):
    """The recheck for that decision: what the person approves is exactly what was drafted."""
    def recheck(asked):
        said = asked["details"]
        if asked["action"] != "send_evidence" or digest(pack) != pack["digest"] or said["pack"] != pack["digest"]:
            yield "the evidence pack has changed since this was asked"
        elif hashlib.sha256(draft(pack, said["audience"], said["to"], notes).encode()).hexdigest() != said["draft"]:
            yield "the draft has changed since this was asked"
    return recheck


def theft_wallets(trail: Trail) -> set[tuple[str, str]]:
    """Wallets for the watcher to refuse. One reached only by assumption may belong to someone
    innocent, so it is left out."""
    return set(trail.certain)
