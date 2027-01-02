"""Starting the agents on a connected repository by asking (runtime/jarvis_jobs.py). One synthetic
GitHub carries the whole way, from the words to the signed record that the real runner reads.

Keeps FB-G: nothing is sent, and nothing can be spent, before the operator confirms one job that
names the issue and the most it can cost; what is sent is what was shown; a person merges.
"""
import json
import re

import pytest

from runtime import jarvis_jobs as jj
from runtime import mission_records as mr
from runtime import mission_run
from runtime.jarvis_commands import respond
from runtime.jarvis_missions import JOB_CHANGED, MissionsError
from tests.test_jarvis import make_jarvis
from tests.test_missions_runner import RULES, RULESET, issue
from tests.test_qa_deploy import ADMIN, KEY, LAB, REPO, GitHub, World, pem  # noqa: F401  fixture


class Repo(GitHub):
    """The pretend GitHub of test_qa_deploy, with issues and a branch that agents may build for."""

    def __init__(self):
        super().__init__()
        self.issues = {n: dict(issue(n), labels=[{"name": "agent-task"}, {"name": "ready"}]) for n in (12, 14)}
        self.issues[20] = issue(20)                                   # open, and not marked ready
        self.rules = RULES

    def answer(self, method, path, query, data):
        rest = path.removeprefix(f"/repos/{REPO}")
        first = "page=" not in query or re.search(r"(?:^|&)page=1(?:&|$)", query)
        if rest == "/issues":
            return list(self.issues.values()) if first else []
        if m := re.fullmatch(r"/issues/(\d+)", rest):
            return self.issues.get(int(m[1]))
        if path in RULESET:
            return RULESET[path]
        fixed = {"/rules/branches/main": self.rules, "/branches": [{"name": "main"}], "/languages": {"Python": 1},
                 "/branches/main": {"protected": True, "commit": {"sha": "a" * 40}},
                 "/labels": [{"name": n} for n in ("agent-task", "ready", "hold", "building")],
                 "/git/trees/main": {"tree": [{"type": "blob", "path": ".github/workflows/ci.yml"}]},
                 "/contents/AGENTS.md": "Rules for agents."}
        return fixed[rest] if rest in fixed else super().answer(method, path, query, data)


@pytest.fixture
def world(tmp_path, pem):  # noqa: F811
    w = World(tmp_path, pem, Repo())
    w.missions.executor = mr.MissionPublisher(w.gh, LAB, 5, KEY, "tok-secret")
    w.missions.set_project(7, REPO, {"enabled": True, "weekly_usd": 30, "test_command": "pytest"}, "op")
    return w


@pytest.fixture
def jarvis(tmp_path, world):
    j, _ = make_jarvis(tmp_path)
    j.missions = world.missions
    return j


def ask(j, text, can_write=True):
    return respond(j, text, {}, can_write=can_write, owner="me")


def confirm(j, res):
    return j.execute(res["proposal"]["token"], owner="me")


def records(world):
    return list(mr.read(world.gh.orders, KEY, {ADMIN}).values())


@pytest.mark.parametrize("text, do, name, number", [
    ("work on issue 12 of acme/app", "one", "acme/app", 12),
    ("please build issue #12 in Caliber, at most $5", "one", "Caliber", 12),
    ("can you have the agents fix issue twelve on the caliber app repository", "one", "caliber app", 12),
    ("start issue 12 on acme/app with a limit of $4", "one", "acme/app", 12),
    ("work on acme/app#12", "one", "acme/app", 12),
    ("work on Caliber issue 12", "one", "Caliber", 12),
    ("work on issues 12 and 14 of acme/app", "several", "acme/app", None),
    ("work on pull request 3 of acme/app", "pull", "acme/app", 3),
    ("start the next job on acme/app", "next", "acme/app", None),
    ("start work on Caliber", "next", "Caliber", None),
    ("put the agents on acme/app", "next", "acme/app", None),
    ("stop the job on acme/app", "stop", "acme/app", None),
    ("stop working on issue 12 of acme/app", "stop", "acme/app", 12),
    ("pause work on Caliber", "stop", "Caliber", None),
    ("how is the job on Caliber going?", "status", "Caliber", None),
    ("what's the status of the work on acme/app", "status", "acme/app", None),
    ("create a task on acme/app: add dark mode", "new", "acme/app", None),
    ("add dark mode to acme/app", "new", "acme/app", None),
])
def test_what_is_asked_for(text, do, name, number):
    asked = jj.understood(text)
    assert (asked["do"], asked["name"], asked.get("number")) == (do, name, number)


@pytest.mark.parametrize("text", [
    "don't work on issue 12 of acme/app", "should I start work on acme/app", "yesterday we had to work on issue 12 of acme/app",
    "pause #12", "work on #34", "start the tour", "what are the agents working on", "do issue 12 for $5",
    "create a task: document the work on acme/app", "run QA on pull request 12 of acme/app", "what is QA doing on acme/app?",
])
def test_what_is_not_about_a_job_is_left_alone(text):
    assert jj.understood(text) is None


def test_one_job_is_proposed_sent_on_yes_and_accepted_by_the_runner(jarvis, world):
    res = ask(jarvis, "work on issue 12 of the acme app repository")
    assert all(s in res["reply"] for s in ("acme/app: issue 12, “Task 12”", "at most $15", "$30 a week", "you merge"))
    assert res["proposal"] and not world.gh.orders and world.missions.status()["missions"] == []   # nothing sent or stored
    assert all(method == "GET" or path.endswith("/access_tokens") for method, path in world.gh.sent)
    done = confirm(jarvis, res)
    assert done["ok"] and "issue 12 on acme/app" in done["message"]
    [rec] = records(world)
    assert (rec["repository"], rec["base_branch"], rec["weekly_usd"], rec["checks"]) == (REPO, "main", 30, ["tests"])
    assert [(t["issue"], t["cap_usd"]) for t in rec["tasks"]] == [(12, 15)]
    cfg = world.orders().cfg
    found = mission_run.discover(cfg, world.orders().reader, app_factory=lambda: world.app)
    assert [(t["issue"], t["repository"]) for t in found] == [(12, REPO)]
    with pytest.raises(PermissionError):
        confirm(jarvis, res)                                          # one yes, one job
    logged = json.dumps([e for e in jarvis.events.after(0) if e["kind"].startswith("command.")])
    assert "Start a job" in logged and "acme" not in logged           # the shared stream never says where


def test_the_next_job_is_the_first_ready_one_that_is_not_running(jarvis, world):
    assert confirm(jarvis, ask(jarvis, "start the next job on acme/app"))["ok"]
    res = ask(jarvis, "start the next job on acme/app")
    assert "is issue 14" in res["reply"] and confirm(jarvis, res)["ok"]
    assert sorted(t["issue"] for r in records(world) for t in r["tasks"]) == [12, 14]
    res = ask(jarvis, "start the next job on acme/app")
    assert "already running" in res["reply"] and not res["proposal"]


def test_the_same_issue_is_never_started_twice(jarvis, world):
    first, second = ask(jarvis, "work on issue 12 of acme/app"), ask(jarvis, "work on issue 12 of acme/app")
    assert confirm(jarvis, first)["ok"]
    done = confirm(jarvis, second)
    assert not done["ok"] and "already running" in done["message"] and len(world.gh.orders) == 1
    assert not ask(jarvis, "work on issue 12 of acme/app")["proposal"]


@pytest.mark.parametrize("change", [
    lambda w: w.gh.issues[12].update(body="do something else"),
    lambda w: w.gh.issues[12].update(title="Another title"),
    lambda w: w.missions.set_project(7, REPO, {"weekly_usd": 500}, "op"),
    lambda w: w.missions.set_project(7, REPO, {"test_command": "make other"}, "op"),
])
def test_what_changed_since_the_question_is_not_started(jarvis, world, change):
    res = ask(jarvis, "work on issue 12 of acme/app")
    change(world)
    done = confirm(jarvis, res)
    assert not done["ok"] and JOB_CHANGED in done["message"] and not world.gh.orders
    assert [m["state"] for m in world.missions.status()["missions"]] == ["stopped"]       # nothing half-made is left


def test_an_issue_held_after_the_question_is_not_started(jarvis, world):
    res = ask(jarvis, "work on issue 12 of acme/app")
    world.gh.issues[12]["labels"].append({"name": "hold"})
    done = confirm(jarvis, res)
    assert not done["ok"] and "hold" in done["message"] and not world.gh.orders


def test_a_limit_can_be_lowered_and_never_raised(jarvis, world):
    res = ask(jarvis, "work on issue 12 of acme/app, at most $4")
    assert "at most $4" in res["reply"] and confirm(jarvis, res)["ok"]
    assert records(world)[0]["tasks"][0]["cap_usd"] == 4
    assert world.missions.get(7, records(world)[0]["mission"])["estimate"]["max_usd"] == 4
    res = ask(jarvis, "work on issue 14 of acme/app, at most $90")
    assert "$90 is above the most one job may spend, so it stays at $15" in res["reply"]
    assert res["proposal"] and confirm(jarvis, res)["ok"] and records(world)[1]["tasks"][0]["cap_usd"] == 15
    for text in ("at most fifty cents", "at most $3 or $4", "at most $0", "up to $10 a week"):
        res = ask(jarvis, f"work on issue 20 of acme/app, {text}")
        assert not res["proposal"], text


@pytest.mark.parametrize("break_it, says", [
    (lambda w: w.missions.set_project(7, REPO, {"enabled": False}, "op"), "isn't switched on"),
    (lambda w: w.missions.set_project(7, REPO, {"paused": True}, "op"), "paused"),
    (lambda w: w.missions.set_project(7, REPO, {"weekly_usd": None}, "op"), "weekly budget"),
    (lambda w: setattr(w.gh, "rules", []), "Which branch"),
    (lambda w: w.gh.issues[12]["labels"].append({"name": "hold"}), "hold"),
    (lambda w: w.gh.issues[12].update(labels=[{"name": "building"}]), "already being built"),
    (lambda w: w.gh.issues[12].update(state="closed"), "not open"),
    (lambda w: w.gh.issues[12].update(author_association="NONE"), "outside the repository"),
    (lambda w: w.gh.issues[12].update(user={"id": 5, "login": "x[bot]", "type": "Bot"}), "opened by a bot"),
    (lambda w: w.gh.issues.pop(12), "can't find issue 12"),
    (lambda w: setattr(w.missions, "executor", None), "runner isn't switched on"),
    (lambda w: setattr(w.gh, "down", True), "didn't answer"),
])
def test_every_check_of_go_applies_and_says_why(jarvis, world, break_it, says):
    break_it(world)
    res = ask(jarvis, "work on issue 12 of acme/app")
    assert says in res["reply"] and not res["proposal"] and not world.gh.orders
    assert world.missions.status()["missions"] == []


def test_the_kill_switch_stops_a_job_when_asked_and_when_confirmed(jarvis, world, monkeypatch):
    res = ask(jarvis, "work on issue 12 of acme/app")
    monkeypatch.setattr(jarvis, "stop_switch", lambda: {"on": True, "told GitHub": "confirmed"})
    assert not confirm(jarvis, res)["ok"] and not world.gh.orders
    asked = ask(jarvis, "work on issue 12 of acme/app")
    assert "kill switch is on" in asked["reply"] and not asked["proposal"]


def test_an_issue_named_by_the_operator_needs_no_ready_label(jarvis, world):
    res = ask(jarvis, "work on issue 20 of acme/app")
    assert res["proposal"] and confirm(jarvis, res)["ok"] and records(world)[0]["tasks"][0]["issue"] == 20


def test_stopping_is_confirmed_and_reaches_the_runner(jarvis, world):
    assert "No job is running" in ask(jarvis, "stop the job on acme/app")["reply"]
    confirm(jarvis, ask(jarvis, "work on issue 12 of acme/app"))
    res = ask(jarvis, "stop the job on acme/app")
    assert "issue 12" in res["reply"] and not records(world)[0]["stopped"]
    assert confirm(jarvis, res)["ok"] and records(world)[0]["stopped"]
    assert "No job is running" in ask(jarvis, "how is the job on acme/app going?")["reply"]
    assert confirm(jarvis, ask(jarvis, "work on issue 12 of acme/app"))["ok"]              # and it can start afresh


def test_how_a_job_is_going(jarvis, world):
    confirm(jarvis, ask(jarvis, "work on issue 12 of acme/app"))
    assert "Issue 12: Building the change" in ask(jarvis, "how is the job on acme/app going?")["reply"]
    world.gh.issues[12]["state"] = "closed"
    assert "is done" in ask(jarvis, "how is the job on acme/app going?")["reply"]


def test_a_mission_planned_in_words_goes_on_to_its_start(jarvis, world):
    res = ask(jarvis, "plan a mission on acme/app: build the next feature")
    assert "builds issues 12 and 14" in res["reply"] and "at most $30" in res["reply"] and not world.gh.orders
    assert confirm(jarvis, res)["ok"] and [t["issue"] for t in records(world)[0]["tasks"]] == [12, 14]
    world.missions.set_project(7, REPO, {"weekly_usd": None}, "op")
    world.gh.issues[30] = dict(issue(30), labels=[{"name": "agent-task"}, {"name": "ready"}])
    res = ask(jarvis, "plan a mission on acme/app: build the next feature")
    assert "can't start yet" in res["reply"] and "weekly budget" in res["reply"] and not res["proposal"]


def test_new_work_is_never_written_anywhere(jarvis, world):
    for text in ("create a task on acme/app: add dark mode", "add dark mode to acme/app", "start a task for app: add dark mode"):
        res = ask(jarvis, text)
        assert "can't write one on acme/app" in res["reply"] and not res["proposal"], text
    res = ask(jarvis, "create a task: add a dark mode to the app")       # no repository named: one of our own, as before
    assert "can't write one" not in res["reply"]


def test_other_sentences_and_other_people_are_answered_as_before(jarvis, world):
    for text in ("start work on the payroll page", "how is the work on the website going?", "work on issue 34 of ledgerslab"):
        assert "acme" not in ask(jarvis, text)["reply"] and not ask(jarvis, text)["proposal"], text
    res = ask(jarvis, "work on issue 12 of acme/app", can_write=False)
    assert "signed in as the administrator" in res["reply"] and not res["proposal"]
    assert ask(jarvis, "work on issue 12 of acme/other", can_write=False)["reply"] == res["reply"]    # says nothing of what is connected
    res = ask(jarvis, "work on issue 12 of acme/other")
    assert "doesn't share" in res["reply"] and not res["proposal"]


def test_a_customer_cannot_confirm_a_job(jarvis, world):
    res = ask(jarvis, "work on issue 12 of acme/app")
    with pytest.raises(PermissionError):
        jarvis.execute(res["proposal"]["token"], owner="me", customer_qa=object())
    assert not world.gh.orders


def test_a_send_that_failed_is_withdrawn_and_reported(jarvis, world):
    res = ask(jarvis, "work on issue 12 of acme/app")
    world.missions.executor = type("P", (), {"publish": staticmethod(lambda record: (_ for _ in ()).throw(RuntimeError("down")))})()
    done = confirm(jarvis, res)
    assert not done["ok"] and "may have reached the runner" in done["message"]
    assert not ask(jarvis, "work on issue 12 of acme/app")["proposal"]   # until it is stopped, it may be running
    with pytest.raises(MissionsError):
        world.missions.offer_job(7, REPO, 12)
