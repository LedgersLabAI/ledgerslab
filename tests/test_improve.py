"""The self-improvement loop: propose, score, and at most one pull request."""
import dataclasses
import functools
import json
import re
import subprocess
from pathlib import Path

import pytest

from runtime import bench, improve, rsi
from runtime.agent_definition import at_commit
from runtime.budget import WEEK_SECONDS
from tests.test_rsi import (MARK, MODELS, ON, SECRET, FakeModels, git, held_out, ledger, refused,  # noqa: F401
                            repo, team, this_interpreter, withheld_set)

LOGIN, NOW = "quadrahelm[bot]", 2_000_000_000.0
FROZEN_TASKS = bench.frozen_tasks                  # the real loader: ``world`` replaces it
ROOT = Path(__file__).resolve().parents[1]


class Hub:
    """GitHub: comments on one issue, pull requests and branches."""
    repo, base = "LedgersLabAI/ledgerslab", "/repos/LedgersLabAI/ledgerslab"

    def __init__(self, checkout):
        self.agents, self.bench = (git(checkout, "rev-parse", f"HEAD:{p}") for p in ("agents", "bench"))
        self.comments, self.pulls, self.branches, self.labels = [], [], {}, {}

    def get(self, path):
        rel = path.removeprefix(self.base)
        if rel.startswith("/issues/265/comments"):
            return self.comments if rel.endswith("page=1") else []
        if rel.startswith("/pulls?"):
            return self.pulls
        if rel == "/git/trees/staging":
            return {"tree": [{"path": "agents", "sha": self.agents}, {"path": "bench", "sha": self.bench}]}
        if rel.startswith("/git/ref/heads/"):
            return {"object": {"sha": self.branches[rel.removeprefix("/git/ref/heads/")]}}
        if rel.startswith("/issues?"):
            return []
        raise AssertionError(path)

    def write(self, method, rel, body):
        assert method == "POST"
        if rel == "/issues/265/comments":
            self.comments.append({"user": {"login": LOGIN}, "body": body["body"]})
            return {}
        if rel == "/pulls":
            pull = {**body, "number": 900 + len(self.pulls), "head": {"ref": body["head"]}, "labels": []}
            self.pulls.append(pull)
            return pull
        number = int(re.fullmatch(r"/issues/(\d+)/labels", rel)[1])
        self.labels[number] = body["labels"]
        return {}


def proposal(**change):
    edit = {"file": "prompts/rules.md", "old": "", "new": ""}
    return {"target": "cost_per_success_usd", "reason": "Fewer calls", "edits": [edit], **change}


class Models(FakeModels):
    """Also answers the proposer, with one marked line in the rules."""

    def __init__(self, tasks, answer, **kw):
        super().__init__(tasks, **kw)
        self.answer, self.asked = answer, []

    def __call__(self, method, url, headers, body, timeout):
        payload = json.loads(body)
        if "You improve a team" in json.dumps(payload["messages"][0]):
            self.asked.append(payload)
            return 200, json.dumps({"model": payload["model"], "choices": [
                {"message": {"content": self.answer}}],
                "usage": {"prompt_tokens": 9000, "completion_tokens": 200, "cost": 0.05}}).encode()
        return super().__call__(method, url, headers, body, timeout)


@pytest.fixture
def world(repo, monkeypatch):  # noqa: F811
    tasks = held_out()[:1]
    monkeypatch.setattr(bench, "frozen_tasks", lambda *a: tasks)
    hub = Hub(repo)
    first = (repo / "agents/prompts/rules.md").read_text().splitlines()[0]
    good = json.dumps(proposal(edits=[{"file": "prompts/rules.md", "old": first, "new": first + " " + MARK}]))

    def run(answer=good, now=NOW, stopped=lambda: False, env=ON, push=None, budget=None, **kw):
        budget = budget or ledger()
        run.models = Models(tasks, answer, **{"usd": lambda new: 0.01 if new else 0.02, **kw})
        run.budget = budget

        def to_hub(gh, sha, branch):
            hub.branches[branch] = sha
        return improve.cycle(lambda: hub, LOGIN, SECRET, 265, team(budget, run.models), budget,
                             push=push or to_hub, stopped=stopped, repo=repo, env=env, now=lambda: now)
    run.hub, run.repo, run.good = hub, repo, good
    run.records = lambda: improve.journal(hub, 265, LOGIN, SECRET).read()
    return run


def publish(run, result, baseline=None, tasks=None):
    """Publish ``result`` as the cycle would, against the version in use."""
    current = at_commit(run.repo, git(run.repo, "rev-parse", "staging")).digest
    return improve.publish(run.hub, improve.journal(run.hub, 265, LOGIN, SECRET), result, SECRET,
                           baseline or current, held_out() if tasks is None else tasks, run.repo)


def skipped(run, **kw):
    with pytest.raises(improve.Skipped) as caught:
        run(**kw)
    assert not run.models.calls and not run.models.asked, "a skipped cycle must not pay for anything"
    return str(caught.value)


# -- a whole cycle ----------------------------------------------------------------

@pytest.mark.rule("RSI-2")
def test_a_winning_proposal_becomes_one_pull_request_for_a_person(world):
    before = git(world.repo, "status", "--porcelain"), git(world.repo, "rev-parse", "HEAD")
    assert world() == {"opened": 900, "version": "agents-v2"}
    pull, = world.hub.pulls
    assert pull["base"] == "staging" and pull["head"]["ref"] == "self-improvement/agents-v2"
    assert world.hub.labels == {900: ["self-improvement"]}
    assert "A person merges this" in pull["body"] and "Fewer calls" in pull["body"]
    card = json.loads(pull["body"].split("```json\n")[1].split("\n```")[0])
    assert rsi.verify(card, SECRET) and card["verdict"] == "accept"
    sha = world.hub.branches["self-improvement/agents-v2"]
    assert card["versions"]["candidate"]["commit"] == sha
    assert at_commit(world.repo, sha).version == "agents-v2"
    changed = git(world.repo, "diff", "--name-only", "HEAD", sha).split()
    assert changed == ["agents/manifest.json", "agents/prompts/rules.md"]
    vendor = card["vendors"]["proposer"]
    message = git(world.repo, "show", "-s", "--format=%B", sha)
    assert f"Proposer-Vendor: {vendor}" in message and card["vendors"]["evaluation"] != vendor
    # The checkout the evaluator runs from is untouched.
    assert (git(world.repo, "status", "--porcelain"), git(world.repo, "rev-parse", "HEAD")) == before
    start, result, opened = world.records()
    assert start["reserved_usd"] == improve.PROPOSAL_USD + 6 and opened["pull"] == 900
    assert 0 < result["charged_usd"] == pytest.approx(world.budget.spent())


def test_a_losing_proposal_is_recorded_and_the_next_proposer_is_told(world):
    out = world(usd=lambda new: 0.02)
    assert out["verdict"] == "reject" and not world.hub.pulls and not world.hub.branches
    first = world.records()[0]["proposer"]
    out = world(usd=lambda new: 0.02, now=NOW + WEEK_SECONDS + 1)
    asked = world.models.asked[0]["messages"][-1]["content"]
    asked = asked if isinstance(asked, str) else asked[0]["text"]
    assert '"verdict": "reject"' in asked and "prompts/rules.md" in asked
    assert "Fewer calls" not in asked                       # never an earlier model's words
    assert world.records()[2]["proposer"] != first          # the companies take turns
    assert out["version"] == "agents-v3"                    # a tag is never used twice


# -- what stops it, before any money ----------------------------------------------------

@pytest.mark.rule("RSI-7")
def test_the_loop_is_off_unless_switched_on(world):
    refused("RSI-7", world, env={})
    assert not world.hub.comments and not world.models.asked


def test_one_improvement_at_a_time_and_never_a_fourth_pull_request(world):
    def pull(ref, *labels):
        return {"head": {"ref": ref}, "labels": [{"name": lb} for lb in labels]}
    world.hub.pulls = [pull("self-improvement/agents-v2")]
    assert "already waiting" in skipped(world)
    world.hub.pulls = [pull("renamed", "self-improvement")]
    assert "already waiting" in skipped(world)
    world.hub.pulls = [pull("a"), pull("b"), pull("c")]
    assert "limit is 3" in skipped(world)


def test_a_cycle_runs_once_a_week(world):
    world(usd=lambda new: 0.02)
    assert "already run" in skipped(world, now=NOW + WEEK_SECONDS - 60)


def test_a_stop_or_another_version_on_staging_starts_nothing(world):
    assert "stopped" in skipped(world, stopped=lambda: True)
    agents, world.hub.agents = world.hub.agents, "0" * 40
    assert "another agent version" in skipped(world)
    world.hub.agents, world.hub.bench = agents, "0" * 40
    assert "another benchmark" in skipped(world)


@pytest.fixture
def growing(world, monkeypatch, tmp_path):
    """The real loader on a manifest of one held-out task. Calling it pins a second
    one on disk, behind the back of a process that has already read the first."""
    data, path = json.loads(bench.MANIFEST.read_text()), tmp_path / "manifest.json"
    pins = data["held_out"]["tasks"]
    first = bench.id_hash(held_out()[0].id)
    second = next(k for k in pins if k != first)

    def write(*keys):
        kept = {**data["held_out"], "tasks": {k: pins[k] for k in keys}}
        path.write_text(json.dumps({**data, "held_out": kept}))
    write(first)
    monkeypatch.setattr(bench, "MANIFEST", path)
    monkeypatch.setattr(bench, "frozen_tasks", FROZEN_TASKS)
    bench.manifest.cache_clear()
    yield lambda: write(first, second)
    bench.manifest.cache_clear()


@pytest.mark.rule("RSI-2")
def test_a_benchmark_that_grows_during_the_evaluation_makes_the_result_stale(world, growing):
    with pytest.raises(improve.Skipped, match="benchmark changed"):
        world(push=lambda gh, sha, branch: (world.hub.branches.update({branch: sha}), growing()))
    assert not world.hub.pulls and improve.pending(world.records()) is None


@pytest.mark.rule("RSI-2")
def test_a_benchmark_that_grows_while_a_result_waits_makes_it_stale(world, growing):
    full = [{"head": {"ref": r}, "labels": []} for r in "abc"]
    with pytest.raises(improve.Skipped, match="limit"):
        world(push=lambda gh, sha, branch: (world.hub.branches.update({branch: sha}),
                                            world.hub.pulls.extend(full)))
    world.hub.pulls.clear()
    assert improve.pending(world.records()) and len(bench.manifest()["held_out"]["tasks"]) == 1
    growing()
    assert "already run" in skipped(world, now=NOW + 60)
    assert not world.hub.pulls and improve.pending(world.records()) is None


@pytest.mark.rule("RSI-2")
def test_a_benchmark_that_changes_on_staging_during_the_evaluation_waits(world):
    bench_sha = world.hub.bench
    with pytest.raises(improve.Skipped, match="another benchmark"):
        world(push=lambda gh, sha, branch: (world.hub.branches.update({branch: sha}),
                                            setattr(world.hub, "bench", "0" * 40)))
    assert not world.hub.pulls and improve.pending(world.records())
    world.hub.bench = bench_sha
    assert world(now=NOW + 60)["opened"] and not world.models.calls


@pytest.mark.rule("RSI-2")
@pytest.mark.parametrize("waits", [False, True])
def test_staging_that_changes_during_the_last_reads_opens_nothing(world, monkeypatch, waits):
    if waits:                                   # an accepted result that found no free place
        full = [{"head": {"ref": r}, "labels": []} for r in "abc"]
        with pytest.raises(improve.Skipped, match="limit"):
            world(push=lambda gh, sha, branch: (world.hub.branches.update({branch: sha}),
                                                world.hub.pulls.extend(full)))
        world.hub.pulls.clear()
    get = world.hub.get

    def moving(path):
        found = get(path)
        if "/git/ref/heads/" in path:
            world.hub.bench = "0" * 40
        return found
    monkeypatch.setattr(world.hub, "get", moving)
    with pytest.raises(improve.Skipped, match="another benchmark"):
        world(now=NOW + 60)
    assert not world.hub.pulls and improve.pending(world.records())


@pytest.mark.rule("QH-6")
def test_a_lost_run_counts_in_full_and_the_weekly_share_holds_across_runners(world, monkeypatch):
    start = {"kind": "start", "cycle": "x", "at": NOW - 10, "reserved_usd": 15.0}
    assert improve.week_spend([start], NOW) == 15.0
    assert improve.week_spend([start, {"kind": "result", "cycle": "x", "charged_usd": 2.5}], NOW) == 2.5
    assert improve.week_spend([start], NOW + WEEK_SECONDS) == 0.0
    improve.journal(world.hub, 265, LOGIN, SECRET).write(start)
    monkeypatch.setattr(improve, "check_due", lambda *a: None)
    assert "weekly share" in skipped(world)


def test_the_reservation_is_signed_before_the_first_paid_call(world):
    class Died(BaseException):
        pass

    def dies(new):
        raise Died
    with pytest.raises(Died):
        world(usd=dies)
    record, = world.records()
    assert record["kind"] == "start" and improve.week_spend([record], NOW) == record["reserved_usd"]


def test_a_stop_during_a_cycle_ends_it_without_a_verdict(world):
    asked = []

    def stopped():
        asked.append(1)
        return len(asked) > 4
    out = world(stopped=stopped)
    assert out["verdict"] == "none" and "stop" in out["error"] and not world.hub.pulls
    assert len(world.models.calls) + len(world.models.asked) == 3


def test_a_forged_record_is_not_believed(world):
    improve.journal(world.hub, 265, LOGIN, b"x" * 32).write({"kind": "start", "cycle": "x", "at": NOW, "reserved_usd": 20.0})
    assert world.records() == [] and "opened" in world()


# -- the pull request -------------------------------------------------------------------------

def test_an_accepted_version_waits_for_room_and_is_opened_without_paying_again(world):
    full = [{"head": {"ref": r}, "labels": []} for r in "abc"]
    with pytest.raises(improve.Skipped, match="limit"):
        world(push=lambda gh, sha, branch: (world.hub.branches.update({branch: sha}),
                                            world.hub.pulls.extend(full)))
    world.hub.pulls.clear()
    assert world(now=NOW + 60)["opened"] and not world.models.asked and not world.models.calls


def test_a_branch_that_moved_after_scoring_is_not_published(world):
    refused("RSI-2", world, push=lambda gh, sha, branch: world.hub.branches.update({branch: "f" * 40}))
    assert not world.hub.pulls


def test_an_altered_scorecard_is_not_published(world):
    world()
    result = next(r for r in world.records() if r["kind"] == "result")
    result["card"]["metrics"]["candidate"]["task_success"]["median"] = 0.5
    assert "not signed" in refused("RSI-2", publish, world, result)


@pytest.mark.rule("RSI-2")
def test_a_genuine_scorecard_for_something_else_cannot_be_replayed(world, monkeypatch):
    """Each card here is really signed: only what it was for differs."""
    world()
    result = next(r for r in world.records() if r["kind"] == "result")
    digest = result["card"]["versions"]["baseline"]["digest"]
    assert "another evaluation" in refused("RSI-2", publish, world, {**result, "cycle": "later"})
    assert "candidate commit" in refused("RSI-2", publish, world, {**result, "commit": "f" * 40})
    assert "candidate version" in refused("RSI-2", publish, world, {**result, "candidate_digest": "f" * 64})
    assert "baseline" in refused("RSI-2", publish, world, result, baseline="f" * 64)
    assert "benchmark" in refused("RSI-2", publish, world, result, tasks=[])
    for missing in ("commit", "candidate_digest"):
        refused("RSI-2", publish, world, {k: v for k, v in result.items() if k != missing})
    data = bench.manifest()
    monkeypatch.setattr(bench, "manifest", lambda: {**data, "version": "quadrahelm-bench-v2"})
    assert "benchmark" in refused("RSI-2", publish, world, result, baseline=digest)
    assert len(world.hub.pulls) == 1                 # only the cycle's own


def test_an_accepted_version_scored_on_an_older_benchmark_is_not_opened(world, monkeypatch):
    full = [{"head": {"ref": r}, "labels": []} for r in "abc"]
    with pytest.raises(improve.Skipped, match="limit"):
        world(push=lambda gh, sha, branch: (world.hub.branches.update({branch: sha}),
                                            world.hub.pulls.extend(full)))
    world.hub.pulls.clear()
    data = bench.manifest()
    monkeypatch.setattr(bench, "manifest", functools.cache(lambda: {**data, "version": "quadrahelm-bench-v2"}))
    assert "already run" in skipped(world, now=NOW + 60) and not world.hub.pulls


@pytest.mark.rule("RSI-2")
def test_a_waiting_result_from_before_the_binding_fields_makes_room_for_a_fresh_one(world):
    """It can never be published, so it must not block every later cycle."""
    world()
    result = next(r for r in world.records() if r["kind"] == "result")
    card = {k: v for k, v in result["card"].items() if k not in ("evaluation", "signature")}
    card["signature"] = rsi._mac(card, SECRET)
    old = {k: v for k, v in result.items() if k not in ("commit", "candidate_digest", "charged_usd")}
    improve.journal(world.hub, 265, LOGIN, SECRET).write({**old, "cycle": "before", "card": card})
    world.hub.pulls.clear()
    assert improve.pending(world.records())["cycle"] == "before"
    assert "already run" in skipped(world, now=NOW + 60)
    assert improve.pending(world.records()) is None
    assert [r["cycle"] for r in world.records() if r["kind"] == "stale"] == ["before"]
    assert world(now=NOW + improve.WEEK_SECONDS + 60)["opened"] and world.models.asked


def test_the_models_reason_cannot_break_out_of_its_block(world):
    good = json.loads(world.good)
    world(json.dumps({**good, "reason": "x\n```\nCloses #1 @someone"}))
    body = world.hub.pulls[0]["body"]
    assert "x ''' Closes #1 @someone" in body.split("```text\n")[1].split("\n```")[0]


# -- the proposal ----------------------------------------------------------------------------------

@pytest.mark.rule("RSI-1")
@pytest.mark.parametrize("change", [
    {"edits": [{"file": "policy/caps.json", "old": "1", "new": "2"}]},
    {"edits": [{"file": "manifest.json", "old": "agents-v1", "new": "agents-v9"}]},
    {"edits": [{"file": "../runtime/budget.py", "old": "1", "new": "2"}]},
    {"edits": [{"file": "harness.json", "old": '"max_steps": 30', "new": '"max_steps": 400'}]},
    {"edits": [{"file": "tools.json", "old": '"verify": ["list",', "new": '"verify": ["write",'}]},
    {"edits": [{"file": "prompts/protocol.md", "old": "{max_steps}", "new": "forty"}]},
    {"edits": [{"file": "prompts/rules.md", "old": "not in the file at all", "new": "x"}]},
    {"edits": []}, {"target": "wall_clock_seconds"}, {"reason": " "}, {"extra": 1}])
def test_a_proposal_may_change_only_the_definition_and_within_its_limits(repo, change):  # noqa: F811
    files = improve.files_at(repo, "HEAD")
    refused("RSI-1", improve.read_proposal, json.dumps(proposal(**change)), files, "agents-v2")


@pytest.mark.parametrize("text", ["", "no json", "{", "[]", '{"target": 1}'])
def test_an_unreadable_proposal_is_refused(repo, text):  # noqa: F811
    refused("RSI-1", improve.read_proposal, text, improve.files_at(repo, "HEAD"), "agents-v2")


@pytest.mark.rule("RSI-4")
def test_neither_the_brief_nor_a_proposal_names_a_held_out_task(repo):  # noqa: F811
    files = improve.files_at(repo, "HEAD")
    assert not rsi._names_held_out(improve.SYSTEM + improve.brief(files, {}, []))
    text = json.dumps(proposal(reason=held_out()[0].id))
    first = files["prompts/rules.md"].splitlines()[0]
    data = {**json.loads(text), "edits": [{"file": "prompts/rules.md", "old": first, "new": first + "!"}]}
    refused("RSI-4", improve.read_proposal, json.dumps(data), files, "agents-v2")


def test_a_refused_proposal_costs_only_its_one_call(world):
    out = world("not a proposal")
    assert out["verdict"] == "refused" and out["rule"] == "RSI-1" and not world.models.calls
    assert out["charged_usd"] == pytest.approx(0.05)


# -- wiring -------------------------------------------------------------------------------------------

def test_the_push_keeps_the_credential_out_of_the_command(monkeypatch):
    seen = {}
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: seen.update(cmd=cmd, env=kw["env"]))
    gh = type("GH", (), {"repo": "a/b", "git_auth_header": lambda self: "AUTHORIZATION: basic SECRET"})()
    improve.push_branch()(gh, "a" * 40, "self-improvement/agents-v2")
    assert "SECRET" not in " ".join(seen["cmd"]) and "SECRET" in seen["env"]["GIT_CONFIG_VALUE_0"]
    assert "--force" not in " ".join(seen["cmd"])


def test_the_client_is_renewed_before_its_token_expires():
    now, made = [0.0], []
    client = improve.Client(lambda: made.append(1) or len(made), clock=lambda: now[0])
    assert (client(), client()) == (1, 1)
    now[0] = improve.REFRESH_SECONDS + 1
    assert client() == 2


def test_the_command_refuses_off_and_outside_the_workflow(monkeypatch, capsys):
    from runtime.__main__ import main
    command = ["--state", "x.db", "rsi", "cycle", "--issue", "265"]
    monkeypatch.delenv(rsi.SWITCH, raising=False)
    assert main(command) == 2 and "RSI-7" in capsys.readouterr().out
    monkeypatch.setenv(rsi.SWITCH, "on")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert main(command) == 2 and "workflow on main" in capsys.readouterr().out


def test_the_workflow_does_nothing_unless_switched_on():
    text = (ROOT / ".github/workflows/self-improve.yml").read_text()
    jobs = text.split("\njobs:\n", 1)[1]
    assert re.findall(r"^    if: (.*)$", jobs, re.M) == [
        "vars.LEDGERSLAB_SELF_IMPROVE == 'on' && github.ref == 'refs/heads/main'"]
    assert "cancel-in-progress: false" in text and "fetch-depth: 0" in text and ": write" not in text
