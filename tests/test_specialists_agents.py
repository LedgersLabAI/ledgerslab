"""The specialist agents: every exam, and what happens after an agent has looked. Made-up data only."""
import importlib
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from specialists import chargebacks, fraud, integrity, kyc, mlro, payments, settlement, vip
from specialists.core.cases import Cases, NotAllowed, Person
from specialists.core.protection import CLEAR

AGENTS = ["chargebacks", "fraud", "integrity", "kyc", "mlro", "payments", "settlement", "vip"]
PEOPLE = {role: Person(role, "Example Person", frozenset({role})) for role in (
    "vip_lead", "vip_manager", "risk_lead", "kyc_reviewer", "mlro", "payments_lead", "integrity_lead",
    "settlement_lead")}


@pytest.fixture
def cases():
    return Cases("example-casino", sign_in=PEOPLE.get)


@pytest.fixture
def desk():
    return mlro.Desk("example-casino", "Example Authority", PEOPLE.get)


@pytest.mark.parametrize("name", AGENTS)
def test_every_agent_passes_its_exam_and_its_demo_runs(name, capsys):
    agent = importlib.import_module(f"specialists.{name}")
    score = agent.exam()
    assert score.passed() and not score.missed and not score.false_alarms
    agent.main()
    assert "Exam passed: True" in capsys.readouterr().out


# VIP

def offer(cases):
    items = vip.today_list([vip.QUIET_VIP], vip.OPERATOR, vip.BOOK, vip.TODAY)
    return vip.propose_offers(items, cases)[0]


def fresh(**change):
    return vip.recheck(lambda ref: replace(vip.QUIET_VIP, **change), vip.OPERATOR, vip.BOOK, lambda: vip.TODAY)


def test_the_vip_lead_approves_an_offer_and_a_manager_cannot(cases):
    proposal = offer(cases)
    with pytest.raises(NotAllowed):
        cases.decide(proposal, "vip_manager", "approve", "ok", fresh())
    cases.decide(proposal, "vip_lead", "approve", "ok", fresh())


@pytest.mark.parametrize("change", [
    {"flags": {"platform": replace(CLEAR, self_excluded=True), "email": CLEAR}}, {"flags": {}},
    {"abuse_alert_open": True}, {"country": "ZZ"}, {"country": "YY"}, {"offers_last_30_days": 2},
    {"ref": "player-9"}])
def test_an_offer_is_stopped_if_the_player_changed_before_approval(cases, change):
    proposal = offer(cases)
    with pytest.raises(NotAllowed):
        cases.decide(proposal, "vip_lead", "approve", "ok", fresh(**change))


def test_every_blocked_vip_gets_the_same_words():
    texts = {vip.today_list([replace(vip.QUIET_VIP, unanswered_hours=99, flags={
        "platform": replace(CLEAR, **{flag: True}), "email": CLEAR})], vip.OPERATOR, vip.BOOK, vip.TODAY)[0].text
        for flag in ("self_excluded", "harm", "on_hold", "opted_out")}
    assert len(texts) == 1


def test_a_country_without_rules_is_a_question_for_the_lead():
    item, = vip.today_list([replace(vip.QUIET_VIP, country="YY")], vip.OPERATOR, vip.BOOK, vip.TODAY)
    assert item.kind == vip.QUIET and item.ask_first


# Fraud and KYC hand suspicions to the MLRO, and nobody else learns why

def test_a_laundering_suspicion_reaches_the_mlro_and_not_the_ordinary_file(cases, desk):
    shared = {"device": frozenset({"d1"}), "bonuses": frozenset({"welcome"}), "deposited": Decimal(3000),
              "withdrawn": Decimal(2900), "staked": Decimal(10)}
    groups = fraud.investigate([fraud.Account("a", **shared), fraud.Account("b", **shared)])
    assert len(fraud.open_cases(groups, cases, desk.raise_suspicion)) == 1
    assert "FR-1" in json.dumps(cases.history("a")) and "FR-4" not in json.dumps(cases.history("a"))
    assert desk.on_hold("a") and desk.on_hold("b")
    assert "FR-4" in json.dumps(desk.open("a", "mlro")["timeline"])


def test_a_kyc_escalation_says_only_hold_in_the_ordinary_file(cases, desk):
    check = replace(kyc.CHECKED, sanctions=kyc.CONFIRMED)
    outcome, reasons = kyc.check(check, ("example",), kyc.BOOK, kyc.TODAY)
    assert kyc.open_case(check, outcome, reasons, cases, desk.raise_suspicion) is None
    (_, _, body), = cases.history(check.ref)
    assert body["found"] == {"outcome": "hold"} and desk.on_hold(check.ref)


def test_a_kyc_reviewer_is_not_told_about_a_suspicion():
    _, reasons = kyc.check(replace(kyc.NEW, suspicion=True), ("example",), kyc.BOOK, kyc.TODAY)
    assert reasons and "suspicion" not in json.dumps(reasons)


@pytest.mark.parametrize("answer", [None, {}, {"outcome": "fine"}, {"outcome": None}, "clear"])
def test_an_unreadable_wallet_answer_is_no_answer(answer):
    assert kyc.from_wallet_screening(answer) is None
    assert kyc.from_wallet_screening({"outcome": "clear"}) == "clear"


# MLRO

def test_raising_a_suspicion_never_says_whether_one_exists(desk):
    first = desk.raise_suspicion("p", "vip", {"play": "none"})
    assert desk.raise_suspicion("p", "vip", {"play": "none"}) == first


def test_a_reported_player_stays_on_hold_until_the_mlro_lifts_it(desk):
    desk.raise_suspicion("p", "fraud", {"play": "none"})
    with pytest.raises(NotAllowed):
        desk.lift_hold("p", "mlro", "too early")
    desk.decide("p", "mlro", True, "reported today")
    assert desk.on_hold("p") and not desk.due("mlro")
    desk.lift_hold("p", "mlro", "the authority agreed")
    assert not desk.on_hold("p")
    desk.raise_suspicion("p", "fraud", {"play": "none"})
    assert desk.on_hold("p") and len(desk.due("mlro")) == 1 and desk.intact()


def test_a_suspicion_that_is_not_reported_frees_the_player(desk):
    desk.raise_suspicion("p", "fraud", {"play": "none"})
    desk.decide("p", "mlro", False, "salary confirmed")
    assert not desk.on_hold("p")


def test_only_the_mlro_team_can_read_decide_or_lift(desk):
    desk.raise_suspicion("p", "fraud", {"play": "none"})
    for proof in ("risk_lead", "kyc_reviewer", None):
        for act in (lambda: desk.open("p", proof), lambda: desk.due(proof),
                    lambda: desk.decide("p", proof, True, "x"), lambda: desk.lift_hold("p", proof, "x")):
            with pytest.raises(NotAllowed):
                act()


def test_every_look_at_a_case_is_recorded_and_the_draft_is_not_a_report(desk):
    desk.raise_suspicion("p", "fraud", {"play": "none"})
    assert "Not filed" in desk.open("p", "mlro")["draft"]
    assert [k for k, _, _ in desk._cases.history("p")] == ["finding", "access"]


# Payments, disputes, markets

def test_payment_differences_are_kept_per_currency_and_hints_are_not_matches(cases):
    line = payments.Payment("ours", payments.DEPOSIT, Decimal(50), "EUR", 1)
    found = payments.reconcile([line, replace(line, ref="x", currency="USD")], [replace(line, ref="theirs")], 100)
    assert [f.ref for f in found] == ["ours", "theirs", "x"]
    assert "same payment as theirs" in found[0].text
    assert payments.totals(found) == {"EUR": 0, "USD": 50}
    assert len(payments.open_cases(found, cases)) == 3


def test_a_payment_line_that_makes_no_sense_is_refused():
    for change in ({"amount": Decimal("NaN")}, {"amount": Decimal(0)}, {"kind": "gift"}, {"status": "?"}):
        with pytest.raises(ValueError):
            replace(payments.Payment("a", payments.DEPOSIT, Decimal(1), "EUR", 1), **change)


def test_a_dispute_on_hold_is_opened_even_when_its_deadline_passed(cases):
    late = chargebacks.Dispute("c", "p", chargebacks.TWICE, Decimal(1), "EUR", date(2026, 1, 1), on_hold=True)
    advice = chargebacks.worklist([late], chargebacks.TODAY)
    assert advice[0].draft is None and len(chargebacks.open_cases(advice, cases)) == 1


def test_market_alerts_and_results_wait_for_a_person(cases):
    market = integrity.Market("m1", insiders=frozenset({"a"}))
    trade = integrity.Trade("t", "a", "m1", "yes", Decimal(1), Decimal("0.5"), 1)
    assert len(integrity.open_cases(integrity.watch(market, [trade], {}), cases)) == 1
    reports = [settlement.Report(s, "yes", 110) for s in settlement.TERMS.sources]
    ready = settlement.resolve(settlement.TERMS, reports, 200)
    assert settlement.open_case(settlement.TERMS, ready, cases)
    assert settlement.open_case(settlement.TERMS, settlement.resolve(settlement.TERMS, [], 200), cases) is None
    assert {k for k, _, _ in cases.history("market:m1")} == {"proposal"}
