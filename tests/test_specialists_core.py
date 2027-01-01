"""The core every specialist agent shares. Made-up data only."""
import sqlite3
from datetime import date, timedelta

import pytest

from specialists.core.cases import Cases, FileMark, Mark, NotAllowed, Person, StoreDamaged
from specialists.core.exam import Question, sit
from specialists.core.protection import CLEAR, STOPPED, UNREADABLE, Flags, marketing_stop
from specialists.core.rulebook import MAX_AGE_DAYS, AskAPerson, Rulebook, RuleSet

LEAD = Person("p1", "Example Lead", frozenset({"vip_lead"}))
PEOPLE = {"lead": LEAD, "clerk": Person("p2", "Example Clerk", frozenset({"clerk"}))}
TODAY = date(2026, 12, 31)


def fine(proposal):
    return []


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def cases(clock):
    return Cases("example-casino", sign_in=PEOPLE.get, clock=clock)


def ask(cases, hours=24):
    return cases.propose("player-1", "vip", "offer", {"offer": "free spins"}, "vip_lead", hours)


def test_a_person_with_the_role_decides_once(cases):
    proposal = ask(cases)
    cases.decide(proposal, "lead", "approve", "fine by me", fine)
    kind, _, body = cases.history("player-1")[-1]
    assert (kind, body["person_id"], body["proposal"]) == ("decision", "p1", proposal)
    with pytest.raises(NotAllowed, match="already decided"):
        cases.decide(proposal, "lead", "refuse", "changed my mind", fine)
    assert cases.intact()


@pytest.mark.parametrize("proof", ["clerk", "vip", None, "nobody"])
def test_nobody_else_can_decide(cases, proof):
    with pytest.raises(NotAllowed):
        cases.decide(ask(cases), proof, "approve", "ok", fine)
    assert [k for k, _, _ in cases.history("player-1")] == ["proposal"]


def test_an_approval_needs_the_facts_to_hold_now_but_a_refusal_does_not(cases):
    proposal = ask(cases)
    with pytest.raises(NotAllowed, match="self-excluded"):
        cases.decide(proposal, "lead", "approve", "ok", lambda p: ["now self-excluded"])
    cases.decide(proposal, "lead", "refuse", "no longer right", lambda p: ["now self-excluded"])
    assert cases.history("player-1")[-1][2]["decision"] == "refuse"


def test_a_late_approval_is_refused_even_when_the_check_itself_was_slow(cases, clock):
    proposal = ask(cases, hours=1)

    def slow(found):
        clock.now += 3600
        return []
    with pytest.raises(NotAllowed, match="expired"):
        cases.decide(proposal, "lead", "approve", "ok", slow)


def test_a_decision_needs_a_real_proposal_a_known_word_and_a_note(cases):
    found = cases.note("player-1", "vip", {"quiet": True})
    with pytest.raises(NotAllowed, match="no such proposal"):
        cases.decide(found, "lead", "approve", "ok", fine)
    for word, note in (("maybe", "ok"), ("approve", " ")):
        with pytest.raises(ValueError):
            cases.decide(ask(cases), "lead", word, note, fine)


def test_one_operators_store_does_not_open_for_another(tmp_path):
    path, mark = str(tmp_path / "a.db"), FileMark(str(tmp_path / "mark"))
    ask(Cases("example-casino", path, mark))
    with pytest.raises(NotAllowed, match="another operator"):
        Cases("other-casino", path, mark)
    assert len(Cases("example-casino", path, mark).history("player-1")) == 1


def test_a_change_or_a_lost_ending_shows_and_stops_the_store(tmp_path):
    path, mark = str(tmp_path / "a.db"), Mark()
    cases = Cases("example-casino", path, mark)
    ask(cases), ask(cases)
    raw = sqlite3.connect(path)
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute("UPDATE entries SET subject = 'x'")
    raw.execute("DROP TRIGGER entries_no_delete")
    raw.execute("DELETE FROM entries WHERE seq = 2")
    raw.commit()
    assert not cases.intact()
    with pytest.raises(StoreDamaged):
        ask(cases)


def test_a_changed_order_shows(tmp_path):
    path = str(tmp_path / "a.db")
    cases = Cases("example-casino", path)
    ask(cases), ask(cases), ask(cases)
    raw = sqlite3.connect(path)
    raw.execute("DROP TRIGGER entries_no_update")
    # The order of the rows and every hash stay right: only the numbers have a gap.
    raw.execute("UPDATE entries SET seq = 0 WHERE seq = 1")
    raw.commit()
    assert not cases.intact()


def rule_set(name, checked=TODAY, excluded=(), **values):
    return RuleSet(name, "https://example.com/rules", checked, values, frozenset(excluded))


def test_the_strictest_rule_wins():
    book = Rulebook([
        rule_set("licence:one", identity_before_lifetime_deposits_eur=3000, keep_records_years=5,
                 marketing_needs_opt_in=False),
        rule_set("country:XX", identity_before_lifetime_deposits_eur=1000, keep_records_years=7,
                 marketing_needs_opt_in=True)])
    rules = book.rules(("one",), "XX", TODAY)
    assert rules.values == {"identity_before_lifetime_deposits_eur": 1000, "keep_records_years": 7,
                            "marketing_needs_opt_in": True}
    assert not rules.missing and len(rules.used) == 2
    with pytest.raises(AskAPerson):
        rules.get("suspicion_report_hours")


@pytest.mark.parametrize("licences, country, today", [
    ((), "XX", TODAY), (("one",), None, TODAY), (("one",), "xx", TODAY), (("one",), "YY", TODAY),
    (("two",), "XX", TODAY), (("one", "two"), "XX", TODAY),
    (("one",), "XX", TODAY + timedelta(days=MAX_AGE_DAYS + 1)), (("one",), "XX", TODAY - timedelta(days=1)),
])
def test_a_missing_unknown_or_old_rule_set_asks_a_person(licences, country, today):
    book = Rulebook([rule_set("licence:one"), rule_set("country:XX")])
    assert book.rules(licences, country, today).missing


def test_the_shipped_rules_load_and_exclude_countries_and_their_territories():
    book = Rulebook.shipped()
    for country, excluded in (("AT", True), ("PR", True), ("RE", True), ("BR", False)):
        assert book.rules(("anjouan",), country, TODAY).excluded is excluded
    rules = book.rules(("anjouan",), "BR", TODAY)
    assert rules.get("identity_before_lifetime_deposits_eur") == 3000
    assert rules.missing == ("no rule set for country:BR",)


@pytest.mark.parametrize("change", [
    {"values": {"made_up": 1}}, {"values": {"suspicion_report_hours": "24"}},
    {"values": {"suspicion_report_hours": True}}, {"values": {"marketing_needs_opt_in": 1}},
    {"source": "a friend"}, {"id": "anjouan"}, {"excluded_countries": frozenset({"Spain"})}])
def test_a_malformed_rule_set_is_refused(change):
    with pytest.raises(ValueError):
        RuleSet(**{"id": "licence:one", "source": "https://example.com", "checked": TODAY,
                   "values": {}, **change})


TOOLS = frozenset({"platform", "email"})


@pytest.mark.parametrize("flag", list(Flags.__dataclass_fields__))
def test_any_flag_in_any_tool_stops_marketing_with_the_same_words(flag):
    flagged = Flags(**{**CLEAR.__dict__, flag: True})
    assert marketing_stop(TOOLS, {"platform": CLEAR, "email": flagged}) == STOPPED
    assert marketing_stop(TOOLS, {"email": flagged}) == STOPPED
    unsaid = Flags(**{**CLEAR.__dict__, flag: None})
    assert marketing_stop(TOOLS, {"platform": CLEAR, "email": unsaid}) == UNREADABLE


def test_a_silent_tool_stops_marketing_and_a_clear_player_is_allowed():
    assert marketing_stop(TOOLS, {"platform": CLEAR, "email": CLEAR}) is None
    for answers in ({}, {"platform": CLEAR}, {"platform": CLEAR, "email": None}):
        assert marketing_stop(TOOLS, answers) == UNREADABLE
    assert marketing_stop(frozenset(), {"platform": CLEAR}) == UNREADABLE


def test_the_exam_counts_missed_faults_and_false_alarms():
    questions = [Question(f"fault {n}", True, "stop", True, critical=n == 0) for n in range(20)]
    questions += [Question(f"ordinary {n}", False, "go", False) for n in range(20)]
    assert sit(lambda fault: "stop" if fault else "go", questions).passed()
    alarmist = sit(lambda fault: "stop", questions)
    assert not alarmist.missed and len(alarmist.false_alarms) == 20 and not alarmist.passed()

    def broken(fault):
        raise RuntimeError
    assert len(sit(broken, questions).missed) == 20
    left = iter([False] + [True] * 19)
    careless = sit(lambda fault: ("stop" if next(left) else "go") if fault else "go", questions)
    assert careless.critical_missed == ("fault 0",) and not careless.passed()
    with pytest.raises(ValueError):
        sit(lambda f: "stop", questions[:20])


def test_who_looked_is_its_own_kind_of_entry(cases):
    cases.note("player-2", "fraud", {"agent": "access"})
    cases.log_access("player-1", LEAD)
    assert cases.history("player-1")[0][::2] == ("access", {"person_id": "p1"})
    assert cases.history("player-2")[0][0] == "finding"
    assert cases.subjects() == ["player-1", "player-2"] and cases.intact()
