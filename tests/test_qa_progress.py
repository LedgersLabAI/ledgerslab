"""What a QA run reports about itself: lanes side by side, lost posts, honest ends (runtime/qa_progress.py)."""
import json
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime import qa_progress as q
from runtime.hosting import verify_body

SECRET = b"x" * 32
ENV = {"LEDGERSLAB_TOWER_INGEST_URL": "https://example.invalid/api/ingest", "LEDGERSLAB_TOWER_INGEST_SECRET": SECRET.decode(),
       "GITHUB_RUN_ID": "10", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_JOB": "qa", "GITHUB_REPOSITORY": "o/r"}
MODEL = SimpleNamespace(timeout=120)


class Server:
    """The real store behind the real signature check. ``answers`` are given first: a status, or an error to raise."""

    def __init__(self, path, answers=()):
        self.path, self.answers, self.posts = path, list(answers), []

    def __call__(self, method, url, headers, body, timeout):
        assert verify_body(SECRET, body, headers["X-Ledgerslab-Signature"])
        self.posts.append(json.loads(body))
        answer = self.answers.pop(0) if self.answers else 200
        if answer == "lost reply":                               # stored, but the sender never hears so
            q.store(self.path, json.loads(body))
            raise TimeoutError
        if isinstance(answer, Exception):
            raise answer
        if answer == 200:
            q.store(self.path, json.loads(body))
        return answer, b"{}"


def only_run(path):
    found = q.recent(path)
    assert found["status"] == "ok" and len(found["runs"]) == 1
    return found["runs"][0]


def test_pull_requests_side_by_side_and_parts_of_one_never_overwrite_each_other(tmp_path):
    path, gate = tmp_path / "s.db", threading.Barrier(4)

    def work(repo, pr, part, stage):
        with q.lane(repo, pr, part) as lane:
            q.update(stage, "Waiting for a model’s reply", MODEL)
            gate.wait(5)                                         # all four are in progress at once
            lane.end("part_done") if part else lane.result({"status": "reviewed: qa:changes"})
    with q.reporting(ENV, 3000, Server(path)):
        threads = [threading.Thread(target=work, args=a) for a in
                   (("o/r", 1, "", "Review"), ("o/r", 2, "", "Fix"), ("o/r", 3, "1", "Review"), ("o/r", 3, "fit", "Review"))]
        [t.start() for t in threads]
        [t.join() for t in threads]
    run = only_run(path)
    assert {(x["pr"], x["part"]): (x["stage"], x["outcome"]) for x in run["lanes"]} == {
        (1, ""): ("Review", "changes"), (2, ""): ("Fix", "changes"), (3, "1"): ("Review", "part_done"), (3, "fit"): ("Review", "part_done")}
    steps = q.recent_steps(path)["steps"]
    assert len(steps) == 10 and len({s["n"] for s in steps}) == 10      # start, 4 stages, 4 ends, end
    assert (run["status"], run["outcome"], run["run_timeout"], run["job_repo"], run["job_id"]) == ("completed", "worked", 3000, "o/r", "10")


def test_a_part_taken_up_by_another_vendor_opens_again(tmp_path):
    path = tmp_path / "s.db"
    with q.reporting(ENV, 0, Server(path)):
        for code in ("not_finished", "part_done"):
            with q.lane("o/r", 3, "2") as lane:
                q.update("Review", "Waiting for a model’s reply", MODEL)
                lane.end(code)
    lane, = only_run(path)["lanes"]
    assert (lane["status"], lane["outcome"]) == ("ended", "part_done")
    assert [s["outcome"] for s in reversed(q.recent_steps(path)["steps"])] == ["", "", "not_finished", "", "part_done", "worked"]


@pytest.mark.parametrize("answers", [[TimeoutError(), 503], ["lost reply", "lost reply"], [401]])
def test_a_post_that_fails_is_sent_again_and_kept_once(tmp_path, monkeypatch, answers):
    monkeypatch.setattr(q, "BEAT_S", .05)
    path, server = tmp_path / "s.db", Server(tmp_path / "s.db", answers)
    with q.reporting(ENV, 0, server):
        with q.lane("o/r", 1) as lane:
            q.update("Review", "Waiting for a model’s reply", MODEL)
            lane.result({"status": "reviewed: qa:pass"})
    run, steps = only_run(path), q.recent_steps(path)["steps"]
    assert run["status"] == "completed" and run["dropped"] == 0 and [s["n"] for s in steps] == [4, 3, 2, 1]


def test_the_last_report_is_sent_again_until_it_arrives_or_its_time_is_up(tmp_path, monkeypatch, capfd):
    path, server = tmp_path / "s.db", Server(tmp_path / "s.db")
    r = q.Reporter(ENV, 0, server)
    r.start()
    while not server.posts:
        time.sleep(.01)
    server.answers = [TimeoutError(), 502]
    r.finish()
    assert only_run(path)["status"] == "completed" and not r.thread.is_alive()
    monkeypatch.setattr(q, "FINISH_S", .3)
    start = time.monotonic()
    with q.reporting(ENV, 0, lambda *a: (503, b"")):
        pass
    assert time.monotonic() - start < 2 and "did not reach Quadrahelm" in capfd.readouterr().err


def test_a_run_that_is_told_no_or_has_nowhere_to_report_never_disturbs_qa(tmp_path, monkeypatch, capfd):
    server = Server(tmp_path / "s.db", [400, 400])               # malformed in both versions: not repeated for ever, and counted
    with q.reporting(ENV, 0, server):
        while not server.posts:
            time.sleep(.01)
    assert only_run(tmp_path / "s.db")["dropped"] >= 1
    for env in ({}, dict(ENV, LEDGERSLAB_TOWER_INGEST_URL="http://plain.invalid"), dict(ENV, LEDGERSLAB_TOWER_INGEST_SECRET="short")):
        sent = []
        with q.reporting(env, 0, lambda *a: sent.append(a)):
            q.update("Review")
        assert sent == []
    monkeypatch.setattr(q.Reporter, "update", lambda *a: 1 / 0)
    with q.reporting({}):
        q.update("private/name")
    q.update("outside any run")
    assert "private" not in capfd.readouterr().err               # the job's log is public


def test_a_crash_is_a_failed_process_and_leaves_no_lane_running(tmp_path):
    path = tmp_path / "s.db"
    with pytest.raises(KeyboardInterrupt), q.reporting(ENV, 0, Server(path)):
        with q.lane("o/r", 1):
            q.update("Fix", "A model is writing and testing the fix", MODEL)
            raise KeyboardInterrupt
    run = only_run(path)
    assert (run["status"], run["outcome"]) == ("failed", "crashed")
    assert (run["lanes"][0]["status"], run["lanes"][0]["outcome"]) == ("ended", "not_finished")


def test_the_limits_of_a_model_call_are_named_apart_and_forgotten_after_it(tmp_path):
    from runtime.providers import MAX_REPLY_S
    r = q.Reporter({}, 3000)
    key = ("o/r", 1, "")
    r.update(key, "Review", "Waiting for a model’s reply", MODEL)
    assert (r.lanes[key]["wait_timeout"], r.lanes[key]["request_timeout"], r.run["run_timeout"]) == (120, MAX_REPLY_S, 3000)
    r.update(key, "Review", "Recording the result", None)
    assert (r.lanes[key]["wait_timeout"], r.lanes[key]["request_timeout"]) == (0, 0)


def test_every_result_qa_can_give_has_its_own_outcome_and_only_a_pass_is_one():
    source = (Path(__file__).parents[1] / "runtime" / "qa.py").read_text()
    said = {re.sub(r"\{.*", "", s) for s in re.findall(r'"status": f?"([^"]+)"', source)} - {""}
    deferred = {re.sub(r"\{.*", "", s) for s in re.findall(r'(?:Deferred|OutOfTime|Busy)\(f?"([^"]+)"', source)} - {""}
    assert len(said) > 20 and len(deferred) > 8
    internal = {"incomplete: too many open pull requests to read whole", "unchanged", " ", "reviewed: qa:"}   # not a pull request's, or read below
    assert {s for s in said - internal if q.lane_outcome({"status": s}) == "other"} == set()
    assert {s for s in deferred if not q.lane_outcome({"status": "deferred: " + s}) in q.LANE_OUTCOMES - {"other"}} == set()
    passes = {s for s in said | {"deferred: " + d for d in deferred} if q.lane_outcome({"status": s}) in ("passed", "already_passed")}
    assert passes == {"approved", "signed off: qa:pass"}
    assert q.lane_outcome({"status": "reviewed: qa:pass"}) == "passed"
    assert q.lane_outcome({"status": "reviewed: qa:pass", "signoff": True}) == "pass_needs_signoff"
    assert q.lane_outcome({"status": "something new"}) == q.lane_outcome(None) == "other"


def test_what_a_run_did_is_told_apart_from_that_it_ended():
    ci, done = {"status": "waiting for CI (pending)"}, {"status": "reviewed: qa:changes"}
    assert q.run_outcome([], {}) == "nothing_open"
    assert q.run_outcome([ci, {"status": "deferred: budget: over"}]) == "nothing_reviewed"
    assert q.run_outcome([ci], {"x/y": [done]}) == "worked"
    assert q.run_outcome([done, {"status": "deferred: stopped"}]) == "stopped"


def post(run_id="r", seq=1, at=1000.0, **run):
    state = {"started": at, "stage_started": at, "stage": "Starting", "reason": "", "status": "running", "outcome": "", "run_timeout": 0,
             "dropped": 0, "job_repo": "", "job_id": "", "rev": 1, **run}
    return {"kind": "qa_progress", "v": 2, "run_id": run_id, "seq": seq, "sent": at, "run": state, "lanes": [], "steps": []}


def test_an_old_or_repeated_post_never_undoes_a_newer_one(tmp_path):
    path, now = tmp_path / "s.db", 1000.0
    q.store(path, post(seq=2, stage="New"), now)
    q.store(path, post(seq=1, stage="Old"), now)
    assert only_run(path)["stage"] == "New"
    q.store(path, post(seq=3, status="completed", outcome="worked"), now)
    q.store(path, post(seq=4, stage="Late"), now)
    assert only_run(path)["status"] == "completed"
    q.store(path, post("later", at=now + q.KEEP_S + 9), now + q.KEEP_S + 9)
    assert only_run(path)["run_id"] == "later"                   # kept for 30 days


@pytest.mark.parametrize("change", [
    {"sent": 1}, {"extra": "x"}, {"v": 1}, {"run_id": "../x"}, {"seq": True}, {"lanes": [{}]}, {"steps": [{}] * 51},
    {"run": {**post()["run"], "stage": "x" * 81}}, {"run": {**post()["run"], "secret": "x"}}, {"run": {**post()["run"], "reason": "a\nb"}},
    {"run": {**post()["run"], "status": "completed"}}, {"run": {**post()["run"], "outcome": "worked"}},
    {"run": {**post()["run"], "status": "completed", "outcome": "passed"}}, {"run": {**post()["run"], "run_timeout": float("nan")}},
    {"run": {**post()["run"], "job_repo": "javascript:alert(1)"}}, {"run": {**post()["run"], "started": 1e12}}])
def test_anything_but_the_exact_fields_is_refused(tmp_path, change):
    with pytest.raises(ValueError):
        q.store(tmp_path / "s.db", {**post(), **change}, 1000.0)
    assert q.recent(tmp_path / "s.db") == {"status": "ok", "runs": []}


def test_a_store_that_cannot_be_read_is_not_an_empty_one(tmp_path):
    path = tmp_path / "s.db"
    empty = {"status": "ok", "steps": [], "truncated": False}
    assert q.recent(path) == {"status": "ok", "runs": []} and q.recent_steps(path) == empty and not path.exists()
    with closing(sqlite3.connect(path)) as db:                   # a ledger that has had no report yet
        db.execute("CREATE TABLE tasks (x)")
        db.commit()
    assert q.recent_steps(path) == empty
    path.write_bytes(b"not a database, whatever its name says" * 40)
    assert q.recent(path) == q.recent_steps(path) == q.one_run(path, "r") == {"status": "unavailable"}


def test_a_long_run_s_steps_stay_reachable_after_many_others(tmp_path, monkeypatch):
    path = tmp_path / "s.db"
    with q.reporting(ENV, 0, Server(path)):
        for i in range(120):                                     # more than two posts can carry
            q.update("Working", str(i))
    monkeypatch.setattr(q, "LATEST_STEPS", 10)
    latest = q.recent_steps(path)
    assert latest["truncated"] and len(latest["steps"]) == 10
    whole = q.one_run(path, "10-2-qa")
    assert len(whole["steps"]) == 122 and not whole["truncated"] and whole["run"]["outcome"] == "worked"
    assert q.one_run(path, "none")["run"] is None


def test_the_screen_has_words_for_exactly_the_outcomes_there_are():
    page = (Path(__file__).parents[1] / "runtime" / "tower_assets" / "jarvis.js").read_text()
    for name, codes in (("QA_LANE_ENDS", q.LANE_OUTCOMES), ("QA_RUN_ENDS", q.RUN_OUTCOMES)):
        block = page.split(f"const {name} = {{", 1)[1].split("};", 1)[0]
        assert set(re.findall(r"(?:^|[,{]\s*)([a-z_]+): ", block, re.M)) == codes
    good = re.findall(r"([a-z_]+): \[\"[^\"]+\", \"good\"\]", page.split("const QA_LANE_ENDS = {", 1)[1].split("};", 1)[0])
    assert set(good) == {"passed", "already_passed"}         # nothing else may look like a pass


def test_each_lane_names_the_ai_on_it_until_its_stage_ends(tmp_path):
    path, server = tmp_path / "s.db", None
    grok = SimpleNamespace(timeout=120, vendor="x-ai")
    server = Server(path)
    with q.reporting(ENV, 3000, server):
        with q.lane("o/r", 3, "1") as part:
            q.update("Review", "Waiting for a model’s reply", grok)
            q.update("Review", "Reading its answer")             # same stage: still the same AI
            part.end("part_done")
        with q.lane("o/r", 4):
            q.update("Review", "Waiting for a model’s reply", grok)
            q.update("Waiting", "For tests")                     # the next stage is nobody's until it is said
        with q.lane("o/r", 5):
            q.update("Review", "", SimpleNamespace(timeout=1, vendor="<b>not a name</b>"))
    lanes = {x["pr"]: x["vendor"] for x in only_run(path)["lanes"]}
    assert lanes == {3: "x-ai", 4: "", 5: ""} and server.posts[-1]["v"] == 3
    steps = q.recent_steps(path)["steps"]
    assert {x["vendor"] for x in steps if x["pr"] == 3} == {"x-ai"}


def test_a_run_from_the_version_before_is_still_kept(tmp_path):
    lane = {"repo": "o/r", "pr": 1, "part": "", "started": 1000.0, "stage_started": 1000.0, "stage": "Review", "reason": "", "status": "running", "outcome": "", "wait_timeout": 0, "request_timeout": 0, "rev": 1}
    q.store(tmp_path / "s.db", {**post(), "lanes": [lane]}, 1000.0)
    assert only_run(tmp_path / "s.db")["lanes"][0]["vendor"] == ""
    for bad in ({**post(), "v": 3, "lanes": [lane]}, {**post(), "v": 3, "lanes": [{**lane, "vendor": "a b", "vendor_started": 1000.0}]}):
        with pytest.raises(ValueError):
            q.store(tmp_path / "s.db", bad, 1000.0)
    q.store(tmp_path / "s.db", {**post(seq=2), "v": 3, "lanes": [{**lane, "vendor": "a-b", "vendor_started": 1000.0, "rev": 2}]}, 1000.0)
    assert only_run(tmp_path / "s.db")["lanes"][0]["vendor"] == "a-b"


def test_a_big_agent_team_is_never_listed_as_qa(tmp_path):
    path = tmp_path / "s.db"
    with q.reporting(ENV, 3300, Server(path), team="2"):
        with q.lane("o/r", 7, "s1") as part:
            q.update("Build", "Writing and testing the code", vendor="openai")
            part.end("part_done")
    assert q.recent(path)["runs"] == [] and q.recent_steps(path)["steps"] == []
    got = q.recent_teams(path)
    assert got["runs"][0]["run_id"].startswith("team-") and got["runs"][0]["lanes"][0]["vendor"] == "openai" and got["steps"]


def test_a_server_from_before_gets_the_same_report_as_it_knows_it_and_loses_nothing(tmp_path):
    path, posts = tmp_path / "s.db", []

    def old(method, url, headers, body, timeout):
        data = json.loads(body)
        posts.append(data["v"])
        if data["v"] != 2:
            return 400, b"{}"
        q.store(path, data)
        return 200, b"{}"
    with q.reporting(ENV, 3000, old):
        with q.lane("o/r", 3) as one:
            q.update("Review", "Waiting for a model’s reply", SimpleNamespace(timeout=1, vendor="x-ai"))
            one.end("passed")
    got = only_run(path)
    assert posts[0] == 3 and set(posts[1:]) == {2} and got["dropped"] == 0 and got["status"] == "completed"
    assert got["lanes"][0]["outcome"] == "passed" and got["lanes"][0]["vendor"] == ""


def test_an_ai_that_takes_over_is_not_given_the_time_of_the_one_before(monkeypatch):
    reporter, clock = q.Reporter({}), [1000.0]
    monkeypatch.setattr(q.time, "time", lambda: clock[0])
    for at, vendor in ((1000.0, "x-ai"), (1060.0, "openai"), (1090.0, None)):
        clock[0] = at
        reporter.on = True
        reporter.update(("o/r", 1, ""), "Review", str(at), None, vendor)
    lane = reporter.lanes[("o/r", 1, "")]
    assert (lane["stage_started"], lane["vendor_started"], lane["vendor"]) == (1000.0, 1060.0, "openai")


def test_a_running_team_is_listed_however_many_ended_after_it(tmp_path):
    path, now = tmp_path / "s.db", time.time()
    q.store(path, post("team-live", at=now - 30), now - 30)
    for n in range(q.RUNS + 5):
        q.store(path, post(f"team-{n}", at=now, status="completed", outcome="worked"), now)
    runs = q.recent_teams(path)["runs"]
    assert "team-live" in [r["run_id"] for r in runs] and len(runs) == q.RUNS + 1


def test_every_running_team_is_listed_even_when_there_are_very_many(tmp_path, monkeypatch):
    monkeypatch.setattr(q, "RUNS", 3)
    path, now = tmp_path / "s.db", time.time()
    for n in range(520):
        q.store(path, post(f"team-live-{n}", at=now - 30), now - 30)
    for n in range(5):
        q.store(path, post(f"team-{n}", at=now, status="completed", outcome="worked"), now)
    assert sum(r["run_id"].startswith("team-live-") for r in q.recent_teams(path)["runs"]) == 520


def test_a_report_refused_in_both_versions_does_not_cost_the_later_ones_their_ai(tmp_path):
    path, posts = tmp_path / "s.db", []

    def server(method, url, headers, body, timeout):
        data = json.loads(body)
        posts.append(data["v"])
        if len(posts) <= 2:
            return 400, b"{}"
        q.store(path, data)
        return 200, b"{}"
    reporter = q.Reporter(ENV, 3000, server)
    assert not reporter._post() and posts == [3, 2]
    reporter.update(("o/r", 3, ""), "Review", "", None, "x-ai")
    assert reporter._post() and posts == [3, 2, 3]
    assert only_run(path)["lanes"][0]["vendor"] == "x-ai"
