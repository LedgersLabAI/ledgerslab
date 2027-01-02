"""A record of every decision that shows when it was tampered with (#302).

Each tenant has its own chain. An entry holds the hash of the one before it, so an edited,
removed or reordered entry breaks the chain. A chain cut off at its end still looks whole,
so a signed checkpoint says how long it was; kept outside the database, it shows the cut.

An entry holds hashes, rule ids and fixed words only. There is no field for free text, so
no secret and no customer content can get in.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .keys import Signer, key_id, verified
from .records import (DIGEST, ID, RULE, Action, ActionClass, Agent, Decision, Outcome, RecordError, _once, _one_of,
                      _Record, _text, _whole)
from .tables import append_only

COLUMNS = ("tenant TEXT NOT NULL, seq INTEGER NOT NULL, prev TEXT NOT NULL, hash TEXT NOT NULL, entry TEXT NOT NULL")
KINDS = ("agent", "action", "decision", "pass", "comparison")
CHECKPOINT = "trust checkpoint v1"


@dataclass(frozen=True)
class Entry(_Record):
    KIND = "entry/v1"
    tenant: str
    seq: int
    prev: str                                # the hash of the entry before
    kind: str
    subject: str                             # the digest of the record it is about
    related: tuple                           # digests of the records that one rests on
    at: int
    action_class: ActionClass | None = None
    outcome: Outcome | None = None
    rules: tuple = ()

    def __post_init__(self):
        _text(self.tenant, ID, "tenant")
        _whole(self.seq, "seq", 1, 2**53)
        _whole(self.at, "at", 1)
        for name in ("prev", "subject"):
            _text(getattr(self, name), DIGEST, name)
        if self.kind not in KINDS:
            raise RecordError("unknown kind of entry")
        for name, pattern in (("related", DIGEST), ("rules", RULE)):
            values = getattr(self, name)
            if type(values) not in (list, tuple) or len(values) > 50:
                raise RecordError(f"{name} is malformed")
            for value in values:
                _text(value, pattern, name)
                if len(value) > 64:
                    raise RecordError(f"{name} is malformed")
            object.__setattr__(self, name, tuple(values))
        for name, kind in (("action_class", ActionClass), ("outcome", Outcome)):
            if getattr(self, name) is not None:
                _one_of(self, name, kind)


FIELDS = {"record", *Entry.__dataclass_fields__}


def read(text: str | bytes) -> Entry:
    """One entry from its stored text, refused unless it is exactly the text that was hashed."""
    try:
        data = json.loads(text, object_pairs_hook=_once)
        if type(data) is not dict or set(data) != FIELDS or data.pop("record") != Entry.KIND:
            raise RecordError("not an entry")
        entry = Entry(**data)
    except (RecursionError, ValueError, TypeError) as exc:
        raise exc if type(exc) is RecordError else RecordError("not an entry") from None
    if entry.canonical() != (text.encode() if isinstance(text, str) else text):
        raise RecordError("the entry's text was changed")
    return entry


def start(tenant: str) -> str:
    """What the first entry of a tenant's chain follows. It differs for every tenant."""
    return hashlib.sha256(f"trust chain v1\n{tenant}".encode()).hexdigest()


class TrustChain:
    def __init__(self, store):
        self.store = store
        append_only(store, "trust_chain", COLUMNS, ("tenant", "seq"))

    def decision(self, tenant: str, decision: Decision, *related: str) -> Entry:
        return self.append(tenant, "decision", decision.digest, (decision.action, decision.policy, *related), at=decision.at,
                           action_class=decision.action_class, outcome=decision.outcome, rules=decision.rules)

    def about(self, record: Agent | Action) -> Entry:
        kind = {Agent: "agent", Action: "action"}[type(record)]
        return self.append(record.tenant, kind, record.digest, (record.agent,) if kind == "action" else ())

    def append(self, tenant: str, kind: str, subject: str, related=(), at: int | None = None, **more) -> Entry:
        """Add the next entry. Reading the last one and adding this one is a single
        transaction under the store's lock, and a number is used once: a chain can't fork."""
        def fn(db):
            last = db.execute("SELECT seq, hash FROM trust_chain WHERE tenant=? ORDER BY seq DESC LIMIT 1",
                              (tenant,)).fetchone()
            seq, prev = (last["seq"] + 1, last["hash"]) if last else (1, start(tenant))
            entry = Entry(tenant, seq, prev, kind, subject, tuple(related),
                          int(self.store.clock()) if at is None else at, **more)
            db.execute("INSERT INTO trust_chain(tenant,seq,prev,hash,entry) VALUES (?,?,?,?,?)",
                       (tenant, seq, prev, entry.digest, entry.canonical().decode()))
            return entry
        return self.store._tx(fn)

    def export(self, tenant: str) -> list[str]:
        """The chain as text, one entry a line, to check anywhere."""
        return [r["entry"] for r in self.store._tx(lambda db: db.execute(
            "SELECT entry FROM trust_chain WHERE tenant=? ORDER BY seq", (tenant,)).fetchall())]

    def checkpoint(self, tenant: str, signer: Signer) -> dict:
        """A signed note of how long the chain is now. Publish it where the database's
        owner can't change it."""
        last = self.store._tx(lambda db: db.execute(
            "SELECT seq, hash FROM trust_chain WHERE tenant=? ORDER BY seq DESC LIMIT 1", (tenant,)).fetchone())
        if last is None:
            raise RecordError("the chain is empty")
        payload = {"tenant": tenant, "seq": last["seq"], "hash": last["hash"], "at": int(self.store.clock()),
                   "key": key_id(signer.public)}
        return {**payload, "signature": signer.sign(CHECKPOINT, payload)}


def verify(tenant: str, lines, checkpoints, public: str) -> dict:
    """Check an exported chain with nothing but the public key. ``ok`` needs every entry in
    place and every checkpoint kept, and at least one checkpoint: without it a cut-off end
    can't be ruled out. ``unproven`` counts the entries after the last checkpoint."""
    lines, problems, hashes, prev, proven = list(lines), [], {}, start(tenant), 0
    for n, line in enumerate(lines, 1):
        try:
            entry = read(line)
        except RecordError as exc:
            problems.append(f"entry {n}: {exc}")
            prev = None                      # whatever follows can't be tied to it
            continue
        if entry.tenant != tenant:
            problems.append(f"entry {n}: belongs to another tenant")
        elif entry.seq != n:
            problems.append(f"entry {n}: numbered {entry.seq}, so one was removed, added or moved")
        elif entry.prev != prev:
            problems.append(f"entry {n}: doesn't follow the entry before it")
        prev = hashes[n] = entry.digest
    total = len(lines)
    for i, point in enumerate(checkpoints, 1):
        payload = {k: v for k, v in point.items() if k != "signature"} if type(point) is dict else {}
        if set(payload) != {"tenant", "seq", "hash", "at", "key"} or not verified(
                public, CHECKPOINT, payload, point.get("signature")):
            problems.append(f"checkpoint {i}: not signed with this key")
        elif payload["tenant"] != tenant:
            problems.append(f"checkpoint {i}: belongs to another tenant")
        elif payload["seq"] > total:
            problems.append(f"checkpoint {i}: the chain had {payload['seq']} entries and now has {total}, so its end was cut off")
        elif hashes.get(payload["seq"]) != payload["hash"]:
            problems.append(f"checkpoint {i}: entry {payload['seq']} isn't the one that was there")
        else:
            proven = max(proven, payload["seq"])
    if not proven and not problems:
        problems.append("no checkpoint: a cut-off end can't be ruled out")
    return {"ok": not problems, "entries": total, "proven": proven, "unproven": total - proven, "problems": problems}
