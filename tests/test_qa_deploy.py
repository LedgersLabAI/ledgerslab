"""Deploy QA on any connected repository (docs/qa-deploy.md): connect, choose, limit, deploy,
review, watch, pause, remove. One synthetic GitHub carries the whole way, from the press of
Deploy to the result on the screen; the models are synthetic too. Nothing is sent anywhere.

Keeps FB-G: the operator alone deploys, spending is bounded and confirmed, a person merges.
"""
import json
import re
import time
from pathlib import Path

import pytest

from runtime import qa_deploy as qd
from runtime import qa_deploy_run as run
from runtime import qa_progress
from runtime.budget import BudgetPolicy
from runtime.github_app import AppAuthError, GitHubApp, InstallationClient
from runtime.jarvis import EventLog
from runtime.jarvis_missions import Missions, MissionsError
from runtime.mission_run import MissionConfig
from runtime.tenancy import TenantError, TenantRegistry

ROOT = Path(__file__).parents[1]
# QA stamps its records with the real time, so "this week" has to be this one.
NOW, KEY, SECRET, ADMIN = time.time(), b"k" * 40, b"s" * 40, 42
LAB, REPO, HEAD = "aj/lab", "acme/app", "a" * 40
LAYER = {"AJ_LLM_LAYER_URL": "https://layer.example.com", "AJ_LLM_LAYER_KEY": "layer-key-" + "0" * 30}
PERMS = {"metadata": "read", "contents": "write", "pull_requests": "write", "issues": "write", "checks": "read"}
PASS = json.dumps({"verdict": "pass", "summary": "Checked.", "findings": [], "previous": [], "criteria": []})


def pull(n, head=HEAD, draft=False, fork=False, who="MEMBER", base="main"):
    return {"number": n, "state": "open", "draft": draft, "title": f"Change {n}", "body": "", "updated_at": "2027-01-15T08:00:00Z",
            "author_association": who, "user": {"id": 9, "login": "dev"}, "base": {"ref": base, "repo": {"full_name": REPO}},
            "head": {"sha": head, "ref": f"feature-{n}", "repo": {"full_name": "fork/app" if fork else REPO}}}


class GitHub:
    """Just enough of api.github.com: one App installed on one repository, and the locked issue."""

    def __init__(self, pulls=(), check="tests"):
        self.pulls, self.check, self.perms, self.installed = {p["number"]: p for p in pulls}, check, dict(PERMS), True
        self.orders, self.comments, self.locked, self.down, self.asked = [], {}, True, False, []
        self.sent, self.message = [], "Change\n\nCo-Authored-By: Claude <noreply@anthropic.com>"

    def __call__(self, method, url, headers, body, timeout):
        path, _, query = url.removeprefix("https://api.github.com").partition("?")
        data = json.loads(body) if body else {}
        if method != "GET":
            self.sent.append((method, path))
        if self.down:
            return 503, b"{}"
        found = self.answer(method, path, query, data)
        return (404, b"{}") if found is None else (200, json.dumps(found).encode())

    def answer(self, method, path, query, data):
        page = int(m.group(1)) if (m := re.search(r"(?:^|&)page=(\d+)", query)) else 1
        if path == "/app":
            return {"slug": "quadrahelm"}
        if path == "/app/installations":
            return [{"id": 7, "account": {"login": "acme", "type": "Organization"}, "permissions": self.perms}] if self.installed else []
        if path == "/app/installations/7/access_tokens":
            self.asked.append(data)
            return {"token": "t", "permissions": data["permissions"],
                    **({"repositories": [{"full_name": REPO}]} if data.get("repositories") else {})}
        if path == "/installation/repositories":
            return {"total_count": 1, "repositories": [{"full_name": REPO, "private": True}]}
        if path == f"/repos/{LAB}/issues/5":
            return {"locked": self.locked}
        if path == f"/repos/{LAB}/issues/5/comments":
            if method == "POST":
                self.orders.append({"id": len(self.orders) + 1, "user": {"id": ADMIN}, "body": data["body"]})
                return {}
            return self.orders[(page - 1) * 100:page * 100]
        if path.startswith(f"/repos/{LAB}/issues/comments/") and method == "PATCH":
            self.orders[int(path.rsplit("/", 1)[1]) - 1]["body"] = data["body"]
            return {}
        if not path.startswith(f"/repos/{REPO}"):
            return None
        rest = path.removeprefix(f"/repos/{REPO}")
        if rest == "":
            return {"full_name": REPO, "default_branch": "main", "private": True, "language": "Python"}
        if rest.startswith("/collaborators/"):
            return {"permission": "admin", "user": {"id": 101, "login": rest.split("/")[2]}}
        if rest == "/pulls":
            return list(self.pulls.values()) if page == 1 else []
        if m := re.fullmatch(r"/pulls/(\d+)", rest):
            return {**self.pulls[int(m.group(1))], "commits": 1, "mergeable_state": "clean"}
        if re.fullmatch(r"/pulls/\d+/files", rest):
            return [{"filename": "app.py", "status": "modified", "patch": "@@ -1 +1 @@\n-a = 0\n+a = 1"}] if page == 1 else []
        if re.fullmatch(r"/pulls/\d+/commits", rest):
            return [{"sha": HEAD, "commit": {"message": self.message, "author": {"name": "dev"}}, "author": {"login": "dev"}}] if page == 1 else []
        if m := re.fullmatch(r"/commits/(\w+)/check-runs", rest):
            return {"check_runs": [{"name": self.check, "app": {"slug": "github-actions"}, "head_sha": m.group(1), "status": "completed",
                                    "conclusion": "success", "check_suite": {"id": 1}, "started_at": "t"}] if self.check else []}
        if m := re.fullmatch(r"/issues/(\d+)/comments", rest):
            kept = self.comments.setdefault(int(m.group(1)), [])
            if method == "POST":
                kept.append({"user": {"login": "quadrahelm[bot]", "type": "Bot"}, "body": data["body"]})
                self.pulls[int(m.group(1))]["updated_at"] = f"2027-01-15T08:00:{len(kept) % 60:02}Z"     # as GitHub does
                return {}
            return kept[(page - 1) * 100:page * 100]
        if rest == "/issues":
            return []
        return None


@pytest.fixture(scope="module")
def pem():
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        s.Encoding.PEM, s.PrivateFormat.TraditionalOpenSSL, s.NoEncryption()).decode()


class World:
    def __init__(self, tmp_path, pem, github):
        self.gh, self.tmp, self.pem, self.at = github, tmp_path, pem, NOW
        self.app = GitHubApp("1", pem, github)
        self.events = EventLog(str(tmp_path / "e.db"), clock=lambda: self.at)
        self.missions = Missions(TenantRegistry(":memory:"), str(tmp_path / "t"), app=self.app, events=self.events,
                                 clock=lambda: self.at)
        self.missions.sync("op")
        self.channel = qd.Channel(github, LAB, 5, KEY, "tok-secret", {ADMIN})
        self.host = qd.QADeployments(self.missions, self.channel, [], SECRET, self.events, clock=lambda: self.at)
        self.missions.on_disabled, self.host.sleep = self.host.project_off, lambda s: None
        self.models = []

    def item(self, **kw):
        return {"repository": REPO, "installation": 7, "mode": "review", "base": "main", "check": "tests", "only": None,
                "per_pr_usd": 3, "weekly_usd": 20, "test_command": "", "setup_command": "", **kw}

    def deploy(self, **kw):
        self.at += 1
        item = self.item(**kw)
        return self.host.deploy([item], item["weekly_usd"], "op")

    def layer(self, method, url, headers, body, timeout):
        import base64
        req = json.loads(base64.b64decode(body) if headers.get("X-AJ-Body-Encoding") == "base64" else body)
        self.models.append(req)
        return 200, json.dumps({"text": PASS, "provider": req["providers"][0], "model": "m-1", "cost_usd": 0.01,
                                "usage": {"input_tokens": 100, "output_tokens": 50}}).encode()

    def orders(self):
        cfg = MissionConfig({"LEDGERSLAB_REPOSITORY": LAB, "LEDGERSLAB_MISSIONS_ISSUE": "5", "LEDGERSLAB_CONTROL_KEY": KEY.decode(),
                             "LEDGERSLAB_CONTROL_TRUSTED_IDS": str(ADMIN), "LEDGERSLAB_APP_ID": "1", "LEDGERSLAB_APP_PRIVATE_KEY": self.pem})
        return run.Orders(cfg, InstallationClient("t", {}, self.gh))

    def work(self, env=None, weekly=100.0, halted=lambda: False, **kw):
        return run.run_all({**LAYER, "LEDGERSLAB_REPOSITORY": LAB, **(env or {})}, self.orders(), self.app,
                           policy=share(weekly), secret=SECRET, state=str(self.tmp / f"q{self.at}.db"),
                           halted=halted, transport=self.layer, **kw)


def share(usd):
    return BudgetPolicy(weekly_usd=300.0, agents_weekly_usd=0.0, deployments_weekly_usd=usd)


@pytest.fixture
def world(tmp_path, pem, monkeypatch):
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    for k in ("LEDGERSLAB_CONTROL_DB", "LEDGERSLAB_CONTROL_ISSUE", "LEDGERSLAB_CONTROL_REQUIRED", "LEDGERSLAB_STOP"):
        monkeypatch.delenv(k, raising=False)
    return World(tmp_path, pem, GitHub([pull(3)]))


# ---------------------------------------------------------- the whole way ---

def test_from_deploy_to_a_result_on_the_screen_and_then_paused(world):
    assert world.host.status()["deployments"] == []
    about = world.host.inspect(7, REPO)
    assert about["checks"] == [{"name": "tests", "app": "github-actions"}] and about["base"] == "main"
    assert [p["number"] for p in about["pulls"]] == [3] and about["lacks"] == {"review": [], "fix": []}

    assert world.deploy() == {"sent": [REPO], "failed": []}
    [on] = world.host.status()["deployments"]
    assert on["state"] == "on" and on["problem"] is None and on["weekly_usd"] == 20

    out = world.work()
    assert out[REPO][0]["pr"] == 3 and out[REPO][0]["status"].startswith("reviewed: qa:pass")
    assert world.models and all(c["data_class"] == "code" for c in world.models)
    said = [c["body"] for c in world.gh.comments[3]]
    assert any("qa:pass" in b for b in said)
    [view] = world.host.board()["projects"]
    assert view["pulls"][0]["state"] == "passed" and view["pulls"][0]["cost_usd"] == 0.01

    asked = len(world.models)
    world.at += 1
    world.work()
    assert len(world.models) == asked                    # the same version is never paid for twice
    world.at += 1
    assert world.host.set_state(REPO, "paused", "op")["sent"] == [REPO]
    world.gh.pulls[3]["head"]["sha"] = "b" * 40
    assert world.work() == {} and len(world.models) == asked
    world.at += 1
    world.host.set_state(REPO, "removed", "op")
    assert world.host.status()["deployments"] == []


def test_a_review_only_deployment_never_gets_a_token_that_can_push(world):
    world.deploy()
    world.gh.asked.clear()
    world.work()
    assert world.gh.asked and all(a["permissions"].get("contents") in (None, "read") for a in world.gh.asked)
    assert {p for m, p in world.gh.sent if p.startswith(f"/repos/{REPO}")} == {f"/repos/{REPO}/issues/3/comments"}


def test_one_pull_request_can_be_tried_first(world):
    world.gh.pulls[4] = pull(4, head="c" * 40)
    world.deploy(only=4)
    out = world.work()
    assert [r["pr"] for r in out[REPO]] == [4] and not world.gh.comments.get(3)


def test_the_one_to_try_is_found_however_many_are_open(world):
    """Past the first page of GitHub's list, for the run and for the host that wakes it."""
    world.gh.pulls[4] = {**pull(4, head="c" * 40), "user": {"id": 12, "login": "other"}}     # not on the first page either
    plain = world.gh.answer
    world.gh.answer = lambda method, path, query, data: (
        [pull(3)] if path == f"/repos/{REPO}/pulls" else plain(method, path, query, data))
    world.deploy(only=4)
    assert world.host.due() == {(REPO, 4, "c" * 40, world.at)}
    [row] = world.work()[REPO]
    assert row["pr"] == 4 and row["status"].startswith("reviewed: qa:pass")
    world.gh.pulls[4]["state"] = "closed"
    assert world.host.due() == set()


def as_github_keeps_tokens(monkeypatch, status=403):
    """A token can do only what was granted when it was made, whatever is granted since."""
    real = InstallationClient.get

    def get(self, path):
        if "/check-runs" in path and self.permissions.get("checks") != "read":
            raise AppAuthError(f"GitHub GET returned HTTP {status}", status)
        return real(self, path)
    monkeypatch.setattr(InstallationClient, "get", get)


def test_a_permission_just_allowed_on_github_works_at_the_next_look(world, monkeypatch):
    as_github_keeps_tokens(monkeypatch)
    world.gh.perms.pop("checks")
    assert world.host.inspect(7, REPO)["lacks"]["review"] == ["checks"]
    made = len(world.gh.asked)
    world.gh.perms["checks"] = "read"
    seen = world.host.inspect(7, REPO)                 # at once: neither answer from before is used
    assert seen["lacks"]["review"] == [] and seen["checks"] == [{"name": "tests", "app": "github-actions"}]
    world.host.inspect(7, REPO)
    assert len(world.gh.asked) == made + 1             # and that token is then kept as before
    world.gh.perms.pop("checks")                       # taken away again: said as missing, not as a failure
    assert world.host.inspect(7, REPO)["lacks"]["review"] == ["checks"]


def test_a_repository_without_a_commit_has_no_checks_and_is_no_failure(world, monkeypatch):
    real = InstallationClient.get

    def get(self, path, status=409):
        if "/check-runs" in path:
            raise AppAuthError(f"GitHub GET returned HTTP {status}", status)
        return real(self, path)
    monkeypatch.setattr(InstallationClient, "get", get)
    with pytest.raises(AppAuthError):                  # with a pull request open, it is a failure
        world.host.inspect(7, REPO)
    world.gh.pulls.clear()
    seen = world.host.inspect(7, REPO)
    assert seen["checks"] == [] and seen["pulls"] == []
    for status in (403, 404, 422):                     # refused or missing is never shown as empty
        monkeypatch.setattr(InstallationClient, "get", lambda self, path, status=status: [] if "/commits?" in path else get(self, path, status))
        with pytest.raises(AppAuthError):
            world.host.inspect(7, REPO)

    def no_commits(self, path):                        # a branch that isn't there, in a repository without a commit
        if "/commits?" in path:
            raise AppAuthError("GitHub GET returned HTTP 409", 409)
        return get(self, path, 422)
    monkeypatch.setattr(InstallationClient, "get", no_commits)
    assert world.host.inspect(7, REPO)["checks"] == []


def test_a_change_to_what_was_shown_names_one_repository(world):
    with pytest.raises(qd.DeployError, match="Name the repository"):
        world.host.set_state(None, "on", "me", 1.0)


def test_a_later_page_of_authors_is_read_too():
    class Many:
        base = "/repos/" + REPO

        def get(self, path):
            if path.endswith("&page=1"):
                return [pull(n) for n in range(1, 101)]
            return [{**pull(101), "user": {"id": 77}}]
    assert run.trusted_authors(Many(), REPO, "main") == {9, 77}


def test_without_automatic_tests_it_reviews_and_says_nothing_was_tested(world):
    world.gh.check = ""
    assert world.host.inspect(7, REPO)["checks"] == []
    world.deploy(check="")
    world.work()
    sent = world.models[0]["messages"][0]["content"]
    assert "NO TEST CHECK IS SET" in sent and "REQUIRED CI CHECK" not in sent
    verdict = next(c["body"] for c in world.gh.comments[3] if "Verdict" in c["body"])
    assert "QA saw no test result" in verdict and "passed" not in verdict.split("\n")[2]


def test_a_change_that_names_no_ai_is_reviewed_and_left_to_a_person(world):
    """Nobody can prove the reviewer didn't write it, so a clean review is advice, as everywhere in QA."""
    world.gh.message = "Change"
    world.deploy()
    assert "a person decides" in world.work()[REPO][0]["status"]
    assert world.host.board()["projects"][0]["pulls"][0]["state"] == "advisory"


def test_only_branches_of_the_repository_by_its_own_people(world):
    world.gh.pulls = {1: pull(1, fork=True), 2: pull(2, who="NONE"), 5: pull(5, draft=True)}
    world.deploy()
    out = world.work()
    assert world.models == [] and all("not reviewed" in r["status"] for r in out[REPO])
    about = world.host.inspect(7, REPO)
    assert [p["number"] for p in about["pulls"]] == [2] and about["skipped"] == 2


# ---------------------------------------------------------------- the money ---

def test_deploy_needs_a_yes_to_the_exact_weekly_total(world):
    for said in (None, True, 19, 200, "20", 20.004, 19.996, float("nan"), float("inf"), 1e308, 10 ** 400, -20):
        with pytest.raises(qd.DeployError, match="20.00"):
            world.host.deploy([world.item()], said, "op")
    assert world.gh.orders == []


def test_cents_added_up_are_still_the_same_total(world):
    world.missions.registry.authorise = lambda *a: None
    world.host._granted = lambda iid: PERMS
    items = [world.item(repository="acme/a", per_pr_usd=0.1, weekly_usd=0.1), world.item(repository="acme/b", per_pr_usd=0.2, weekly_usd=0.2)]
    assert world.host.deploy(items, 0.1 + 0.2, "op")["sent"] == ["acme/a", "acme/b"]     # 0.30000000000000004


def test_the_limit_of_one_pull_request_binds_by_itself(world):
    world.deploy(per_pr_usd=0.01, weekly_usd=20)          # both weekly limits have plenty of room
    assert world.work(weekly=100.0)[REPO][0]["status"] == "a person decides (limit)" and world.models == []
    world.deploy(per_pr_usd=3, weekly_usd=20)
    world.at += 1
    world.gh.pulls[3]["head"]["sha"] = "b" * 40           # at its limit it waits for a person, or a new version
    world.work(weekly=100.0)
    assert world.models


def test_a_run_that_broke_off_after_it_paid_counts_what_it_had_reserved(world):
    """The signed reservation is posted before the paid call, so what was spent is never lost."""
    world.deploy(per_pr_usd=3, weekly_usd=20)
    plain, died = world.gh.answer, []

    def answer(method, path, query, data):
        if world.models and method == "POST" and path.startswith(f"/repos/{REPO}"):
            died.append(path)
            raise KeyboardInterrupt                       # the machine is lost before any result is written
        return plain(method, path, query, data)
    world.gh.answer = answer
    with pytest.raises(KeyboardInterrupt):
        world.work()
    world.gh.answer = plain
    spent, _ = run.spent_this_week(world.app, world.orders().now().values(), "quadrahelm[bot]", SECRET, world.at)
    assert died and spent[REPO] == 3.0


@pytest.mark.parametrize("bad", [{"weekly_usd": 0}, {"weekly_usd": 1001}, {"per_pr_usd": 11}, {"per_pr_usd": 5, "weekly_usd": 4},
                                 {"weekly_usd": float("nan")}, {"per_pr_usd": 0.004}, {"weekly_usd": 20.001}, {"weekly_usd": True}, {"mode": "merge"}, {"base": "../x"},
                                 {"mode": "fix"}, {"only": 0}, {"test_command": "a\nb"}, {"check_app": "Bad App"}])
def test_an_order_out_of_range_is_refused_and_nothing_is_sent(world, bad):
    with pytest.raises(qd.DeployError):
        world.host.deploy([world.item(**bad)], bad.get("weekly_usd", 20), "op")
    assert world.gh.orders == []


def test_the_weekly_limits_hold_across_runs_and_for_all_deployments_together(world):
    world.deploy(per_pr_usd=1, weekly_usd=1)
    assert world.work(weekly=0.001)[REPO][0]["status"] != "reviewed: qa:pass" and world.models == []
    world.work()
    spent, _ = run.spent_this_week(world.app, world.orders().now().values(), "quadrahelm[bot]", SECRET, world.at)
    assert spent[REPO] > 0
    world.deploy(per_pr_usd=0.01, weekly_usd=0.01)        # less than it has already spent
    asked, world.gh.pulls[3]["head"]["sha"] = len(world.models), "b" * 40
    assert world.work()[REPO] == [{"status": "error", "detail": "its weekly limit is reached"}]
    assert len(world.models) == asked


def test_a_repository_that_cannot_be_read_counts_as_its_whole_limit(world):
    world.deploy()
    world.gh.installed = False
    spent, clients = run.spent_this_week(world.app, world.orders().now().values(), "q[bot]", SECRET, world.at)
    assert spent == {REPO: 20.0} and clients == {}


# ------------------------------------------------------------------- stopping ---

def test_a_pause_reaches_a_run_that_is_already_working(world):
    world.deploy()
    seen = []

    def qa_run(ctx, only, base):
        seen.append(ctx.stopped())
        world.at += 30
        world.host.set_state(REPO, "paused", "op")
        seen.append(ctx.stopped())
        return []
    world.work(qa_run=qa_run)
    assert seen == [False, True]


@pytest.mark.parametrize("meanwhile", ["nothing", "paused", "removed", "changed", "unreadable"])
def test_the_very_next_paid_call_is_not_made_after_a_change(world, meanwhile):
    """Through the runner and the real Layer client: the first model's answer can't be read, so
    another would be asked at once. No time passes in between."""
    world.deploy()

    def layer(*call):
        code, body = world.layer(*call)
        if len(world.models) == 1:
            if meanwhile in ("paused", "removed"):
                world.host.set_state(REPO, meanwhile, "op")
            elif meanwhile == "changed":
                world.host.deploy([world.item(per_pr_usd=2)], 20, "op")
            elif meanwhile == "unreadable":
                world.gh.locked = False
            return code, json.dumps({**json.loads(body), "text": "no review"}).encode()
        return code, body
    run.run_all({**LAYER, "LEDGERSLAB_REPOSITORY": LAB}, world.orders(), world.app, policy=share(100.0), secret=SECRET,
                state=str(world.tmp / "s.db"), halted=lambda: False, transport=layer)
    assert (len(world.models) > 1) is (meanwhile == "nothing")


def test_orders_that_cannot_be_read_stop_the_work(world):
    world.deploy()
    orders = world.orders()
    [rec] = orders.now().values()
    world.gh.down = True
    assert not orders.unchanged(rec)
    world.gh.down = False
    assert orders.unchanged(rec)


def test_pausing_or_removing_the_project_pauses_qa_and_says_so_when_it_could_not(world):
    world.deploy()
    world.at += 1
    world.missions.set_project(7, REPO, {"weekly_usd": 30}, "op")
    assert world.host.status()["deployments"][0]["state"] == "on"      # a budget is not a stop
    world.at += 30
    world.missions.set_project(7, REPO, {"paused": True}, "op")
    assert world.host.status()["deployments"][0]["state"] == "paused"
    world.deploy()
    world.at += 30
    world.gh.down = True
    with pytest.raises(MissionsError, match="may still be running"):
        world.missions.remove(7, REPO, "op")


def test_a_host_that_lost_its_settings_never_says_qa_stopped(world):
    lost = qd.QADeployments(world.missions, None, ["LEDGERSLAB_CONTROL_PUBLISH_TOKEN"])
    with pytest.raises(MissionsError, match="may still be running.*PUBLISH_TOKEN"):
        lost.project_off(REPO, "op")
    never = qd.QADeployments(world.missions, None, qd.missing_settings({}))
    assert never.project_off(REPO, "op") is None and never.cut_off() is None
    # One that deployed, and then lost every setting, still knows that it did.
    gone = qd.QADeployments(world.missions, None, qd.missing_settings({}), events=world.events)
    assert gone.cut_off() is None
    world.deploy()
    with pytest.raises(MissionsError, match="may still be running"):
        gone.project_off(REPO, "op")


def test_the_master_stop_says_when_it_could_not_reach_deployed_qa(world, tmp_path):
    from runtime.control import LocalControlStore
    from runtime.control_centre import AdminAuth, ControlCentre
    from tests.test_jarvis import Writer, make_jarvis
    centre = ControlCentre(LocalControlStore(str(tmp_path / "c.db")), str(tmp_path / "ledger.db"), AdminAuth("0" * 64), {})
    j, _ = make_jarvis(tmp_path, writer=Writer(), centre=centre)
    world.deploy()
    j.qa_deploy = qd.QADeployments(world.missions, None, qd.missing_settings({}), events=world.events)
    done = j.execute(j.propose({"kind": "master_stop"}, "x")["token"], "test")
    assert "Deployed QA was NOT paused" in done["message"]


def test_a_deployment_that_could_not_be_read_back_is_still_remembered(world, monkeypatch):
    monkeypatch.setattr(qd, "READ_BACK_S", ())
    monkeypatch.setattr(world.host, "_not_in_force", lambda posted: [r["repository"] for r in posted])
    with pytest.raises(qd.DeployError, match="wasn't confirmed"):
        world.deploy()
    gone = qd.QADeployments(world.missions, None, qd.missing_settings({}), events=world.events)
    assert gone.cut_off()


def test_a_limit_of_any_size_or_kind_is_refused_plainly(world):
    for bad in (10 ** 400, float("inf"), float("nan"), -1, 0, True, "3"):
        with pytest.raises(qd.DeployError):
            world.host.deploy([world.item(weekly_usd=bad)], 20, "op")
    assert world.gh.orders == []


def test_a_pause_that_qa_would_not_follow_is_never_shown_as_made(world):
    """The publish token now belongs to an account QA doesn't trust: GitHub still takes its comments."""
    world.deploy()
    plain = world.gh.answer

    def answer(method, path, query, data):
        found = plain(method, path, query, data)
        if method == "POST" and path == f"/repos/{LAB}/issues/5/comments":
            world.gh.orders[-1]["user"] = {"id": 666}
        return found
    world.gh.answer, world.at = answer, world.at + 1
    with pytest.raises(qd.DeployError, match="isn't in force.*TRUSTED_IDS"):
        world.host.set_state(REPO, "paused", "op")
    with pytest.raises(MissionsError, match="may still be running"):
        world.host.project_off(REPO, "op")
    assert world.host.status()["deployments"][0]["state"] == "on"


def test_a_change_that_github_lists_late_is_still_confirmed(world):
    late, plain = [], world.channel.records
    world.host.sleep = lambda s: late.append(s)
    world.channel.records = lambda: plain() if late or not world.gh.orders else {}
    assert world.deploy()["sent"] == [REPO] and late == [qd.READ_BACK_S[0]]


def test_a_look_that_overlaps_a_change_never_hides_the_new_deployment(world):
    world.deploy()
    plain = world.host.due

    def due():
        found = plain()
        world.at += 1
        world.deploy(per_pr_usd=2)                        # changed after the look, before it is noted
        return found
    world.host.due = due
    assert world.host.tick() is True
    world.host.due = plain
    assert world.host.tick() is True


def test_pull_requests_that_were_not_listed_are_never_shown_as_none(world):
    plain = world.gh.answer
    world.gh.answer = lambda method, path, query, data: (
        {} if path == f"/repos/{REPO}/pulls" else plain(method, path, query, data))
    with pytest.raises(qd.DeployError, match="didn't list"):
        world.host.inspect(7, REPO)


def test_resume_everything_is_never_one_press(world):
    world.deploy()
    world.at += 1
    world.host.set_state(None, "paused", "op")
    world.at += 1
    assert world.host.set_state(None, "on", "op")["sent"] == []
    assert world.host.status()["deployments"][0]["state"] == "paused"


# ------------------------------------------------------------------ the orders ---

def test_orders_are_signed_private_and_the_newest_stands(world):
    world.deploy()
    first = world.gh.orders[0]
    shown = re.sub(r'"enc": "[\w=-]+"', '"enc": ""', first["body"])     # random text can hold four letters by chance
    assert len(shown) < len(first["body"]) and "acme" not in shown and "tok-secret" not in repr(world.channel)
    world.at += 1
    world.host.set_state(REPO, "paused", "op")
    again = {**first, "id": 9}                            # the old order, posted again
    assert qd.read([*world.gh.orders, again], KEY, {ADMIN})[REPO]["state"] == "paused"
    assert qd.read([{**first, "user": {"id": 666}}], KEY, {ADMIN}) == {}
    assert qd.read([first], b"x" * 40, {ADMIN}) == {}
    world.gh.locked = False
    world.at += 60
    with pytest.raises(qd.DeployError):
        world.host.status()


def test_of_two_orders_with_the_same_time_the_one_that_stops_more_stands(world):
    world.deploy()
    [on] = world.orders().now().values()
    body = [{"user": {"id": ADMIN}, "body": qd.comment({**on, "state": s}, KEY)} for s in ("on", "paused", "removed")]
    for order in (body, body[::-1]):
        assert qd.read(order, KEY, {ADMIN})[REPO]["state"] == "removed"
        assert qd.read([c for c in order if c is not body[2]], KEY, {ADMIN})[REPO]["state"] == "paused"


def test_a_pause_pressed_while_a_change_is_being_sent_stands_even_if_the_clock_went_back(world):
    import threading
    world.deploy()
    world.at -= 3600
    sending, go, plain = threading.Event(), threading.Event(), world.channel.publish

    def slow(rec):
        if rec["state"] == "on":
            sending.set()
            go.wait(5)
        plain(rec)
    world.channel.publish = slow
    change = threading.Thread(target=lambda: world.host.deploy([world.item(per_pr_usd=2)], 20, "op"))
    pause = threading.Thread(target=lambda: world.host.set_state(REPO, "paused", "op"))
    change.start()
    assert sending.wait(5)
    pause.start()
    pause.join(0.2)                                       # it waits for its turn, and then sees the change
    go.set()
    change.join(5)
    pause.join(5)
    [now] = world.orders().now().values()
    assert now["state"] == "paused" and now["per_pr_usd"] == 2


@pytest.mark.parametrize("page", [None, {}, "x"])
def test_a_page_of_orders_that_is_not_a_list_is_never_the_end_of_them(world, page):
    world.deploy()
    first = world.gh.orders[0]
    world.gh.orders += [{"id": n, "user": {"id": 1}, "body": "x"} for n in range(2, 101)]
    world.at += 1
    world.host.set_state(REPO, "paused", "op")            # on the second page
    assert world.gh.orders[0] is first and len(world.gh.orders) == 101

    class Reader:
        def get(self, path):
            if "comments" not in path:
                return {"locked": True}
            return world.gh.orders[:100] if path.endswith("page=1") else page
    with pytest.raises(qd.RecordError, match="read whole"):
        qd.comments_on(Reader(), LAB, 5)


@pytest.mark.parametrize("sig", ["é" * 64, "a" * 63, 7, None, ["a"]])
def test_a_malformed_signature_is_ignored_and_the_valid_orders_still_count(world, sig):
    world.deploy()
    good = world.gh.orders[0]
    rec = json.loads(qd.MARKER.search(good["body"]).group(1))
    bad = {"user": {"id": ADMIN}, "body": f"<!-- ledgerslab-qa-deploy {json.dumps({**rec, 'sig': sig})} -->"}
    assert qd.read([bad], KEY, {ADMIN}) == {}
    assert qd.read([bad, good], KEY, {ADMIN})[REPO]["state"] == "on"


def test_a_mission_record_is_never_read_as_a_deployment_even_with_a_valid_key(world):
    from runtime import mission_records as mr
    rec = qd.validate({**world.item(), "check_app": "github-actions", "state": "on", "actor": "op", "issued_at": NOW})
    forged = {"enc": mr.seal(mr._canonical(rec), KEY), "sig": mr.sign(rec, KEY)}
    body = f"x <!-- ledgerslab-qa-deploy {json.dumps(forged)} -->"
    assert qd.read([{"user": {"id": ADMIN}, "body": body}], KEY, {ADMIN}) == {}


def test_what_cannot_be_deployed(world):
    with pytest.raises(TenantError):
        world.host.deploy([world.item(repository="acme/other")], 20, "op")
    with pytest.raises(qd.DeployError, match="already reviewed"):
        world.host.deploy([world.item(repository="LedgersLabAI/ledgerslab")], 20, "op")
    with pytest.raises(qd.DeployError, match="twice"):
        world.host.deploy([world.item(), world.item()], 40, "op")
    world.gh.perms["checks"] = "none"
    world.missions._broker._cache = None
    with pytest.raises(qd.DeployError, match="checks"):
        world.deploy()
    assert world.gh.orders == []


def test_nothing_deployed_is_never_shown_when_github_could_not_be_read(world):
    world.deploy()
    world.gh.down = True
    with pytest.raises(qd.DeployError, match="couldn't be read"):
        world.host.status()


def test_a_host_without_its_settings_names_them(world):
    host = qd.QADeployments(world.missions, None, qd.missing_settings({}))
    s = host.status()
    assert s["ready"] is False and len(s["missing"]) == 4
    with pytest.raises(qd.DeployError, match="LEDGERSLAB_MISSIONS_ISSUE"):
        host.deploy([world.item()], 20, "op")
    assert host.tick() is False


# ----------------------------------------------------------------- the trouble ---

def test_each_trouble_is_said_on_the_deployment(world):
    world.deploy()
    world.gh.perms["pull_requests"] = "read"
    world.missions._broker._cache = None
    assert world.host.status()["deployments"][0]["problem"]["code"] == "permission"
    world.missions.registry.disconnect(7)
    assert world.host.status()["deployments"][0]["problem"]["code"] == "disconnected"


def test_why_a_run_could_not_start_reaches_quadrahelm_in_fixed_words(world):
    world.deploy()
    with qa_progress.reporting({}) as progress:
        out = world.work(env={"AJ_LLM_LAYER_KEY": ""})
        assert out[REPO][0]["status"] == "error" and world.models == []
        last = progress.steps[-1]
    assert last["stage"] == run.CANT and last["reason"] == f"{REPO}: the AJ LLM Layer isn’t set up for deployed QA"
    assert REPO not in json.dumps(run.summary(out))       # GitHub's logs are public
    assert world.work(env={"LEDGERSLAB_QA_REPOS": REPO})[REPO][0]["detail"].startswith("QA already reviews it")


# ------------------------------------------------------------------ waking it ---

def test_the_host_wakes_qa_once_for_each_version_that_is_ready(world):
    world.deploy()
    assert world.host.tick() is True and world.host.tick() is False
    world.gh.pulls[3]["head"]["sha"] = "b" * 40
    world.gh.check = "other"                              # its tests haven't finished
    assert world.host.tick() is False
    world.gh.check = "tests"
    world.at += 60
    orders = len(world.gh.orders)
    assert world.host.tick() is True
    assert len(world.gh.orders) == orders                 # the one wake comment is edited, never another added
    world.gh.pulls[3]["head"]["sha"] = "d" * 40
    world.gh.down = True
    assert world.host.tick() is False
    world.gh.down = False
    world.at += 60
    assert world.host.tick() is True                      # a wake that failed is tried again


# ---------------------------------------------------------------- the workflow ---

def test_it_runs_only_from_its_own_workflow_on_main():
    good = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "issue_comment", "GITHUB_REF": "refs/heads/main", "GITHUB_REPOSITORY": "AJ/lab",
            "LEDGERSLAB_REPOSITORY": "AJ/lab", "GITHUB_WORKFLOW_REF": "AJ/lab/.github/workflows/qa-deployments.yml@refs/heads/main"}
    run.verify_context(good)
    for k, v in (("GITHUB_REF", "refs/heads/x"), ("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_ACTIONS", ""),
                 ("GITHUB_WORKFLOW_REF", "AJ/lab/.github/workflows/missions.yml@refs/heads/main")):
        with pytest.raises(AppAuthError):
            run.verify_context({**good, k: v})


def test_the_workflow_never_uses_a_comments_text_and_builds_the_image_the_runner_names():
    text = (ROOT / ".github/workflows/qa-deployments.yml").read_text()
    steps = text[text.index("    steps:"):]
    assert "github.event" not in steps and run.PYTHON_IMAGE in text
    assert "comment.body" not in text                     # not even to decide whether to run
    head, job = text.split("jobs:", 1)
    # A run that the job's conditions leave out must not take the one waiting place.
    assert "concurrency:" not in head and job.index("    if:") < job.index("    concurrency:") < job.index("    steps:")


def test_the_command_does_nothing_while_switched_off(monkeypatch, capsys, pem):
    from runtime.__main__ import main
    for k, v in {"LEDGERSLAB": json.dumps({"on": False}), "LEDGERSLAB_REPOSITORY": LAB, "LEDGERSLAB_MISSIONS_ISSUE": "5",
                 "LEDGERSLAB_CONTROL_KEY": "k" * 40, "LEDGERSLAB_CONTROL_TRUSTED_IDS": "42", "LEDGERSLAB_APP_ID": "1",
                 "LEDGERSLAB_APP_PRIVATE_KEY": pem}.items():
        monkeypatch.setenv(k, v)
    assert main(["--state", ":memory:", "qa-deployed"]) == 0
    assert json.loads(capsys.readouterr().out) == {"stopped": "switched off"}


def test_when_the_layer_has_no_room_left_this_week_every_repository_says_so(world, monkeypatch):
    """The Layer's own limit isn't the operator's limit here: it gets its own words, and nobody else is tried."""
    said, asked = [], []
    monkeypatch.setattr(run.qa_progress, "update", lambda stage, why="", **_: said.append((stage, why)))
    records = {r: {**world.item(), "repository": r, "state": "on", "issued_at": world.at} for r in ("acme/app", "acme/b")}
    monkeypatch.setattr(run, "spent_this_week", lambda *a: ({r: 0.0 for r in records}, {r: (7, world.gh_client) for r in records}))
    monkeypatch.setattr(run, "context", lambda *a, **k: None)
    world.gh_client = type("C", (), {"secret_values": lambda self: []})()

    def one(ctx, **kw):
        asked.append(1)
        return [{"pr": 3, "status": f"deferred: {run.qa.LAYER_WEEK}"}]
    out = run.run_all({**LAYER, "LEDGERSLAB_REPOSITORY": LAB}, type("O", (), {"now": lambda self: records})(), world.app,
                      policy=share(100.0), secret=SECRET, state=str(world.tmp / "w.db"),
                      halted=lambda: False, qa_run=one)
    assert len(asked) == 1 and set(out) == set(records)
    assert sorted(w for s, w in said if s == run.CANT) == [f"{r}: {run.LAYER_FULL}" for r in sorted(records)]


def test_the_shares_of_the_agents_and_missions_are_never_spent_by_deployments():
    assert run.week_share(BudgetPolicy(weekly_usd=100.0)) == 0.0
    assert run.week_share(BudgetPolicy(weekly_usd=100.0, agents_weekly_usd=60.0, missions_weekly_usd=30.0,
                                       deployments_weekly_usd=4.0)) == 4.0


@pytest.fixture
def site(world, tmp_path):
    """The real host's routes, in front of the same pretend GitHub."""
    import hashlib
    import threading
    from http.server import ThreadingHTTPServer

    from runtime.control import LocalControlStore
    from runtime.control_centre import AdminAuth, ControlCentre
    from runtime.hosting import SessionAuth
    from runtime.jarvis_voice import Voice
    from runtime.store import Store
    from runtime.tower import make_handler
    from tests.test_jarvis import HOST, PASSWORD, Writer, make_jarvis
    ledger = str(tmp_path / "ledger.db")
    Store(ledger).db.close()
    centre = ControlCentre(LocalControlStore(str(tmp_path / "control.db")), ledger,
                           AdminAuth(hashlib.sha256(PASSWORD.encode()).hexdigest()), {})
    session = SessionAuth()
    j, _ = make_jarvis(tmp_path, writer=Writer(), centre=centre)
    j.clock = time.time
    j.missions, j.qa_deploy = world.missions, world.host
    hosting = {"session": session, "auth": centre.auth, "secure": False, "importer": None, "ingest_secret": b""}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(j.tower, {"127.0.0.1", HOST}, centre, hosting, j,
                                                                Voice(lambda *a: (500, b""), env={})))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def ask(path, body=None, signed=True):
        import urllib.error
        import urllib.request
        headers = {"Content-Type": "application/json", "Origin": base, "X-Requested-With": "ledgerslab-admin",
                   **({"Cookie": "ll_session=" + session.issue()} if signed else {})}
        req = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")
    ask.base, ask.cookie, ask.ledger = base, session.issue(), j.tower.path
    yield ask
    httpd.shutdown()
    httpd.server_close()


API = "/api/jarvis/qa/deployments"


def test_the_routes_are_the_operators_alone(site, world):
    for path, body in ((API, None), (API + "/results", None), (API + "/repository?installation=7&repository=" + REPO, None),
                       ("/api/jarvis/qa/deploy", {"repositories": [world.item()], "confirm_weekly_usd": 20}),
                       ("/api/jarvis/qa/deployment", {"repository": REPO, "state": "paused"}), ("/api/jarvis/qa/run-now", {})):
        assert site(path, body, signed=False)[0] in (401, 403), path
    assert world.gh.orders == []


def test_a_read_github_refuses_says_so(site, world, monkeypatch):
    path = API + "/repository?installation=7&repository=" + REPO
    for status, words in ((403, "GitHub refused this (HTTP 403)"), (500, "GitHub GET returned HTTP 500")):
        def get(self, _path, status=status):
            raise AppAuthError(f"GitHub GET returned HTTP {status}", status)
        monkeypatch.setattr(InstallationClient, "get", get)
        code, out = site(path)
        assert code == 502 and words in out["error"] and "AppAuthError" not in out["error"]


def test_the_screens_way_through_the_routes(site, world):
    assert site(API)[1]["deployments"] == []
    code, about = site(API + "/repository?installation=7&repository=" + REPO)
    assert code == 200 and about["checks"][0]["name"] == "tests"
    deploy = "/api/jarvis/qa/deploy"
    assert site(deploy, {"repositories": [world.item()], "confirm_weekly_usd": 5})[0] >= 400      # not the total that was shown
    assert world.gh.orders == []
    code, out = site(deploy, {"repositories": [world.item()], "confirm_weekly_usd": 20})
    assert code == 200 and out["sent"] == [REPO], out
    assert [d["state"] for d in site(API)[1]["deployments"]] == ["on"]
    assert site("/api/jarvis/qa/deployment", {"repository": REPO, "state": "paused"})[1]["sent"] == [REPO]
    assert [d["state"] for d in site(API)[1]["deployments"]] == ["paused"]
    assert site("/api/jarvis/qa/deployment", {"state": "paused"})[0] == 400
    assert site("/api/jarvis/qa/deployment", {"repository": REPO, "state": "removed"})[0] == 200
    assert site(API)[1]["deployments"] == []


def test_the_screens_files_are_served_and_loaded_first():
    from pathlib import Path
    assets = Path(run.__file__).parent / "tower_assets"
    page = (assets / "jarvis.html").read_text()
    assert page.index("/qa-deploy.js") < page.index("/jarvis.js") and "/qa-deploy.css" in page
    js = (assets / "qa-deploy.js").read_text()
    assert run.CANT in js                                  # the page looks for the words the run says
    assert "innerHTML" not in js and "style=" not in js


def test_fixing_gets_the_operators_commands_and_reviewing_gets_no_way_to_push(world, monkeypatch):
    made = []
    monkeypatch.setattr(run.qa_repos, "fix_tools", lambda app, inst, repo, fix, image, **kw: made.append((repo, fix, kw["base"])) or {})
    gh = type("G", (), {"base": "/repos/" + REPO, "get": lambda self, path: {"default_branch": "main"}})()
    monkeypatch.setattr(run, "trusted_authors", lambda *a: None)

    def build(**kw):
        rec = {**world.item(**kw), "check_app": "github-actions", "state": "on", "issued_at": world.at}
        budget = type("B", (), {"control": None})()
        monkeypatch.setattr(run.qa_repos, "layer_providers", lambda *a: {})
        return run.context({}, rec, None, {}, gh, "quadrahelm[bot]", SECRET, budget, halted=lambda: False, orders=None,
                           redact=None, transport=None, max_steps=5, ends=None)
    ctx = build()
    assert made == [] and ctx.fix_fallbacks == 0
    build(mode="fix", test_command="pytest -q", setup_command="pip install -r requirements.txt")
    [(repo, fix, base)] = made
    assert (repo, base) == (REPO, "main") and "pytest -q" in str(fix) and run.PYTHON_IMAGE in str(fix)


def test_review_and_fix_runs_both_commands_and_pushes_only_to_the_pull_requests_branch(world, monkeypatch):
    from types import SimpleNamespace
    setups, cloned, tested, pushed = [], [], [], []

    class Ws:
        root = world.tmp

        def __init__(self, branch):
            self.branch = branch

        time_left = None

        def restore(self, tree):
            pass

        def head(self):
            return HEAD

        def changed(self):
            return ["app.py"]
        changed_files = changed

        def run(self, command):
            tested.append((command, self.test_image))
            return 0, ""

        def commit_and_push(self, branch, message, expected_head=None):
            pushed.append((branch, expected_head))
            return "b" * 40

        def remove(self):
            pass

    def clone(url, branch, header, secrets):
        cloned.append((url, branch))
        return Ws(branch)

    class Fixer:
        def __init__(self, provider, ws, test_command, **kw):
            self.ws, self.test_command = ws, test_command

        def run(self, *a):
            self.ws.run(self.test_command)
            return SimpleNamespace(status="finished", tests_passed=True, failure=None)
    monkeypatch.setattr("runtime.agent.Agent", Fixer)
    real = run.qa_repos.fix_tools
    monkeypatch.setattr(run.qa_repos, "fix_tools", lambda *a, **kw: real(
        *a, **kw, clone=clone, build=lambda image, setup, root: setups.append((image, setup)) or "sha256:built"))
    world.deploy(mode="fix", test_command="pytest -q tests", setup_command="pip install -r requirements.txt")

    def layer(*call):
        code, body = world.layer(*call)
        found = {"verdict": "changes", "summary": "One problem.", "previous": [], "criteria": [],
                 "findings": [{"severity": "blocker", "file": "app.py", "line": 1, "problem": "Wrong", "fix": "Right"}]}
        return code, json.dumps({**json.loads(body), "text": json.dumps(found)}).encode()
    out = run.run_all({**LAYER, "LEDGERSLAB_REPOSITORY": LAB}, world.orders(), world.app, policy=share(100.0), secret=SECRET,
                      state=str(world.tmp / "x.db"), halted=lambda: False, transport=layer)
    assert out[REPO][0]["status"] == "fix pushed", out
    assert setups == [(run.PYTHON_IMAGE, "pip install -r requirements.txt")] and ("pytest -q tests", "sha256:built") in tested
    assert pushed == [("feature-3", HEAD)] and {u for u, _ in cloned} == {f"https://github.com/{REPO}.git"}
    assert {(m, p) for m, p in world.gh.sent if p.startswith(f"/repos/{REPO}")} == {("POST", f"/repos/{REPO}/issues/3/comments")}


def moved(world, home="https://api.github.com/repositories/99/", token_ok=True):
    """The pretend GitHub, after the operator's own repository moved: reads are redirected, changes get a 307."""
    channel, plain = world.host.channel, world.host.channel.transport

    def transport(method, url, headers, body, timeout):
        old = f"https://api.github.com/repos/{LAB}/"
        if method != "GET" and url.startswith(old):
            return 307, json.dumps({"url": home + url.removeprefix(old)}).encode()
        if url.startswith("https://api.github.com/repositories/99/"):
            return plain(method, url.replace("https://api.github.com/repositories/99/", old), headers, body, timeout) if token_ok else (403, b"{}")
        return plain(method, url, headers, body, timeout)
    channel.transport = transport


def test_deploy_pause_and_wake_reach_a_repository_that_moved(world):
    moved(world)
    world.deploy()
    world.at += 1
    assert world.host.run_now() == {"started": True}              # posted
    orders = len(world.gh.orders)
    world.at += 1
    assert world.host.run_now() == {"started": True}              # edited, at the new address too
    assert len(world.gh.orders) == orders
    world.at += 1
    assert world.host.set_state(REPO, "paused", "op")["sent"] == [REPO]


def test_a_refused_change_says_why_and_no_other_address_is_followed(world):
    moved(world, token_ok=False)
    with pytest.raises(qd.DeployError, match="can't write to this repository's issues"):
        world.deploy()
    world.host.channel.transport = world.gh
    moved(world, home="https://evil.example/")
    with pytest.raises(qd.DeployError, match="HTTP 307"):
        world.deploy()
    assert world.gh.orders == []


def test_deployed_qa_spends_nothing_without_a_share_and_qas_other_work_never_touches_it(world):
    """QA here and deployed QA run in two workflows, perhaps at once: each keeps to its own fixed amount."""
    import runtime.__main__ as m
    from runtime.budget import Budget
    from runtime.store import Store
    world.deploy()
    policy = BudgetPolicy(weekly_usd=100.0, agents_weekly_usd=60.0, missions_weekly_usd=39.0)
    out = run.run_all({**LAYER, "LEDGERSLAB_REPOSITORY": LAB}, world.orders(), world.app, policy=policy, secret=SECRET,
                      state=str(world.tmp / "n.db"), halted=lambda: False, transport=world.layer)
    assert out[REPO][0]["detail"] == run.NO_SHARE and world.models == []
    both = BudgetPolicy(weekly_usd=100.0, agents_weekly_usd=60.0, missions_weekly_usd=30.0, deployments_weekly_usd=8.0)
    lab = Budget(Store(str(world.tmp / "lab.db")), both, prices={})
    gh = type("G", (), {"base": "/repos/" + LAB, "get": lambda self, path: []})()
    assert m.qa_carry({}, lab, gh, "quadrahelm[bot]", SECRET) == 98.0            # $2 is left for QA here
    assert lab.spent() == 98.0                                                   # held in the budget, not only reported
    with pytest.raises(ValueError):
        BudgetPolicy(weekly_usd=100.0, agents_weekly_usd=60.0, missions_weekly_usd=39.0, deployments_weekly_usd=2.0)


def test_a_pass_that_failed_counts_as_the_whole_limit_for_the_others(world, monkeypatch):
    records = {r: {**world.item(weekly_usd=5), "repository": r, "state": "on", "issued_at": world.at} for r in ("acme/a", "acme/b")}
    client = type("C", (), {"secret_values": lambda self: []})()
    monkeypatch.setattr(run, "spent_this_week", lambda *a: ({r: 0.0 for r in records}, {r: (7, client) for r in records}))
    monkeypatch.setattr(run, "context", lambda *a, **k: None)
    tried = []

    def breaks(ctx, **kw):
        tried.append(1)
        raise OSError("lost")
    out = run.run_all({**LAYER, "LEDGERSLAB_REPOSITORY": LAB}, type("O", (), {"now": lambda self: records})(), world.app,
                      policy=share(5.0), secret=SECRET, state=str(world.tmp / "f.db"), halted=lambda: False, qa_run=breaks)
    assert len(tried) == 1 and run.SHARE_FULL in [rows[0]["detail"] for rows in out.values()]


def test_a_repository_the_installation_no_longer_covers_is_refused(world):
    world.deploy()
    [rec] = world.orders().now().values()
    assert run.installation_for(world.app, rec)
    with pytest.raises(AppAuthError, match="no longer includes"):
        run.installation_for(world.app, {**rec, "repository": "acme/elsewhere"})


def test_the_master_stop_and_team_stop_reach_a_run_that_is_working(world, monkeypatch):
    world.deploy()
    master, flag, seen = [False], [False], []
    monkeypatch.setattr("runtime.caliber.open_flag", lambda gh, label: label == "team:stop" and flag[0])

    def qa_run(ctx, only, base):
        seen.append(ctx.stopped())
        master[0] = True
        seen.append(ctx.stopped())
        master[0], flag[0] = False, True
        seen.append(ctx.stopped())
        return []
    world.work(qa_run=qa_run, halted=lambda: master[0])
    assert seen == [False, True, True]


def test_sign_off_does_not_wait_for_tests_that_do_not_exist(monkeypatch):
    from types import SimpleNamespace
    from runtime import qa
    monkeypatch.setattr(qa, "_silent", lambda *a: set())
    monkeypatch.setattr(qa, "material", lambda *a: (_ for _ in ()).throw(qa.QAError("reached")))
    monkeypatch.setattr(qa, "_stop", lambda *a: {"status": "went on"})
    gh = type("G", (), {"base": "/repos/x/y", "get": lambda self, path: {"check_runs": []}})()
    pr = {"number": 1, "head": {"sha": "a" * 40}}
    ctx = SimpleNamespace(gh=gh, required_check="", check_app="github-actions", trusted=set())
    assert qa._signoff(ctx, pr, {}, [])["status"] == "went on"
    ctx.required_check = "tests"
    assert "waiting for CI" in qa._signoff(ctx, pr, {}, [])["status"]


def test_what_qa_spent_on_the_layer_must_fit_beside_the_deployments_share(world, monkeypatch):
    import runtime.__main__ as m
    from runtime import qa
    from runtime.budget import Budget
    from runtime.store import Store
    budget = Budget(Store(":memory:"), BudgetPolicy(weekly_usd=100.0, agents_weekly_usd=60.0, deployments_weekly_usd=30.0), prices={})
    monkeypatch.setattr(qa, "weekly_spent", lambda *a, **k: 9.0)
    assert m.qa_layer_week_fits({}, budget, None, "q[bot]", SECRET) == 9.0
    monkeypatch.setattr(qa, "weekly_spent", lambda *a, **k: 11.0)
    with pytest.raises(ValueError):
        m.qa_layer_week_fits({}, budget, None, "q[bot]", SECRET)


def test_shares_that_fill_the_week_exactly_fit_and_a_cent_more_does_not():
    from runtime import autonomous
    for deployed, fits in ((0.1, True), (0.11, False)):
        shares = {"weekly_usd": 10, "agents_weekly_usd": 9.8, "missions_weekly_usd": 0.1, "deployments_weekly_usd": deployed}
        env = {"LEDGERSLAB": json.dumps({"on": True, **shares})}
        if fits:
            assert autonomous.settings(env)["deployments_weekly_usd"] == deployed and BudgetPolicy(**shares)
            continue
        with pytest.raises(autonomous.SettingsError):
            autonomous.settings(env)
        with pytest.raises(ValueError):
            BudgetPolicy(**shares)
    # As binary fractions these add up to a hair more than the week.
    exact = {"weekly_usd": 64.16, "agents_weekly_usd": 21.66, "missions_weekly_usd": 42.21, "deployments_weekly_usd": 0.29}
    assert 21.66 + 42.21 + 0.29 > 64.16 and BudgetPolicy(**exact)
    assert autonomous.settings({"LEDGERSLAB": json.dumps({"on": True, **exact})})
    for value in (True, False):
        with pytest.raises(ValueError):
            BudgetPolicy.from_env({"LEDGERSLAB_BUDGET": json.dumps({"weekly_usd": 10, "agents_weekly_usd": 1, "deployments_weekly_usd": value})})
    with pytest.raises(ValueError, match="total_usd"):
        BudgetPolicy(total_usd=5, weekly_usd=10, agents_weekly_usd=4, deployments_weekly_usd=4)
    with pytest.raises(autonomous.SettingsError):
        autonomous.settings({"LEDGERSLAB": '{"weekly_usd": 10, "agents_weekly_usd": 1, "deployments_weekly_usd": NaN}'})


@pytest.mark.parametrize("deployed, agents, ok", [(10, 60, True), (0, 60, True), (11, 60, False), (5, None, False),
                                                  (-1, 60, False), (True, 60, False)])
def test_the_deployments_share_must_fit_beside_the_others_in_the_setting(deployed, agents, ok):
    from runtime import autonomous
    value = {"on": True, "weekly_usd": 100, "deployments_weekly_usd": deployed}
    if agents is not None:
        value |= {"agents_weekly_usd": agents, "missions_weekly_usd": 30}
    env = {"LEDGERSLAB": json.dumps(value)}
    if ok:
        assert autonomous.settings(env)["deployments_weekly_usd"] == deployed
    else:
        with pytest.raises(autonomous.SettingsError):
            autonomous.settings(env)
