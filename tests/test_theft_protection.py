"""Crypto theft protection. Every wallet, payment and person here is made up."""
import json
import re
from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction
from pathlib import Path

import pytest

from specialists.core.cases import FileMark, NotAllowed
from specialists.core.exam import sit
from specialists.theft_protection import trace as tracing
from specialists.theft_protection.advice import QUESTIONS, HotWallet, advise
from specialists.theft_protection.chaindata import APPROVAL, EVENTS, Etherscan, calls, from_logs, live_source, moves
from specialists.theft_protection.demo import (ASSETS, DAI, NOW, USDT, Casino, address, exam_questions, main, pay,
                                               spoke, theft, tx)
from specialists.theft_protection.evidence import Event, ask_to_send, build, draft, internal_notes, theft_wallets, unchanged
from specialists.theft_protection.guard import HOLD_TEXT
from specialists.theft_protection.records import APPROVED, NATIVE, PAID, Change, Limits, Move
from specialists.theft_protection.trace import Owner, trace
from specialists.wallet_screening.providers import Unavailable

HOT, THIEF = address("hot"), address("thief")


def rules(result):
    return {r["rule"] for r in result["reasons"]}


def forged(casino, label="forged", amount=900):
    casino.guard.move(pay(label, HOT, THIEF, amount, at=casino.now))


# The exam

def test_the_exam_is_passed_with_nothing_missed_and_no_false_alarm():
    questions = exam_questions()
    score = sit(spoke, questions)
    assert (score.missed, score.false_alarms) == ((), ()) and score.passed()
    assert sum(q.critical for q in questions) >= 10


# Payments out of the wallets

def test_one_approved_withdrawal_covers_one_payment():
    c = Casino()
    c.pay_out("w1", "c1", 500)
    assert not c.alerts
    c.guard.move(pay("again", HOT, address("home of c1"), 500))
    assert c.rules() == {"TP-1"}


def test_the_same_payment_seen_twice_counts_once():
    c = Casino()
    c.pay_out()
    c.guard.move(pay("w1", HOT, address("home of c1"), 500))
    assert not c.alerts


@pytest.mark.parametrize("changes", [
    {"status": "waiting"}, {"status": "refused"}, {"status": PAID}, {"amount": D(499)}, {"asset": DAI}, {"tx": "0xother"},
    {"address": address("elsewhere")}, {"chain": "bsc"}])
def test_a_withdrawal_that_does_not_fit_the_payment_does_not_cover_it(changes):
    c = Casino()
    c.book.all.append(c.request(**{"status": APPROVED, **changes}))
    c.guard.move(pay("p", HOT, address("home of c1"), 500))
    assert c.rules() == {"TP-1"}


def test_a_network_fee_taken_off_the_payment_is_not_a_theft():
    c = Casino()
    c.book.all.append(c.request(status=PAID, tx=tx("p")))
    c.guard.move(pay("p", HOT, address("home of c1"), "499.2"))
    assert not c.alerts


def test_records_that_cannot_be_read_never_cover_a_payment():
    c = Casino()
    c.book.to_address = lambda *a: 1 / 0
    forged(c)
    assert c.rules() == {"TP-1"}


def test_a_drain_is_measured_against_the_balance_and_a_missing_price_is_reported():
    c = Casino()
    c.guard.balance("ethereum", HOT, D(2_000), NOW + 3601)
    c.now = NOW + 7300
    c.pay_out(amount=700)
    assert c.rules() == {"TP-2"}  # 35% of what is left, though far below the hourly limit
    c = Casino()
    c.book.all.append(c.request(status=APPROVED))
    c.guard.move(pay("p", HOT, address("home of c1"), 500, usd=False))
    assert c.rules() == {"TP-12"}


def test_a_fake_token_cannot_open_an_incident():
    c = Casino()
    c.guard.move(Move(tx("fake"), "ethereum", address("fake USDT"), HOT, THIEF, D(10**9), NOW))
    assert c.rules() == {"TP-9"} and not c.guard.desk.open


def test_an_operators_wallet_that_is_a_contract_is_watched_for_changes():
    c = Casino()
    c.guard.change(Change(tx("s"), "ethereum", address("cold"), "signer_added", THIEF, NOW))
    assert c.rules() == {"TP-6"}


# Alerts, holds and incidents

def test_an_alert_that_is_not_accepted_is_kept_and_offered_again():
    c = Casino()
    c.accept = False
    forged(c)
    assert c.guard.desk.unsent
    c.accept = True
    c.guard.tick()
    assert not c.guard.desk.unsent and c.alerts[0].id == c.alerts[-1].id


def test_repeats_are_counted_instead_of_flooding_the_alarms():
    c = Casino()
    for i in range(30):
        forged(c, f"f{i}", 10)
    assert sum(a.rule == "TP-1" for a in c.alerts) == 1
    c.now += 601
    c.beat()
    c.guard.tick()
    assert any(a.rule == "TP-1" and a.text.startswith("29 more") for a in c.alerts)


def test_an_incident_asks_to_hold_everything_waiting_with_a_neutral_reason():
    c = Casino()
    c.book.all += [c.request("w1"), c.request("w2", chain="bsc", status=APPROVED), c.request("w3", status=PAID)]
    forged(c)
    assert c.holds == [("w1", HOLD_TEXT), ("w2", HOLD_TEXT)]
    assert not re.search("theft|stolen|fraud|launder|suspic", HOLD_TEXT, re.I)


def test_an_alert_still_goes_out_when_the_case_file_is_broken():
    c = Casino()
    c.cases.note = lambda *a: 1 / 0
    with pytest.raises(ZeroDivisionError):
        forged(c)
    assert c.rules() == {"TP-1"} and c.guard.desk.open


def test_text_from_a_contract_cannot_add_markup_to_an_alert():
    c = Casino()
    c.guard.change(Change("0xab\n<b>", "ethereum", address("vault"), "upgraded", "x\n# [pay](http://evil)", NOW))
    assert not re.search(r"[\n#<\[]", c.alerts[0].text + "".join(c.alerts[0].evidence))


def test_an_unconfirmed_hold_is_an_alert():
    for answer in (False, None, "yes"):
        c = Casino()
        c.confirm = answer
        assert c.guard.check(c.request(supported_usd=None))["hold_confirmed"] is False
        assert c.rules() == {"TP-13"}


def test_an_incident_outlives_a_restart(tmp_path):
    path, mark = str(tmp_path / "cases.db"), FileMark(str(tmp_path / "mark"))
    forged(Casino(path, mark))
    again = Casino(path, mark)
    assert again.guard.desk.open and "TW-1" in rules(again.guard.check(again.request()))


def test_only_the_right_person_closes_an_incident_and_not_after_a_new_alert():
    c = Casino()
    forged(c)
    desk = c.guard.desk
    first = desk.ask_to_close("incident_lead", "Keys replaced")
    for proof in ("other", "nobody", None):
        with pytest.raises(NotAllowed):
            desk.close(first, proof, "approve", "fine")
    c.guard.change(Change(tx("up"), "ethereum", address("vault"), "upgraded", "x", NOW))
    with pytest.raises(NotAllowed, match="critical alert since"):
        desk.close(first, "badge", "approve", "fine")
    second = desk.ask_to_close("incident_lead", "Contract restored")
    with pytest.raises(NotAllowed, match="newest"):
        desk.close(first, "badge", "approve", "fine")
    desk.close(second, "badge", "refuse", "not yet")
    assert desk.open
    third = desk.ask_to_close("incident_lead", "Contract restored")
    desk.close(third, "badge", "approve", "checked")
    assert not desk.open and c.guard.check(c.request())["outcome"] == "clear"
    forged(c, "second theft")  # within ten minutes of the first, and still told at once
    assert desk.open and c.alerts[-1].rule == "TP-1"


# Withdrawals

@pytest.mark.parametrize("changes, rule", [
    ({"supported_usd": None}, "TW-6"), ({"security_changed_at": None}, "TW-7"),
    ({"asset": address("odd")}, "TW-4"), ({"amount": 2_000}, "TW-11"), ({"amount": 20_001}, "TW-9"),
    ({"amount": 50_001}, "TW-13")])
def test_a_withdrawal_is_held(changes, rule):
    c = Casino()
    result = c.guard.check(c.request(**changes))
    assert result["outcome"] == "hold" and rule in rules(result) and c.holds


@pytest.mark.parametrize("answer, outcome", [("hold", "hold"), ("escalate", "escalate"), (None, "hold"), ("ok", "hold")])
def test_the_wallet_screener_must_say_clear(answer, outcome):
    c = Casino()
    c.answer = answer
    assert c.guard.check(c.request())["outcome"] == outcome


def test_unreadable_records_a_shared_address_and_a_silent_chain_hold():
    c = Casino()
    c.book.all.append(c.request("w9", "c2", status=PAID, address=address("home of c1")))
    assert rules(c.guard.check(c.request())) == {"TW-10"}
    c.book.by_customer = lambda *a: 1 / 0
    assert "TW-8" in rules(c.guard.check(c.request()))
    assert "TW-2" in rules(c.guard.check(c.request(chain="polygon")))


def test_an_address_that_received_stolen_money_is_escalated():
    c = Casino()
    stolen, *source = theft()
    c.guard.known_theft |= theft_wallets(trace(stolen, *source))
    result = c.guard.check(c.request(address=THIEF.upper().replace("0X", "0x")))
    assert result["outcome"] == "escalate" and "TW-3" in rules(result)


def test_limits_refuse_nonsense():
    good = dict(hour_usd=D(1), large_usd=D(1), customer_day_usd=D(1), new_address_usd=D(1))
    for bad in ({"hour_usd": D(0)}, {"large_usd": D("NaN")}, {"approvers": 1}, {"drain_pct": 101}, {"quiet_minutes": 0}):
        with pytest.raises(ValueError):
            Limits(**{**good, **bad})


def test_it_fits_the_real_wallet_screener():
    from specialists.wallet_screening.cases import Cases as ScreeningCases
    from specialists.wallet_screening.engine import Screener
    c = Casino()
    c.guard._screen = Screener([], ScreeningCases()).screen  # no provider answers, so it holds
    result = c.guard.check(c.request())
    assert [r["text"] for r in result["reasons"]] == ["the wallet screener holds it"]


# Tracing

def ends(trail):
    return {(e.reason, e.address, e.asset): e.stolen for e in trail.endings}


def world(*every):
    return lambda c, a: ([m for m in every if m.chain == c and a in (m.sender, m.receiver)], True)


A, B, C = address("a"), address("b"), address("c")


def test_everything_stolen_is_accounted_for_through_a_split_a_swap_a_bridge_and_a_mixer():
    stolen, *source = theft()
    trail = trace(stolen, *source)
    assert trail.stolen == 85_000 == sum(e.stolen for e in trail.endings)
    found = ends(trail)
    assert found[tracing.SERVICE, address("exchange"), USDT] == 20_000
    assert found[tracing.MIXER, address("mixer"), DAI] == Fraction(40_000 * 3_000, 39_900)
    far = next(e for e in trail.endings if e.address == address("far side"))
    assert far.chain == "bsc" and {tracing.SWAP, tracing.BRIDGE} <= far.basis


def test_first_in_is_first_out_and_says_so():
    stolen = pay("t", HOT, A, 100)
    history = world(pay("own", C, A, 60, at=NOW - 5), stolen, pay("out", A, B, 100, at=NOW + 5))
    trail = trace([stolen], history, min_usd=D(1))
    assert ends(trail) == {(tracing.STILL, A, USDT): 60, (tracing.STILL, B, USDT): 40}
    assert ("ethereum", B) not in trail.certain and ("ethereum", A) in trail.certain
    assert next(s for s in trail.steps if s.move.receiver == B).basis == {tracing.MIXED}


def test_money_spent_before_the_theft_is_not_part_of_the_trail():
    stolen = pay("t", HOT, A, 500)
    trail = trace([stolen], world(pay("i", C, A, 60, at=NOW - 9), pay("o", A, B, 60, at=NOW - 5), stolen))
    assert ends(trail) == {(tracing.STILL, A, USDT): 500} and len(trail.steps) == 1


def test_payments_inside_one_block_are_settled_in_the_right_order():
    stolen, through, on = pay("one", HOT, A, 500), pay("two", A, B, 500), pay("one", B, C, 500)
    trail = trace([stolen], world(on, through, stolen))
    assert ends(trail) == {(tracing.STILL, C, USDT): 500}


def test_a_circle_ends():
    stolen = pay("t", HOT, A, 500)
    trail = trace([stolen], world(stolen, pay("x", A, B, 500, at=NOW + 1), pay("y", B, A, 500, at=NOW + 2)))
    assert ends(trail) == {(tracing.STILL, A, USDT): 500}
    same = trace([pay("t", HOT, A, 500)], world(stolen, pay("x", A, B, 500), pay("y", B, A, 500)))
    assert same.stolen == sum(e.stolen for e in same.endings)


@pytest.mark.parametrize("history, options, reason", [
    (lambda c, a: ([], False), {}, tracing.TOO_MANY), (lambda c, a: 1 / 0, {}, tracing.NO_ANSWER),
    (lambda c, a: ([], True), {}, tracing.NOT_SEEN), (world(), {"min_usd": D(10**6)}, tracing.TOO_SMALL),
    (world(), {"max_hops": 0}, tracing.TOO_FAR), (world(), {"max_wallets": 0}, tracing.TOO_WIDE)])
def test_what_cannot_be_followed_is_reported_with_the_reason(history, options, reason):
    trail = trace([pay("t", HOT, A, 500)], history, **options)
    assert [(e.reason, e.stolen) for e in trail.endings] == [(reason, 500)]


def test_a_swap_into_several_things_is_not_guessed_at():
    stolen = pay("t", HOT, A, 500)
    swap = [Move(tx("s"), "ethereum", a, x, y, D(n), NOW + 5) for a, x, y, n in
            ((USDT, A, B, 500), (DAI, B, A, 300), (NATIVE, B, A, 1))]
    trail = trace([stolen], world(stolen, *swap))
    assert [(e.reason, e.stolen) for e in trail.endings] == [(tracing.UNCLEAR, 500)]


def test_a_coin_destroyed_to_cross_a_bridge_is_reported_and_its_record_is_followed():
    burn, far = pay("t", HOT, "0x" + "0" * 40, 500), pay("m", address("mint"), A, 500, chain="bsc")
    assert [e.reason for e in trace([burn], world(burn)).endings] == [tracing.BURNED]
    assert ends(trace([burn], world(burn, far), bridge=lambda m: far if m == burn else None)) == {
        (tracing.STILL, A, USDT): 500}


def test_a_bridge_that_points_at_itself_stops():
    trail = trace([pay("t", HOT, A, 500)], world(), bridge=lambda m: m)
    assert sum(e.stolen for e in trail.endings) == 500


def test_a_trace_needs_valued_payments_each_once():
    m = pay("t", HOT, A, 500)
    for bad in ([], [m, m], [replace(m, usd=None)]):
        with pytest.raises(ValueError):
            trace(bad, world(m))


# The evidence pack

def pack(label=None):
    stolen, history, known, bridge = theft()
    trail = trace(stolen, history, label or known, bridge)
    return build("i-1", stolen, trail, ASSETS, [Event(NOW - 60, "Odd sign-in\n# Fake heading", "server log")],
                 NOW), internal_notes(trail)


def test_a_private_person_is_never_named():
    everyone = frozenset({"police"})
    p, notes = pack(lambda c, a: Owner("Jo Example", "individual", "T", everyone) if a == THIEF else None)
    assert notes and "Jo Example" not in json.dumps([p, notes]) + draft(p, "police", notes=notes)


def test_what_a_provider_said_stays_out_of_the_pack_and_reaches_only_those_its_terms_allow():
    p, notes = pack()
    whole = json.dumps(p)
    for word in ("Example Exchange", "Example Mixer", "Example Tracing", "mixing", "reached a service"):
        assert word not in whole and word not in draft(p, "insurer", notes=notes)
    police = draft(p, "police", notes=notes)
    assert "Example Mixer (mixer), according to Example Tracing" in police and "Example Exchange" not in police
    assert Owner("X", "exchange", "T").share == frozenset()


def test_each_recipient_sees_only_its_part():
    p, notes = pack()
    assert {n["contact"] for n in notes} == {"Example Exchange", None}
    said = draft(p, "exchange", "Example Exchange", notes)
    assert address("exchange") in said and address("mixer") not in said and "Odd sign-in" not in said
    for audience, to in (("exchange", "Other"), ("exchange", ""), ("issuer", "Tether"), ("press", "")):
        with pytest.raises(ValueError):
            draft(p, audience, to, notes)


def test_outside_text_cannot_add_a_heading_and_assumptions_are_marked():
    said = draft(pack()[0], "police")
    assert "\n# Fake" not in said and "Inference: " in said and "A wallet is not a person" in said


def test_a_stablecoin_issuer_is_named_only_for_the_operators_real_token():
    m = pay("t", HOT, A, 500)
    real = build("i", [m], trace([m], world(m)), ASSETS)
    assert real["issuers"] == ["Tether"] and "freezing" in draft(real, "issuer", "Tether")
    assert build("i", [m], trace([m], world(m)), {})["issuers"] == []


def test_a_person_approves_exactly_the_draft_they_were_shown():
    c, (p, notes) = Casino(), pack()
    asked = ask_to_send(c.cases, p, "police", "", "incident_lead", notes)
    with pytest.raises(NotAllowed, match="changed"):
        c.cases.decide(asked, "badge", "approve", "ok", unchanged(p))  # the provider notes are missing
    changed = {**p, "stolen_usd": "1.00"}
    with pytest.raises(NotAllowed, match="changed"):
        c.cases.decide(asked, "badge", "approve", "ok", unchanged(changed, notes))
    c.cases.decide(asked, "badge", "approve", "ok", unchanged(p, notes))
    assert "Example Tracing" not in json.dumps([c.cases.history(s) for s in c.cases.subjects()])
    assert c.cases.intact()


# Chain data

def row(label, sender, receiver, value, **more):
    return {"hash": tx(label), "from": sender, "to": receiver, "value": str(value), "blockNumber": "7",
            "timeStamp": "1790000000", "isError": "0", "gasUsed": "21000", "gasPrice": "1000000000", **more}


def test_histories_are_read_with_fees_failures_and_repeats():
    token = row("k", A, B, 5_000_000, contractAddress=USDT, tokenDecimal="6")
    found = moves("ethereum", [row("n", A, B, 10**18), row("bad", A, B, 10**18, isError="1"),
                               row("new", A, "", 10**18, contractAddress=C)],
                  [row("i", B, A, 10**17)], [token, token, {**token, "value": "0"}])
    assert [m.amount for m in found if m.asset == USDT] == [5, 5] and len({m.key for m in found}) == len(found)
    assert sum(m.receiver == "" for m in found) == 3  # the failed transaction still paid its fee
    assert sum(m.amount == 1 for m in found) == 2 and any(m.receiver == C for m in found)


def test_logs_become_changes_and_permissions():
    def log(topic, *topics, data="0x"):
        return {"transactionHash": tx("l"), "address": USDT, "timeStamp": "0x6ab13b80", "data": data,
                "topics": [topic, *("0x" + "0" * 24 + t[2:] for t in topics)]}
    upgrade = next(t for t, k in EVENTS.items() if k == "upgraded")
    found = from_logs("ethereum", [log(upgrade, C), log(APPROVAL, HOT, THIEF, data="0x" + "f" * 64),
                                   log(APPROVAL, HOT, THIEF, C), log("0x" + "1" * 64)])
    assert [type(f).__name__ for f in found] == ["Change", "Approval"]
    assert found[0].kind == "upgraded" and (found[1].owner, found[1].spender) == (HOT, THIEF)
    assert [c.method for c in calls("ethereum", B, [row("n", A, B, 0, input="0xdeadbeef0000")])] == ["0xdeadbeef"]


def test_live_data_is_off_until_switched_on_and_a_refusal_is_not_an_empty_history():
    with pytest.raises(RuntimeError, match="off"):
        live_source({"THEFT_PROTECTION_ETHERSCAN_KEY": "k"})
    with pytest.raises(Unavailable):
        Etherscan("k").history("ethereum", A)
    replies = [{"status": "0", "message": "NOTOK", "result": "Max rate limit reached"}]
    urls = []

    def transport(method, url, headers, body, timeout):
        urls.append(url)
        return 200, json.dumps(replies[0]).encode()
    source = live_source({"THEFT_PROTECTION_LIVE": "on", "THEFT_PROTECTION_ETHERSCAN_KEY": "k3y"}, transport)
    with pytest.raises(Unavailable) as caught:
        source.history("ethereum", A)
    assert "k3y" not in str(caught.value)
    replies[0] = {"status": "0", "message": "No transactions found", "result": []}
    assert source.history("ethereum", A) == ([], True)
    assert all(u.startswith("https://api.etherscan.io/v2/api?chainid=1&") for u in urls)


# Advice, and what the agent can't do

def test_advice_reports_unanswered_questions_and_too_much_in_a_hot_wallet():
    week = tuple(D(1_000) for _ in range(168))
    said = advise({**dict.fromkeys(QUESTIONS, True), "stop_switch": False, "keys_per_chain": None},
                  [HotWallet("big", D(50_000), week), HotWallet("fine", D(3_000), week), HotWallet("new", D(9), ())])
    assert [(s["status"], s["about"]) for s in said] == [
        ("improve", "big"), ("improve", "stop_switch"), ("unanswered", "new"), ("unanswered", "keys_per_chain")]
    assert "46,000 USD" in said[0]["text"]


def test_nothing_in_the_agent_can_sign_or_pay():
    text = "\n".join(p.read_text() for p in Path("specialists/theft_protection").glob("*.py")
                     if p.name != "demo.py")
    assert not re.search(r"def \w*(sign|pay_|transfer|release|broadcast|send_raw)\w*\(|private_key|seed_phrase|mnemonic|"
                         r"sendRawTransaction|web3|eth_account", text)


def test_the_demo_runs(capsys):
    main()
    said = capsys.readouterr().out
    assert "0 false alarms" in said and "DRAFT" in said
