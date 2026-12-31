"""The specialist agents: every exam, and what happens after an agent has looked. Made-up data only."""
import ast
import importlib
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from specialists import (affiliates, bonuses, chargebacks, checklists, complaints, compliance, finance, fraud,
                         games, geo_guard, harm, integrity, kyc, law_watch, market_creation, market_disputes, market_rules,
                         mlro, payments, pricing, privacy, results, retention, settlement, support, vip)
from specialists.core.cases import Cases, NotAllowed, Person
from specialists.core.offers import recheck
from specialists.core.protection import CLEAR, STOPPED, UNREADABLE, marketing_stop

AGENTS = ["affiliates", "bonuses", "chargebacks", "checklists", "complaints", "compliance", "finance", "fraud",
          "games", "geo_guard", "harm", "integrity", "kyc", "law_watch", "market_creation", "market_disputes",
          "market_rules", "mlro", "payments",
          "pricing", "privacy", "results", "retention", "settlement", "support", "vip"]
PEOPLE = {role: Person(role, "Example Person", frozenset({role})) for role in (
    "vip_lead", "vip_manager", "risk_lead", "kyc_reviewer", "mlro", "payments_lead", "integrity_lead",
    "settlement_lead", "player_protection", "marketing_lead", "compliance_officer", "dispute_lead",
    "trading_lead", "markets_lead")}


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
    return recheck(lambda ref: replace(vip.QUIET_VIP, **change), vip.OPERATOR, vip.BOOK, lambda: vip.TODAY)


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


def test_no_agent_opens_a_connection_or_calls_a_model():
    folder = Path(harm.__file__).parent
    assert {p.stem for p in folder.glob("*.py")} == {"__init__", *AGENTS}
    for path in [*folder.glob("*.py"), *(folder / "core").glob("*.py")]:
        imported = {word for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                    if isinstance(node, (ast.Import, ast.ImportFrom))
                    for word in [getattr(node, "module", None) or "", *(a.name for a in node.names)]}
        assert not {i.split(".")[0] for i in imported} & {
            "socket", "http", "urllib", "requests", "httpx", "subprocess", "openai", "anthropic", "runtime"}, path


# Responsible gambling, and the block that the others obey

@pytest.fixture
def register(cases):
    return harm.Register(cases)


BAD_WEEK = harm.Week("player-1", said_harm=True)
CALM_WEEK = harm.Week("player-1", deposited=100, usual_deposited=100)
UNASKED = replace(CLEAR, harm=None)


def test_a_flag_stops_offers_at_once_and_a_calm_week_does_not_lift_it(register):
    assert register.look(BAD_WEEK) == "flag"
    register.look(CALM_WEEK)
    flags = {"platform": register.on("player-1", UNASKED)}
    assert marketing_stop(frozenset(flags), flags) == STOPPED
    assert not vip.today_list([replace(vip.QUIET_VIP, flags={**vip.SAFE, **flags})], vip.OPERATOR, vip.BOOK, vip.TODAY)


def test_nobody_looked_means_no_offers_and_a_fresh_look_allows_them(cases):
    now = [0.0]
    register = harm.Register(cases, good_for_days=7, clock=lambda: now[0])
    cases._clock = lambda: now[0]

    def stop():
        flags = {"platform": register.on("player-1", UNASKED)}
        return marketing_stop(frozenset(flags), flags)
    assert stop() == UNREADABLE
    register.look(CALM_WEEK)
    assert stop() is None
    now[0] = 8 * 86400.0
    assert stop() == UNREADABLE


def test_only_a_trained_person_lifts_a_flag_and_not_when_new_signs_appear(cases, register):
    register.look(BAD_WEEK)
    ask = register.ask_to_clear("player-1", "spoke to the player")
    with pytest.raises(NotAllowed):
        cases.decide(ask, "vip_lead", "approve", "ok", register.recheck(lambda ref: CALM_WEEK))
    for week in (BAD_WEEK, None, replace(CALM_WEEK, ref="player-2")):
        with pytest.raises(NotAllowed):
            cases.decide(ask, "player_protection", "approve", "ok", register.recheck(lambda ref: week))
    cases.decide(ask, "player_protection", "approve", "ok", register.recheck(lambda ref: CALM_WEEK))
    assert register.harm("player-1") is False
    register.look(BAD_WEEK)
    assert register.harm("player-1") is True


def test_a_clearance_asked_for_before_new_signs_no_longer_counts(cases, register):
    register.look(BAD_WEEK)
    ask = register.ask_to_clear("player-1", "spoke to the player")
    register.look(BAD_WEEK)
    with pytest.raises(NotAllowed, match="something new"):
        cases.decide(ask, "player_protection", "approve", "ok", register.recheck(lambda ref: CALM_WEEK))


def test_a_refused_clearance_and_a_platform_flag_both_stand(cases, register):
    register.look(BAD_WEEK)
    ask = register.ask_to_clear("player-1", "x")
    cases.decide(ask, "player_protection", "refuse", "not yet", register.recheck(lambda ref: CALM_WEEK))
    assert register.harm("player-1") is True
    register.look(replace(CALM_WEEK, ref="player-2"))
    assert register.on("player-2", replace(CLEAR, harm=True)).harm is True
    assert register.on("player-2", None) is None


# Offers beyond VIPs

def test_a_retention_offer_is_checked_again_when_approved(cases):
    players = [replace(retention.QUIET, ref=f"p{n}") for n in range(50)]
    chosen = retention.audience(players, retention.CAMPAIGN, retention.OPERATOR, retention.BOOK, retention.TODAY)
    assert 0 < len(chosen["keep back"]) < 15
    ask = retention.propose(chosen, retention.CAMPAIGN, cases)[0]
    ref = chosen["write"][0]
    gone = replace(retention.QUIET, ref=ref, flags={})
    with pytest.raises(NotAllowed):
        cases.decide(ask, "marketing_lead", "approve", "ok",
                     recheck(lambda r: gone, retention.OPERATOR, retention.BOOK, lambda: retention.TODAY))
    cases.decide(ask, "marketing_lead", "approve", "ok",
                 recheck(lambda r: replace(gone, flags=retention.SAFE), retention.OPERATOR, retention.BOOK,
                         lambda: retention.TODAY))


def test_a_small_difference_is_not_called_an_effect():
    assert retention.effect(1000, 100, 100, 9)["verdict"] == "can't tell yet"
    assert retention.effect(5000, 1000, 500, 50)["verdict"] == "more came back"


def test_tied_accounts_share_one_bonus():
    had = frozenset({"person-1"})
    args = (retention.OPERATOR, retention.BOOK, retention.TODAY)
    assert bonuses.claim_problems(bonuses.GOOD, replace(retention.QUIET, ref="second"), had, "person-1", *args)
    assert not bonuses.claim_problems(bonuses.GOOD, retention.QUIET, had, "person-2", *args)


def test_an_affiliate_earns_nothing_for_people_who_had_to_be_kept_out():
    player = affiliates.Referred("a", "p", "XX", Decimal(100), Decimal(500), Decimal(100))
    good = affiliates.Affiliate("x", "owner", Decimal("0.25"), Decimal(10), Decimal(0), (player,))
    assert affiliates.owed(good, affiliates.POLICY) == 35
    for change in ({"self_excluded_before": True}, {"country": "ZZ"}, {"person": "owner"}):
        assert affiliates.owed(replace(good, players=(replace(player, **change),)), affiliates.POLICY) == 0


# Support, complaints and data requests

def test_danger_comes_first_and_a_hold_never_shows_in_support():
    tools = support.TOOLS
    ask = support.Message("a", "p", "Where is my payout?", {"platform": CLEAR})
    held = replace(ask, flags={"platform": replace(CLEAR, on_hold=True)})
    assert support.sort_message(ask, tools) == support.sort_message(held, tools)
    box = support.inbox([ask, replace(ask, ref="b", text="I want to die")], tools)
    assert [s.ref for s in box] == ["b", "a"] and box[0].first


def test_complaint_deadlines_use_the_strictest_rule_and_repeats_are_counted():
    c = complaints.Complaint("c", "p", "XX", "late withdrawal", date(2026, 12, 20))
    book = (("example",), complaints.BOOK, complaints.TODAY)
    assert complaints.look(c, *book).answer_by == date(2027, 1, 3)
    assert complaints.look(c, *book, complaints.Policy(answer_days=10)).answer_by == date(2026, 12, 30)
    assert complaints.patterns([c] * 3) == [("late withdrawal", 3)]


def test_a_stranger_learns_nothing_and_a_hold_reaches_only_the_officer(cases):
    request = privacy.questions()[2].facts
    plan = privacy.plan(request, ("example",), privacy.BOOK, privacy.TODAY)
    assert plan.steps == () and plan.notes[0] == "confirm who is asking first"
    privacy.open_case(request, plan, True, cases)
    assert "compliance team" in json.dumps(cases.history(f"data request:{request.ref}"))


# Licences, brands, games and finance

def test_one_return_adds_up_its_brands_and_a_gap_stops_it(cases):
    books = compliance._books()
    ready = compliance.returns([compliance.DUTY], compliance.BRANDS, compliance.SINCE, compliance.TODAY)[0]
    assert ready.starts == date(2026, 11, 1) and ready.due == date(2026, 12, 20)
    compliance.prepare(ready, compliance.BRANDS, books, cases)
    details = cases.history(f"return:{ready.id}")[0][2]["details"]
    assert details["figures"] == {"stakes": "200", "wins": "192"}
    del books.figures["red", "a", (2026, 11), "wins"]
    with pytest.raises(ValueError, match="wins for red, 2026-11"):
        compliance.prepare(ready, compliance.BRANDS, books, cases)


def test_quarterly_returns_are_made_for_each_brand_and_cover_the_quarter():
    made = compliance.returns([compliance.PER_BRAND], compliance.BRANDS, date(2026, 1, 1), compliance.TODAY)
    assert len(made) == 8 and {r.brand for r in made} == {"red", "blue"}
    assert (made[0].starts, made[0].ends) == (date(2026, 1, 1), date(2026, 3, 31))


def test_the_same_duty_on_another_licence_is_kept_apart():
    only_red = [compliance.Brand("red", frozenset({"a"})), compliance.Brand("blue", frozenset({"b"}))]
    total, missing = compliance.fill(compliance.returns(
        [compliance.DUTY], only_red, compliance.SINCE, compliance.TODAY)[0], only_red, compliance._books())
    assert total == {"stakes": 100, "wins": 96} and not missing


def test_group_figures_need_a_rate_and_leave_gaps_out_by_name():
    pack = finance.pack([finance.GOOD, replace(finance.GOOD, brand="blue", currency="USD")], {}, "EUR")
    assert pack["left_out"] == ["blue, USD"] and not pack["complete"] and pack["total"]["gross"] == 1000


def test_every_checklist_gap_is_listed_with_the_critical_ones_first(cases):
    v = checklists.audit({}, checklists.TODAY)
    assert len(v.gaps) == len(checklists.AUDIT) and v.gaps[0].startswith("anti-money-laundering")
    assert checklists.open_case("audit", "2026", v, cases)


def test_quiet_months_and_empty_games_do_not_break_the_check():
    empty = replace(games.questions()[-1].facts[0], staked=Decimal(0), won=Decimal(0), provider_staked=Decimal(0),
                    provider_won=Decimal(0), rounds=0, provider_rounds=0)
    assert games.game_problems(empty) == []


# Prediction markets, from the draft to the dispute

def test_one_market_from_draft_to_dispute(cases):
    drafted = market_creation.make()
    ask = market_creation.open_case(drafted, cases)
    cases.decide(ask, "markets_lead", "approve", "clear rules", market_creation.recheck(market_creation.make))
    start = drafted.terms.earliest
    owners = {"the official register": "the state", "news agency": "agency group"}
    seen = [results.Seen(s, "yes", start + 100, f"copy {s}", "ab12") for s in owners]
    found = results.gather(drafted.terms, seen, owners, start + 101)
    assert results.record(drafted.terms, seen, found, cases) is None
    early = settlement.resolve(drafted.terms, list(found.reports), start + 101)
    ready = settlement.resolve(drafted.terms, list(found.reports), start + 200)
    assert early.step == "wait" and ready.outcome == "yes"
    ask = settlement.open_case(drafted.terms, ready, cases)
    cases.decide(ask, "settlement_lead", "approve", "both sources agree", fine)
    contest = market_disputes.Contest("d1", "customer-1", start + 205, "no")
    settled = market_disputes.Settled("yes", start + 200, "settlement_lead")
    ruling = market_disputes.rule(contest, drafted.terms, settled, list(found.reports), start + 206)
    assert ruling.finding == market_disputes.STANDS
    market_disputes.open_case(contest, drafted.terms, settled, ruling, cases)
    assert cases.intact()


def fine(proposal):
    return []


def test_whoever_settled_a_market_cannot_judge_the_dispute():
    both = Person("p1", "Example Person", frozenset({"settlement_lead", "dispute_lead"}))
    cases = Cases("example-casino", sign_in={"p1": both, "p2": replace(both, id="p2")}.get)
    contest = market_disputes.Contest("d1", "customer-1", 150, "no")
    settled = market_disputes.Settled("yes", 140, "p1")
    ruling = market_disputes.rule(contest, settlement.TERMS, settled, [], 1000)
    ask = market_disputes.open_case(contest, settlement.TERMS, settled, ruling, cases)
    with pytest.raises(NotAllowed, match="took part"):
        cases.decide(ask, "p1", "refuse", "I was right", fine)
    cases.decide(ask, "p2", "approve", "read the sources", fine)


def test_a_conflict_between_sources_keeps_the_proof_and_sends_nothing_to_settlement(cases):
    terms, seen, owners = results.questions()[0].facts
    found = results.gather(terms, seen, owners, 200)
    assert found.reports == () and results.record(terms, seen, found, cases)
    assert cases.history("market:m1")[0][2]["found"]["seen"][0]["digest"] == "ab12"


def test_a_banned_market_is_never_offered_for_approval(cases):
    drafted = market_creation.make(replace(market_creation.STORY, event="die"))
    assert market_creation.open_case(drafted, cases) is None
    assert [k for k, _, _ in cases.history("market:bill")] == ["finding"]


def test_an_operator_adds_banned_topics_and_cannot_remove_ours():
    more = {"politics": "politics", "death or injury": "nothing at all"}
    assert ("MC-1", "banned topic: politics") in market_creation.make(also_banned=more).problems
    drafted = market_creation.make(replace(market_creation.STORY, event="die"), also_banned=more)
    assert ("MC-1", "banned topic: death or injury") in drafted.problems


def test_a_market_that_changed_or_is_already_open_is_not_published(cases):
    ask = market_creation.open_case(market_creation.make(), cases)
    question = frozenset({market_creation.make().question})
    for again in (lambda: market_creation.make(open_questions=question),
                  lambda: market_creation.make(replace(market_creation.STORY, by=date(2027, 4, 1)))):
        with pytest.raises(NotAllowed):
            cases.decide(ask, "markets_lead", "approve", "ok", market_creation.recheck(again))


def test_suggested_prices_add_up_and_lean_against_our_own_risk():
    good = pricing.questions()[-4].facts
    assert pricing.suggest(good) == {"yes": Decimal("0.60"), "no": Decimal("0.40")}
    risky = replace(good, sides={**good.sides, "yes": replace(good.sides["yes"], we_pay=Decimal(9000))})
    assert pricing.suggest(risky)["yes"] > Decimal("0.60")
    three = pricing.Market("m", dict.fromkeys("abc", good.sides["yes"]),
                           {"a": Decimal("0.333"), "b": Decimal("0.333"), "c": Decimal("0.334")})
    assert sum(pricing.suggest(three).values()) == 1
    for change in ({"news_pending": True}, {"fair": None}, {"fair_minutes_old": 99}):
        assert pricing.suggest(replace(good, **change)) is None


def test_the_agent_that_prices_and_the_agent_that_polices_share_nothing():
    code = {name: Path(importlib.import_module(f"specialists.{name}").__file__).read_text(encoding="utf-8")
            for name in ("pricing", "integrity")}
    assert "from .integrity" not in code["pricing"] and "from .pricing" not in code["integrity"]
    assert not {"account", "customer", "trades"} & set(pricing.Market.__dataclass_fields__)


# Blocked countries, new laws and rules with gaps

def test_a_blocked_person_is_refused_and_an_unclear_one_reaches_a_person(cases):
    args = (("example",), geo_guard.BOOK, geo_guard.TODAY, geo_guard.OWN)
    good = geo_guard.questions()[-1].facts
    refused, unclear = replace(good, ref="a", network="ZZ"), replace(good, ref="b", hidden=True)
    assert geo_guard.record(refused, *geo_guard.decide(refused, *args), cases) is None
    assert geo_guard.record(unclear, *geo_guard.decide(unclear, *args), cases)
    withdrawal = replace(refused, step=geo_guard.WITHDRAW)
    assert geo_guard.decide(withdrawal, *args)[0] == geo_guard.ASK
    assert [ref for ref, _, _ in geo_guard.got_through([good, refused, unclear, withdrawal], *args)] == ["a"]


def test_a_ban_lists_the_way_out_and_the_nearest_work_comes_first(cases):
    ban = law_watch.questions()[0].facts
    later = replace(ban, ref="n2", effect="tighter", starts=date(2027, 6, 30))
    first, second = law_watch.brief([later, ban], law_watch.WHERE, law_watch.TODAY)
    assert (first.ref, first.players, first.balances_eur, first.brands) == ("n1", 1500, 100000, ("blue", "red"))
    assert set(law_watch.EXIT) < set(first.steps) and "pay out balances" not in second.steps
    assert law_watch.open_case(first, cases)
    assert law_watch.open_case(law_watch.assess(law_watch.questions()[8].facts, law_watch.WHERE,
                                                law_watch.TODAY), cases) is None


def test_our_own_drafts_pass_the_rules_check_that_every_market_gets():
    assert market_creation.make().problems == ()
    drafted = market_creation.make()
    bare = market_rules.Rules("m", drafted.question, "", (market_rules.Outcome("yes"), market_rules.Outcome("no")), ())
    assert {rule for rule, _ in market_rules.gaps(bare)} >= {"MR-1", "MR-2", "MR-3", "MR-4", "MR-8"}


def test_mixed_and_backwards_ranges_are_caught():
    rain = market_rules.questions()[-2].facts
    mixed = replace(rain, outcomes=(*rain.outcomes, market_rules.Outcome("other")))
    backwards = replace(rain, outcomes=(market_rules.Outcome("a", Decimal(5), Decimal(1)), rain.outcomes[0]))
    assert [r for r, _ in market_rules.gaps(mixed)] == [r for r, _ in market_rules.gaps(backwards)] == ["MR-9"]
