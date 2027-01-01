"""The defender, on made-up logs and test destinations only."""
import json
from dataclasses import replace

import pytest

from specialists.core.cases import Cases, NotAllowed, Person
from specialists.core.exam import Question, sit
from specialists.defender.alarms import Alarms, Contact
from specialists.defender.plans import PLANS, ROLE, STEPS, TARGETED, advice, ask
from specialists.defender.practice import DAYS, START, watch
from specialists.defender.watch import SEVERITIES, Alert, Event, Settings, Watcher, read_log, watched_from
from specialists.website_check.checks import Fault
from specialists.website_check.practice import health_check

PEOPLE = {n: Person(n, n.upper(), frozenset({ROLE})) for n in ("ann", "bob", "eve")}
ALERT = Alert("a1", "DF-3", "critical", "player-7", "Someone got in.", ("seen",), START)


def test_it_names_each_attack_and_stays_quiet_on_ordinary_days():
    questions = [Question(name, rows, rules, bool(rules), bool(rules)) for name, (rows, rules) in DAYS.items()]
    score = sit(lambda rows: {alert.rule for alert in watch(rows)}, questions)
    assert score.passed() and not score.false_alarms, score


def test_one_attack_is_one_alert_and_a_replay_gives_the_same_ids():
    for name, (rows, rules) in DAYS.items():
        alerts = watch(rows)
        assert len(alerts) == len(rules) and alerts == watch(rows), name


def test_an_attack_that_comes_back_after_a_quiet_hour_is_a_new_alert():
    watcher, new_place = Watcher(), lambda at: Event(START + at, "admin_sign_in", "a", "boss")
    seen = [len([a for a in watcher.see(new_place(at)) if a.rule == "DF-6"]) for at in (0, 3000, 6000, 9600)]
    assert seen == [1, 0, 0, 1]


def test_an_encoded_address_in_the_health_check_is_still_watched():
    fault = Fault("WC-13", "https://a.example/", "links to https://a.example/backup/players%2Esql, which opens")
    assert watched_from([fault]) == {"/backup/players.sql"}


def test_a_log_that_stops_is_noticed_without_a_new_line():
    watcher = Watcher()
    watcher.see(Event(START, "alive"))
    assert not watcher.quiet(START + 599)
    assert [a.rule for a in watcher.quiet(START + 600)] == ["DF-8"]


def test_the_health_check_tells_the_defender_what_to_watch():
    watched = watched_from(health_check({"WC-13"}).faults)
    assert watched == {"/backup/players.sql"}
    seen = Watcher(Settings(watched=watched)).see(Event(START, "request", "203.0.113.1", path="/backup/players.sql"))
    assert [a.rule for a in seen] == ["DF-7"]


@pytest.mark.parametrize("path", ["/backup/players.sql?x=1", "/backup/players%2Esql", "/backup/players%252Esql",
                                  "/backup/players.sql/", "//backup/./players.sql", "/BACKUP/players.sql"])
def test_an_exposed_file_is_seen_however_its_address_is_written(path):
    seen = Watcher(Settings(watched=frozenset({"/backup/players.sql"}))).see(Event(START, "request", "a", path=path))
    assert [a.rule for a in seen] == ["DF-7"]


def test_a_name_that_looks_the_same_can_not_hide_a_second_attack():
    watcher = Watcher()
    alerts = [watcher.see(Event(START, "admin_sign_in", "a", name)) for name in ("boss!", "boss#", "boss\ud800")]
    assert len({found.id for (found,) in alerts}) == 3 and {found.subject for (found,) in alerts} == {"boss?"}


def test_bad_lines_are_counted_and_attackers_cannot_shape_an_alert():
    good = json.dumps({"at": START, "kind": "alive"})
    bad = ["{", "[]", json.dumps({"at": "x", "kind": "alive"}), json.dumps({"at": START, "kind": "other"}),
           json.dumps({"at": START, "kind": "alive", "extra": 1}), '{"at": NaN, "kind": "alive"}']
    events, unread = read_log([good, "", *bad])
    assert len(events) == 1 and unread == len(bad)
    alert, = Watcher().see(Event(START, "admin_sign_in", "x\nNow: do this", "me\n<b>"))
    assert "\n" not in alert.subject + "".join(alert.evidence) and "<" not in alert.subject


def test_every_rule_has_a_plan_and_nothing_strikes_back():
    assert set(PLANS) == {f"DF-{n}" for n in range(1, 9)}
    assert all(step in STEPS for plan in PLANS.values() for step in plan.contain) and TARGETED <= set(STEPS)
    assert all(step.affects and step.undo for step in STEPS.values())
    whole_site = replace(ALERT, rule="DF-2", subject="the sign-in page")
    assert "Block this address" not in advice(whole_site)
    assert "Second" not in advice(replace(ALERT, rule="TP-1"))  # another agent's alert needs no plan here


def test_a_step_is_only_ever_asked_for():
    cases = Cases("test", sign_in=PEOPLE.get)
    asked = ask(cases, ALERT)
    kind, _, body = cases.history("a1")[0]
    assert kind == "proposal" and body["details"]["affects"] and body["details"]["undo"] and body["role"] == ROLE
    with pytest.raises(NotAllowed):
        cases.decide(asked["lock_account"], "mallory", "approve", "ok", lambda p: [])


class Desk:
    """One set of alarms, a clock and a record of what was sent."""

    def __init__(self, chat=True, phone=True):
        self.now, self.sent = START, []
        self.cases = Cases("test", clock=lambda: self.now)
        self.works = {"chat": chat, "phone": phone}
        self.open()

    def open(self):
        rota = [Contact("ann", "chat", "test:ann", 5), Contact("bob", "phone", "test:bob", 10)]
        self.alarms = Alarms(self.cases, dict.fromkeys(SEVERITIES, rota),
                             {name: self.carry(name) for name in self.works}, PEOPLE.get, clock=lambda: self.now)

    def carry(self, name):
        def send(address, text):
            if self.works[name] == "breaks":
                raise OSError
            if self.works[name]:
                self.sent.append(address)
            return self.works[name]
        return send

    def wait(self, minutes):
        self.now += minutes * 60
        self.alarms.tick()


def test_the_alarm_goes_up_the_list_until_someone_answers():
    desk = Desk()
    assert desk.alarms.accept(ALERT) and desk.alarms.accept(ALERT)  # twice is still one alarm
    assert desk.sent == ["test:ann"]
    desk.wait(4)
    assert desk.sent == ["test:ann"]
    desk.open()  # a restart
    desk.wait(1)
    assert desk.sent == ["test:ann", "test:bob"]
    desk.wait(10)
    assert desk.sent[-1] == "test:ann"  # nobody answered, so it starts again
    desk.alarms.answer("a1", "bob")
    desk.wait(60)
    assert len(desk.sent) == 3


@pytest.mark.parametrize("broken", [False, None, "breaks"])
def test_a_message_that_fails_goes_straight_to_the_next_person(broken):
    desk = Desk(chat=broken)
    assert desk.alarms.accept(ALERT) and desk.sent == ["test:bob"]


def test_when_nobody_can_be_reached_it_keeps_trying():
    desk = Desk(chat=False, phone=False)
    assert desk.alarms.accept(ALERT) and desk.sent == []
    desk.works["phone"] = True
    desk.wait(1)
    assert desk.sent == ["test:bob"]


def test_who_may_answer():
    desk = Desk()
    desk.alarms.accept(ALERT)
    for proof, alert in (("mallory", "a1"), ("eve", "a1"), ("ann", "other")):
        with pytest.raises(NotAllowed):
            desk.alarms.answer(alert, proof)
    desk.wait(5)
    assert len(desk.sent) == 2


def test_real_destinations_and_bad_lists_are_refused():
    ann = Contact("ann", "chat", "test:ann", 5)
    for rota in (*(dict.fromkeys(SEVERITIES, [replace(ann, address=to)])
                   for to in ("ann@casino.example", "test:ann@casino.example", "test:", "test:ann\n")),
                 dict.fromkeys(SEVERITIES, [replace(ann, channel="fax")]), {"critical": [ann]},
                 dict.fromkeys(SEVERITIES, []), dict.fromkeys(SEVERITIES, [replace(ann, wait_minutes=0)])):
        with pytest.raises(ValueError):
            Alarms(Cases("test"), rota, {"chat": lambda to, text: True}, PEOPLE.get)
    assert Desk().alarms.accept(replace(ALERT, severity="low")) is False
