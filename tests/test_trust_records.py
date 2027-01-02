"""Typed trust records (#298): strict, one hash for the same facts, and no way to pay."""
import dataclasses
import json

import pytest

from runtime.trust.records import (Action, ActionClass, Agent, Decision, Outcome, RecordError, classify, is_payment,
                                   parse)
from runtime.workspace import in_protected_zone, is_safeguard

H = "a" * 64
AGENT = {"record": "agent/v1", "id": "qa", "version": 1, "owner": "aj", "tenant": "own", "role": "reviewer",
         "expires_at": 1_900_000_000}
ACTION = {"record": "action/v1", "agent": H, "tenant": "own", "project": "org/repo", "task": "issue-12",
          "name": "pull_request.comment", "target": "org/repo#12", "inputs": "b" * 64, "action_class": "A1"}
DECISION = {"record": "decision/v1", "action": H, "action_class": "A1", "outcome": "allow", "rules": ["TR-1"],
            "policy": "c" * 64, "at": 1_800_000_000}
ALL = (AGENT, ACTION, DECISION)
PINNED = ["095e90c918265997edb597b632f64292f9cf273563506677a1f2ffeb8dfc8615",
          "ec44ba989fc45cc8ffad7878b3580d3ec68a0ffc5dd801279fad343349b12732",
          "6a1c3ba27dea595f24691c65724c7e9fd0d817e58f3ab507835924029d937c30"]


@pytest.mark.parametrize("data", ALL, ids=lambda d: d["record"])
def test_a_record_survives_a_round_trip_with_one_hash(data):
    record = parse(data)
    shuffled = dict(reversed(list(data.items())))
    assert parse(json.dumps(shuffled, indent=3)) == record == parse(record.canonical())
    assert parse(shuffled).digest == record.digest == parse(record.as_dict()).digest
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.tenant = "other"


def test_the_hashes_stay_what_they_are():
    """A stored hash must still match after any later change to this code."""
    assert [parse(d).digest for d in ALL] == PINNED


@pytest.mark.parametrize("data", ALL, ids=lambda d: d["record"])
def test_every_field_counts_and_none_can_be_added_or_left_out(data):
    record = parse(data)
    other = {"version": 2, "expires_at": 1_900_000_001, "at": 1_800_000_001, "agent": "d" * 64, "inputs": "d" * 64,
             "action": "d" * 64, "policy": "d" * 64, "name": "pull_request.label", "action_class": "A2",
             "outcome": "deny", "rules": ["TR-2"]}
    for field in set(data) - {"record"}:
        assert parse({**data, field: other.get(field, "other")}).digest != record.digest, field
        rest = {k: v for k, v in data.items() if k != field}
        if field != "action_class" or data is not ACTION:
            with pytest.raises(RecordError):
                parse(rest)
        for bad in (None, True, 1.5, "", [], {}, "x\n", -1, float("nan")):
            if not (bad is None and field == "action_class" and data is ACTION):
                with pytest.raises(RecordError):
                    parse({**data, field: bad})
    with pytest.raises(RecordError):
        parse({**data, "note": "trust me"})


@pytest.mark.parametrize("text", ["", "[]", "null", "{", '{"record":"agent/v2"}', '{"record":["agent/v1"]}', "[" * 100_000,
                                  json.dumps(AGENT)[:-1] + ',"owner":"someone"}', b"\xff"])
def test_what_is_not_a_record_is_refused(text):
    with pytest.raises(RecordError):
        parse(text)


def test_an_action_without_a_class_is_for_a_person():
    without = {k: v for k, v in ACTION.items() if k != "action_class"}
    assert parse(without).action_class is ActionClass.HUMAN_ONLY
    assert parse(without).digest == parse({**ACTION, "action_class": "A3"}).digest


PAYMENTS = ["payment.approve", "payment.release", "payment.send", "payments.release", "payment_run.approve", "bank.payment.send",
            "invoice.pay", "supplier_payment.submit", "payout.create", "bank_transfer.send", "wallet.withdraw", "customer.refund",
            "payment.anything_new", "funds.move", "bank.wire", "bank.send_payment", "invoice.pay_now", "payment.read_and_send"]


@pytest.mark.parametrize("name", PAYMENTS)
def test_paying_is_prohibited_and_cannot_be_reclassified(name):
    assert classify(name) is ActionClass.PROHIBITED
    for given in ("A0", "A1", "A2", "A3"):
        with pytest.raises(RecordError):
            parse({**ACTION, "name": name, "action_class": given})
    action = parse({k: v for k, v in {**ACTION, "name": name}.items() if k != "action_class"})
    assert action.action_class is ActionClass.PROHIBITED
    with pytest.raises(RecordError):
        dataclasses.replace(action, action_class=ActionClass.READ)
    for outcome in ("allow", "needs_approval"):
        with pytest.raises(RecordError):
            parse({**DECISION, "action_class": "A4", "outcome": outcome})


@pytest.mark.parametrize("name", ["payment.read", "payment_run.list", "payment.prepare", "pull_request.merge", "file.write"])
def test_looking_at_payments_and_other_work_keeps_the_class_it_was_given(name):
    assert not is_payment(name)
    assert classify(name, ActionClass.READ) is ActionClass.READ


def test_only_a_person_allows_an_a3_action():
    with pytest.raises(RecordError):
        Decision(H, ActionClass.HUMAN_ONLY, Outcome.ALLOW, ("TR-1",), H, 1)
    assert Decision(H, "A3", "needs_approval", ["TR-2", "TR-1", "TR-2"], H, 1).rules == ("TR-1", "TR-2")


def test_records_made_directly_are_checked_too():
    with pytest.raises(RecordError):
        Agent("qa", 0, "aj", "own", "reviewer", 1)
    with pytest.raises(RecordError):
        Action(H, "own", "p", "t", "File.Write", "x", H)
    with pytest.raises(RecordError):
        Action(H, "own", "p", "t", "file.write", "cafe\u0301", H)       # one name, two spellings


def test_agents_cannot_change_the_trust_code():
    for path in ("runtime/trust/records.py", "runtime/trust/anything_new.py", "tests/test_trust_records.py"):
        assert in_protected_zone(path) and is_safeguard(path)
