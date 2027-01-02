"""Tables whose rows are added and never changed, on the SQLite and the Postgres store
(``runtime/store.py``, ``runtime/elastic_db.py``). No database of their own."""
from __future__ import annotations

import re


def append_only(store, table: str, columns: str, key: tuple[str, ...]) -> None:
    """Create ``table`` if it is missing, and make the database itself refuse to change or
    remove a row, including by replacing it. Names come from the code, never from data."""
    if not all(re.fullmatch(r"[a-z_]+", name) for name in (table, *key)):
        raise ValueError("table and column names are small letters")
    create = f"CREATE TABLE IF NOT EXISTS {table} ({columns}, PRIMARY KEY ({', '.join(key)}))"
    if hasattr(store, "_pg"):
        def fn(db):
            db.execute(create)
            if db.execute("SELECT 1 FROM pg_trigger WHERE tgname = ? AND tgrelid = ?::regclass",
                          (f"{table}_kept", table)).fetchone() is None:
                db.execute(f"CREATE OR REPLACE FUNCTION {table}_keep() RETURNS trigger LANGUAGE plpgsql AS "
                           f"$$ BEGIN RAISE EXCEPTION '{table} is append-only'; END $$")
                db.execute(f"CREATE TRIGGER {table}_kept BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
                           f"FOR EACH STATEMENT EXECUTE FUNCTION {table}_keep()")
    else:
        same = " AND ".join(f"{k} = NEW.{k}" for k in key)
        stop = f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"

        def fn(db):
            db.execute(create)
            db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_u BEFORE UPDATE ON {table} {stop}")
            db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_d BEFORE DELETE ON {table} {stop}")
            # INSERT OR REPLACE would remove the old row without the DELETE trigger.
            db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_r BEFORE INSERT ON {table} "
                       f"WHEN EXISTS (SELECT 1 FROM {table} WHERE {same}) {stop}")
    store._tx(fn)
