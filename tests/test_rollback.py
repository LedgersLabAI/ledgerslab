"""Agent versions in use: tagged, watched, and undone when they do worse (RSI-6)."""
import json

import pytest

from runtime import improve, rollback, rsi
from runtime.agent_definition import at_commit, policy
from runtime.handover import Journal
from runtime.policy import BROKEN_MODEL
from tests.test_improve import LOGIN, Hub
from tests.test_rsi import ON, SECRET, git, refused, repo  # noqa: F401

RULE = policy("evaluation")


class Versions(Hub):
    """GitHub with tags, and tasks that hold signed stage records."""

    def __init__(self, checkout):
        super().__init__(checkout)
        self.checkout, self.tags, self.tasks, self.staging = checkout, {}, {}, None

    def get(self, path):
        rel = path.removeprefix(self.base)
        if rel == "/git/ref/heads/staging":
            return {"object": {"sha": self.staging or git(self.checkout, "rev-parse", "HEAD")}}
        if rel.startswith("/git/matching-refs/tags/"):
            start = "refs/tags/" + rel.rsplit("/", 1)[1]
            return [{"ref": r, "object": {"sha": s}} for r, s in self.tags.items() if r.startswith(start)]
        if rel.startswith("/issues?"):
            page = int(rel.rpartition("&page=")[2])
            newest = [{"number": 1, "pull_request": {}}, *({"number": n} for n in reversed(self.tasks))]
            return newest[100 * (page - 1):100 * page]
        number = rel.split("/")[2] if rel.startswith("/issues/") else ""
        if number.isdigit() and int(number) in self.tasks:
            return self.tasks[int(number)] if rel.endswith("page=1") else []
        return super().get(path)

    def write(self, method, rel, body):
        if rel == "/git/refs":
            self.tags[body["ref"]] = body["sha"]
            return {}
        number = rel.split("/")[2] if rel.startswith("/issues/") else ""
        if rel.endswith("/comments") and int(number) in self.tasks:
            self.tasks[int(number)].append({"user": {"login": LOGIN}, "body": body["body"]})
            return {}
        return super().write(method, rel, body)

    def work(self, version, count=6, usd=1.0, failed=0):
        """``count`` finished tasks, each with ``failed`` failed attempts first."""
        for _ in range(count):
            number = 1000 + len(self.tasks)
            self.tasks[number] = []
            for r in task(version, usd, failed):
                Journal(self, number, "digest", LOGIN, SECRET).write(r)


def task(version, usd=1.0, failed=0):
    return ([{"stage": "ready", "action": "failed", "vendor": "v", "usd": 0.0, "agents": version}] * failed
            + [{"stage": s, "action": "passed", "vendor": "v", "usd": usd / 4, "agents": version}
               for s in rollback.STAGE_ORDER])


def release(repo, version, text):  # noqa: F811
    """Merge a new version into the branch in use."""
    rules, manifest = repo / "agents/prompts/rules.md", repo / "agents/manifest.json"
    rules.write_text(rules.read_text() + text + "\n")
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "version": version}, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", version)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def world(repo):  # noqa: F811
    hub = Versions(repo)
    first = git(repo, "rev-parse", "HEAD")
    second = release(repo, "agents-v2", "Be quick.")

    def push(gh, sha, branch):
        hub.branches[branch] = sha

    def fetch(gh, sha):
        git(repo, "cat-file", "-e", sha)          # both branches are in this checkout already

    def watch(env=ON):
        return rollback.watch(hub, LOGIN, SECRET, push=push, fetch=fetch, repo=repo, env=env)
    watch.hub, watch.repo, watch.push, watch.first, watch.second = hub, repo, push, first, second
    watch.fetch = fetch
    return watch


def undone(world):
    """The one open pull request restores agents-v1 exactly, for a person."""
    pull, = world.hub.pulls
    sha = world.hub.branches[pull["head"]["ref"]]
    assert at_commit(world.repo, sha).digest == at_commit(world.repo, world.first).digest
    assert pull["base"] == "staging" and world.hub.labels[pull["number"]] == ["self-improvement", "needs-human"]
    assert "A person merges this" in pull["body"]
    return pull


@pytest.mark.rule("RSI-6")
def test_the_version_in_use_is_tagged_once_where_it_arrived(world):
    release_commit = world.second
    (world.repo / "runtime/budget.py").write_text("LIMIT = 2\n")
    git(world.repo, "commit", "-qam", "other work")
    assert world()["tagged"] is True
    assert world.hub.tags == {"refs/tags/agents-v2": release_commit}
    assert world()["tagged"] is False


@pytest.mark.rule("RSI-6")
def test_a_tag_that_names_another_definition_is_refused_not_moved(world):
    world.hub.tags["refs/tags/agents-v2"] = world.first
    refused("RSI-6", world)
    assert world.hub.tags == {"refs/tags/agents-v2": world.first}


def test_a_longer_tag_is_not_mistaken_for_this_one(world):
    world.hub.tags["refs/tags/agents-v21"] = world.first
    assert world()["tagged"] is True


@pytest.mark.rule("RSI-6")
@pytest.mark.parametrize("worse, says", [({"usd": 1.5}, "from $1.00 to $1.50"),
                                         ({"failed": 2}, "from 100% to 67%")])
def test_a_regression_opens_a_rollback_for_a_person(world, worse, says):
    world.hub.work("agents-v1")
    world.hub.work("agents-v2", **worse)
    out = world()
    assert out["verdict"] == "worse" and out["opened"] == 900
    assert says in undone(world)["body"]
    with pytest.raises(rollback.NoRoom, match="already waiting"):
        world()                    # the next day opens no second one, and still says so
    assert len(world.hub.pulls) == 1


def test_a_version_that_does_as_well_stays(world):
    world.hub.work("agents-v1")
    world.hub.work("agents-v2", usd=1.1)
    assert world()["verdict"] == "fine" and not world.hub.pulls


@pytest.mark.rule("QH-5")
def test_too_little_or_unknown_is_never_called_fine(world):
    world.hub.work("agents-v1")
    world.hub.work("agents-v2", count=RULE["regression_min_tasks"] - 1, usd=9)
    assert world()["verdict"] == "unknown"
    world.hub.work("agents-v2", count=1, usd=9)
    assert world()["verdict"] == "worse"
    unpriced = {n: task("a") for n in range(6)}
    del unpriced[0][0]["usd"]
    numbers = rollback.measure(unpriced, "a")
    assert numbers["usd_per_passed_task"] is None and numbers["success_rate"] == 1
    assert rollback.compare(rollback.measure({n: task("b") for n in range(6)}, "b"), numbers, RULE)[0] == "unknown"


def test_only_what_the_version_did_itself_counts():
    fair = {"stage": "ready", "action": "failed", "usd": 0.1, "agents": "a"}
    tasks = {1: [{**fair, "budget": True}, {**fair, "reason": BROKEN_MODEL[0]}, *task("a")],
             2: [*task("a")[:2], *task("b")[2:]],                     # changed version half-way
             3: [{k: v for k, v in r.items() if k != "agents"} for r in task("a")]}   # before versions were signed
    out = rollback.measure(tasks, "a")
    assert out["tasks"] == 1 and out["attempts"] == 4 and out["success_rate"] == 1
    assert out["usd_per_passed_task"] == pytest.approx(1.2)           # the money was still spent


def test_a_regression_with_no_free_place_is_reported_not_lost(world):
    world.hub.work("agents-v1")
    world.hub.work("agents-v2", usd=2)
    world.hub.pulls = [{"head": {"ref": r}, "labels": []} for r in "abc"]
    with pytest.raises(rollback.NoRoom, match="limit is 3"):
        world()
    assert not world.hub.branches


@pytest.mark.rule("RSI-6")
def test_a_person_can_roll_back_in_one_step(world):
    out = rollback.roll_back(world.hub, push=world.push, fetch=world.fetch, repo=world.repo, env=ON)
    assert (out["from"], out["to"]) == ("agents-v2", "agents-v1")
    assert "A person asked" in undone(world)["body"]
    assert git(world.repo, "status", "--porcelain") == ""


def test_a_restored_version_is_not_swapped_back_for_the_one_that_failed(world):
    rollback.roll_back(world.hub, push=world.push, fetch=world.fetch, repo=world.repo, env=ON)
    sha, = world.hub.branches.values()
    git(world.repo, "merge", "-q", "--no-ff", "-m", "roll back", sha)
    world.hub.pulls.clear()
    history = rollback.releases(world.repo)
    assert [r.definition.version for r in history] == ["agents-v1", "agents-v2", "agents-v1"]
    assert rollback.before(history) is None and world()["verdict"] == "first version"
    refused("RSI-6", rollback.roll_back, world.hub, push=world.push, fetch=world.fetch, repo=world.repo, env=ON)
    release(world.repo, "agents-v3", "Be careful.")                   # the next one falls back to v1, not v2
    assert rollback.before(rollback.releases(world.repo)).definition.version == "agents-v1"


@pytest.mark.rule("RSI-7")
def test_off_reads_and_writes_nothing(world):
    refused("RSI-7", world, env={})
    refused("RSI-7", rollback.roll_back, None, push=None, fetch=None, repo=world.repo, env={})
    assert not world.hub.tags and not world.hub.pulls


def test_a_rollback_waits_until_main_and_staging_have_the_same_version(world):
    world.hub.staging = world.first
    with pytest.raises(improve.Skipped, match="promote"):
        rollback.roll_back(world.hub, push=world.push, fetch=world.fetch, repo=world.repo, env=ON)


@pytest.mark.rule("RSI-6")
def test_the_pull_request_holds_only_the_rollback_when_main_and_staging_differ(world):
    def moved(branch, name):
        git(world.repo, "checkout", "-q", "-B", branch, world.second)
        (world.repo / name).write_text("x = 1\n")
        git(world.repo, "add", "-A")
        git(world.repo, "commit", "-qm", name)
        return git(world.repo, "rev-parse", "HEAD")
    world.hub.staging = moved("on-staging", "staging_only.py")
    moved("on-main", "main_only.py")                                   # the workflow runs here
    rollback.roll_back(world.hub, push=world.push, fetch=world.fetch, repo=world.repo, env=ON)
    undone(world)
    sha, = world.hub.branches.values()
    assert git(world.repo, "rev-parse", f"{sha}^") == world.hub.staging
    assert git(world.repo, "diff", "--name-only", world.hub.staging, sha).split() == [
        "agents/manifest.json", "agents/prompts/rules.md"]


def test_attempts_that_say_nothing_do_not_count_towards_the_minimum():
    empty = [{"stage": "ready", "action": "failed", "usd": 0.1, "agents": "b", "budget": True}]
    failing = task("b", failed=9)
    old = rollback.measure({n: task("a") for n in range(6)}, "a")
    new = rollback.measure({**{n: empty for n in range(4)}, 4: failing}, "b")
    assert (new["tasks"], new["judged"]) == (5, 1)
    assert rollback.compare(old, new, RULE) == ("unknown", [])


@pytest.mark.parametrize("failed, verdict", [(6, "fine"), (7, "worse")])
def test_a_drop_of_exactly_the_limit_is_not_a_regression(failed, verdict):
    def side(failed):
        return {"judged": 9, "passed": 9, "attempts": 20, "failed": failed,
                "success_rate": 1 - failed / 20, "usd_per_passed_task": 1.0}
    assert rollback.compare(side(4), side(failed), RULE)[0] == verdict


@pytest.mark.rule("RSI-6")
def test_a_baseline_older_than_the_newest_page_is_still_found(world):
    world.hub.work("agents-v1", count=5)
    world.hub.work("agents-v2", count=100, usd=2)
    out = world()
    assert out["verdict"] == "worse" and out["before"]["passed"] == 5


def test_a_pull_request_left_without_its_labels_gets_them_on_the_next_run(world, monkeypatch):
    def ask():
        return rollback.roll_back(world.hub, push=world.push, fetch=world.fetch, repo=world.repo, env=ON)
    write = world.hub.write

    def fails(method, rel, body):
        if rel.endswith("/labels"):
            raise RuntimeError("GitHub is down")
        return write(method, rel, body)
    monkeypatch.setattr(world.hub, "write", fails)
    with pytest.raises(RuntimeError):
        ask()
    monkeypatch.setattr(world.hub, "write", write)
    with pytest.raises(improve.Skipped, match="#900 for this rollback is already waiting"):
        ask()
    undone(world)


@pytest.mark.parametrize("command, code", [("rollback", 1), ("watch", 0)])
def test_a_rollback_a_person_asked_for_never_looks_done_when_it_is_not(monkeypatch, capsys, command, code):
    from types import SimpleNamespace

    from runtime import caliber, elastic_cli
    from runtime.__main__ import main
    gh = SimpleNamespace(secret_values=lambda: ())
    monkeypatch.setenv(rsi.SWITCH, "on")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setattr(elastic_cli, "setup", lambda **kw: SimpleNamespace(gh=gh, login=LOGIN, secret=SECRET))
    monkeypatch.setattr(caliber, "open_flag", lambda *a: False)

    def skips(*a, **kw):
        raise improve.Skipped("the limit is 3")
    monkeypatch.setattr(rollback, "roll_back", skips)
    monkeypatch.setattr(rollback, "watch", skips)
    assert main(["rsi", command]) == code and "the limit is 3" in capsys.readouterr().out


def test_the_commands_refuse_off_and_outside_the_workflow(monkeypatch, capsys):
    from runtime.__main__ import main
    for command in ("watch", "rollback"):
        monkeypatch.delenv(rsi.SWITCH, raising=False)
        assert main(["rsi", command]) == 2 and "RSI-7" in capsys.readouterr().out
        monkeypatch.setenv(rsi.SWITCH, "on")
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
        assert main(["rsi", command]) == 2 and "workflow on main" in capsys.readouterr().out
