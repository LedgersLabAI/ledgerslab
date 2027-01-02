"""Who each agent is and who answers for it (#299), on SQLite and Postgres."""
import os
import threading
from dataclasses import replace

import pytest

from runtime.elastic_db import PgStore
from runtime.store import Store
from runtime.trust.records import Agent, RecordError
from runtime.trust.registry import AgentRegistry, RegistryError, Standing

PG_URL = os.environ.get("LEDGERSLAB_TEST_PG_URL")
NOW = 1_800_000_000
QA = Agent(id="qa", version=1, owner="aj", tenant="own", role="reviewer", expires_at=NOW + 100)


class Clock:
    t = NOW

    def __call__(self):
        return self.t


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(
    not PG_URL, reason="set LEDGERSLAB_TEST_PG_URL to a throwaway Postgres database"))])
def opened(request, tmp_path):
    """Opens the same database again, as another machine would."""
    clock = Clock()
    if request.param == "postgres":
        import psycopg
        with psycopg.connect(PG_URL, autocommit=True) as c:
            c.execute("DROP TABLE IF EXISTS trust_agents CASCADE")
        return lambda: PgStore(PG_URL, clock=clock)
    return lambda: Store(str(tmp_path / "t.db"), clock=clock)


@pytest.fixture
def agents(opened):
    return AgentRegistry(opened())


@pytest.mark.parametrize("field", ["owner", "tenant", "role", "expires_at"])
def test_owner_tenant_role_and_expiry_are_required(field):
    for missing in (None, ""):
        with pytest.raises(RecordError):
            replace(QA, **{field: missing})


def test_every_change_is_a_new_version_and_the_old_ones_stay(agents):
    agents.register(QA, "aj", "first QA agent")
    second = agents.change(replace(QA, version=2, role="fixer"), "aj", "it also fixes")
    agents.revoke("own", "qa", "aj", "no longer needed")
    assert [(v.agent.version, v.agent.role, v.revoked, v.actor, v.reason) for v in agents.history("own", "qa")] == [
        (1, "reviewer", False, "aj", "first QA agent"), (2, "fixer", False, "aj", "it also fixes"),
        (3, "fixer", True, "aj", "no longer needed")]
    assert agents.history("own", "qa")[1].agent == second


def test_what_became_of_a_record_is_reported(agents):
    assert agents.standing(QA) is Standing.UNKNOWN
    agents.register(QA, "aj", "new")
    assert agents.standing(QA) is Standing.CURRENT
    assert agents.standing(replace(QA, owner="someone")) is Standing.UNKNOWN      # never registered like this
    assert agents.standing(QA, now=QA.expires_at - 1) is Standing.CURRENT
    assert agents.standing(QA, now=QA.expires_at) is Standing.EXPIRED
    second = agents.change(replace(QA, version=2, expires_at=NOW + 500), "aj", "longer")
    assert (agents.standing(QA), agents.standing(second)) == (Standing.REPLACED, Standing.CURRENT)
    last = agents.revoke("own", "qa", "aj", "stop")
    assert {agents.standing(a) for a in (QA, second, last)} == {Standing.REVOKED}


def test_a_revoked_agent_stays_revoked(agents):
    agents.register(QA, "aj", "new")
    assert agents.revoke("own", "qa", "aj", "stop") == agents.revoke("own", "qa", "aj", "stop again")
    for again in (replace(QA, version=3), replace(QA, version=2)):
        with pytest.raises(RegistryError):
            agents.change(again, "aj", "back")
    with pytest.raises(RegistryError):
        agents.register(QA, "aj", "back")
    assert len(agents.history("own", "qa")) == 2


@pytest.mark.parametrize("agent, actor, reason", [
    (QA, "aj", "twice"), (replace(QA, version=3), "aj", "skips one"), (replace(QA, version=2), "", "no name"),
    (replace(QA, version=2), "aj", "  "), (replace(QA, version=2, expires_at=NOW), "aj", "already over"),
    (replace(QA, version=2), "aj", "two\nlines")])
def test_a_wrong_change_leaves_nothing_behind(agents, agent, actor, reason):
    agents.register(QA, "aj", "new")
    with pytest.raises(RegistryError):
        (agents.register if agent.version == 1 else agents.change)(agent, actor, reason)
    assert [v.agent for v in agents.history("own", "qa")] == [QA]


def test_one_tenant_never_sees_another(agents):
    other = replace(QA, tenant="customer", owner="them")
    agents.register(QA, "aj", "ours")
    assert agents.standing(other) is Standing.UNKNOWN and agents.current("customer", "qa") is None
    agents.register(other, "them", "theirs")
    agents.revoke("customer", "qa", "them", "stop")
    assert agents.standing(QA) is Standing.CURRENT and agents.standing(other) is Standing.REVOKED


def test_of_two_changes_at_once_one_wins(opened):
    AgentRegistry(opened()).register(QA, "aj", "new")
    results, start = [], threading.Barrier(4)
    machines = [AgentRegistry(opened()) for _ in range(4)]

    def change(n):
        start.wait()
        try:
            results.append(machines[n].change(replace(QA, version=2, role=f"role{n}"), "aj", "at once"))
        except RegistryError:
            results.append(None)
    threads = [threading.Thread(target=change, args=(n,)) for n in range(4)]
    [t.start() for t in threads], [t.join() for t in threads]
    won = [r for r in results if r]
    assert len(results) == 4 and [v.agent for v in machines[0].history("own", "qa")] == [QA, *won] and len(won) == 1


@pytest.mark.parametrize("sql", [
    "UPDATE trust_agents SET revoked = 1", "DELETE FROM trust_agents",
    "INSERT OR REPLACE INTO trust_agents SELECT tenant,agent,version,'x',record,revoked,actor,reason,at FROM trust_agents"])
def test_the_database_itself_refuses_to_rewrite_history(agents, sql):
    agents.register(QA, "aj", "new")
    if "REPLACE" in sql and isinstance(agents.store, PgStore):
        pytest.skip("SQLite's own statement")
    with pytest.raises(Exception, match="append-only"):
        agents.store._tx(lambda db: db.execute(sql))
    assert agents.standing(QA) is Standing.CURRENT


def test_a_row_that_was_tampered_with_is_not_believed(agents):
    agents.register(QA, "aj", "new")
    forged = replace(QA, version=2, owner="thief").canonical().decode()
    agents.store._tx(lambda db: db.execute(
        "INSERT INTO trust_agents(tenant,agent,version,digest,record,revoked,actor,reason,at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("own", "qa", 2, QA.digest, forged, 0, "aj", "x", NOW)))
    with pytest.raises(RecordError):
        agents.current("own", "qa")
