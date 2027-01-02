"""What the Live screen takes from the state (runtime/tower_assets/live.js), run in Node as it is served."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).parent.parent / "runtime" / "tower_assets"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")
NOW = 1_800_000_000
HELP = """const L = require("./live.js"), V = {"x-ai": "xai", xai: "xai", google: "google", openai: "openai", anthropic: "anthropic"};
const o = {read: 3, project: "", vendorOf: (a) => V[String(a.vendor || "").replace("peer-", "")] || null, vendorName: (v) => v, qaEnd: (c) => ({passed: ["Review passed", "good"], fix_pushed: ["Fix pushed, not reviewed yet", ""]}[c] || ["Ended", "warn"]), stepOf: () => 1, ago: () => "2 min ago"};
"""
PROJECTS = [{"name": "Lab", "repository": "o/lab", "status": "connected", "actions": "ok", "fetched_at": 1}, {"name": "Caliber", "repository": "o/caliber", "status": "connected", "actions": "ok", "fetched_at": 1}]


def node(code):
    out = subprocess.run(["node", "-e", HELP + code], cwd=ASSETS, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def read(state=None, **options):
    whole = {"projects": PROJECTS, "tasks": [], "runs": [], "qa_progress": {"status": "ok", "receiving": True, "runs": []},
             "team_progress": {"status": "ok", "receiving": True, "runs": [], "steps": []}, "qa_events": {"status": "ok", "receiving": True, "steps": []}, **(state or {})}
    return node(f"console.log(JSON.stringify(L.read({json.dumps(whole)}, {{...o, now: {NOW}, ...{json.dumps(options)}}})))")


def lane(**x):
    return {"repo": "o/caliber", "pr": 12, "part": "", "vendor": "", "stage": "Review", "reason": "Waiting for a reply", "status": "running", "outcome": "", "started": NOW - 60, "stage_started": NOW - 50, **x}


def run(*lanes, ago=5, run_id="77-1-qa", **x):
    return {"run_id": run_id, "status": "running", "received": NOW - ago, "started": NOW - 100, "stage": "Working", "job_id": run_id.split("-")[0], "job_repo": "o/lab", "lanes": list(lanes), **x}


def qa(*runs):
    return {"qa_progress": {"status": "ok", "receiving": True, "runs": list(runs)}}


def task(n, **x):
    return {"number": n, "title": "Explain", "project": "Lab", "status": "building", "journal": [], "job": None, "phase": {}, **x}


def test_one_shared_review_is_one_job_with_every_agent_and_its_part():
    got = read(qa(run(lane(), lane(part="2", vendor="google"), lane(part="1", vendor="x-ai"), lane(part="fit", vendor="openai", status="ended"), lane(pr=13, stage="Fix", vendor="openai"))))
    shared, fix = sorted(got["jobs"], key=lambda j: j["number"])
    assert [(m["vendor"], m["part"], m["over"]) for m in shared["team"]] == [("xai", "Part 1", False), ("google", "Part 2", False), ("openai", "Across all parts", True)]
    assert shared["joins"] and fix["kind"] == "QA fix" and got["agents"] == 3 and got["projects"] == ["Caliber", "Lab"] and got["sure"]


def test_silence_waiting_and_an_unnamed_ai_are_each_told_apart():
    got = read(qa(run(lane(), ago=61), run(lane(pr=14, stage="Waiting"), lane(pr=15), run_id="78-1-qa"), run(lane(pr=16), ago=4000, run_id="79-1-qa")))
    assert [j["number"] for j in got["jobs"]] == [15] and got["agents"] == 0 and got["jobs"][0]["team"][0]["vendor"] is None
    assert [j["number"] for j in got["lost"]] == [12] and [w["title"] for w in got["waiting"]] == ["QA on Caliber, 14"]


def test_tasks_other_jobs_and_a_job_already_reporting_are_counted_once():
    runs = [{"id": "a", "workflow": "ledgerslab", "name": "qa", "status": "in_progress", "run": 77, "issue": None, "project": "Lab"},
            {"id": "b", "workflow": "ledgerslab", "name": "discover", "status": "in_progress", "run": 80, "issue": None, "project": "Lab"},
            {"id": "c", "workflow": "missions", "name": "work (1)", "status": "in_progress", "run": 81, "issue": None, "project": "Lab", "step": "Plan"},
            {"id": "d", "workflow": "bench", "name": "bench", "status": "queued", "run": 82, "issue": None, "project": "Lab"}]
    tasks = [task(1, phase={"state": "working", "function": "redteam", "peer": "peer-xai", "since": NOW - 9}), task(2, job={"status": "in_progress", "started": NOW - 5, "step": "Checkout"}),
             task(3, job={"status": "queued"}), task(4, status="merged", phase={"state": "working", "function": "build"})]
    got = read({**qa(run(lane())), "runs": runs, "tasks": tasks})

    kinds = {j["id"]: j["kind"] for j in got["jobs"]}
    assert kinds["run:c"] == "Mission" and len(got["jobs"]) == len(kinds) == 4
    assert set(kinds.values()) >= {"QA", "Red team", "Task"} and "run:b" not in kinds and "run:a" not in kinds and "task:Lab#4" not in kinds
    assert {w["id"] for w in got["waiting"]} == {"task:Lab#3", "run:d"}


def test_a_big_team_is_its_own_task_with_a_row_for_each_part():
    team = {"team_progress": {"status": "ok", "receiving": True, "steps": [], "runs": [run(lane(repo="o/lab", pr=1, part="s1", vendor="xai", stage="Build"), run_id="team-1"), run(lane(repo="o/lab", pr=1, part="s2", vendor="openai", stage="Build"), run_id="team-2")]}}
    got = read({**team, "tasks": [task(1, phase={"state": "working", "function": "build", "peer": "peer-openai"})]})
    (job,) = got["jobs"]
    assert job["title"] == "1 Explain" and [(m["vendor"], m["part"]) for m in job["team"]] == [("xai", "Item 1"), ("openai", "Item 2")] and job["kind"] == "Build"


@pytest.mark.parametrize("state, options", [
    ({"projects": [{**PROJECTS[0], "actions": "unavailable"}]}, {}), ({"projects": [{**PROJECTS[0], "fetched_at": None}]}, {}), ({"qa_progress": {"status": "sign_in"}}, {}), ({"qa_progress": {"status": "unavailable"}}, {}),
    ({"qa_progress": {"status": "ok", "receiving": False, "runs": []}}, {}), ({"qa_progress": None}, {}), ({"stale": True}, {}), ({}, {"read": 90})])
def test_what_could_not_be_read_makes_nothing_running_unsure(state, options):
    got = read(state, **options)
    assert not got["jobs"] and not got["sure"] and len(got["notes"]) == 1
    assert read()["sure"]


def test_finished_work_is_told_once_and_a_fix_is_not_a_pass():
    end = {"status": "ended", "repo": "o/caliber", "pr": 12, "part": "", "vendor": "xai", "run_id": "1"}
    steps = [{**end, "outcome": "fix_pushed", "at": NOW - 10}, {**end, "outcome": "passed", "at": NOW - 20}, {**end, "pr": 13, "outcome": "ci", "at": NOW - 5}, {**end, "pr": 14, "outcome": "passed", "at": NOW - 90000}, {**end, "pr": 15, "part": "1", "outcome": "part_done", "at": NOW}]
    got = read({"qa_events": {"status": "ok", "receiving": True, "steps": steps}})
    assert [(f["title"], f["tone"]) for f in got["finished"]] == [("QA on Caliber, 12", "")]


def test_the_job_you_just_gave_waits_first_then_leads_the_list():
    asked = {"at": NOW - 5, "repo": "o/caliber", "number": None, "title": "QA on caliber"}
    got = read(asked=asked)
    assert got["waiting"][0]["why"] == "You just asked for this" and not got["jobs"]
    other = task(1, phase={"state": "working", "function": "build", "peer": "peer-xai", "since": NOW - 900})
    got = read({**qa(run(lane())), "tasks": [other]}, asked=asked)
    assert got["projects"][0] == "Caliber" and got["jobs"][0]["mine"] and not got["waiting"]
    assert not any(j["mine"] for j in read(qa(run(lane())), asked={**asked, "at": NOW - 4000})["jobs"])
    assert [j["project"] for j in read({**qa(run(lane())), "tasks": [other]}, project="Lab")["jobs"]] == ["Lab"]


def test_every_thread_reaches_the_globe_and_follows_it():
    got = node("""const p = L.places(1000, 800, 6), t = L.path(0, 300, p, 0, true), q = []; for (let i = 0; i < t.pts.length; i += 4) q.push(Math.hypot(t.pts[i] - p.cx, t.pts[i + 1] - p.cy) / p.R);
      console.log(JSON.stringify({ok: t.pts.every(Number.isFinite), least: Math.min(...q), end: q[q.length - 1], touch: t.touch, ais: p.ais}))""")
    assert got["ok"] and .9 < got["least"] <= got["end"] + .01 < 1 and 0 < got["touch"] < 1 and len(got["ais"]) == 6


SAID = {"Show me what is happening live.": 1, "can I see it live?": 1, "Live": 1, "anything live": 1, "what are you working on now?": 1, "Show me live": 1, "what are the agents doing right now": 1,
        "what is happening": 0, "stop working on 34": 0, "why are you working on 34": 0, "what is happening live with Caliber and why": 0, "open the live map": 0}


def test_the_words_that_open_it():
    got = node(f"""const T = require("./talk.js"); console.log(JSON.stringify({json.dumps(list(SAID))}.map((t) => (T.place(t, {{live: "Live", deploy: "Deploy"}}) || {{}}).to === "live")))""")
    assert got == [bool(x) for x in SAID.values()]


def test_a_silent_team_is_not_running_even_if_its_task_says_so():
    team = {"team_progress": {"status": "ok", "receiving": True, "steps": [], "runs": [run(lane(repo="o/lab", pr=1, part="s1", vendor="xai"), run_id="team-1", ago=90)]}}
    got = read({**team, "tasks": [task(1, phase={"state": "working", "function": "build", "peer": "peer-openai"}, job={"status": "in_progress"})]})
    assert not got["jobs"] and [(x["kind"], x["title"]) for x in got["lost"]] == [("Team", "1 Explain")]


def test_an_unconnected_project_is_named_and_alone_makes_the_count_unknown():
    shut = {"name": "Shut", "repository": "o/shut", "status": "not authorised"}
    both, alone = read({"projects": [*PROJECTS, shut]}), read({"projects": [shut]})
    assert both["sure"] and both["shut"] == ["Shut"] and not alone["sure"]


def test_jobs_that_could_not_all_be_read_make_the_count_unsure():
    assert not read({"projects": [{**PROJECTS[0], "actions_partial": True}]})["sure"]


def test_another_github_job_that_ended_says_only_that():
    runs = [{"id": "b", "workflow": "bench", "name": "bench", "status": "completed", "conclusion": "success", "completed": NOW - 60, "issue": None, "project": "Lab"}]
    assert [(f["title"], f["end"], f["tone"]) for f in read({"runs": runs})["finished"]] == [("Comparing AI models", "Job ended", "")]
