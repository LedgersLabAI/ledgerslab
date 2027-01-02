"""Typed records of agents, actions and decisions (#298). Nothing calls them yet.

A record is checked however it is made, never changes afterwards, and has one hash: the
same facts give the same hash, and any other fact gives another. Times are whole seconds
in UTC. A record holds names, references and hashes, never a secret or customer content.

The class of an action comes from us, never from the agent that asks for it. An action
nobody gave a class is for a person to decide.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, fields
from enum import Enum


class RecordError(ValueError):
    """A record that is malformed, or that says something no record may say."""


class ActionClass(str, Enum):
    READ = "A0"            # changes nothing
    REVERSIBLE = "A1"      # can be put back
    CONSEQUENTIAL = "A2"   # hard to put back, or others see it
    HUMAN_ONLY = "A3"      # only a person decides
    PROHIBITED = "A4"      # never, whoever asks


class Outcome(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    NEEDS_APPROVAL = "needs_approval"


# Paying. Any verb on money is prohibited unless it is listed as harmless, so a new
# word for sending money is refused rather than let through.
MONEY = frozenset({"payment", "payments", "payout", "payouts", "transfer", "transfers", "wire", "wires",
                   "refund", "refunds", "withdrawal", "withdrawals", "disbursement", "disbursements",
                   "remittance", "remittances", "funds", "money", "settlement", "settlements"})
PAYING = frozenset({"pay", "payout", "refund", "withdraw", "disburse", "remit", "wire", "repay", "prepay"})
HARMLESS = frozenset({"read", "list", "prepare"})

NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@#-]{0,199}")
DIGEST = re.compile(r"[0-9a-f]{64}")
RULE = re.compile(r"[A-Z][A-Z0-9]*(-[A-Z0-9]+)+")
MAX_TIME = 32_503_680_000            # the year 3000


def is_payment(name: str) -> bool:
    """Whether an action called ``name`` (``object.verb``) approves, releases or sends money."""
    *parts, verb = name.split(".")
    about = {word for part in parts for word in part.split("_")}
    does = set(verb.split("_"))
    return bool(does & (PAYING | MONEY)) or bool(about & MONEY) and verb not in HARMLESS


def classify(name: str, given: ActionClass | None = None) -> ActionClass:
    """The class of an action. Paying is prohibited and can't be given another class."""
    if is_payment(name):
        if given not in (None, ActionClass.PROHIBITED):
            raise RecordError("approving, releasing or sending a payment is always A4")
        return ActionClass.PROHIBITED
    return ActionClass.HUMAN_ONLY if given is None else given


def _text(value, pattern, what):
    if type(value) is not str or not pattern.fullmatch(value):
        raise RecordError(f"{what} is missing or malformed")


def _whole(value, what, least, most=MAX_TIME):
    if type(value) is not int or not least <= value <= most:
        raise RecordError(f"{what} must be a whole number in range")


def _one_of(record, name, kind):
    """A plain value becomes its enum member; anything unknown is refused."""
    value = getattr(record, name)
    if type(value) is not kind:
        try:
            value = kind(value) if type(value) is str else None
        except ValueError:
            value = None
        if value is None:
            raise RecordError(f"{name} is not one of {', '.join(k.value for k in kind)}")
        object.__setattr__(record, name, value)


class _Record:
    KIND = ""

    def as_dict(self) -> dict:
        out = {"record": self.KIND}
        for f in fields(self):
            value = getattr(self, f.name)
            out[f.name] = value.value if isinstance(value, Enum) else list(value) if type(value) is tuple else value
        return out

    def canonical(self) -> bytes:
        return json.dumps(self.as_dict(), ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.canonical()).hexdigest()


@dataclass(frozen=True)
class Agent(_Record):
    """One version of an agent: whose it is, where it works and until when."""
    KIND = "agent/v1"
    id: str
    version: int
    owner: str
    tenant: str
    role: str
    expires_at: int

    def __post_init__(self):
        for name in ("id", "owner", "tenant", "role"):
            _text(getattr(self, name), ID, name)
        _whole(self.version, "version", 1, 1_000_000)
        _whole(self.expires_at, "expires_at", 1)


@dataclass(frozen=True)
class Action(_Record):
    """One thing an agent asks to do. ``inputs`` is the hash of what it would do it with."""
    KIND = "action/v1"
    agent: str                       # the digest of the Agent record
    tenant: str
    project: str
    task: str
    name: str                        # object.verb, such as pull_request.merge
    target: str
    inputs: str
    action_class: ActionClass | None = None

    def __post_init__(self):
        for name in ("agent", "inputs"):
            _text(getattr(self, name), DIGEST, name)
        for name in ("tenant", "project", "task"):
            _text(getattr(self, name), ID, name)
        if type(self.name) is not str or len(self.name) > 100 or not NAME.fullmatch(self.name):
            raise RecordError("name must be object.verb, in small letters")
        if (type(self.target) is not str or not 0 < len(self.target) <= 500 or not self.target.isprintable()
                or unicodedata.normalize("NFC", self.target) != self.target):
            raise RecordError("target is missing or malformed")
        if self.action_class is not None:
            _one_of(self, "action_class", ActionClass)
        object.__setattr__(self, "action_class", classify(self.name, self.action_class))


@dataclass(frozen=True)
class Decision(_Record):
    """What was decided about one action, by which rules of which policy."""
    KIND = "decision/v1"
    action: str                      # the digest of the Action record
    action_class: ActionClass
    outcome: Outcome
    rules: tuple
    policy: str                      # the digest of the policy
    at: int

    def __post_init__(self):
        for name in ("action", "policy"):
            _text(getattr(self, name), DIGEST, name)
        _one_of(self, "action_class", ActionClass)
        _one_of(self, "outcome", Outcome)
        if type(self.rules) not in (list, tuple) or not 1 <= len(self.rules) <= 50:
            raise RecordError("a decision names the rules it follows")
        for rule in self.rules:
            _text(rule, RULE, "rule")
        object.__setattr__(self, "rules", tuple(sorted(set(self.rules))))
        _whole(self.at, "at", 1)
        if self.action_class is ActionClass.PROHIBITED and self.outcome is not Outcome.DENY:
            raise RecordError("a prohibited action is always denied")
        if self.action_class is ActionClass.HUMAN_ONLY and self.outcome is Outcome.ALLOW:
            raise RecordError("only a person allows an A3 action")


KINDS = {c.KIND: c for c in (Agent, Action, Decision)}


def parse(data) -> Agent | Action | Decision:
    """The record in ``data``, a dict or its JSON. Unknown, missing and repeated fields are
    refused. Only ``action_class`` may be left out of an action: it is then A3, or A4 for paying."""
    if isinstance(data, (str, bytes)):
        try:
            data = json.loads(data, object_pairs_hook=_once)
        except RecordError:
            raise
        except (ValueError, RecursionError):
            raise RecordError("not a JSON record") from None
    if type(data) is not dict:
        raise RecordError("a record is a set of named fields")
    kind = data.get("record")
    cls = KINDS.get(kind) if type(kind) is str else None
    if cls is None:
        raise RecordError("unknown kind of record")
    given = {k: v for k, v in data.items() if k != "record"}
    known = {f.name for f in fields(cls)}
    optional = {"action_class"} if cls is Action else set()
    if set(given) - known:
        raise RecordError("unknown field")
    if known - optional - set(given):
        raise RecordError("missing field")
    return cls(**given)


def _once(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise RecordError("a field is given twice")
    return out
