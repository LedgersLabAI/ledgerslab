"""Who each agent is and who answers for it (#299).

Every agent belongs to one tenant. Its record is never changed: each change, revoking
included, adds a version, and every version stays readable. Being registered allows
nothing by itself. It says whose the agent is and whether its record still stands.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from enum import Enum

from .records import Agent, RecordError, parse
from .tables import append_only

COLUMNS = ("tenant TEXT NOT NULL, agent TEXT NOT NULL, version INTEGER NOT NULL, digest TEXT NOT NULL, "
           "record TEXT NOT NULL, revoked INTEGER NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, at REAL NOT NULL")


class RegistryError(ValueError):
    """A change the registry refuses."""


class Standing(str, Enum):
    CURRENT = "current"
    REPLACED = "replaced"        # a newer version exists
    EXPIRED = "expired"
    REVOKED = "revoked"
    UNKNOWN = "unknown"          # never registered for this tenant


@dataclass(frozen=True)
class Version:
    agent: Agent
    revoked: bool
    actor: str                   # who made this change
    reason: str
    at: float


class AgentRegistry:
    def __init__(self, store):
        self.store = store
        append_only(store, "trust_agents", COLUMNS, ("tenant", "agent", "version"))

    def register(self, agent: Agent, actor: str, reason: str) -> Agent:
        """Add a new agent, as version 1."""
        if agent.version != 1:
            raise RegistryError("a new agent starts at version 1")
        return self._add(agent, actor, reason)

    def change(self, agent: Agent, actor: str, reason: str) -> Agent:
        """Add the next version. ``agent.version`` must follow the one it was made from, so
        of two people changing the same version only the first succeeds."""
        if agent.version < 2:
            raise RegistryError("a change is version 2 or later")
        return self._add(agent, actor, reason)

    def revoke(self, tenant: str, agent_id: str, actor: str, reason: str) -> Agent:
        """End an agent for good. Doing it again changes nothing, so a stop never fails for
        having been pressed twice."""
        def fn(db):
            last = self._last(db, tenant, agent_id)
            if last is None:
                raise RegistryError("no such agent")
            if last.revoked:
                return last.agent
            return self._insert(db, replace(last.agent, version=last.agent.version + 1), True, actor, reason)
        return self.store._tx(fn)

    def current(self, tenant: str, agent_id: str) -> Version | None:
        return self.store._tx(lambda db: self._last(db, tenant, agent_id))

    def history(self, tenant: str, agent_id: str) -> list[Version]:
        return self.store._tx(lambda db: [self._version(r) for r in db.execute(
            "SELECT * FROM trust_agents WHERE tenant=? AND agent=? ORDER BY version", (tenant, agent_id)).fetchall()])

    def standing(self, agent: Agent, now: float | None = None) -> Standing:
        """Whether this exact record still stands. Anything in doubt is not ``CURRENT``."""
        def fn(db):
            last = self._last(db, agent.tenant, agent.id)
            known = last and db.execute("SELECT 1 FROM trust_agents WHERE tenant=? AND agent=? AND version=? AND digest=?",
                                        (agent.tenant, agent.id, agent.version, agent.digest)).fetchone()
            return last if known else None
        last = self.store._tx(fn)
        if last is None:
            return Standing.UNKNOWN
        if last.revoked:
            return Standing.REVOKED
        if last.agent.digest != agent.digest:
            return Standing.REPLACED
        when = self.store.clock() if now is None else now
        return Standing.CURRENT if when < agent.expires_at else Standing.EXPIRED

    # -- one transaction each -------------------------------------------------
    def _add(self, agent, actor, reason):
        if type(agent) is not Agent:
            raise RegistryError("not an agent record")

        def fn(db):
            last = self._last(db, agent.tenant, agent.id)
            if last is not None and last.revoked:
                raise RegistryError("a revoked agent stays revoked: register a new one")
            if agent.version != (last.agent.version if last else 0) + 1:
                raise RegistryError("the agent was changed since, or is already registered")
            if agent.expires_at <= self.store.clock():
                raise RegistryError("the record has already expired")
            return self._insert(db, agent, False, actor, reason)
        return self.store._tx(fn)

    def _insert(self, db, agent, revoked, actor, reason):
        for what, text in (("who made the change", actor), ("a reason", reason)):
            if type(text) is not str or not text.strip() or len(text) > 300 or not text.isprintable():
                raise RegistryError(f"a change needs {what}")
        db.execute("INSERT INTO trust_agents(tenant,agent,version,digest,record,revoked,actor,reason,at) "
                   "VALUES (?,?,?,?,?,?,?,?,?)",
                   (agent.tenant, agent.id, agent.version, agent.digest, agent.canonical().decode(), int(revoked),
                    actor, reason, self.store.clock()))
        return agent

    def _last(self, db, tenant, agent_id):
        row = db.execute("SELECT * FROM trust_agents WHERE tenant=? AND agent=? ORDER BY version DESC LIMIT 1",
                         (tenant, agent_id)).fetchone()
        return None if row is None else self._version(row)

    @staticmethod
    def _version(row) -> Version:
        agent = parse(json.loads(row["record"]))
        if type(agent) is not Agent or (agent.digest, agent.tenant, agent.id, agent.version) != (
                row["digest"], row["tenant"], row["agent"], row["version"]):
            raise RecordError("a stored agent record does not match its row")
        return Version(agent, bool(row["revoked"]), row["actor"], row["reason"], row["at"])
