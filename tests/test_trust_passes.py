"""Short-lived signed passes for a run (#300)."""
import base64
import json
import logging
import os

import pytest

from runtime.elastic_db import PgStore
from runtime.store import Store
from runtime.trust import passes
from runtime.trust.keys import SIGNING_KEY, Signer
from runtime.trust.passes import MAX_LIFE_S, PassRefused, Revoked, check, issue
from runtime.trust.records import ActionClass, Agent, RecordError
from runtime.trust.registry import Standing
from runtime.workspace import Workspace

PG_URL = os.environ.get("LEDGERSLAB_TEST_PG_URL")
NOW = 1_800_000_000
AGENT = Agent("qa", 1, "aj", "own", "reviewer", NOW + 90_000)
SECRET = base64.b64encode(bytes(range(32))).decode()
SIGNER = Signer.from_env({SIGNING_KEY: SECRET})
OTHER = Signer.from_env({SIGNING_KEY: base64.b64encode(b"x" * 32).decode()})
POLICY = "c" * 64
RUN = dict(project="org/repo", task="issue-1", classes=("A1", "A0"), policy=POLICY)


def give(signer=SIGNER, agent=AGENT, standing=Standing.CURRENT, now=NOW, **more):
    return issue(signer, agent, standing, now=now, **{**RUN, **more})


def use(token, **more):
    return check(token, **{**dict(public_keys=[SIGNER.public], revoked=(), now=NOW + 5, tenant="own", project="org/repo",
                                  task="issue-1", action_class=ActionClass.REVERSIBLE, policy=POLICY), **more})


def refused(token, **more):
    with pytest.raises(PassRefused) as error:
        use(token, **more)
    return error.value.code


def signed(signer=SIGNER, **change):
    """A pass whose contents were changed and then signed again."""
    data = {**json.loads(base64.urlsafe_b64decode(give().split(".")[0])), **change}
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return f"{base64.urlsafe_b64encode(raw).decode()}.{signer.sign(passes.PURPOSE, data)}"


def test_a_pass_names_its_agent_task_project_classes_and_policy():
    run = use(give(), agent=AGENT.digest)
    assert (run.agent, run.tenant, run.project, run.task, run.classes, run.policy, run.expires_at) == (
        AGENT.digest, "own", "org/repo", "issue-1", ("A0", "A1"), POLICY, NOW + MAX_LIFE_S)
    assert use(give()).id != run.id


def test_a_forged_pass_is_refused():
    body, signature = give().split(".")
    other_body = give(task="issue-2").split(".")[0]
    for token in (give(OTHER), signed(OTHER), f"{other_body}.{signature}", f"{body}.", body, f"{body}.{signature}.x", "", None,
                  f"{body}.{SIGNER.sign('trust checkpoint v1', {})}", "x" * 5000, f"{body[:-4]}.{signature}", f"!{body}.{signature}"):
        assert refused(token) == "forged"
    assert refused(give(), public_keys=[]) == refused(give(), public_keys=[OTHER.public]) == "forged"
    assert use(give(), public_keys=[OTHER.public, SIGNER.public])             # while keys are being changed


def test_an_expired_pass_is_refused():
    assert use(give(), now=NOW + MAX_LIFE_S - 1)
    assert refused(give(), now=NOW + MAX_LIFE_S) == "expired"
    assert refused(give(), now=NOW - 61) == "not yet valid"
    ending = Agent("qa", 1, "aj", "own", "reviewer", NOW + 30)
    assert refused(give(agent=ending), now=NOW + 30) == "expired"                # never outlives the agent


@pytest.mark.parametrize("more, code", [
    ({"task": "issue-2"}, "wrong task"), ({"project": "org/other"}, "wrong project"), ({"tenant": "customer"}, "wrong tenant"),
    ({"agent": "d" * 64}, "wrong agent"), ({"policy": "d" * 64}, "old policy"),
    *(({"action_class": c}, "class not covered") for c in ("A2", "A3", "A4", None, ""))])
def test_a_pass_for_something_else_is_refused(more, code):
    assert refused(give(), **more) == code


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(
    not PG_URL, reason="set LEDGERSLAB_TEST_PG_URL to a throwaway Postgres database"))])
def store(request, tmp_path):
    if request.param == "postgres":
        import psycopg
        with psycopg.connect(PG_URL, autocommit=True) as c:
            c.execute("DROP TABLE IF EXISTS trust_revoked_passes CASCADE")
        return PgStore(PG_URL)
    return Store(str(tmp_path / "p.db"))


def test_a_revoked_pass_is_refused_for_good(store):
    revoked, token = Revoked(store), give()
    run = use(token, revoked=revoked)
    revoked.add(run.id, "aj"), revoked.add(run.id, "aj")
    assert refused(token, revoked=revoked) == refused(token, revoked=Revoked(store)) == "revoked"
    assert use(give(), revoked=revoked)
    with pytest.raises(Exception, match="append-only"):
        store._tx(lambda db: db.execute("DELETE FROM trust_revoked_passes"))


def test_a_check_cannot_forget_to_ask_about_revoked_passes():
    with pytest.raises(TypeError):
        check(give(), public_keys=[SIGNER.public], now=NOW, tenant="own", project="org/repo", task="issue-1",
              action_class="A1", policy=POLICY)


@pytest.mark.parametrize("standing", [s for s in Standing if s is not Standing.CURRENT])
def test_only_a_current_agent_gets_a_pass(standing):
    with pytest.raises(PassRefused):
        give(standing=standing)
    with pytest.raises(PassRefused):
        give(now=AGENT.expires_at)


@pytest.mark.parametrize("more", [{"classes": ()}, {"classes": ("A3",)}, {"classes": ("A1", "A4")}, {"classes": ("all",)},
                                  {"life_s": MAX_LIFE_S + 1}, {"life_s": 0}, {"task": ""}, {"policy": "x"}])
def test_no_pass_is_given_for_too_much_or_too_long(more):
    with pytest.raises(RecordError):
        give(**more)


@pytest.mark.parametrize("change", [{"classes": ["A0", "A1", "A4"]}, {"classes": ["A3"]}, {"expires_at": NOW + 10 * MAX_LIFE_S},
                                    {"more": 1}, {"record": "pass/v2"}, {"classes": ["A1", "A0"]}, {"issued_at": True}])
def test_even_our_own_signature_does_not_stretch_a_pass(change):
    assert refused(signed(**change)) == "malformed"


def test_the_signing_key_reaches_no_log_no_error_and_no_agent(caplog, tmp_path, monkeypatch):
    caplog.set_level(logging.DEBUG)
    shown = [give(), repr(SIGNER), str(use(give()))]
    try:
        use("x")
    except PassRefused as exc:
        shown.append(repr(exc))
    assert SECRET not in "".join(shown) + caplog.text
    monkeypatch.setenv(SIGNING_KEY, SECRET)                     # what an agent runs never gets it
    done = Workspace(tmp_path).run("env")
    assert done[0] == 0 and SECRET not in done[1] and SIGNING_KEY not in done[1]
