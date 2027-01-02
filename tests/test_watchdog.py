"""Watchdog rules, reading and delivery, with synthetic data only."""
import contextlib
import io
import json
import unittest
from datetime import datetime, timezone

from runtime import watchdog as wd

TRUSTED = 1001
H = 3600


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# 2026-12-18 12:05 UTC: away from the daily all-clear window (08:00).
NOW = datetime(2026, 12, 18, 12, 5, tzinfo=timezone.utc).timestamp()


def issue(n, labels=("agent-task", "ready"), updated=NOW - 60, body="", user=TRUSTED):
    return {"number": n, "title": f"Task {n}", "state": "open", "body": body,
            "labels": [{"name": x} for x in labels], "updated_at": iso(updated),
            "user": {"id": user, "type": "User"}, "author_association": "OWNER",
            "html_url": f"https://github.example/issues/{n}"}


def run(conclusion="success", updated=NOW - 600, **kw):
    return {"id": kw.get("id", 1), "name": "ledgerslab", "conclusion": conclusion,
            "status": kw.get("status", "completed"), "updated_at": iso(updated),
            "created_at": iso(kw.get("created", updated)), "html_url": "https://github.example/run"}


def facts(**kw):
    base = dict(now=NOW, runs=[run()], active_runs=[], open_issues=[issue(1)],
                last_task_closed_at=NOW - 600, trusted={TRUSTED})
    base.update(kw)
    return wd.Facts(**base)


def keys(alerts):
    return [a.key for a in alerts]


class DueTest(unittest.TestCase):
    def test_fires_once_after_threshold_then_on_repeat(self):
        th, iv, rep = 3 * H, 900, 12 * H
        self.assertFalse(wd.due(th - 1, th, iv, rep))
        self.assertTrue(wd.due(th, th, iv, rep))
        self.assertTrue(wd.due(th + 899, th, iv, rep))
        self.assertFalse(wd.due(th + 900, th, iv, rep))
        self.assertFalse(wd.due(th + 6 * H, th, iv, rep))
        self.assertTrue(wd.due(th + 12 * H + 10, th, iv, rep))


class BackupTest(unittest.TestCase):
    """Quadrahelm's own health, read from outside it."""

    def found(self, tower, now=NOW):
        return [a for a in wd.evaluate(facts(now=now, tower=tower, runs=[run(updated=now - 600)],
                                             open_issues=[issue(1, updated=now - 60)]))
                if a.key.startswith(("backup", "tower"))]

    def test_a_good_backup_and_an_unwatched_tower_are_quiet(self):
        for tower in (None, {"backup": {"at": NOW - 20 * H, "elsewhere": "off"}},
                      {"backup": {"at": NOW - 20 * H, "elsewhere": "failed", "elsewhere_at": NOW - 20 * H}}):
            self.assertEqual(self.found(tower), [])

    def test_a_late_backup_is_told_when_it_becomes_late_and_then_repeated(self):
        tower = lambda h: {"backup": {"at": NOW - h * H}}
        self.assertEqual(self.found(tower(35.9)), [])
        alert, = self.found(tower(36.1))
        self.assertEqual((alert.key, alert.severity), ("backup-late", "critical"))
        self.assertEqual(self.found(tower(40)), [])
        self.assertEqual(len(self.found(tower(48.1))), 1)

    def test_what_never_worked_is_told_by_the_clock(self):
        for tower, key in (({"ok": True}, "backup-late"), ({"backup": {"at": None}}, "backup-late"),
                           ({"backup": {"at": NOW, "elsewhere": "failed", "elsewhere_at": None}}, "backup-elsewhere"),
                           ("TimeoutError", "tower-unreadable")):
            self.assertEqual([a.key for a in self.found(tower)], [key])      # 12:05, in the window
            self.assertEqual(self.found(tower, NOW + 2 * H), [])

    def test_copies_that_stopped_reaching_the_other_storage_are_told(self):
        alert, = self.found({"backup": {"at": NOW, "elsewhere": "failed", "elsewhere_at": NOW - 36.1 * H}})
        self.assertEqual(alert.key, "backup-elsewhere")

    def test_a_late_backup_holds_back_the_all_clear(self):
        eight = NOW - 4 * H
        said = lambda at: keys(wd.evaluate(facts(now=eight, tower={"backup": {"at": at}})))
        self.assertEqual(said(eight), ["daily"])
        self.assertNotIn("daily", said(eight - 40 * H))

    def test_reading_the_health_address(self):
        calls = []

        def transport(method, url, headers, body, timeout):
            calls.append((method, url, headers))
            return answer
        answer = (200, b'{"ok": true}')
        self.assertIsNone(wd.tower_health("", transport))
        self.assertEqual(wd.tower_health("https://app.example.test/", transport), {"ok": True})
        self.assertEqual(calls, [("GET", "https://app.example.test/healthz", {"User-Agent": "ledgerslab-watchdog"})])
        answer = (502, b"")
        self.assertEqual(wd.tower_health("https://app.example.test", transport), "HTTP 502")
        answer = (200, b"<html>")
        self.assertEqual(wd.tower_health("https://app.example.test", transport), "JSONDecodeError")
        self.assertIn("https://", wd.tower_health("http://app.example.test", transport))
        self.assertEqual(len(calls), 3)


class RulesTest(unittest.TestCase):
    def test_healthy_factory_is_quiet(self):
        self.assertEqual(wd.evaluate(facts()), [])

    def test_actions_failing_after_two_failures_in_a_row(self):
        f = facts(runs=[run("startup_failure", NOW - 60, created=NOW - 120),
                        run("failure", NOW - 300, created=NOW - 400),
                        run("success", NOW - 5 * H)])
        alerts = wd.evaluate(f)
        self.assertEqual(keys(alerts), ["actions-failing"])
        self.assertEqual(alerts[0].severity, "critical")
        self.assertIn("2 `ledgerslab` runs in a row", alerts[0].text)
        self.assertIn("startup_failure", alerts[0].text)

    def test_one_failure_is_not_an_outage(self):
        f = facts(runs=[run("failure", NOW - 60, created=NOW - 120), run("success", NOW - H)])
        self.assertEqual(wd.evaluate(f), [])

    def test_failing_alert_not_repeated_every_run(self):
        # Anchored on the run that made it a streak (the second failure here).
        f = facts(runs=[run("failure", NOW - H, created=NOW - H - 60),
                        run("failure", NOW - 2 * H, created=NOW - 2 * H)])
        self.assertEqual(wd.evaluate(f), [])
        f.runs[0]["updated_at"] = iso(NOW - 12 * H - 60)
        self.assertEqual(keys(wd.evaluate(f)), ["actions-failing"])

    def test_first_failing_alert_comes_promptly_with_hourly_runs(self):
        # QA #131 finding 1: hourly failures, a 15-minute watchdog. The alert must
        # come in the first run after the second failure, not 12 hours later.
        sent = []
        for step in range(0, 13 * 4):                       # 13 hours of 15-minute runs
            now = NOW + step * 900
            fails = [run("failure", NOW + h * H, created=NOW + h * H - 300, id=100 + h)
                     for h in range(0, 13) if NOW + h * H <= now]
            f = facts(now=now, runs=list(reversed(fails)) + [run("success", NOW - H)])
            if "actions-failing" in keys(wd.evaluate(f)):
                sent.append((now - NOW) / H)
        self.assertTrue(sent and sent[0] <= 1.25, sent)       # second failure at +1 h
        self.assertLessEqual(len(sent), 2)                    # then only every 12 h

    def test_no_all_clear_while_something_is_wrong(self):
        # QA #131 finding 2: failing, but between repeat windows, at 08:05.
        eight = datetime(2026, 12, 18, 8, 5, tzinfo=timezone.utc).timestamp()
        f = facts(now=eight, runs=[run("failure", eight - 3 * H), run("failure", eight - 4 * H)],
                  open_issues=[issue(1, updated=eight - 60)], last_task_closed_at=eight - 60)
        self.assertNotIn("daily", keys(wd.evaluate(f)))

    def test_without_trusted_ids_task_rules_say_so_instead_of_guessing(self):
        # QA #131 finding 5: no trusted ids made every ready task look ineligible.
        f = facts(now=NOW - NOW % 86400 + 60, trusted=set(), open_issues=[issue(1)],
                  last_task_closed_at=NOW - 10 * H)
        found = keys(wd.evaluate(f))
        self.assertIn("watchdog-config", found)
        self.assertNotIn("queue-empty", found)

    def test_skipped_cancelled_and_running_are_ignored(self):
        f = facts(runs=[run("skipped", NOW - 60), run("cancelled", NOW - 70),
                        run(None, NOW - 80, status="in_progress"),
                        run("failure", NOW - 90, created=NOW - 100), run("success", NOW - 600)])
        self.assertEqual(wd.evaluate(f), [])

    def test_quiet_schedule_alone_is_not_alerted(self):
        f = facts(runs=[run("success", NOW - 10 * H)])
        self.assertEqual(wd.evaluate(f), [])

    def test_stuck_run(self):
        stuck = run(None, NOW - 80 * 60, status="queued", id=7, created=NOW - 80 * 60)
        stuck["run_started_at"] = iso(NOW - 76 * 60)
        alerts = wd.evaluate(facts(active_runs=[stuck]))
        self.assertEqual(keys(alerts), ["run-stuck:7"])

    def test_queue_empty_after_six_hours(self):
        f = facts(open_issues=[], last_task_closed_at=NOW - 6 * H - 120)
        self.assertEqual(keys(wd.evaluate(f)), ["queue-empty"])
        f.last_task_closed_at = NOW - 5 * H
        self.assertEqual(wd.evaluate(f), [])

    def test_held_untrusted_or_dependent_issues_do_not_count_as_queued(self):
        f = facts(open_issues=[issue(2, ("agent-task", "ready", "hold")),
                               issue(3, user=999),
                               issue(4, body="depends on #2")],
                  last_task_closed_at=NOW - 6 * H - 60)
        self.assertEqual(keys(wd.evaluate(f)), ["queue-empty"])

    def test_not_picked_up(self):
        f = facts(open_issues=[issue(5, updated=NOW - 3 * H - 60)])
        alerts = wd.evaluate(f)
        self.assertEqual(keys(alerts), ["not-picked-up:5"])
        self.assertEqual(alerts[0].url, "https://github.example/issues/5")

    def test_needs_human_once_then_daily(self):
        f = facts(open_issues=[issue(1), issue(6, ("agent-task", "needs-human"), updated=NOW - 120)])
        self.assertEqual(keys(wd.evaluate(f)), ["needs-human:6"])
        f.open_issues[1] = issue(6, ("agent-task", "needs-human"), updated=NOW - 2 * H)
        self.assertEqual(wd.evaluate(f), [])

    def test_critical_first(self):
        f = facts(runs=[run("failure", NOW - 60, created=NOW - 60),
                        run("failure", NOW - 70, created=NOW - 70)],
                  open_issues=[issue(6, ("needs-human",), updated=NOW - 60)],
                  last_task_closed_at=NOW - 6 * H - 60)
        self.assertEqual([a.severity for a in wd.evaluate(f)], ["critical", "warning", "decision"])

    def test_daily_all_clear(self):
        eight = datetime(2026, 12, 18, 8, 3, tzinfo=timezone.utc).timestamp()
        f = facts(now=eight, runs=[run("success", eight - 600)],
                  open_issues=[issue(1, updated=eight - 60)], last_task_closed_at=eight - 60)
        alerts = wd.evaluate(f)
        self.assertEqual(keys(alerts), ["daily"])
        self.assertIn("Watchdog OK", alerts[0].text)


class InvestigationTest(unittest.TestCase):
    """Every failure alert says why and what to do, read from the failed jobs."""

    def failing(self, notes):
        f = facts(runs=[run("failure", NOW - 60, created=NOW - 120), run("failure", NOW - 300, created=NOW - 400)],
                  failure_notes=notes)
        [alert] = wd.evaluate(f)
        return alert.text

    def test_lost_branch_protection_is_named_with_its_fix(self):
        # 18 Dec 2026: the ruleset lost its required check; every run refused to start.
        text = self.failing(["Process completed with exit code 2.",
                             'error="main must require the trusted GitHub Actions checks"'])
        self.assertIn("no longer requires the `tests` check", text)
        self.assertIn("add the required status check `tests`", text)

    def test_billing_budget_and_provider_causes(self):
        self.assertIn("billing", self.failing(["The job was not started because your account is locked due to a billing issue."]))
        self.assertIn("weekly AI budget", self.failing(['error="weekly budget reached"']))
        self.assertIn("AI provider", self.failing(["OpenRouter returned 429"]))

    def test_unknown_cause_is_quoted_not_guessed(self):
        text = self.failing(["Process completed with exit code 1.", "something odd happened"])
        self.assertIn("Cause not recognised", text)
        self.assertIn("something odd happened", text)
        self.assertIn("unknown", self.failing([]))

    def test_reader_collects_annotations_of_the_newest_failed_run(self):
        t = FakeTransport({"/actions/runs/7/jobs": {"jobs": [{"id": 70, "conclusion": "failure"},
                                                              {"id": 71, "conclusion": "success"}]},
                           "/check-runs/70/annotations": [{"message": "Process completed with exit code 2."},
                                                          {"message": 'error="main must require the trusted GitHub Actions checks"'}]})
        notes = wd.GitHubReader("o/r", "tok", t).failure_notes([run("failure", id=7), run("failure", id=6)])
        self.assertEqual(len(notes), 2)
        self.assertFalse(any("/check-runs/71/" in c[1] for c in t.calls))
        # Unreadable: None, reported as "could not be read", never an error.
        self.assertIsNone(wd.GitHubReader("o/r", "tok", FakeTransport({})).failure_notes([run("failure", id=8)]))
        self.assertIn("could not be read", wd.diagnose(None)[0])
        # A failure from before the last success is not the current cause.
        self.assertEqual(wd.GitHubReader("o/r", "tok", t).failure_notes([run("success", id=6), run("failure", id=7)]), [])

    def test_causes_do_not_misfire_on_ordinary_test_names(self):
        # QA #131 finding 8.
        self.assertIsNone(wd.diagnose(["Process completed with exit code 1."]))
        for note in ("FAILED tests/test_payment_run.py::test_ok", "FAILED test_timeout_handling",
                     "SyntaxError at line 429"):
            self.assertIn("Cause not recognised", wd.diagnose([note])[0], note)


class FakeTransport:
    def __init__(self, routes, webhook_status=200):
        self.routes, self.webhook_status, self.calls = routes, webhook_status, []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, headers, body))
        if method == "POST":
            return self.webhook_status, b"ok"
        assert method == "GET", "the watchdog must never write to GitHub"
        for prefix, payload in self.routes.items():
            if prefix in url:
                return 200, json.dumps(payload).encode()
        return 404, b"{}"


def routes(open_issues, workflow_runs, closed=()):
    return {"/actions/workflows/ledgerslab.yml/runs": {"workflow_runs": workflow_runs},
            "/actions/runs?status=": {"workflow_runs": []},
            "/issues?state=open": open_issues,
            "/issues?state=closed": list(closed)}


ENV = {"LEDGERSLAB_WATCHDOG_TOKEN": "tok", "LEDGERSLAB_ALERT_WEBHOOK": "https://hooks.example/x",
       "LEDGERSLAB_WATCHDOG_TRUSTED_IDS": str(TRUSTED)}


class RunTest(unittest.TestCase):
    def test_quiet_run_sends_nothing(self):
        t = FakeTransport(routes([issue(1)], [run()]))
        self.assertEqual(wd.run("o/r", ENV, t, now=NOW, out=io.StringIO()), 0)
        self.assertFalse([c for c in t.calls if c[0] == "POST"])
        self.assertTrue(all(c[2]["Authorization"] == "Bearer tok" for c in t.calls))

    def test_alert_is_posted_to_webhook(self):
        t = FakeTransport(routes([], [run("failure", NOW - 60, created=NOW - 60),
                                      run("failure", NOW - 90, created=NOW - 90)],
                                 closed=[{"closed_at": iso(NOW - 600)}]))
        self.assertEqual(wd.run("o/r", ENV, t, now=NOW, out=io.StringIO()), 0)
        posts = [c for c in t.calls if c[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1], "https://hooks.example/x")
        self.assertIn("runs in a row have failed", json.loads(posts[0][3])["text"])

    def test_missing_webhook_fails_the_run(self):
        t = FakeTransport(routes([], [run()], closed=[{"closed_at": iso(NOW - 6 * H - 60)}]))
        env = {k: v for k, v in ENV.items() if k != "LEDGERSLAB_ALERT_WEBHOOK"}
        self.assertEqual(wd.run("o/r", env, t, now=NOW, out=io.StringIO()), 1)

    def test_dry_run_never_posts(self):
        t = FakeTransport(routes([], [run()], closed=[{"closed_at": iso(NOW - 6 * H - 60)}]))
        self.assertEqual(wd.run("o/r", ENV, t, now=NOW, dry_run=True, out=io.StringIO()), 0)
        self.assertFalse([c for c in t.calls if c[0] == "POST"])

    def test_github_unreachable_is_alerted(self):
        t = FakeTransport({})
        out = io.StringIO()
        self.assertEqual(wd.run("o/r", ENV, t, now=NOW, out=out), 0)
        self.assertIn("could not read GitHub", out.getvalue())

    def test_webhook_failure_does_not_leak_url(self):
        t = FakeTransport(routes([], [run()], closed=[{"closed_at": iso(NOW - 6 * H - 60)}]),
                          webhook_status=500)
        out = io.StringIO()
        self.assertEqual(wd.run("o/r", ENV, t, now=NOW, out=out), 1)
        self.assertNotIn("hooks.example", out.getvalue().split("delivery failed")[1])

    def test_webhook_url_never_printed_even_when_malformed(self):
        # QA #131 finding 3: a stray space made urllib quote the secret path.
        def boom(method, url, headers, body, timeout):
            if method == "POST":
                raise ValueError(f"URL can't contain control characters. {url!r}")
            return FakeTransport(routes([], [run("failure", NOW - 60, created=NOW - 60),
                                             run("failure", NOW - 90, created=NOW - 90)]))(method, url, headers, body, timeout)
        out = io.StringIO()
        env = dict(ENV, LEDGERSLAB_ALERT_WEBHOOK="https://hooks.example/T0/B0/secretpath ")
        self.assertEqual(wd.run("o/r", env, boom, now=NOW, out=out), 1)
        self.assertNotIn("secretpath", out.getvalue())

    def test_titles_and_messages_cannot_ping_or_disguise_links(self):
        # QA #131 finding 4: Slack mrkdwn injection.
        text = wd.message("o/r", [wd.Alert("needs-human:1", "decision",
                                           "#1 needs your decision: <!channel> <https://evil|Sign in>",
                                           "https://github.example/issues/1")])
        self.assertNotIn("<!channel>", text)
        self.assertNotIn("<https://evil", text)
        self.assertIn("&lt;!channel&gt;", text)
        self.assertIn("<https://github.example/issues/1|open>", text)

    def test_rejects_plain_http_webhook_and_bad_repo(self):
        with self.assertRaises(ValueError):
            wd.send("http://hooks.example/x", "hi", FakeTransport({}))
        with self.assertRaises(ValueError):
            wd.GitHubReader("not a repo", None)


class DeadlineTest(unittest.TestCase):
    """Every task handed to the agents ends, waits for a person or is reported."""

    def late(self, handed=NOW - 24 * H - 60, n=1, **kw):
        i = issue(n, **kw)
        i["created_at"] = iso(handed)
        return i

    def test_a_busy_task_is_overdue_all_the_same(self):
        alerts = wd.evaluate(facts(open_issues=[self.late(updated=NOW - 60)]))
        self.assertEqual(keys(alerts), ["overdue:1"])
        self.assertIn("neither finished nor waiting", alerts[0].text)

    def test_not_before_the_deadline_and_not_every_run(self):
        self.assertEqual(wd.evaluate(facts(open_issues=[self.late(NOW - 23 * H)])), [])
        self.assertEqual(wd.evaluate(facts(open_issues=[self.late(NOW - 26 * H)])), [])
        self.assertEqual(keys(wd.evaluate(facts(open_issues=[self.late(NOW - 36 * H - 60)]))), ["overdue:1"])

    def test_it_counts_from_the_last_hand_over(self):
        f = facts(open_issues=[self.late(NOW - 200 * H)], handed_over={1: NOW - 2 * H})
        self.assertEqual(wd.evaluate(f), [])

    def test_a_held_or_unready_task_is_a_persons(self):
        for labels in (("agent-task",), ("agent-task", "ready", "hold"), ("agent-task", "ready", "needs-aj")):
            f = facts(open_issues=[self.late(labels=labels), issue(2)])
            self.assertEqual(wd.evaluate(f), [])

    def test_it_says_why_the_agents_ignore_a_task(self):
        for kw, says in (({"user": 7}, "author not trusted"), ({"body": "x" * 8001}, "description too long"),
                         ({"body": "Depends on #9"}, "epends on #9")):
            alerts = wd.evaluate(facts(open_issues=[self.late(**kw), issue(2)]))
            self.assertEqual(keys(alerts), ["overdue:1"])
            self.assertIn(says, alerts[0].text)

    def test_an_overdue_task_stops_the_all_clear(self):
        eight = NOW - NOW % 86400 + 8 * H + 60
        f = facts(now=eight, runs=[run("success", eight - 60)],
                  open_issues=[self.late(eight - 30 * H, updated=eight - 60)])
        self.assertEqual(wd.evaluate(f), [])

    def test_the_runtime_clearing_its_own_pause_does_not_restart_the_clock(self):
        def event(kind, label, hours, actor="User"):
            return {"event": kind, "label": {"name": label}, "created_at": iso(NOW - hours * H),
                    "actor": {"type": actor}}
        first = [event("labeled", "ready", 50, "Bot"), event("unlabeled", "needs-human", 9, "Bot"),
                 event("labeled", "size", 1), {"event": "closed", "created_at": iso(NOW)}]
        self.assertEqual(wd.handed_over_at(first), ts(50))
        self.assertEqual(wd.handed_over_at(first + [event("unlabeled", "needs-human", 5)]), ts(5))
        self.assertIsNone(wd.handed_over_at([]))
        reopened = {"event": "reopened", "created_at": iso(NOW - 4 * H)}
        self.assertEqual(wd.handed_over_at(first + [{**reopened, "actor": {"type": "User"}}]), ts(4))
        self.assertEqual(wd.handed_over_at(first + [{**reopened, "actor": {"type": "Bot"}}]), ts(50))

    def test_only_late_tasks_cost_a_read(self):
        asked = []

        def transport(method, url, headers, body, timeout):
            asked.append(url)
            return 200, json.dumps([{"event": "labeled", "label": {"name": "ready"},
                                     "created_at": iso(NOW - 3 * H)}]).encode()
        reader = wd.GitHubReader("o/r", "t", transport)
        late = [self.late(n=n) for n in range(1, 40)]
        found = reader.handed_over([self.late(NOW - H, n=99), self.late(n=98, labels=("agent-task",)), *late],
                                   NOW - 24 * H)
        self.assertEqual(len(asked), wd.MAX_LATE)
        self.assertEqual(found[1], ts(3))
        self.assertFalse({98, 99} & set(found))

    def test_one_unreadable_history_does_not_hide_the_others(self):
        def transport(method, url, headers, body, timeout):
            if "/issues/1/" in url:
                return 502, b""
            return 200, json.dumps([{"event": "labeled", "label": {"name": "ready"},
                                     "created_at": iso(NOW - 3 * H)}]).encode()
        found = wd.GitHubReader("o/r", "t", transport).handed_over([self.late(n=1), self.late(n=2)], NOW - 24 * H)
        self.assertEqual(found, {2: ts(3)})

    def test_a_history_that_is_not_a_list_of_events_is_said_and_passed_over(self):
        def transport(method, url, headers, body, timeout):
            if "/issues/1/" in url:
                return 200, b"[null]"
            return 200, json.dumps([{"event": "labeled", "label": {"name": "ready"},
                                     "created_at": iso(NOW - 3 * H)}]).encode()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            found = wd.GitHubReader("o/r", "t", transport).handed_over([self.late(n=1), self.late(n=2)], NOW - 24 * H)
        self.assertEqual(found, {2: ts(3)})
        self.assertIn("#1", err.getvalue())

    def test_a_long_history_is_read_past_its_first_page(self):
        def transport(method, url, headers, body, timeout):
            page = [{"event": "labeled", "label": {"name": "size"}, "created_at": iso(NOW)}] * 100
            if url.endswith("&page=2"):
                page = [{"event": "labeled", "label": {"name": "ready"}, "created_at": iso(NOW - 3 * H)}]
            return 200, json.dumps(page).encode()
        self.assertEqual(wd.GitHubReader("o/r", "t", transport).handed_over([self.late()], NOW - 24 * H), {1: ts(3)})

    def test_a_reopening_after_the_first_500_events_counts(self):
        def reader(last):
            def transport(method, url, headers, body, timeout):
                n = int(url.rsplit("=", 1)[1])
                page = [{"event": "labeled", "label": {"name": "ready"}, "created_at": iso(NOW - 90 * H)}] * 100
                if n == last:
                    page = [{"event": "reopened", "actor": {"type": "User"}, "created_at": iso(NOW - 3 * H)}]
                return 200, json.dumps(page).encode()
            return wd.GitHubReader("o/r", "t", transport)
        self.assertEqual(reader(6).handed_over([self.late()], NOW - 24 * H), {1: ts(3)})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):          # never read whole: an older time is not trusted
            self.assertEqual(reader(None).handed_over([self.late()], NOW - 24 * H), {})
        self.assertIn("#1", err.getvalue())

    def test_the_deadline_setting_reaches_the_alert(self):
        def said(**env):
            t = FakeTransport({"/issues/1/events": [], **routes([self.late(NOW - 30 * H - 60, updated=NOW - 60)], [run()])})
            out = io.StringIO()
            wd.run("o/r", {**ENV, **env}, t, now=NOW, dry_run=True, out=out)
            return out.getvalue()
        self.assertIn("deadline 30 h", said(LEDGERSLAB_WATCHDOG_DEADLINE_HOURS="30"))
        self.assertNotIn("handed to the agents", said(LEDGERSLAB_WATCHDOG_DEADLINE_HOURS="48"))

    def test_a_bad_setting_falls_back(self):
        self.assertEqual([wd._deadline(x) for x in (None, "", "x", "nan", "0", "9999", "48")],
                         [24, 24, 24, 24, 24, 24, 48])


def ts(hours):
    return NOW - hours * H

if __name__ == "__main__":
    unittest.main()


class FakeSMTP:
    """Records what the watchdog does with the mail server."""
    sent, logins, tls, instances = [], [], [], []

    def __init__(self, host, port, timeout=None, context=None, starttls=True, refuse=None):
        self.host, self.port, self.offer_tls, self.refuse = host, port, starttls, refuse
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        pass

    def has_extn(self, name):
        return self.offer_tls

    def starttls(self, context=None):
        FakeSMTP.tls.append(self.host)

    def login(self, user, password):
        if self.refuse:
            raise self.refuse
        FakeSMTP.logins.append((user, password))

    def send_message(self, msg, from_addr=None, to_addrs=None):
        FakeSMTP.sent.append((msg, from_addr, to_addrs))


MAIL = {"LEDGERSLAB_ALERT_EMAIL": "hello@caliberai.work", "LEDGERSLAB_SMTP_HOST": "smtp.example.com",
        "LEDGERSLAB_SMTP_USER": "hello@caliberai.work", "LEDGERSLAB_SMTP_PASSWORD": "app-pass-123"}
FAILING = lambda: FakeTransport(routes([], [run("failure", NOW - 60, created=NOW - 60),
                                            run("failure", NOW - 90, created=NOW - 90)],
                                       closed=[{"closed_at": iso(NOW - 600)}]))


class EmailTest(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.tls, FakeSMTP.instances = [], [], [], []
        self.env = {k: v for k, v in ENV.items() if k != "LEDGERSLAB_ALERT_WEBHOOK"}
        self.env.update(MAIL)

    def test_alert_is_emailed_over_starttls(self):
        out = io.StringIO()
        self.assertEqual(wd.run("o/r", self.env, FAILING(), now=NOW, out=out, smtp=FakeSMTP), 0)
        self.assertEqual(FakeSMTP.tls, ["smtp.example.com"])
        self.assertEqual(FakeSMTP.logins, [("hello@caliberai.work", "app-pass-123")])
        msg, sender, to = FakeSMTP.sent[0]
        self.assertEqual(to, ["hello@caliberai.work"])
        self.assertIn("Critical", msg["Subject"])
        self.assertIn("runs in a row have failed", msg.get_content())
        self.assertNotIn("app-pass-123", out.getvalue())

    def test_email_alone_is_enough_without_a_webhook(self):
        t = FakeTransport(routes([issue(1)], [run()]))
        self.assertEqual(wd.run("o/r", self.env, t, now=NOW, out=io.StringIO(), smtp=FakeSMTP), 0)
        self.assertEqual(FakeSMTP.sent, [])  # quiet: nothing to send

    def test_no_channel_at_all_fails_the_run(self):
        env = {k: v for k, v in self.env.items() if k not in MAIL}
        out = io.StringIO()
        self.assertEqual(wd.run("o/r", env, FAILING(), now=NOW, out=out, smtp=FakeSMTP), 1)
        self.assertIn("no alert channel is set", out.getvalue())

    def test_half_configured_email_is_reported_not_ignored(self):
        env = dict(self.env)
        del env["LEDGERSLAB_SMTP_PASSWORD"]
        out = io.StringIO()
        self.assertEqual(wd.run("o/r", env, FAILING(), now=NOW, out=out, smtp=FakeSMTP), 1)
        self.assertIn("missing LEDGERSLAB_SMTP_PASSWORD", out.getvalue())

    def test_both_channels_get_the_alert(self):
        t = FAILING()
        env = dict(self.env, LEDGERSLAB_ALERT_WEBHOOK="https://hooks.example/x")
        self.assertEqual(wd.run("o/r", env, t, now=NOW, out=io.StringIO(), smtp=FakeSMTP), 0)
        self.assertEqual(len([c for c in t.calls if c[0] == "POST"]), 1)
        self.assertEqual(len(FakeSMTP.sent), 1)

    def test_one_channel_failing_fails_the_run_but_the_other_still_sends(self):
        t = FAILING()
        t.webhook_status = 500
        env = dict(self.env, LEDGERSLAB_ALERT_WEBHOOK="https://hooks.example/x")
        self.assertEqual(wd.run("o/r", env, t, now=NOW, out=io.StringIO(), smtp=FakeSMTP), 1)
        self.assertEqual(len(FakeSMTP.sent), 1)

    def test_refuses_a_server_without_starttls(self):
        out = io.StringIO()
        smtp = lambda *a, **k: FakeSMTP(*a, starttls=False, **k)
        self.assertEqual(wd.run("o/r", self.env, FAILING(), now=NOW, out=out, smtp=smtp), 1)
        self.assertEqual(FakeSMTP.logins, [])  # the password never went over plain text
        self.assertIn("does not offer STARTTLS", out.getvalue())

    def test_wrong_password_is_named_without_the_password(self):
        import smtplib
        out = io.StringIO()
        smtp = lambda *a, **k: FakeSMTP(*a, refuse=smtplib.SMTPAuthenticationError(535, b"bad app-pass-123"), **k)
        self.assertEqual(wd.run("o/r", self.env, FAILING(), now=NOW, out=out, smtp=smtp), 1)
        self.assertIn("refused the sign-in", out.getvalue())
        self.assertNotIn("app-pass-123", out.getvalue())

    def test_port_465_uses_implicit_tls(self):
        env = dict(self.env, LEDGERSLAB_SMTP_PORT="465")
        self.assertEqual(wd.run("o/r", env, FAILING(), now=NOW, out=io.StringIO(), smtp=FakeSMTP), 0)
        self.assertEqual(FakeSMTP.instances[0].port, 465)
        self.assertEqual(FakeSMTP.tls, [])  # no STARTTLS on an already-encrypted connection

    def test_unsafe_settings_are_refused(self):
        for key, value in (("LEDGERSLAB_SMTP_PORT", "25"), ("LEDGERSLAB_ALERT_EMAIL", "a@b.co\nBcc: x@y.co"),
                           ("LEDGERSLAB_SMTP_HOST", "smtp.example.com/evil"), ("LEDGERSLAB_ALERT_FROM", "not an address")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                wd.EmailConfig.from_env(dict(MAIL, **{key: value}))

    def test_issue_titles_cannot_add_headers(self):
        cfg = wd.EmailConfig.from_env(MAIL)
        msg = wd.email_message("o/r", [wd.Alert("needs-human:1", "decision",
                                                "#1 title\r\nBcc: attacker@evil.example", None)], cfg)
        self.assertNotIn("\n", msg["Subject"])
        self.assertIsNone(msg["Bcc"])

    def test_password_not_in_repr(self):
        self.assertNotIn("app-pass-123", repr(wd.EmailConfig.from_env(MAIL)))


class EmailHardeningTest(unittest.TestCase):
    """QA #219 findings."""

    def test_odd_line_breaks_in_titles_cannot_silence_email(self):
        cfg = wd.EmailConfig.from_env(MAIL)
        for bad in ("\x0b", "\x1c", "\x85", "\u2028", "\u2029", "\x00", "\x1b[31m"):
            with self.subTest(char=repr(bad)):
                msg = wd.email_message("o/r", [wd.Alert("k", "critical", f"title{bad}Bcc: x@evil.example")], cfg)
                self.assertNotIn(bad, msg["Subject"])
                self.assertIsNone(msg["Bcc"])
                self.assertIn("title", msg.as_string())

    def test_refused_recipient_fails_the_run(self):
        class Refusing(FakeSMTP):
            def send_message(self, msg, from_addr=None, to_addrs=None):
                return {to_addrs[0]: (550, b"no such user")}
        FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.tls, FakeSMTP.instances = [], [], [], []
        env = {k: v for k, v in ENV.items() if k != "LEDGERSLAB_ALERT_WEBHOOK"}
        env.update(MAIL)
        out = io.StringIO()
        self.assertEqual(wd.run("o/r", env, FAILING(), now=NOW, out=out, smtp=Refusing), 1)
        self.assertIn("refused 1 of 1 recipient", out.getvalue())

    def test_malformed_domains_are_refused(self):
        for addr in ("a@.x.com", "a@-x.com", "a@x..com", "a@x-.com", "a@x.c"):
            with self.subTest(addr=addr), self.assertRaises(ValueError):
                wd.EmailConfig.from_env(dict(MAIL, LEDGERSLAB_ALERT_EMAIL=addr))
        for addr in ("first.last+alerts@mail.example.co.uk", "a@b.io"):
            with self.subTest(addr=addr):
                self.assertEqual(wd.EmailConfig.from_env(dict(MAIL, LEDGERSLAB_ALERT_EMAIL=addr)).to, (addr,))

    def test_dry_run_with_bad_email_settings_always_exits_1(self):
        env = {k: v for k, v in ENV.items() if k != "LEDGERSLAB_ALERT_WEBHOOK"}
        env.update(MAIL, LEDGERSLAB_SMTP_PORT="25")
        quiet = FakeTransport(routes([issue(1)], [run()]))
        self.assertEqual(wd.run("o/r", env, quiet, now=NOW, dry_run=True, out=io.StringIO()), 1)
        self.assertEqual(wd.run("o/r", env, FAILING(), now=NOW, dry_run=True, out=io.StringIO()), 1)

    def test_password_spaces_are_kept(self):
        cfg = wd.EmailConfig.from_env(dict(MAIL, LEDGERSLAB_SMTP_PASSWORD="abcd efgh ijkl mnop\n"))
        self.assertEqual(cfg.password, "abcd efgh ijkl mnop")
