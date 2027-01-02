"""Allow, deny, or ask a person: one pure function (#301).

The answer depends only on the arguments: no clock, file, network or model is read, and
there is nowhere to pass an agent's own explanation. Whatever is missing or malformed is
denied. Nothing enforces the answer yet; #303 first compares it with today's gates.

A policy is a list of rules. A rule with an empty scope speaks for the whole platform; one
that names a tenant, project, role or agent is narrower. Every rule that fits counts and the
strictest wins, and an action needs a platform rule that fits, so a narrower rule can only
tighten. The rules in ``FIXED`` are code and no policy changes them.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from .actions import class_of
from .records import ID, Action, ActionClass, Agent, Decision, Outcome, RecordError, _once
from .registry import Standing

FIXED = {
    "TR-POLICY": "without a valid policy, everything is denied",
    "TR-AGENT": "the agent must be registered, current and the one that asks",
    "TR-TENANT": "an agent works only in its own tenant",
    "TR-NEVER": "a prohibited action, such as a payment, is always denied",
    "TR-PERSON": "an A3 action, or one nobody gave a class, needs a person",
    "TR-DEFAULT": "an action no platform rule speaks about is denied",
}
STRICT = {Outcome.ALLOW: 0, Outcome.NEEDS_APPROVAL: 1, Outcome.DENY: 2}
SCOPE = ("tenant", "project", "role", "agent")
RULE_ID = re.compile(r"[A-Z][A-Z0-9]*(-[A-Z0-9]+)+")
PATTERN = re.compile(r"\*|[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*\.(\*|[a-z][a-z0-9_]*)")
NO_POLICY = hashlib.sha256(b"no valid policy").hexdigest()


class PolicyError(ValueError):
    """A policy that is malformed."""


@dataclass(frozen=True)
class Rule:
    id: str
    outcome: Outcome
    actions: tuple
    classes: tuple               # empty: any class
    scope: tuple                 # of (field, value); empty: the whole platform

    def fits(self, action: Action, agent: Agent, kind: ActionClass) -> bool:
        where = {"tenant": action.tenant, "project": action.project, "role": agent.role, "agent": agent.id}
        return ((not self.classes or kind in self.classes) and all(where[k] == v for k, v in self.scope)
                and any(p == "*" or p == action.name or p.endswith(".*") and action.name.startswith(p[:-1])
                        for p in self.actions))


@dataclass(frozen=True)
class Policy:
    rules: tuple
    digest: str


def load(data) -> Policy:
    """A policy from a dict or its JSON. Anything unknown, missing or repeated is refused."""
    try:
        if isinstance(data, (str, bytes)):
            data = json.loads(data, object_pairs_hook=_once)
        if type(data) is not dict or set(data) != {"record", "rules"} or data["record"] != "policy/v1":
            raise PolicyError("not a policy")
        rules = tuple(_rule(r) for r in _some(data["rules"], 500))
        if len({r.id for r in rules}) != len(rules):
            raise PolicyError("two rules have one id")
        text = json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (RecordError, RecursionError, ValueError, TypeError, KeyError) as exc:
        raise exc if type(exc) is PolicyError else PolicyError("malformed policy") from None
    return Policy(rules, hashlib.sha256(text.encode()).hexdigest())


def _some(value, most):
    if type(value) is not list or not 1 <= len(value) <= most:
        raise PolicyError("a list is missing, empty or too long")
    return value


def _rule(data) -> Rule:
    if type(data) is not dict or not {"id", "outcome", "actions"} <= set(data) <= {
            "id", "outcome", "actions", "classes", "scope", "why"}:
        raise PolicyError("a rule has an id, an outcome and actions, and perhaps classes, a scope and a why")
    if type(data["id"]) is not str or not RULE_ID.fullmatch(data["id"]) or data["id"] in FIXED:
        raise PolicyError("a rule's id is malformed or belongs to a fixed rule")
    actions = tuple(_some(data["actions"], 100))
    if not all(type(a) is str and PATTERN.fullmatch(a) for a in actions):
        raise PolicyError("an action is object.verb, object.* or *")
    scope = data.get("scope", {})
    if type(scope) is not dict or not set(scope) <= set(SCOPE) or not all(
            type(v) is str and ID.fullmatch(v) for v in scope.values()):
        raise PolicyError("a scope names a tenant, project, role or agent")
    if type(data.get("why", "")) is not str:
        raise PolicyError("why is text")
    classes = tuple(ActionClass(c) for c in _some(data["classes"], 5)) if "classes" in data else ()
    return Rule(data["id"], Outcome(data["outcome"]), actions, classes, tuple(sorted(scope.items())))


def evaluate(policy: Policy | None, agent: Agent | None, standing: Standing, action: Action, at: int) -> Decision:
    """The decision on one action. ``standing`` is what the registry says of ``agent``, and
    ``at`` the time to put on the decision."""
    # Whichever is stricter: the class on the record, or our own. A label can't loosen it.
    kind = max(action.action_class, class_of(action.name), key=lambda c: c.value)
    found = []                                   # (outcome, rule id)
    if kind is ActionClass.PROHIBITED:
        found.append((Outcome.DENY, "TR-NEVER"))
    if kind is ActionClass.HUMAN_ONLY:
        found.append((Outcome.NEEDS_APPROVAL, "TR-PERSON"))
    known = type(agent) is Agent and agent.digest == action.agent
    if not known or standing is not Standing.CURRENT or at >= agent.expires_at:
        found.append((Outcome.DENY, "TR-AGENT"))
    if known and agent.tenant != action.tenant:
        found.append((Outcome.DENY, "TR-TENANT"))
    valid = type(policy) is Policy
    if not valid:
        found.append((Outcome.DENY, "TR-POLICY"))
    elif known:
        fits = [r for r in policy.rules if r.fits(action, agent, kind)]
        found += [(r.outcome, r.id) for r in fits]
        if not any(not r.scope for r in fits):
            found.append((Outcome.DENY, "TR-DEFAULT"))
    worst = max((o for o, _ in found), key=STRICT.__getitem__)
    return Decision(action=action.digest, action_class=kind, outcome=worst,
                    rules=tuple(rule for outcome, rule in found if outcome is worst)[:50],
                    policy=policy.digest if valid else NO_POLICY, at=at)
