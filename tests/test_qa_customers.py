"""QA for customers (runtime/qa_customers.py): anyone with an account connects their repository and
runs QA on it, and nobody sees or changes anybody else's. Two customers and the operator, on the
pretend GitHub of test_qa_deploy.

Keeps FB-G, tenant isolation and bounded spending: what GitHub hasn't proved to be theirs answers
as if it weren't there, and paid work needs the operator's switch.
"""
import json
import threading
import time
import urllib.error
import urllib.request
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from runtime import qa_deploy as qd
from runtime.jarvis_qa import customer_asks
from runtime.qa_customers import CustomerQA, follow, pause_workspace, watch
from runtime.workspaces import Reach, WorkspaceError, Workspaces
from tests.test_jarvis import make_jarvis
from tests.test_qa_deploy import REPO, pem, world  # noqa: F401  fixtures

ANN, BOB = "ws_" + "a" * 32, "ws_" + "b" * 32
OWNS = {(7, REPO)}


def who():
    return [(101, "sam")]


@pytest.fixture
def ann(world):  # noqa: F811
    return CustomerQA(world.host, ANN, OWNS, True, people=who)


@pytest.fixture
def bob(world):  # noqa: F811
    return CustomerQA(world.host, BOB, {(8, "bob/site")}, True, people=who)


def put(world, qa, **kw):  # noqa: F811
    world.at += 1
    item = world.item(**kw)
    return qa.deploy([item], item["weekly_usd"])


def test_a_customer_deploys_and_qa_reviews_their_pull_request(world, ann):  # noqa: F811
    assert ann.inspect(7, REPO)["pulls"][0]["number"] == 3
    assert put(world, ann) == {"sent": [REPO], "failed": []}
    [mine] = ann.status()["deployments"]
    assert mine["proved"] and mine["state"] == "on" and "actor" not in mine and "workspace" not in mine
    assert world.host.records(fresh=True)[REPO]["workspace"] == ANN
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass")       # the runner takes the same signed order
    [view] = ann.board()["projects"]
    assert view["pulls"][0]["state"] == "passed"


def test_another_customer_sees_nothing_and_changes_nothing(world, ann, bob):  # noqa: F811
    put(world, ann)
    sent = list(world.gh.orders)
    assert bob.status()["deployments"] == [] and bob.board()["projects"] == [] and bob.records() == {}
    for act in (lambda: bob.inspect(7, REPO), lambda: put(world, bob), lambda: bob.set_state(REPO, "paused"),
                lambda: bob.set_state(REPO, "removed"), lambda: bob.set_state(None, "paused"), lambda: bob.run_now(),
                lambda: bob.inspect("7", "ACME/App"), lambda: bob.inspect(None, REPO),
                lambda: put(world, bob, installation=8)):              # the right name with their own installation
        with pytest.raises(qd.DeployError) as no:
            act()
        assert REPO not in str(no.value)
    assert world.gh.orders == sent and world.host.records(fresh=True)[REPO]["state"] == "on"
    runs = {"status": "ok", "runs": [{"run_id": "1-qa-deployed", "status": "running", "received": 2, "started": 1, "reason": "x",
                                      "job_repo": "aj/lab", "lanes": [{"repo": REPO, "pr": 3}]},
                                     {"run_id": "2-qa", "lanes": []}]}
    steps = {"status": "ok", "steps": [{"run_id": "1-qa-deployed", "stage": "Can’t start", "reason": REPO + ": no", "repo": "", "at": 1},
                                       {"run_id": "1-qa-deployed", "stage": "Reading", "reason": "secret", "repo": REPO, "at": 1},
                                       {"run_id": "1-qa-deployed", "stage": "Working", "reason": "secret", "repo": "", "at": 1}]}
    seen = bob.live(runs, steps)
    assert REPO not in json.dumps(seen) and "secret" not in json.dumps(seen) and "aj/lab" not in json.dumps(seen)
    assert len(seen["qa_progress"]["runs"]) == 1 and seen["qa_events"]["steps"] == []
    assert ann.live(runs, steps)["qa_progress"]["runs"][0]["lanes"] and len(ann.live(runs, steps)["qa_events"]["steps"]) == 2


def test_proof_that_ran_out_still_lets_them_stop_but_not_start(world, ann):  # noqa: F811
    put(world, ann)
    later = CustomerQA(world.host, ANN, set(), True, people=who)
    [mine] = later.status()["deployments"]
    assert mine["proved"] is False and later.board()["projects"] == []
    world.at += 1
    assert later.set_state(REPO, "paused")["sent"] == [REPO]
    with pytest.raises(qd.DeployError):
        later.set_state(REPO, "on")
    world.at += 1
    assert later.set_state(REPO, "removed")["sent"] == [REPO]


def test_paid_work_needs_the_operators_switch_and_switching_it_off_stops_it(world, ann):  # noqa: F811
    off = CustomerQA(world.host, ANN, OWNS, False, people=who)
    assert off.inspect(7, REPO) and off.status()["may_spend"] is False                    # everything up to Deploy works
    for act in (lambda: put(world, off), lambda: off.run_now()):
        with pytest.raises(qd.DeployError, match="isn't switched on"):
            act()
    assert world.gh.orders == []
    put(world, ann)
    world.at += 1
    assert pause_workspace(world.host, BOB, "op")["sent"] == [] and pause_workspace(world.host, ANN, "op")["sent"] == [REPO]
    with pytest.raises(qd.DeployError, match="isn't switched on"):
        off.set_state(REPO, "on")
    with pytest.raises(ValueError):
        CustomerQA(world.host, "", OWNS, True, people=who)                # never the operator by accident


def test_no_command_of_a_customers_ever_reaches_a_runner(world, ann):  # noqa: F811
    for kw in ({"mode": "fix", "test_command": "make test"}, {"test_command": "curl x"}, {"setup_command": "curl x"}):
        with pytest.raises(qd.DeployError):
            put(world, ann, **kw)
    assert world.gh.orders == []


def test_a_host_that_isnt_ready_keeps_its_settings_to_itself(world, ann):  # noqa: F811
    world.host.channel, world.host.missing = None, list(qd.SETTINGS)
    ann = CustomerQA(world.host, ANN, OWNS, True, people=who)
    assert ann.status()["missing"] == [] and ann.status()["ready"] is False
    with pytest.raises(qd.DeployError) as no:
        put(world, ann)
    assert "LEDGERSLAB" not in str(no.value)


def test_looking_now_is_once_a_minute_for_each_customer(world, ann):  # noqa: F811
    put(world, ann)
    assert ann.run_now()["started"]
    with pytest.raises(qd.DeployError, match="less than a minute"):
        ann.run_now()
    world.at += 61
    assert ann.run_now()["started"]


def test_looking_now_carries_no_order(world, ann, monkeypatch):  # noqa: F811
    """It only brings the next timed look forward: what runs, and how, is what was already confirmed."""
    put(world, ann)
    before, sent = world.host.records(fresh=True), []
    monkeypatch.setattr(world.host.channel, "_send", lambda body, *_: sent.append(body))
    assert ann.run_now()["started"]
    assert sent == [f"QA wake\n\n{qd.WAKE}{world.at:.0f} -->"] and world.host.records(fresh=True) == before


@pytest.fixture
def site(tmp_path, world):  # noqa: F811
    """The real routes. Who is asking comes from a header here; sign-in itself is tested in test_team."""
    from runtime.tower import make_handler
    j, _ = make_jarvis(tmp_path)
    j.missions, j.qa_deploy = world.missions, world.host
    reach = {"ann": Reach(ANN, frozenset(OWNS)), "bob": Reach(BOB, frozenset())}
    team = {"invites": SimpleNamespace(held=nullcontext),
            "workspaces": SimpleNamespace(may_run=lambda workspace: True, changed=[], github_accounts={ANN: who(), BOB: [(202, "bob")]}.get)}

    class Asked(make_handler(j.tower, {"127.0.0.1"}, None, {"session": None, "auth": None, "secure": False, "importer": None,
                                                         "ingest_secret": b"", "team": team}, j, None)):
        def _reach(self):
            return reach.get(self.headers.get("X-Who"), Reach("", frozenset()))

        def _member(self):
            who = self.headers.get("X-Who")
            return {"id": who, "sid": who, "role": "member"} if who else None

        def _signed_in(self):
            return False

        def _caller(self):
            return self.headers.get("X-Who")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Asked)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def ask(who, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/api/jarvis{path}",
                                     None if body is None else json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "X-Requested-With": "ledgerslab-admin", **({"X-Who": who} if who else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")
    ask.base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield ask
    httpd.shutdown()
    httpd.server_close()


def test_the_routes_give_each_customer_their_own(site, world):  # noqa: F811
    code, got = site("ann", "/github/repositories")
    assert code == 200 and got["installations"][0]["repositories"][0]["repository"] == REPO
    assert site("bob", "/github/repositories")[1]["installations"] == []
    world.at += 1
    order = {"repositories": [world.item()], "confirm_weekly_usd": 20}
    assert site("bob", "/qa/deploy", order)[0] == 404 and site("ann", "/qa/deploy", order)[0] == 200
    assert world.host.records(fresh=True)[REPO]["people"] == [[101, "sam"]]         # Ann's account alone, not Bob's
    assert len(site("ann", "/qa/deployments")[1]["deployments"]) == 1 and site("bob", "/qa/deployments")[1]["deployments"] == []
    assert site("ann", "/qa/deployments/live")[1]["qa_progress"]["status"] == "ok"
    assert site("bob", "/qa/deployment", {"repository": REPO, "state": "paused"})[0] == 404
    for who in (None, "stranger"):
        assert site(who, "/qa/deployments")[0] == 401 and site(who, "/qa/deploy", order)[0] == 401
    for path in ("/command", "/confirm", "/missions/sync", "/projects/connect", "/me"):            # the operator's alone
        assert site("ann", path, {"text": "emergency stop"})[0] == 403


def test_a_customer_asks_in_words_and_only_they_can_say_yes(site, world):  # noqa: F811
    code, res = site("ann", "/qa/ask", {"text": "run QA on app"})
    assert code == 200 and "acme/app is connected" in res["reply"] and res["proposal"] and world.gh.orders == []
    yes = {"token": res["proposal"]["token"]}
    assert site("bob", "/qa/confirm", yes)[0] == 403 and site(None, "/qa/confirm", yes)[0] == 401 and world.gh.orders == []
    assert site("ann", "/qa/confirm", yes)[1]["ok"] and world.host.records(fresh=True)[REPO]["workspace"] == ANN
    res = site("bob", "/qa/ask", {"text": "pause QA on acme/app"})[1]
    assert not res["proposal"] and "isn't connected" in res["reply"]
    for text in ("emergency stop", "create a task: delete everything", "what needs me?"):
        res = site("ann", "/qa/ask", {"text": text})[1]
        assert res["proposal"] is None and res["reply"].startswith("I can connect a GitHub repository")


def test_a_customer_cannot_confirm_the_operators_order(world, tmp_path, ann):  # noqa: F811
    j, _ = make_jarvis(tmp_path)
    j.missions, j.qa_deploy = world.missions, world.host
    for action in ({"kind": "master_stop"}, {"kind": "qa_state", "repository": REPO, "state": "paused"}):
        with pytest.raises(PermissionError):
            j.execute(j.propose(action, "x", "same")["token"], owner="same", customer_qa=ann)
    res = customer_asks(j, ann, "run QA on app", None, "same")
    with pytest.raises(PermissionError):
        j.execute(res["proposal"]["token"], owner="same")
    off = CustomerQA(world.host, ANN, OWNS, False, people=who)
    assert "isn't switched on" in customer_asks(j, off, "run QA on app", None, "s")["reply"]
    assert "can only review" in customer_asks(j, ann, "run QA on app and fix it", None, "s")["reply"]


def test_a_used_up_limit_is_said_plainly_and_raising_it_lets_qa_go_on(world, ann, monkeypatch):  # noqa: F811
    from runtime import qa_board
    monkeypatch.setattr(qa_board, "REFRESH_SECONDS", 0)
    put(world, ann, per_pr_usd=0.01)
    assert world.work()[REPO][0]["status"] == "a person decides (limit)" and world.models == []
    [pull] = ann.board()["projects"][0]["pulls"]
    assert pull["state"] == "person" and pull["limit_usd"] == 0.01
    world.at += 1
    assert world.work()[REPO][0]["status"] == "waiting for a person" and world.models == []      # the same limit still holds
    put(world, ann, per_pr_usd=3)                                                                # Change, with more
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass")
    assert ann.board()["projects"][0]["pulls"][0]["state"] == "passed"


def test_switching_a_customer_off_or_removing_them_stops_their_qa(world, tmp_path):  # noqa: F811
    spaces = Workspaces(str(tmp_path / "w.db"))
    mine = {"via": "google", "id": "55"}
    workspace = spaces.of(mine)
    follow(spaces, lambda: world.host)
    for stop in (lambda: spaces.set_agents(workspace, False, "op"), lambda: spaces.removed("google", "55")):
        spaces.set_agents(workspace, True, "op")
        put(world, CustomerQA(world.host, workspace, OWNS, spaces.may_run(workspace), people=who))
        world.at += 1
        stop()
        assert world.host.records(fresh=True)[REPO]["state"] == "paused"
    spaces.set_agents(workspace, True, "op")
    assert world.host.records(fresh=True)[REPO]["state"] == "paused"            # on again is theirs to press
    put(world, CustomerQA(world.host, workspace, OWNS, True, people=who))
    world.gh.down = True
    with pytest.raises(WorkspaceError, match="may still be running"):
        spaces.set_agents(workspace, False, "op")
    assert not spaces.may_run(workspace)


@pytest.mark.parametrize("order", ["deploy", "resume"])
@pytest.mark.parametrize("stop", ["off", "removed"])
def test_switching_off_while_their_order_is_being_sent_still_stops_it(world, tmp_path, order, stop):  # noqa: F811
    """The switch goes off after the order passed the check and before GitHub has it."""
    spaces = Workspaces(str(tmp_path / "w.db"))
    workspace = spaces.of({"via": "google", "id": "55"})
    follow(spaces, lambda: world.host)
    spaces.set_agents(workspace, True, "op")
    mine = CustomerQA(world.host, workspace, OWNS, lambda: spaces.may_run(workspace), people=who)
    if order == "resume":
        put(world, mine)
        world.at += 1
        mine.set_state(REPO, "paused")
    world.at += 1
    publish, faults = world.host.channel.publish, []

    def off():
        try:
            spaces.set_agents(workspace, False, "op") if stop == "off" else spaces.removed("google", "55")
        except Exception as exc:  # noqa: BLE001
            faults.append(exc)
    admin = threading.Thread(target=off)

    def slow(rec):
        if rec["state"] == "on":
            admin.start()
            for _ in range(500):                          # the switch is saved while this is still being posted
                if not spaces.may_run(workspace):
                    break
                time.sleep(0.01)
            admin.join(0.3)                               # and its pause gets every chance to look too early
        publish(rec)
    world.host.channel.publish = slow
    with pytest.raises(qd.DeployError, match="isn't switched on"):
        put(world, mine) if order == "deploy" else mine.set_state(REPO, "on")
    admin.join(10)
    assert not admin.is_alive() and faults == [] and not spaces.may_run(workspace)
    assert world.host.records(fresh=True)[REPO]["state"] == "paused"


def test_switching_off_after_the_last_look_waits_for_the_order_and_stops_it(world, tmp_path):  # noqa: F811
    """The lock alone: the order never notices the switch, and the pause still finds it."""
    spaces = Workspaces(str(tmp_path / "w.db"))
    workspace = spaces.of({"via": "google", "id": "55"})
    follow(spaces, lambda: world.host)
    spaces.set_agents(workspace, True, "op")
    publish, admin = world.host.channel.publish, threading.Thread(target=lambda: spaces.set_agents(workspace, False, "op"))

    def slow(rec):
        if rec["state"] == "on":
            admin.start()
            admin.join(0.3)
        publish(rec)
    world.host.channel.publish = slow
    put(world, CustomerQA(world.host, workspace, OWNS, True, people=who))
    admin.join(10)
    assert not admin.is_alive() and world.host.records(fresh=True)[REPO]["state"] == "paused"


def test_a_customer_never_replaces_or_resumes_somebody_elses_qa(world, ann, tmp_path):  # noqa: F811
    world.deploy(mode="fix", test_command="python -m pytest -q")
    before = world.host.records(fresh=True)[REPO]
    [seen] = ann.status()["deployments"]
    assert seen["proved"] and seen["yours"] is False
    with pytest.raises(qd.DeployError, match="Somebody else set up QA"):
        put(world, ann)
    assert world.host.records(fresh=True)[REPO] == before
    j, _ = make_jarvis(tmp_path)
    j.missions, j.qa_deploy = world.missions, world.host
    res = customer_asks(j, ann, "run QA on pull request 3 of app", None, "s")
    assert "Somebody else set up QA" in res["reply"] and not res["proposal"]
    world.at += 1
    assert ann.set_state(REPO, "paused")["sent"] == [REPO]                # it is their repository, so they can stop it
    with pytest.raises(qd.DeployError, match="Somebody else set up QA"):
        ann.set_state(REPO, "on")
    assert "Somebody else set up QA" in customer_asks(j, ann, "resume QA on app", None, "s")["reply"]
    world.at += 1
    ann.set_state(REPO, "removed")
    put(world, ann)
    assert ann.status()["deployments"][0]["yours"] and world.host.records(fresh=True)[REPO]["mode"] == "review"


def test_nobody_signed_in_is_never_taken_for_the_operator(tmp_path, world):  # noqa: F811
    """The real way of telling who is asking, without the stand-in of ``site``."""
    from runtime.tower import make_handler
    j, _ = make_jarvis(tmp_path)
    j.missions, j.qa_deploy = world.missions, world.host
    world.deploy()
    spaces = Workspaces(str(tmp_path / "w.db"))

    class Nobody(make_handler(j.tower, {"127.0.0.1"}, None, {"session": None, "auth": None, "secure": False, "importer": None,
                                                           "ingest_secret": b"", "team": {"workspaces": spaces}}, j, None)):
        def __init__(self):                               # no socket: only who is asking
            pass

        def _member(self):
            return None

        def _operator(self):
            return False
    assert Nobody()._reach() == Reach("", frozenset()) and Nobody()._my_qa() is None


@pytest.fixture
def owned(world, tmp_path):  # noqa: F811
    """A customer who connected GitHub as sam (id 101), deployed QA, and whom GitHub can be asked about."""
    spaces = Workspaces(str(tmp_path / "w.db"), clock=lambda: world.at)
    person = {"via": "google", "id": "55"}
    answers = {"/user": {"id": 101, "login": "sam"}, "/user/installations": {"installations": [{"id": 7}]},
               "/user/installations/7/repositories": {"repositories": [{"full_name": REPO, "permissions": {"admin": True}}]}}
    workspace = spaces.of(person)
    spaces.set_agents(workspace, True, "op")
    follow(spaces, lambda: world.host)
    watch(world.host, lambda: spaces)
    gh = SimpleNamespace(people={101: "sam"}, level={"sam": "admin"}, asked=[], ids={"sam": 101}, unread=None)
    answer = world.gh.answer

    def also(method, path, query, data):
        if path == "/app/installations/7":
            return answer(method, "/app/installations", query, data)[0]
        if "/collaborators" in path:
            login = path.split("/")[5]
            assert (method, path) == ("GET", f"/repos/{REPO}/collaborators/{login}/permission")
            gh.asked.append(login)
            return {"permission": gh.level.get(login, "none"), "user": {"id": gh.ids[login], "login": login}} if login in gh.ids else None
        if path.startswith("/user/"):
            login = gh.people.get(int(path.split("/")[2]))
            return {"id": int(path.split("/")[2]), "login": login} if login else None
        if path == f"/repos/{REPO}" and gh.unread:
            return gh.unread
        return answer(method, path, query, data)
    world.gh.answer, spaces.app = also, lambda: world.app
    spaces.refresh(person, lambda path: answers[path.partition("?")[0]], world.missions.registry, world.app)
    gh.connect = lambda: spaces.refresh(person, lambda path: answers[path.partition("?")[0]], world.missions.registry, world.app)
    gh.spaces, gh.workspace = spaces, workspace
    gh.qa = lambda: CustomerQA(world.host, *[getattr(spaces.reach(person, world.missions.registry), k) for k in ("workspace", "repositories")],
                               lambda: spaces.may_run(workspace), lambda: spaces.reach(person, world.missions.registry).repositories,
                               lambda: spaces.github_accounts(workspace))
    put(world, gh.qa())
    world.at += 1
    return gh


def state(world):  # noqa: F811
    return world.host.records(fresh=True)[REPO]["state"]


def test_qa_stops_when_the_customer_no_longer_administers_the_repository(world, owned):  # noqa: F811
    world.host.tick()
    world.host.tick()
    owned.level["sam"] = "write"
    world.at += 3599
    world.host.tick()
    assert state(world) == "on" and owned.asked == ["sam"]                # at once, then once an hour
    world.at += 1
    wakes = len([o for o in world.gh.orders if qd.WAKE in o["body"]])
    world.host._seen.clear()
    world.host.tick()
    assert state(world) == "paused" and len([o for o in world.gh.orders if qd.WAKE in o["body"]]) == wakes
    world.at += 1
    with pytest.raises(qd.DeployError):
        owned.qa().set_state(REPO, "on")                                  # the twelve hours of the earlier answer are over too
    with pytest.raises(qd.DeployError):
        put(world, owned.qa())


def test_a_new_name_is_still_them_and_their_old_name_is_not(world, owned):  # noqa: F811
    owned.people[101], owned.ids, owned.level = "samuel", {"samuel": 101, "sam": 999}, {"samuel": "admin", "sam": "none"}
    world.host.tick()
    assert state(world) == "on" and owned.asked == ["sam", "samuel"]
    owned.level = {"samuel": "read", "sam": "admin"}                      # somebody else took the old name, and administers it
    world.at += 3601
    world.host.tick()
    assert state(world) == "paused"


def test_a_github_account_that_is_gone_administers_nothing(world, owned):  # noqa: F811
    owned.people, owned.ids = {}, {}
    world.host.tick()
    assert state(world) == "paused"


@pytest.mark.parametrize("wrong", [None, {}, {"permission": "none"}, {"permission": "none", "user": {}},
                                   {"permission": "odd", "user": {"id": 101}}, {"user": {"id": 101, "login": "sam"}}])
def test_nothing_stops_while_github_cannot_be_read(world, owned, wrong):  # noqa: F811
    """Half an answer about them is never a no, though the repository can be read; nor is "not found"
    (None) when it can't be."""
    owned.level["sam"] = "none"
    answer = world.gh.answer
    world.gh.answer = lambda m, path, q, d: (wrong if "/collaborators/" in path
                                             else None if wrong is None and path == f"/repos/{REPO}" else answer(m, path, q, d))
    world.host.tick()
    assert state(world) == "on" and owned.qa().repositories == frozenset(OWNS) and not world.host.barred
    world.gh.answer = answer                                              # and it is asked again at the next look
    world.host.tick()
    assert state(world) == "paused"


def test_a_request_that_began_before_access_ended_starts_nothing(world, owned):  # noqa: F811
    before = owned.qa()
    owned.level["sam"] = "none"
    world.host.tick()
    world.at += 1
    posted = [dict(o) for o in world.gh.orders]
    for act in (lambda: before.set_state(REPO, "on"), lambda: put(world, before)):
        before._reaches(OWNS)                                             # as it was when the request came in
        with pytest.raises(qd.DeployError, match="isn't connected to your account"):
            act()
        assert world.gh.orders == posted                                  # neither an order nor a wake was sent
    assert state(world) == "paused"


def test_access_that_ends_while_an_order_is_being_posted_stops_that_order(world, owned):  # noqa: F811
    """The new order passed every check. Before GitHub has it, the host is told no about the one in force.
    Its pause waits for the order being posted and then stops that one: no later look is needed."""
    publish, asks, woken, denied = world.host.channel.publish, world.host.administers, [], threading.Event()
    world.host.channel.wake = woken.append
    host = threading.Thread(target=world.host.tick)

    def told(*a):
        found = asks(*a)
        if found is False:
            denied.set()
        return found

    def slow(rec):
        if rec["state"] == "on":
            owned.level["sam"] = "none"
            host.start()
            assert denied.wait(10) and state(world) == "on"               # the host knows, and hasn't paused anything yet
        publish(rec)
    world.host.administers, world.host.channel.publish = told, slow
    assert put(world, owned.qa(), per_pr_usd=2) == {"sent": [REPO], "failed": []}
    host.join(10)
    assert not host.is_alive()
    now = world.host.records(fresh=True)[REPO]
    assert now["state"] == "paused" and now["per_pr_usd"] == 2 and woken == []
    assert world.work() == {} and world.models == []


def test_access_that_ends_while_qa_is_being_resumed_costs_nothing(world, owned):  # noqa: F811
    """The host finds it still paused, so there is nothing to ask about. Then the resumed order is in force:
    no run pays for anything, and the next look pauses it without waking QA."""
    owned.qa().set_state(REPO, "paused")
    world.at += 1
    publish, woken = world.host.channel.publish, []
    world.host.channel.wake = woken.append

    def slow(rec):
        if rec["state"] == "on":
            owned.level["sam"] = "none"
            host = threading.Thread(target=world.host.tick)
            host.start()
            host.join(10)
            assert not host.is_alive() and state(world) == "paused"       # that look is over before the order is posted
        publish(rec)
    world.host.channel.publish = slow
    owned.qa().set_state(REPO, "on")
    assert state(world) == "on" and "administers it" in world.work()[REPO][0]["detail"] and world.models == []
    world.host.tick()
    assert state(world) == "paused" and woken == [] and world.models == []


def test_a_pause_that_cannot_be_sent_never_wakes_qa_and_is_sent_later(world, owned):  # noqa: F811
    owned.level["sam"] = "none"
    publish, woken = world.host.channel.publish, []
    world.host.channel.wake = woken.append

    def refuse(rec):
        raise OSError
    world.host.channel.publish = refuse
    assert world.host.tick() is False and state(world) == "on" and woken == []
    with pytest.raises(qd.DeployError):
        owned.qa().run_now()
    owned.level["sam"] = "admin"                                          # given back before the pause could be sent
    assert world.host.tick() is True and woken
    owned.level["sam"], world.host.channel.publish = "none", publish
    world.at += 3601
    world.host.tick()
    assert state(world) == "paused" and len(woken) == 1 and not world.host.barred


def test_a_pause_that_failed_is_sent_at_the_next_look(world, owned):  # noqa: F811
    """Within the hour, so it is that pause being tried again and not the next hourly question."""
    owned.level["sam"] = "none"
    publish, woken = world.host.channel.publish, []
    world.host.channel.wake = woken.append

    def refuse(rec):
        raise OSError
    world.host.channel.publish = refuse
    world.host.tick()
    world.host.channel.publish = publish
    world.at += qd.WATCH_S
    world.host.tick()
    assert state(world) == "paused" and woken == []


def test_github_is_asked_less_and_less_while_it_gives_no_answer(world, owned, monkeypatch):  # noqa: F811
    asks, at, start = world.host.administers, [], world.at

    def down(*a):
        at.append(round(world.at - start))
        raise OSError
    monkeypatch.setattr(world.host, "administers", down)
    for _ in range(40):
        world.host.tick()
        world.at += qd.WATCH_S
    assert at == [0, 300, 900, 2100, 4500, 8100, 11700] and state(world) == "on"
    monkeypatch.setattr(world.host, "administers", asks)
    owned.level["sam"] = "none"
    world.at += 3600
    world.host.tick()
    assert state(world) == "paused"


def test_a_pause_that_raises_is_tried_at_every_look(world, owned, monkeypatch):  # noqa: F811
    owned.level["sam"], tries, pause = "none", [], world.host.set_state

    def broken(*a):
        tries.append(a)
        raise qd.DeployError("GitHub didn't answer")
    monkeypatch.setattr(world.host, "set_state", broken)
    for _ in range(5):
        world.host.tick()
        world.at += qd.WATCH_S
    assert len(tries) == 5
    monkeypatch.setattr(world.host, "set_state", pause)
    world.host.tick()
    assert state(world) == "paused"


@pytest.mark.parametrize("role", ["maintain", "write", "triage", "read", "none"])
def test_only_an_administrator_administers_it(world, owned, role):  # noqa: F811
    owned.level["sam"] = role
    world.host.tick()
    assert state(world) == "paused"


def test_a_check_that_fails_is_logged_without_the_repositorys_name(world, owned, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(world.host, "administers", lambda *a: {}["missing"])
    world.host.tick()
    assert "couldn't be checked: KeyError" in caplog.text and REPO not in caplog.text


def test_a_customers_order_from_before_people_were_named_stops_until_they_deploy_again(world, owned):  # noqa: F811
    now, key = world.host.records(fresh=True)[REPO], world.channel._key

    def signed(rec):
        record = {"enc": qd.seal(qd._canonical(rec), key), "sig": qd.sign(rec, key)}
        return {**world.gh.orders[0], "body": f"<!-- ledgerslab-qa-deploy {json.dumps(record, sort_keys=True)} -->"}
    world.gh.orders[:] = [signed(now)]
    assert state(world) == "on"                                           # signed like this, an order counts
    world.gh.orders[:] = [signed({k: v for k, v in now.items() if k != "people"})]
    assert world.work() == {} and world.models == [] and world.host.records(fresh=True) == {}
    world.at += 6
    owned.connect()
    put(world, owned.qa())
    world.at += 1
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass") and world.models


def test_a_repository_answer_that_says_nothing_is_not_a_no(world, owned):  # noqa: F811
    owned.ids, owned.unread = {}, {"default_branch": "main"}              # the account is there, its access can't be told
    world.host.tick()
    assert state(world) == "on" and owned.qa().repositories == frozenset(OWNS)
    owned.unread = None
    world.host.tick()
    assert state(world) == "paused"


def test_a_yes_to_one_run_is_not_kept_for_the_next(world, owned):  # noqa: F811
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass")
    paid, order = len(world.models), world.host.records(fresh=True)[REPO]
    owned.level["sam"] = "write"                                          # the host hasn't looked, and the order is as it was
    world.gh.pulls[3]["head"]["sha"] = "b" * 40                           # and there is something new to review
    assert "administers it" in world.work()[REPO][0]["detail"] and len(world.models) == paid
    assert world.host.records(fresh=True)[REPO] == order
    owned.level["sam"] = "admin"                                          # it was reviewable: only the answer stopped it
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass") and len(world.models) > paid


def test_they_resume_it_once_they_administer_it_and_connect_again(world, owned):  # noqa: F811
    owned.level["sam"] = "write"
    world.host.tick()
    assert state(world) == "paused"
    owned.level["sam"] = "admin"
    world.at += 6
    with pytest.raises(qd.DeployError):
        owned.qa().set_state(REPO, "on")                                  # not before GitHub has said so again
    owned.connect()
    assert owned.qa().set_state(REPO, "on")["sent"] == [REPO] and state(world) == "on"
    world.at += 1
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass") and world.models
    world.host.tick()
    assert state(world) == "on"


def test_every_run_asks_too_so_a_pause_that_was_never_sent_costs_nothing(world, owned):  # noqa: F811
    """Whatever started the run: another deployment, the hourly run or somebody pressing a button."""
    owned.level["sam"] = "write"
    assert state(world) == "on"
    assert "administers it" in world.work()[REPO][0]["detail"] and world.models == []
    owned.level["sam"] = "odd"                                            # unclear: nothing is paid for either
    assert "didn’t say" in world.work()[REPO][0]["detail"] and world.models == []
    answer, owned.level["sam"] = world.gh.answer, "admin"

    def unread(method, path, query, data):
        if "/collaborators/" in path:
            raise OSError("no answer")
        return answer(method, path, query, data)
    world.gh.answer = unread                                              # the orders can be read, this question can't
    assert "didn’t say" in world.work()[REPO][0]["detail"] and world.models == []
    for half in ({}, {"permission": "admin"}, {"permission": "admin", "user": {}}, {"user": {"id": 101}}, ["admin"], "admin"):
        world.gh.answer = lambda m, path, q, d, half=half: half if "/collaborators/" in path else answer(m, path, q, d)
        assert "didn’t say" in world.work()[REPO][0]["detail"] and world.models == []
    world.gh.answer = answer
    world.at += 1
    assert world.work()[REPO][0]["status"].startswith("reviewed: qa:pass")


def test_an_order_that_names_nobody_is_paused_if_the_host_ever_reads_one(world, owned, monkeypatch):  # noqa: F811
    """``read`` drops such an order, so this only holds if that ever changes."""
    records, sent = world.host.records, []
    monkeypatch.setattr(world.host, "records", lambda fresh=False: {
        n: {k: v for k, v in r.items() if k != "people"} for n, r in records(fresh).items()})
    monkeypatch.setattr(world.host, "set_state", lambda *a: sent.append(a) or {"failed": []})
    world.host.tick()
    assert sent == [(REPO, "paused", "administrator")]


def test_an_order_changed_while_github_was_asked_is_paused_too(world, owned, monkeypatch):  # noqa: F811
    owned.level["sam"] = "none"
    asks, woken = world.host.administers, []

    def slow(*a):
        found = asks(*a)
        put(world, owned.qa(), per_pr_usd=2)                              # the customer changes it meanwhile
        return found
    monkeypatch.setattr(world.host, "administers", slow)
    world.host.channel.wake = woken.append
    world.host.tick()
    assert world.host.records(fresh=True)[REPO]["per_pr_usd"] == 2 and state(world) == "paused" and woken == []


def test_access_given_back_while_github_was_asked_is_kept(world, owned, monkeypatch):  # noqa: F811
    """The answer that they don't administer it is older than GitHub's answer to them that they do."""
    asks, again = world.host.administers, []

    def slow(*a):
        found = asks(*a)
        if not again:
            again.append(world.at)
            world.at += 6
            owned.connect()
            owned.level["sam"] = "admin"
            put(world, owned.qa(), per_pr_usd=2)
        return found
    owned.level["sam"] = "none"
    monkeypatch.setattr(world.host, "administers", slow)
    for _ in range(2):
        world.host.tick()
        assert state(world) == "on" and owned.qa().repositories == frozenset(OWNS) and not world.host.barred


def test_an_order_stands_only_while_somebody_it_names_administers_it(world, owned, monkeypatch):  # noqa: F811
    """The runs ask about the accounts in the order, so the host never leaves on an order that every run refuses."""
    owned.ids["kim"], owned.people[102], owned.level = 102, "kim", {"sam": "none", "kim": "admin"}
    monkeypatch.setattr(owned.spaces, "github_accounts", lambda w: [(101, "sam"), (102, "kim")])
    assert "administers it" in world.work()[REPO][0]["detail"]
    world.host.tick()
    assert state(world) == "paused" and owned.qa().repositories == frozenset(OWNS)
    world.at += 1
    owned.qa().set_state(REPO, "on")                                      # kim starts it again, and is named now
    world.at += 1
    world.host.tick()
    assert state(world) == "on" and world.work()[REPO][0]["status"].startswith("reviewed: qa:pass")


def test_a_new_order_that_names_who_administers_it_is_kept(world, owned, monkeypatch):  # noqa: F811
    owned.ids["kim"], owned.people[102], owned.level = 102, "kim", {"sam": "none", "kim": "admin"}
    monkeypatch.setattr(owned.spaces, "github_accounts", lambda w: [(101, "sam"), (102, "kim")])
    asks, again = world.host.administers, []

    def slow(*a):
        found = asks(*a)
        if not again:
            again.append(put(world, owned.qa(), per_pr_usd=2))
        return found
    monkeypatch.setattr(world.host, "administers", slow)
    for _ in range(2):
        world.host.tick()
        assert state(world) == "on" and not world.host.barred


def test_a_host_made_before_the_sign_in_checks_what_is_already_deployed(world, owned):  # noqa: F811
    """A restart: the customer is already switched on and nothing about them changes."""
    made, later = qd.QADeployments(world.missions, world.channel, [], world.host.key, world.events, clock=lambda: world.at), []
    made.sleep = lambda s: None
    watch(made, lambda: later[0] if later else None)
    owned.level["sam"] = "none"
    made.tick()
    assert state(world) == "on"                                           # no sign-in yet, so nobody to ask about
    later.append(owned.spaces)
    made.tick()
    assert state(world) == "paused"


def test_one_unclear_answer_does_not_hide_a_member_who_administers_it():
    def ask(who, login):
        if login == "odd":
            raise OSError
        return login == "sam"
    assert qd.anybody(ask, [(1, "odd"), (2, "sam")]) is True
    assert qd.anybody(ask, [(3, "ann")]) is False and qd.anybody(ask, []) is False
    with pytest.raises(OSError):
        qd.anybody(ask, [(1, "odd"), (3, "ann")])


def test_a_customers_order_says_who_to_ask_about(world):  # noqa: F811
    for people in (lambda: [], lambda: [(0, "sam")], lambda: [(101, "sam/../x")]):
        with pytest.raises(qd.DeployError, match="connect GitHub again"):
            put(world, CustomerQA(world.host, ANN, OWNS, True, people=people))
    with pytest.raises(qd.DeployError, match="at most 20"):
        put(world, CustomerQA(world.host, ANN, OWNS, True, people=lambda: [(n, "sam") for n in range(1, 22)]))
    assert world.gh.orders == []
    world.deploy()
    assert "people" not in world.host.records(fresh=True)[REPO]


def test_the_administrators_own_qa_is_never_stopped_by_it(world, owned):  # noqa: F811
    owned.level["sam"] = "none"
    world.deploy()
    world.host.tick()
    assert state(world) == "on" and owned.asked == []
