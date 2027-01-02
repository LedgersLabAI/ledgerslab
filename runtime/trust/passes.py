"""A short-lived signed pass for one run (#300).

It names the agent, its tenant, project and task, the classes of action it may take and the
policy it was given under. Checking one needs only the public key and the list of revoked
passes. Nothing asks for a pass yet, and the signed journals (HMAC) stay as they are.
"""
from __future__ import annotations

import base64
import binascii
import json
import secrets
from dataclasses import dataclass

from .keys import KeyProblem, Signer, key_id, verified
from .records import DIGEST, ID, ActionClass, Agent, RecordError, _once, _Record, _text, _whole
from .registry import Standing
from .tables import append_only

PURPOSE = "trust run pass v1"
MAX_LIFE_S = 2 * 3600
MAX_TOKEN = 4096
EARLY_S = 60                         # two machines' clocks may differ by this much


class PassRefused(PermissionError):
    """Why a pass was refused, in one fixed word: ``code``."""

    def __init__(self, code: str):
        super().__init__(f"run pass refused: {code}")
        self.code = code


@dataclass(frozen=True)
class RunPass(_Record):
    KIND = "pass/v1"
    id: str
    agent: str                       # the digest of the Agent record
    tenant: str
    project: str
    task: str
    classes: tuple
    policy: str
    issued_at: int
    expires_at: int
    key: str                         # which public key checks it

    def __post_init__(self):
        for name in ("agent", "policy"):
            _text(getattr(self, name), DIGEST, name)
        for name in ("id", "tenant", "project", "task", "key"):
            _text(getattr(self, name), ID, name)
        _whole(self.issued_at, "issued_at", 1)
        _whole(self.expires_at, "expires_at", self.issued_at + 1, self.issued_at + MAX_LIFE_S)
        if type(self.classes) not in (list, tuple) or not self.classes:
            raise RecordError("a pass names the classes of action it covers")
        try:
            classes = sorted({ActionClass(c) for c in self.classes}, key=lambda c: c.value)
        except (ValueError, TypeError):
            raise RecordError("unknown class of action") from None
        if classes[-1] in (ActionClass.HUMAN_ONLY, ActionClass.PROHIBITED):
            raise RecordError("no pass covers what only a person may do, or what is prohibited")
        object.__setattr__(self, "classes", tuple(c.value for c in classes))


def issue(signer: Signer, agent: Agent, standing: Standing, *, project: str, task: str, classes, policy: str,
          now: int, life_s: int = MAX_LIFE_S) -> str:
    """A pass for one run of a current agent. It never outlives the agent's own record."""
    if standing is not Standing.CURRENT or now >= agent.expires_at:
        raise PassRefused("agent")
    run = RunPass(id=secrets.token_hex(16), agent=agent.digest, tenant=agent.tenant, project=project, task=task,
                  classes=tuple(classes), policy=policy, issued_at=now,
                  expires_at=min(now + life_s, agent.expires_at), key=key_id(signer.public))
    return f"{base64.urlsafe_b64encode(run.canonical()).decode()}.{signer.sign(PURPOSE, run.as_dict())}"


def check(token, *, public_keys, revoked, now: float, tenant: str, project: str, task: str,
          action_class: ActionClass, policy: str, agent: str | None = None) -> RunPass:
    """The pass, if it covers this action now; otherwise ``PassRefused``. Every argument
    but ``agent`` must be given, the revoked ids included, so none is forgotten. The
    signature is checked before anything in the pass is believed."""
    try:
        if type(token) is not str or len(token) > MAX_TOKEN:
            raise ValueError
        body, signature = token.split(".")
        raw = base64.b64decode(body, altchars=b"-_", validate=True)
        data = json.loads(raw, object_pairs_hook=_once)
        key = data["key"]
        public = {key_id(k): k for k in public_keys}[key]
    except (ValueError, KeyError, TypeError, binascii.Error, RecursionError, KeyProblem):
        raise PassRefused("forged") from None
    if not verified(public, PURPOSE, data, signature):
        raise PassRefused("forged")
    try:
        if set(data) != {"record", *RunPass.__dataclass_fields__} or data.pop("record") != RunPass.KIND:
            raise RecordError("not a pass")
        run = RunPass(**data)
        if run.canonical() != raw:
            raise RecordError("not the text we write")
    except (RecordError, TypeError):
        raise PassRefused("malformed") from None
    for bad, code in ((run.id in revoked, "revoked"), (now >= run.expires_at, "expired"),
                      (run.issued_at > now + EARLY_S, "not yet valid"), (run.tenant != tenant, "wrong tenant"),
                      (run.project != project, "wrong project"), (run.task != task, "wrong task"),
                      (agent is not None and run.agent != agent, "wrong agent"), (run.policy != policy, "old policy"),
                      (getattr(action_class, "value", action_class) not in run.classes, "class not covered")):
        if bad:
            raise PassRefused(code)
    return run


class Revoked:
    """The ids of passes taken back before they ended."""

    def __init__(self, store):
        self.store = store
        append_only(store, "trust_revoked_passes", "id TEXT NOT NULL, actor TEXT NOT NULL, at REAL NOT NULL", ("id",))

    def add(self, pass_id: str, actor: str) -> None:
        for what, value in (("the pass", pass_id), ("who revokes it", actor)):
            _text(value, ID, what)
        self.store._tx(lambda db: None if self._has(db, pass_id) else db.execute(
            "INSERT INTO trust_revoked_passes(id,actor,at) VALUES (?,?,?)", (pass_id, actor, self.store.clock())))

    def __contains__(self, pass_id) -> bool:
        return self.store._tx(lambda db: self._has(db, pass_id))

    @staticmethod
    def _has(db, pass_id) -> bool:
        return db.execute("SELECT 1 FROM trust_revoked_passes WHERE id=?", (pass_id,)).fetchone() is not None
