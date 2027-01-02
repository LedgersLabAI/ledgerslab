"""Repeating jobs (#486): what was said, when it is due, and starting each due time at most once."""
import threading
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from runtime.jarvis import GitHubRefused
from runtime.schedules import (GRACE, LOST_AFTER, MAX_EACH, MAX_FAILURES, MayHaveStarted, NotStarted, Refused, Schedules,
                               Unclear, clean_rule, describe, next_after, parse, schedules_from_env, schedules_path, starter)
from tests.test_jarvis import Writer, make_jarvis

LONDON = "Europe/London"
ME, OTHER = "a" * 64, "b" * 64
MONDAY_9 = {"freq": "week", "days": [0], "every": 1, "at": "09:00", "tz": LONDON}
DAILY = {**MONDAY_9, "days": list(range(7))}
DAY = 86400


def at(text, tz=LONDON):
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(tz)).timestamp()


def shown(ts, tz=LONDON):
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%a %Y-%m-%d %H:%M")


# ------------------------------------------------------------- what was said ---

@pytest.mark.parametrize("said, when, request_", [
    ("every Monday at 9, check supplier invoices", "every Monday at 09:00", "check supplier invoices"),
    ("Please check the invoices every Monday and Thursday at half past four in the afternoon",
     "every Monday and Thursday at 16:30", "check the invoices"),
    ("every weekday at 5pm email me a summary", "every weekday at 17:00", "email me a summary"),
    ("every other Friday at 10:30 review the backlog", "every other week on Friday at 10:30", "review the backlog"),
    ("check the site every 3 weeks on Tuesday at 9 o'clock", "every 3 weeks on Tuesday at 09:00", "check the site"),
    ("every month on the 15th at noon, run the report", "on the 15th of every month at 12:00", "run the report"),
    ("on the last day of every month at 17:00 list open tasks", "on the last day of every month at 17:00", "list open tasks"),
    ("list open tasks on the first Monday of every month at 8am", "on the first Monday of every month at 08:00", "list open tasks"),
    ("every Monday evening at 7 review the code", "every Monday at 19:00", "review the code"),
    ("at 9 write the report every Monday", "every Monday at 09:00", "write the report"),
    ("every Monday write the report at quarter to nine", "every Monday at 08:45", "write the report"),
    ("every Monday at 9 30 check the site", "every Monday at 09:30", "check the site"),
    ("can you remind me every Monday at 9 to send the payroll file", "every Monday at 09:00", "remind me to send the payroll file"),
    ("check the site daily at 21:15", "every day at 21:15", "check the site"),
    ("every sunday night back up the notes", "every Sunday at 21:00", "back up the notes"),
])
def test_what_was_said_becomes_a_rule_and_a_request(said, when, request_):
    asked = parse(said, LONDON)
    assert describe(asked.rule) == f"{when} ({LONDON})" and asked.request == request_
    assert not asked.assumed_time and not asked.refers_back


def test_a_missing_time_is_nine_and_says_it_was_assumed():
    asked = parse("do this every Monday", LONDON)
    assert asked.rule == MONDAY_9 and asked.assumed_time and asked.refers_back


@pytest.mark.parametrize("said, question", [
    ("every second Friday review the backlog", "second Friday of each month"),
    ("every day at 5 write the report", "morning or the afternoon"),
    ("every Monday at midnight check it", "night before"),
    ("every Monday night at 12 check it", "night before"),
    ("every hour check the site", "once a day"),
    ("check the site every 2 weeks", "day of the week"),
    ("every month send the report", "day of the month"),
    ("every quarter prepare VAT", "can't repeat"),
    ("check prices every weekend", "Saturday, Sunday or both"),
    ("every Monday", "What should I do"),
    ("every Monday check the site and every Friday write the report", "more than one"),
    ("every Monday at 9am and Friday check it", "Which days"),
    ("every Monday until March check the site", "start, an end or an exception"),
    ("the 5th Monday of every month check it", "first to the fourth"),
    ("every Monday at 25 check it", "What time"),
])
def test_anything_unclear_is_asked_never_guessed(said, question):
    with pytest.raises(Unclear, match=question):
        parse(said, LONDON)


@pytest.mark.parametrize("said", [
    "", "what happened every Monday", "on Monday check the site", "stop checking the site every Monday",
    "don't do this every Monday", "create a task to fix the bug that appears every time I log in",
    "write about how every Monday meeting goes", "what's happening?"])
def test_other_requests_are_left_alone(said):
    assert parse(said, LONDON) is None


def test_every_day_inside_the_request_is_not_a_second_schedule():
    assert parse("every Monday summarise what the agents did every day", LONDON).request == "summarise what the agents did every day"


# -------------------------------------------------------------- when it is due ---

def test_nine_stays_nine_when_the_clocks_change():
    before = next_after(MONDAY_9, at("2027-03-23 12:00"))          # the clocks go forward on 28 March 2027
    after = next_after(MONDAY_9, before)
    assert (shown(before), shown(after)) == ("Mon 2027-03-29 09:00", "Mon 2027-04-05 09:00")
    winter = next_after(MONDAY_9, at("2027-03-15 12:00"))
    assert before - winter == 7 * DAY - 3600


def test_a_skipped_or_repeated_clock_time_happens_once():
    rule = {**DAILY, "at": "01:30"}
    due, seen = at("2027-03-26 12:00"), []
    for _ in range(3):
        due = next_after(rule, due)
        seen.append(shown(due))
    assert seen == ["Sat 2027-03-27 01:30", "Sun 2027-03-28 02:30", "Mon 2027-03-29 01:30"]
    due, seen = at("2027-10-30 12:00"), []                         # 01:30 comes twice on 31 October
    for _ in range(2):
        due = next_after(rule, due)
        seen.append(shown(due))
    assert seen == ["Sun 2027-10-31 01:30", "Mon 2027-11-01 01:30"]


def test_monthly_rules():
    month = {"freq": "month", "at": "09:00", "tz": LONDON}
    assert shown(next_after({**month, "day": 31}, at("2027-02-01 10:00"))) == "Sun 2027-02-28 09:00"
    assert shown(next_after({**month, "day": -1}, at("2028-02-01 10:00"))) == "Tue 2028-02-29 09:00"
    assert shown(next_after({**month, "days": [0], "nth": 1}, at("2027-01-04 09:00"))) == "Mon 2027-02-01 09:00"
    assert shown(next_after({**month, "days": [4], "nth": -1}, at("2027-01-04 09:00"))) == "Fri 2027-01-29 09:00"


def test_every_other_week_counts_from_its_first_date():
    rule = {**MONDAY_9, "every": 2, "since": "2027-01-04"}
    assert shown(next_after(rule, at("2027-01-04 09:00"))) == "Mon 2027-01-18 09:00"
    assert shown(next_after({**rule, "every": 12}, at("2027-01-04 09:00"))) == "Mon 2027-03-29 09:00"


@pytest.mark.parametrize("rule", [
    None, {}, {**MONDAY_9, "days": []}, {**MONDAY_9, "days": [7]}, {**MONDAY_9, "days": [True]}, {**MONDAY_9, "every": 0},
    {**MONDAY_9, "at": "9:00"}, {**MONDAY_9, "at": "24:00"}, {**MONDAY_9, "tz": "Mars/Base"}, {**MONDAY_9, "tz": "../etc/passwd"},
    {**MONDAY_9, "tz": None}, {**MONDAY_9, "freq": "hour"}, {"freq": "month", "at": "09:00", "tz": LONDON, "day": 32},
    {"freq": "month", "at": "09:00", "tz": LONDON, "days": [0], "nth": 5}])
def test_a_rule_that_makes_no_sense_is_refused(rule):
    with pytest.raises(Refused):
        clean_rule(rule)


# ------------------------------------------------------ keeping and starting ---

class Host:
    """A host: a clock, a stop switch and a record of what was started."""

    def __init__(self, path=":memory:"):
        self.now, self.stop, self.raises, self.started = at("2027-01-02 20:00"), False, None, []
        self.s = Schedules(str(path), start=self.start, stopped=lambda: self.stop, clock=lambda: self.now)

    def start(self, **given):
        self.started.append(given)
        if self.raises:
            raise self.raises
        return {"job": f"j{len(self.started)}"}

    def add(self, rule=MONDAY_9, owner=ME, request="Check the supplier invoices", kind="task", limit=2, **more):
        return self.s.add(owner, kind, request, rule, limit, **more)["id"]

    def last(self, sid):
        return self.s.get(ME, sid)["last"]


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path / "s.db")


def test_it_starts_when_due_and_once(host):
    sid = host.add()
    assert host.s.tick() == 0
    host.now = at("2027-01-04 09:00")
    assert host.s.tick() == 1 and host.s.tick() == 0
    assert host.started == [{"kind": "task", "request": "Check the supplier invoices", "spec": None, "owner": ME,
                             "limit_usd": 2, "key": f"{sid}:{int(host.now)}"}]
    kept = host.s.get(ME, sid)
    assert kept["last"]["state"] == "started" and kept["last"]["job"] == "j1"
    assert shown(kept["next_at"]) == "Mon 2027-01-11 09:00"


def test_two_copies_of_the_host_start_it_once(tmp_path):
    hosts = [Host(tmp_path / "s.db") for _ in range(4)]
    for n in range(5):
        hosts[0].add(request=f"Check list number {n}")
    for h in hosts:
        h.now = at("2027-01-04 09:01")
    threads = [threading.Thread(target=h.s.tick) for h in hosts]
    [t.start() for t in threads]
    [t.join() for t in threads]
    keys = [s["key"] for h in hosts for s in h.started]
    assert len(keys) == 5 == len(set(keys))


def test_a_start_cut_off_by_a_restart_is_not_repeated(tmp_path):
    host = Host(tmp_path / "s.db")
    sid = host.add()
    host.now = at("2027-01-04 09:00")
    host.raises = KeyboardInterrupt()                       # the process dies while starting it
    with pytest.raises(KeyboardInterrupt):
        host.s.tick()
    again = Host(tmp_path / "s.db")
    again.now = host.now + 60
    assert again.s.tick() == 0 and again.last(sid)["state"] == "starting"
    again.now += LOST_AFTER
    assert again.s.tick() == 0 and again.started == []
    assert again.last(sid)["state"] == "unknown" and "may or may not" in again.s.needs_you(ME)[0]["why"]


def test_a_late_job_still_starts_and_a_backlog_never_does(host):
    sid = host.add(DAILY)
    host.now = at("2027-01-06 09:00") + GRACE               # down since the 2nd: four were due, the last six hours ago
    assert host.s.tick() == 1 and len(host.started) == 1
    runs = host.s.runs(ME, sid)
    assert [r["state"] for r in runs] == ["started", "missed"] and "3 times" in runs[1]["why"]
    host.now = at("2027-01-07 09:00") + GRACE + 1
    assert host.s.tick() == 0 and host.last(sid)["state"] == "missed"
    assert host.s.needs_you(ME)[0]["id"] == sid


def test_nothing_starts_while_stopped_or_when_the_stop_cannot_be_read(host):
    sid = host.add()
    host.now, host.stop = at("2027-01-04 09:00"), None
    assert host.s.tick() == 0 and host.last(sid) is None    # it waits
    host.stop = False
    assert host.s.tick() == 1
    host.now, host.stop = at("2027-01-11 09:00"), True
    assert host.s.tick() == 0 and host.last(sid)["state"] == "skipped"
    host.stop = False
    assert host.s.tick() == 0 and len(host.started) == 1    # lifting the stop starts nothing old
    host.now, host.stop = at("2027-01-18 09:00"), "no"      # anything but a plain no is not a no
    assert host.s.tick() == 0
    host.now += GRACE + 1
    assert host.s.tick() == 0 and host.last(sid)["state"] == "missed"


def test_failures_are_recorded_and_three_in_a_row_pause_it(host):
    sid = host.add(DAILY)
    for n, error in enumerate((NotStarted("GitHub refused it."), OSError("secret detail"), MayHaveStarted("Check #50.")), 1):
        host.now, host.raises = at(f"2027-01-0{n + 2} 09:00"), error
        assert host.s.tick() == 0 and host.s.tick() == 0
        assert host.last(sid)["state"] == ("failed" if n == 1 else "unknown")
        assert "secret detail" not in host.last(sid)["why"]
    assert len(host.started) == MAX_FAILURES and host.s.get(ME, sid)["state"] == "paused"
    need, = host.s.needs_you(ME)
    assert "Check #50." in need["why"] and "3 times in a row" in need["why"]
    host.raises, host.now = None, at("2027-01-09 12:00")
    assert host.s.tick() == 0                               # paused is paused
    assert shown(host.s.resume(ME, sid)["next_at"]) == "Sun 2027-01-10 09:00"
    host.now = at("2027-01-10 09:00")
    assert host.s.tick() == 1 and host.s.get(ME, sid)["failures"] == 0 and host.s.needs_you(ME) == []


def test_one_schedule_in_trouble_does_not_hold_up_the_others(host):
    bad = host.add()
    host.s.db.execute("UPDATE schedules SET rule='{}' WHERE id=?", (bad,))
    host.s.db.execute("INSERT INTO schedules SELECT 'good',owner,kind,'Another',spec,?,limit_usd,state,why,next_at,failures,"
                      "created_at,changed_at FROM schedules WHERE id=?", (str(MONDAY_9).replace("'", '"'), bad))
    host.now = at("2027-01-04 09:00")
    assert host.s.tick() == 1


def test_pause_resume_and_remove(host):
    sid = host.add()
    assert host.s.pause(ME, sid)["next_at"] is None and host.s.needs_you(ME) == []
    host.now = at("2027-01-05 09:00")
    assert host.s.tick() == 0
    assert shown(host.s.resume(ME, sid)["next_at"]) == "Mon 2027-01-11 09:00"
    host.s.remove(ME, sid)
    host.now = at("2027-01-11 09:00")
    assert host.s.tick() == 0 and host.s.list(ME) == []
    host.add()                                              # a removed one doesn't count as already there


def test_each_person_reaches_only_their_own(host):
    sid = host.add()
    assert host.s.list(OTHER) == [] and host.s.needs_you(OTHER) == []
    for act in (host.s.get, host.s.runs, host.s.pause, host.s.resume, host.s.remove):
        with pytest.raises(Refused, match="can't find"):
            act(OTHER, sid)
    assert host.s.get(ME, sid)["state"] == "active"


@pytest.mark.parametrize("change", [
    {"kind": "payment"}, {"kind": "merge"}, {"request": " "}, {"request": "do this"}, {"request": "x" * 2001}, {"owner": ""},
    {"limit": None}, {"limit": 0}, {"limit": float("nan")}, {"limit": 1001}, {"limit": True},
    {"request": "log in, the password is hunter2"}, {"kind": "ask", "limit": 2}, {"kind": "job", "limit": None},
    {"kind": "job", "limit": None, "spec": {"kind": "shell", "spec": {}}},
    {"kind": "job", "limit": None, "spec": {"kind": "steps", "spec": {"steps": [{"do": "fill", "label": "Password", "value": "x"}]}}}])
def test_what_may_not_repeat_is_refused(host, change):
    with pytest.raises(Refused):
        host.add(**change)
    assert host.s.list(ME) == []


def test_duplicates_and_too_many_are_refused(host):
    host.add({**MONDAY_9, "every": 2})
    with pytest.raises(Refused, match="already"):
        host.add({**MONDAY_9, "every": 2}, request="check the supplier invoices")
    for n in range(MAX_EACH - 1):
        host.add(request=f"Check list {n}")
    with pytest.raises(Refused, match="most I keep"):
        host.add(request="One more")
    host.add(owner=OTHER)


def test_every_other_week_starts_at_the_next_one(host):
    sid = host.add({**MONDAY_9, "every": 2, "since": "2026-12-28"})
    assert shown(host.s.get(ME, sid)["next_at"]) == "Mon 2027-01-04 09:00"
    host.now = at("2027-01-04 09:00")
    host.s.tick()
    assert shown(host.s.get(ME, sid)["next_at"]) == "Mon 2027-01-18 09:00"


# -------------------------------------------------------- what starts them ---

def go(jarvis, kind="task", request="Write a short report on open tasks", limit=2.0, spec=None):
    return starter(jarvis)(kind=kind, request=request, owner=ME, limit_usd=limit, spec=spec, key="k:1")


def test_a_task_is_opened_with_its_limit_by_the_usual_path(tmp_path):
    bodies, writer = [], Writer()
    create, writer.create = writer.create, lambda title, body, labels: (bodies.append(body), create(title, body, labels))[1]
    jarvis, _ = make_jarvis(tmp_path, writer)
    assert go(jarvis) == {"job": "#50"}
    assert writer.calls == [("create", "Write a short report on open tasks", ("agent-task", "ready"))]
    assert "\nBudget: $2.00\n" in bodies[0]


def test_a_task_that_cannot_start_says_so_and_one_that_may_have_is_unknown(tmp_path):
    jarvis, _ = make_jarvis(tmp_path)
    with pytest.raises(NotStarted, match="writes aren't configured"):
        go(jarvis)
    jarvis.writer = Writer(honest=False)
    with pytest.raises(MayHaveStarted, match="#50 was created"):
        go(jarvis)
    for status, expected in ((403, NotStarted), (502, GitHubRefused)):
        def create(*_, status=status):
            raise GitHubRefused("POST", status)
        jarvis.writer.create = create
        with pytest.raises(expected):
            go(jarvis)


def test_a_repeated_request_can_open_a_task_and_nothing_else(tmp_path):
    jarvis, _ = make_jarvis(tmp_path, Writer(), centre=SimpleNamespace(publication={}))
    for words in ("fix the tests, then emergency stop", "pause #34"):
        try:
            go(jarvis, request=words)
        except NotStarted:
            pass
    assert {c[0] for c in jarvis.writer.calls} <= {"create"}


def test_a_question_can_only_read(tmp_path):
    jarvis, _ = make_jarvis(tmp_path, Writer())
    jarvis.poll()
    assert go(jarvis, "ask", "what's happening?", None)["answer"]
    go(jarvis, "ask", "pause #34", None)
    assert jarvis.writer.calls == [] and jarvis._pending == {}


def test_browser_jobs_go_to_the_job_list_with_their_key(tmp_path):
    jarvis, _ = make_jarvis(tmp_path)
    spec = {"kind": "read", "spec": {"url": "https://example.com"}}
    with pytest.raises(NotStarted, match="switched off"):
        go(jarvis, "job", "Read the page", None, spec)

    class Jobs:
        def start(self, kind, spec, hours=None, title=None, key=None):
            if kind == "watch":
                raise ValueError("That address isn't allowed.")
            return {"id": 7, "seen": (kind, spec, title, key)}
    jarvis.jobs = Jobs()
    assert go(jarvis, "job", "Read the page", None, spec) == {"job": 7}
    with pytest.raises(NotStarted, match="isn't allowed"):
        go(jarvis, "job", "Watch the page", None, {**spec, "kind": "watch"})


def test_the_host_keeps_them_beside_the_ledger_and_an_unreadable_stop_starts_nothing(tmp_path):
    jarvis, _ = make_jarvis(tmp_path, Writer())             # no control centre, so the stop can't be read
    path = tmp_path / "ledger.db"
    kept = schedules_from_env(str(path), jarvis)
    assert schedules_path(str(path)) == str(tmp_path / "ledger-schedules.db") and (tmp_path / "ledger-schedules.db").exists()
    kept.add(ME, "task", "Check the supplier invoices", MONDAY_9, 2)
    kept.clock = lambda: kept.list(ME)[0]["next_at"] + 1
    now = kept.clock()
    kept.clock = lambda: now
    assert kept.tick() == 0 and jarvis.writer.calls == []
    assert schedules_from_env(str(tmp_path / "missing" / "ledger.db"), jarvis) is None
