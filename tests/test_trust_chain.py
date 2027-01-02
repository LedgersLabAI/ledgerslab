"""The record of decisions shows tampering offline (#302), on SQLite and Postgres."""
import base64
import json
import os
import pickle
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from runtime.elastic_db import PgStore
from runtime.store import Store
from runtime.trust import chain as chain_module
from runtime.trust.chain import Entry, TrustChain, read, start, verify
from runtime.trust.keys import SIGNING_KEY, KeyProblem, Signer, verified
from runtime.trust.records import Action, Agent, Decision, RecordError

ROOT = Path(__file__).resolve().parents[1]
PG_URL = os.environ.get("LEDGERSLAB_TEST_PG_URL")
NOW = 1_800_000_000
SECRET = base64.b64encode(bytes(range(32))).decode()
SIGNER = Signer.from_env({SIGNING_KEY: SECRET})
OTHER = Signer.from_env({SIGNING_KEY: base64.b64encode(b"x" * 32).decode()})
H = "a" * 64


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(
    not PG_URL, reason="set LEDGERSLAB_TEST_PG_URL to a throwaway Postgres database"))])
def opened(request, tmp_path):
    if request.param == "postgres":
        import psycopg
        with psycopg.connect(PG_URL, autocommit=True) as c:
            c.execute("DROP TABLE IF EXISTS trust_chain CASCADE")
        return lambda: PgStore(PG_URL, clock=lambda: NOW)
    return lambda: Store(str(tmp_path / "t.db"), clock=lambda: NOW)


def filled(chain, n=5, tenant="own"):
    for i in range(n):
        chain.decision(tenant, Decision(H, "A1", "allow", ("TR-WORK",), H, NOW + i))
    return chain.export(tenant)


@pytest.fixture
def made(tmp_path):
    chain = TrustChain(Store(str(tmp_path / "m.db"), clock=lambda: NOW))
    return filled(chain), chain.checkpoint("own", SIGNER)


def check(lines, *points, tenant="own", key=SIGNER.public):
    return verify(tenant, lines, points, key)


def test_a_whole_chain_checks_out(opened):
    chain = TrustChain(opened())
    agent = Agent("qa", 1, "aj", "own", "reviewer", NOW + 9)
    action = Action(agent.digest, "own", "org/repo", "issue-1", "file.write", "a customer's file name.txt", H)
    chain.about(agent), chain.about(action)
    filled(chain, 3)
    point = chain.checkpoint("own", SIGNER)
    chain.append("own", "pass", H)
    found = check(chain.export("own"), point)
    assert found == {"ok": True, "entries": 6, "proven": 5, "unproven": 1, "problems": []}
    assert "customer" not in "".join(chain.export("own"))


@pytest.mark.parametrize("harm, says", [
    (lambda x: [x[0], x[1].replace('"allow"', '"deny"'), *x[2:]], "entry 3: doesn't follow"),
    (lambda x: [x[0], *x[2:]], "numbered 3"),
    (lambda x: [x[0], x[2], x[1], *x[3:]], "numbered 3"),
    (lambda x: x[:-1], "its end was cut off"),
    (lambda x: [], "its end was cut off"),
    (lambda x: [*x[:-1], x[-1].replace('"allow"', '"deny"')], "isn't the one that was there"),
    (lambda x: [x[0], x[1].replace(",", ", ", 1), *x[2:]], "text was changed"),
    (lambda x: [x[0], x[1][:-1] + ',"note":"x"}', *x[2:]], "entry 2: not an entry"),
    (lambda x: [x[0], *x], "numbered 1"),
    (lambda x: [*x[:2], "{", *x[3:]], "entry 3"),
])
def test_tampering_is_found_offline(made, harm, says):
    lines, point = made
    assert check(lines, point)["ok"]
    found = check(harm(lines), point)
    assert not found["ok"] and any(says in p for p in found["problems"]), found


def test_a_chain_rebuilt_from_scratch_is_found(made, tmp_path):
    """Someone who owns the database can make a new, whole chain. They can't sign for it."""
    _, point = made
    chain = TrustChain(Store(str(tmp_path / "new.db"), clock=lambda: NOW + 1))
    for _ in range(5):
        chain.append("own", "pass", H)
    assert not check(chain.export("own"), point)["ok"]
    assert not check(chain.export("own"), chain.checkpoint("own", OTHER))["ok"]


@pytest.mark.parametrize("change", [{"seq": 4}, {"hash": H}, {"tenant": "x"}, {"at": 1}, {"signature": ""}, {"signature": None},
                                    {"more": 1}])
def test_a_changed_checkpoint_proves_nothing(made, change):
    lines, point = made
    assert not check(lines, {**point, **change})["ok"]
    assert not check(lines)["ok"] and not check(lines, None)["ok"] and not check(lines, point, key="")["ok"]


def test_each_tenant_has_its_own_chain(opened):
    chain = TrustChain(opened())
    filled(chain, 2), filled(chain, 3, "customer")
    ours, theirs = chain.export("own"), chain.export("customer")
    assert (len(ours), len(theirs), start("own") == start("customer")) == (2, 3, False)
    assert check(ours, chain.checkpoint("own", SIGNER))["ok"]
    assert not check(theirs, chain.checkpoint("customer", SIGNER))["ok"]           # read as ours
    assert not check(ours, chain.checkpoint("customer", SIGNER))["ok"]


def test_writers_at_the_same_time_cannot_fork_the_chain(opened):
    chains, start_, failed = [TrustChain(opened()) for _ in range(4)], threading.Barrier(4), []

    def write(chain):
        start_.wait()
        try:
            filled(chain, 10)
        except Exception as exc:  # noqa: BLE001
            failed.append(exc)
    threads = [threading.Thread(target=write, args=(c,)) for c in chains]
    [t.start() for t in threads], [t.join() for t in threads]
    found = check(chains[0].export("own"), chains[0].checkpoint("own", SIGNER))
    assert not failed and found["ok"] and found["entries"] == 40


@pytest.mark.parametrize("sql", ["UPDATE trust_chain SET entry = 'x'", "DELETE FROM trust_chain"])
def test_the_database_refuses_to_rewrite_it(opened, sql):
    chain = TrustChain(opened())
    filled(chain, 1)
    with pytest.raises(Exception, match="append-only"):
        chain.store._tx(lambda db: db.execute(sql))


@pytest.mark.parametrize("more", [{"kind": "note"}, {"subject": "sk-live-key"}, {"related": ("a customer's words",)},
                                  {"rules": ("because I said so",)}, {"rules": ("A-" + "B" * 80,)}, {"outcome": "maybe"}])
def test_there_is_no_room_for_words(more):
    good = dict(tenant="own", seq=1, prev=H, kind="decision", subject=H, related=(), at=NOW)
    assert read(Entry(**good).canonical())
    with pytest.raises(RecordError):
        Entry(**{**good, **more})


def test_the_signing_key_is_never_shown():
    for text in (repr(SIGNER), str(SIGNER), str(vars(SIGNER).get("public"))):
        assert SECRET not in text
    with pytest.raises(TypeError):
        pickle.dumps(SIGNER)
    for bad in ("", "x", SECRET[:-4], SECRET + "AAAA"):
        with pytest.raises(KeyProblem) as error:
            Signer.from_env({SIGNING_KEY: bad})
        assert not bad or bad not in str(error.value) or bad == "x"
    signed = SIGNER.sign("one purpose", {"a": 1})
    assert verified(SIGNER.public, "one purpose", {"a": 1}, signed)
    assert not verified(SIGNER.public, "another", {"a": 1}, signed) and not verified(OTHER.public, "one purpose", {"a": 1}, signed)


def test_the_command_needs_only_the_files_and_the_public_key(made, tmp_path):
    lines, point = made
    (tmp_path / "p").write_text(json.dumps(point))

    def run(text):
        (tmp_path / "c").write_text(text)
        done = subprocess.run([sys.executable, "-m", "runtime.trust.verify", "--tenant", "own", "--chain", tmp_path / "c",
                               "--checkpoints", tmp_path / "p", "--public-key", SIGNER.public],
                              cwd=ROOT, env={"PATH": os.environ["PATH"]}, capture_output=True, text=True)
        return done.returncode, json.loads(done.stdout)["ok"]
    assert run("\n".join(lines)) == (0, True)
    assert run("\n".join(lines[:-1])) == (1, False)
    assert chain_module.CHECKPOINT not in lines[0]
