"""The runtime's audit table refuses changes to what was recorded (#294).

The Postgres half runs when LEDGERSLAB_TEST_PG_URL names a throwaway database.
"""
import os
import sqlite3

import pytest

from runtime.elastic_db import PG_BASE_SCHEMA, PgStore
from runtime.store import Store

PG_URL = os.environ.get("LEDGERSLAB_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="set LEDGERSLAB_TEST_PG_URL to a throwaway Postgres database")
CHANGES = ["UPDATE audit SET actor='someone else'", "DELETE FROM audit"]


def actions(db):
    return [r["action"] for r in db.execute("SELECT action FROM audit ORDER BY seq").fetchall()]


@pytest.mark.parametrize("change", [
    *CHANGES,
    "INSERT OR REPLACE INTO audit(seq,ts,actor,action,detail) VALUES (1,0,'x','forged','{}')"])
def test_sqlite_refuses_to_change_a_recorded_row(change):
    store = Store()
    store.stop(reason="drill")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.db.execute(change)
    store.resume()
    assert actions(store.db) == ["stop", "resume"]


def test_an_existing_sqlite_ledger_gains_the_guard_and_keeps_its_rows(tmp_path):
    path = str(tmp_path / "ledger.db")
    old = Store(path)
    for name in ("audit_no_u", "audit_no_d", "audit_no_r", "audit_no_n"):
        old.db.execute(f"DROP TRIGGER {name}")
    old.stop(reason="before the guard")
    old.db.close()
    store = Store(path)
    for change in CHANGES:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            store.db.execute(change)
    assert actions(store.db) == ["stop"]


def test_an_old_row_numbered_minus_one_never_blocks_the_audit_and_cannot_be_replaced(tmp_path):
    path = str(tmp_path / "ledger.db")
    old = Store(path)
    for name in ("audit_no_u", "audit_no_d", "audit_no_r", "audit_no_n"):
        old.db.execute(f"DROP TRIGGER {name}")
    old.db.execute("INSERT INTO audit(seq,ts,actor,action,detail) VALUES (-1,0,'x','legacy','{}')")
    old.db.commit()
    old.db.close()
    store = Store(path)
    store.stop(reason="drill")
    store.resume()
    for seq in (-1, 1):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            store.db.execute("INSERT OR REPLACE INTO audit(seq,ts,actor,action,detail) "
                             f"VALUES ({seq},0,'x','forged','{{}}')")
    assert actions(store.db) == ["legacy", "stop", "resume"]


@pytest.fixture
def pg():
    import psycopg
    with psycopg.connect(PG_URL, autocommit=True) as c:
        c.execute("DROP TABLE IF EXISTS audit, stops, worker_runs CASCADE")
        yield c


@needs_pg
def test_postgres_refuses_to_change_a_recorded_row(pg):
    import psycopg
    store = PgStore(PG_URL)
    store.stop(reason="drill")
    for change in [*CHANGES, "TRUNCATE audit"]:
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            store.db.execute(change)
    store.resume()
    assert actions(store.db) == ["stop", "resume"]


@needs_pg
def test_an_existing_postgres_ledger_gains_the_guard_once(pg):
    import psycopg
    for statement in PG_BASE_SCHEMA.split(";"):
        if statement.strip():
            pg.execute(statement)
    pg.execute("INSERT INTO audit(ts,actor,action,detail) VALUES (0,'a','old','{}')")
    PgStore(PG_URL)
    store = PgStore(PG_URL)  # a second worker connects: nothing is added twice
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        store.db.execute("DELETE FROM audit")
    assert actions(store.db) == ["old"]
    assert pg.execute("SELECT count(*) FROM pg_trigger WHERE tgname='audit_append_only'").fetchone()[0] == 1
