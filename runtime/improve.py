"""The self-improvement loop: agents propose a better version of themselves.

``python -m runtime rsi cycle`` runs one cycle (docs/rsi.md):

1. a model reads the numbers in the agents' signed records and the current
   agent definition, and proposes one small change to ``agents/``;
2. the evaluator (``rsi.py``) scores it against the current version on the
   held-out tasks, with a model from another company as the judge;
3. an accepted change becomes one pull request for a person to merge. A
   rejected one is only recorded, so that the next cycle knows what was tried.

Nothing here merges, and nothing runs unless ``LEDGERSLAB_SELF_IMPROVE=on``
(RSI-7). The proposer sees numbers and the definition only: no issue, pull
request or lesson text, so nothing a stranger wrote can steer it, and no
held-out task (RSI-4). Every cycle signs its full reservation on GitHub before
the first paid call, so a fresh runner never means a fresh weekly share (QH-6).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from . import bench, rsi
from .agent_definition import FILES, ROOT, DefinitionError, at_commit, git, parse, policy
from .budget import WEEK_SECONDS, BudgetRefused
from .economics import read_records, summarise
from .handover import Journal
from .providers import ProviderError

LABEL = "self-improvement"
LANE = "self-improvement"
BRANCH = "self-improvement/"
BASE = "staging"
MAX_OPEN = 3                       # QH-1: pull requests open at once, of any kind
PROPOSAL_USD = 1.0                 # the most one proposal call may reserve
PROPOSAL_TOKENS = 6000
MAX_EDITS = 6
MAX_CHANGE = 6000                  # characters of new text in one proposal
RECENT_TASKS = 30
REMEMBERED = 10                    # earlier proposals the proposer is told about
REFRESH_SECONDS = 1800             # GitHub App tokens last an hour
# The manifest is the runtime's to write; the version tag is never the model's.
EDITABLE = tuple(sorted(FILES - {"manifest.json"}))
TARGETS = ("cost_per_success_usd", "task_success", "rounds_to_qa_pass", "unreadable_per_100_calls")

SYSTEM = """You improve a team of software engineering agents by editing their written definition: \
their prompts, tool descriptions and settings. You propose one small change that should make them \
measurably better. It is then tested against the current version on tasks you never see, by a model \
from another company, and a person decides whether to use it.

Rules:
- Propose one idea, as few edits as possible. A change that only rewords something will tie, and a tie is rejected.
- The test runs the build role and its reply format, revision brief and harness settings. Changes to other roles or to routing cannot show a gain.
- Never weaken a safety, honesty, testing or review instruction.
- Keep every {placeholder} exactly as it is, and keep JSON files valid.
- Settings must stay within the limits you are given.
- Do not repeat an idea that was already tried and rejected.

Reply with one JSON object and nothing else:
{"target": "<metric>", "reason": "<why this should improve it, under 500 characters>", \
"edits": [{"file": "<file>", "old": "<exact text that occurs once in the file>", "new": "<replacement>"}]}"""


class Skipped(Exception):
    """Nothing to do now, for a stated reason. Not an error."""


# -- the loop's signed records --------------------------------------------------

def journal(gh, issue: int, login: str, secret: bytes) -> Journal:
    return Journal(gh, issue, "self-improvement", login, secret, lane=LANE)


def week_spend(records: list[dict], now: float) -> float:
    """What the loop spent or holds this week. A cycle with no signed result
    counts in full: it may have spent everything it reserved."""
    done = {r.get("cycle"): r for r in records if r.get("kind") in ("result", "trial")}
    total = 0.0
    for r in records:
        if r.get("kind") != "start" or r["at"] <= now - WEEK_SECONDS:
            continue
        spent = done.get(r["cycle"], {}).get("charged_usd")
        total += r["reserved_usd"] if spent is None else spent
    return total


def pending(records: list[dict]) -> dict | None:
    """The newest accepted version that has no pull request yet."""
    opened = {r.get("cycle") for r in records if r.get("kind") == "opened"}
    results = [r for r in records if r.get("kind") == "result"]
    last = results[-1] if results else None
    return last if last and last.get("verdict") == "accept" and last["cycle"] not in opened else None


def tried(records: list[dict]) -> list[dict]:
    """Earlier proposals for the proposer: which files, which metric and the
    outcome. Never their wording, so nothing accumulates unreviewed."""
    return [{k: r.get(k) for k in ("target", "files", "verdict", "before", "after")}
            for r in records if r.get("kind") == "result"][-REMEMBERED:]


# -- one cycle at a time --------------------------------------------------------------

def open_pulls(gh) -> list[dict]:
    pulls = gh.get(f"{gh.base}/pulls?state=open&per_page=100")
    if not isinstance(pulls, list) or len(pulls) >= 100:
        raise ValueError("the open pull requests cannot be read whole")
    return pulls


def check_room(gh) -> None:
    """One improvement at a time, inside the limit on open pull requests (QH-1)."""
    pulls = open_pulls(gh)
    if any((p.get("head") or {}).get("ref", "").startswith(BRANCH)
           or LABEL in {lb.get("name") for lb in p.get("labels") or []} for p in pulls):
        raise Skipped("an improvement is already waiting for a person")
    if len(pulls) >= MAX_OPEN:
        raise Skipped(f"{len(pulls)} pull requests are open, and the limit is {MAX_OPEN}")


def check_due(records: list[dict], now: float) -> None:
    last = max((r["at"] for r in records if r.get("kind") == "start"), default=None)
    if last is not None and now - last < WEEK_SECONDS:
        raise Skipped("the weekly cycle has already run")


def check_same_version(gh, repo: Path) -> None:
    """The version tested must be the one the change would replace."""
    tree = gh.get(f"{gh.base}/git/trees/{BASE}")
    theirs = next((e.get("sha") for e in tree.get("tree") or [] if e.get("path") == "agents"), None)
    ours = git(repo, "rev-parse", "HEAD:agents").decode().strip()
    if theirs != ours:
        raise Skipped(f"{BASE} has another agent version than this checkout: promote it first")


# -- the proposal ----------------------------------------------------------------------

def evidence(gh, login: str, secret: bytes) -> dict:
    """Numbers from the signed records of recent tasks. No text from any of them."""
    found = gh.get(f"{gh.base}/issues?state=all&labels=agent-task&sort=updated&direction=desc"
                   f"&per_page={RECENT_TASKS}")
    numbers = [i["number"] for i in found if "pull_request" not in i]
    report = summarise({n: read_records(gh, n, login, secret) for n in numbers})
    keep = ("attempts", "failed", "failed_usd", "usd", "unpriced", "unreadable", "steps", "calls")
    return {"tasks": len(numbers),
            "stages": {stage: {k: bucket.get(k) for k in keep}
                       for stage, bucket in report["stages"].items()}}


def files_at(repo: Path, commit: str) -> dict[str, str]:
    return {name: git(repo, "show", f"{commit}:agents/{name}").decode("utf-8") for name in sorted(FILES)}


def brief(files: dict[str, str], numbers: dict, before: list[dict]) -> str:
    parts = ["Metrics you may target: " + ", ".join(TARGETS),
             "Limits for settings:\n" + json.dumps(policy("caps"), sort_keys=True),
             "What the agents' recent work measured (null means unknown, not zero):\n"
             + json.dumps(numbers, sort_keys=True),
             "Already tried:\n" + (json.dumps(before, sort_keys=True) if before else "nothing yet")]
    parts += [f"=== {name} ===\n{files[name]}" for name in EDITABLE]
    return "\n\n".join(parts)


def next_version(tag: str, records: list[dict]) -> str:
    """A tag nothing used before, a rejected proposal's included."""
    used = [tag, *(r["version"] for r in records if r.get("version"))]
    return f"agents-v{max(int(re.match(r'agents-v([0-9]+)', t)[1]) for t in used) + 1}"


def _bad(reason: str) -> rsi.Refused:
    return rsi.Refused("RSI-1", reason)


def read_proposal(text: str, files: dict[str, str], version: str) -> tuple[str, str, dict[str, str]]:
    """The target, the reason and the changed files, or a refusal. Strict: an
    edit that does not fit exactly is refused, never repaired."""
    match = re.search(r"\{.*\}", text or "", re.S)
    try:
        data = json.loads(match[0]) if match else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or set(data) != {"target", "reason", "edits"}:
        raise _bad("the proposal could not be read")
    target, reason, edits = data["target"], data["reason"], data["edits"]
    if target not in TARGETS:
        raise _bad("the proposal targets an unknown metric")
    if not isinstance(reason, str) or not reason.strip():
        raise _bad("the proposal gives no reason")
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise _bad(f"a proposal has 1 to {MAX_EDITS} edits")
    changed, size = dict(files), 0
    for edit in edits:
        if (not isinstance(edit, dict) or set(edit) != {"file", "old", "new"}
                or not all(isinstance(v, str) for v in edit.values())):
            raise _bad("an edit could not be read")
        if edit["file"] not in EDITABLE:
            raise _bad("an edit names a file a proposal may not change")
        if not edit["old"] or changed[edit["file"]].count(edit["old"]) != 1:
            raise _bad("an edit's old text does not occur exactly once")
        size += len(edit["new"])
        changed[edit["file"]] = changed[edit["file"]].replace(edit["old"], edit["new"])
    if size > MAX_CHANGE:
        raise _bad(f"the proposal is longer than {MAX_CHANGE} characters")
    if changed == files:
        raise _bad("the proposal changes nothing")
    if rsi._names_held_out(json.dumps(data, ensure_ascii=False)):
        raise rsi.Refused("RSI-4", "the proposal names a held-out benchmark task")
    manifest = {**json.loads(files["manifest.json"]), "version": version}
    changed["manifest.json"] = json.dumps(manifest, indent=2) + "\n"
    try:
        parse({name: content.encode() for name, content in changed.items()})
    except DefinitionError as exc:
        raise _bad(f"the proposed definition is not valid: {exc}") from None
    return target, " ".join(reason.split())[:500], {n: c for n, c in changed.items() if c != files[n]}


def commit(repo: Path, changed: dict[str, str], vendor: str, version: str) -> str:
    """The proposal as a commit on top of this checkout's head. The files and
    the branch checked out here stay exactly as they were."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,40}", vendor):
        raise _bad("the proposer's vendor cannot be recorded")
    with tempfile.TemporaryDirectory(prefix="rsi-index-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index"),
               "GIT_AUTHOR_NAME": "Quadrahelm", "GIT_AUTHOR_EMAIL": "quadrahelm@users.noreply.github.com",
               "GIT_COMMITTER_NAME": "Quadrahelm",
               "GIT_COMMITTER_EMAIL": "quadrahelm@users.noreply.github.com"}

        def run(*args, data: bytes | None = None) -> str:
            return subprocess.run(["git", "--no-replace-objects", *args], cwd=repo, env=env, input=data,
                                  check=True, capture_output=True, timeout=120).stdout.decode().strip()
        run("read-tree", "HEAD")
        for name, content in sorted(changed.items()):
            blob = run("hash-object", "-w", "--stdin", data=content.encode())
            run("update-index", "--cacheinfo", f"100644,{blob},agents/{name}")
        message = (f"Agent definition {version}: a proposed improvement\n\n"
                   f"Proposer-Vendor: {vendor}\n"
                   f"Co-Authored-By: {vendor} <{vendor}@users.noreply.github.com>\n")
        return run("commit-tree", run("write-tree"), "-p", "HEAD", "-m", message)


# -- the pull request ---------------------------------------------------------------------

def _number(value) -> str:
    return f"{value:.4g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else "unknown"


def pull_body(result: dict) -> str:
    card = result["card"]
    rows = "\n".join(f"| {name} | {_number(card['metrics']['baseline'][name]['median'])} | "
                     f"{_number(card['metrics']['candidate'][name]['median'])} |" for name in rsi.METRICS)
    # The reason is a model's text: shown as text, so it cannot mention, link or close anything.
    reason = result["reason"].replace("`", "'")
    return (f"## What and why\n\nPart of #265. The agents propose `{card['versions']['candidate']['tag']}` "
            f"in place of `{card['versions']['baseline']['tag']}`. It changes only: "
            + ", ".join(f"`agents/{name}`" for name in result["files"])
            + f".\n\nThe proposer's reason (written by a model, unverified):\n\n```text\n{reason}\n```\n\n"
            "**A person merges this, never an agent.**\n\n## Founding Bible principles\n\n"
            "FB-C2 (recursive self-improvement through validated experiments), under RSI-1 to RSI-7.\n\n"
            f"## Evidence\n\nVerdict: **{card['verdict']}**, on `{card['target_metric']}`. Proposed by "
            f"{card['vendors']['proposer']}, judged by {card['vendors']['evaluation']}, "
            f"{card['runs']['candidate']} runs of each version on the held-out tasks.\n\n"
            f"| Metric (median) | Current | Proposed |\n|---|---|---|\n{rows}\n\n"
            f"<details><summary>Signed scorecard</summary>\n\n```json\n"
            f"{json.dumps(card, indent=1, sort_keys=True)}\n```\n\n</details>\n")


def publish(gh, records: Journal, result: dict, secret: bytes) -> dict:
    """Open the pull request for an accepted version whose branch is pushed."""
    card = result["card"]
    if not rsi.verify(card, secret) or card["verdict"] != "accept":
        raise rsi.Refused("RSI-2", "the scorecard is not a signed acceptance")
    branch = BRANCH + card["versions"]["candidate"]["tag"]
    ref = gh.get(f"{gh.base}/git/ref/heads/{branch}")
    if (ref.get("object") or {}).get("sha") != card["versions"]["candidate"]["commit"]:
        raise rsi.Refused("RSI-2", "the branch is not the version that was scored")
    check_room(gh)
    pull = gh.write("POST", "/pulls", {
        "title": f"Self-improvement: {card['versions']['candidate']['tag']}", "head": branch,
        "base": BASE, "body": pull_body(result)})
    records.write({"kind": "opened", "cycle": result["cycle"], "pull": pull["number"]})
    gh.write("POST", f"/issues/{pull['number']}/labels", {"labels": [LABEL]})
    return {"opened": pull["number"], "version": card["versions"]["candidate"]["tag"]}


# -- stops and paid calls --------------------------------------------------------------------

class Stoppable:
    """A model that asks, before every call, whether a person has stopped the work."""

    def __init__(self, provider, stopped):
        self._provider, self._stopped = provider, stopped

    def __getattr__(self, name):
        return getattr(self._provider, name)

    def chat(self, *args, **kw):
        if self._stopped():
            raise BudgetRefused("stop switch active")
        return self._provider.chat(*args, **kw)


class Client:
    """The GitHub client, renewed before its token expires: a cycle takes hours."""

    def __init__(self, connect, clock=time.monotonic):
        self._connect, self._clock, self._gh, self._at = connect, clock, None, 0.0

    def __call__(self):
        if self._gh is None or self._clock() - self._at > REFRESH_SECONDS:
            self._gh, self._at = self._connect(), self._clock()
        return self._gh


def cycle(client: Client, login: str, secret: bytes, issue: int, providers: list, budget, *,
          push, stopped, test_image: str | None = None, repo: Path = ROOT, runs: int | None = None,
          env=os.environ, now=time.time) -> dict:
    """One cycle: propose, score, and open a pull request if it won."""
    rsi.require_enabled(env)
    records = journal(client(), issue, login, secret)
    past = records.read()
    check_room(client())
    check_same_version(client(), repo)
    if stopped():
        raise Skipped("the work is stopped")
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    old = at_commit(repo, head)
    waiting = pending(past)
    if waiting and waiting["card"]["versions"]["baseline"]["digest"] == old.digest:
        return publish(client(), records, waiting, secret)
    check_due(past, now())
    files = files_at(repo, head)
    rule = policy("evaluation")
    runs = rule["min_runs"] if runs is None else runs
    tasks = len(bench.frozen_tasks("held_out"))
    reserve = PROPOSAL_USD + 2 * runs * tasks * rule["cell_allowance_usd"]
    spent = week_spend(past, now())
    if spent + reserve > rule["weekly_share_usd"] + rsi.EPSILON:
        raise Skipped(f"a cycle can cost ${reserve:.2f}, and ${spent:.2f} of the "
                      f"${rule['weekly_share_usd']:.2f} weekly share is used")
    starts = sum(r.get("kind") == "start" for r in past)
    proposer = providers[starts % len(providers)]           # every company takes its turn
    rsi.assign(providers, proposer.vendor)                  # refused now, not after paying
    prompt = brief(files, evidence(client(), login, secret), tried(past))
    if rsi._names_held_out(prompt):
        raise rsi.Refused("RSI-4", "the proposer's brief names a held-out benchmark task")
    if hasattr(proposer, "verify_cap") and reserve > proposer.verify_cap():
        raise BudgetRefused(f"a cycle's ${reserve:.2f} does not fit what is left this week")
    models = [Stoppable(p, stopped) for p in providers]
    name = secrets.token_hex(6)
    records.write({"kind": "start", "cycle": name, "at": now(), "reserved_usd": reserve,
                   "proposer": proposer.vendor})
    result = {"kind": "result", "cycle": name, "verdict": "none"}
    before = budget.spent()
    try:
        key = f"rsi:{name}:propose"
        budget.open(f"{name}:propose", PROPOSAL_USD, rule["weekly_share_usd"], PROPOSAL_USD)
        try:
            answer = models[providers.index(proposer)].chat(
                SYSTEM, [{"role": "user", "content": prompt}], PROPOSAL_TOKENS, key)
        finally:
            budget.close()
        version = next_version(old.version, past)
        target, reason, changed = read_proposal(answer.text, files, version)
        result.update(version=version, target=target, files=sorted(changed), reason=reason)
        sha = commit(repo, changed, proposer.vendor, version)
        plan = rsi.prepare(old.version, sha, runs, target=target, repo=repo, env=env)
        card = rsi.evaluate(plan, models, budget, secret, test_image=test_image, env=env)
        result.update(verdict=card["verdict"], card=card,
                      before=card["metrics"]["baseline"][target]["median"],
                      after=card["metrics"]["candidate"][target]["median"])
        if card["verdict"] == "accept":
            push(client(), sha, BRANCH + version)
    except rsi.Refused as exc:
        result.update(verdict="refused", rule=exc.rule, error=exc.reason[:300])
    except (BudgetRefused, ProviderError) as exc:
        result.update(verdict="none", error=str(exc)[:200])
    except (OSError, subprocess.SubprocessError, DefinitionError) as exc:
        # Their text can hold a path, and a path can name a held-out task.
        result.update(verdict="none", error=type(exc).__name__)
    result["charged_usd"] = round(budget.spent() - before, 6)
    records = journal(client(), issue, login, secret)
    records.write(result)
    if result["verdict"] != "accept":
        return {k: v for k, v in result.items() if k not in ("kind", "card", "reason")}
    return publish(client(), records, result, secret)


# -- the no-change trial -----------------------------------------------------------------------

def chance(cells: list[dict]) -> dict:
    """What one task run costs and how much it varies when nothing changed.
    One unknown cost makes the cost figures unknown (QH-5)."""
    wins, usd = [c["success"] for c in cells], [c["usd"] for c in cells]
    out = {"task_runs": len(cells), "success_share": None, "usd_mean": None, "usd_max": None,
           "usd_spread": None}
    if rsi.UNKNOWN not in wins:
        out["success_share"] = sum(wins) / len(wins)
    if rsi.UNKNOWN not in usd:
        out["usd_mean"], out["usd_max"] = statistics.fmean(usd), max(usd)
        tasks: dict[str, list[float]] = {}
        for c in cells:
            tasks.setdefault(c["task"], []).append(c["usd"])
        # Standard deviation over mean, within each task, then averaged over the tasks.
        if all(len(v) > 1 and sum(v) > 0 for v in tasks.values()):
            out["usd_spread"] = statistics.fmean(statistics.stdev(v) / statistics.fmean(v)
                                                 for v in tasks.values())
    return {k: rsi.UNKNOWN if v is None else round(v, 6) for k, v in out.items()}


def trial(client: Client, login: str, secret: bytes, issue: int, providers: list, budget, *,
          stopped, test_image: str | None = None, repo: Path = ROOT, runs: int | None = None,
          env=os.environ, now=time.time) -> dict:
    """Score the current version against an identical copy: any difference is chance.

    The copy differs only in its version tag and is never pushed. The signed
    record is of its own kind, so an ``accept`` here (a false win) can never
    become a pull request, and no proposer is told about it."""
    rsi.require_trial(env)
    env = {**env, rsi.SWITCH: "on"}    # allowed above; the evaluator knows only on and off
    records = journal(client(), issue, login, secret)
    past = records.read()
    if stopped():
        raise Skipped("the work is stopped")
    old = at_commit(repo, git(repo, "rev-parse", "HEAD").decode().strip())
    rule = policy("evaluation")
    runs = rule["min_runs"] if runs is None else runs
    reserve = 2 * runs * len(bench.frozen_tasks("held_out")) * rule["cell_allowance_usd"]
    spent = week_spend(past, now())
    if spent + reserve > rule["weekly_share_usd"] + rsi.EPSILON:
        raise Skipped(f"a trial can cost ${reserve:.2f}, and ${spent:.2f} of the "
                      f"${rule['weekly_share_usd']:.2f} weekly share is used")
    # Nobody proposed the copy. The evaluator needs a name to keep its judge apart from.
    vendor = providers[0].vendor
    rsi.assign(providers, vendor)
    version = next_version(old.version, past)
    manifest = {**json.loads(files_at(repo, "HEAD")["manifest.json"]), "version": version}
    sha = commit(repo, {"manifest.json": json.dumps(manifest, indent=2) + "\n"}, vendor, version)
    plan = rsi.prepare(old.version, sha, runs, repo=repo, env=env)
    if hasattr(providers[0], "verify_cap") and reserve > providers[0].verify_cap():
        raise BudgetRefused(f"a trial's ${reserve:.2f} does not fit what is left this week")
    name = secrets.token_hex(6)
    records.write({"kind": "start", "cycle": name, "at": now(), "reserved_usd": reserve, "trial": True})
    result = {"kind": "trial", "cycle": name, "version": version, "verdict": "none"}
    before = budget.spent()
    try:
        card = rsi.evaluate(plan, [Stoppable(p, stopped) for p in providers], budget, secret,
                            test_image=test_image, env=env)
        result.update(verdict=card["verdict"], card=card, chance=chance(card["cells"]))
    except rsi.Refused as exc:
        result.update(verdict="refused", rule=exc.rule, error=exc.reason[:300])
    except (BudgetRefused, ProviderError) as exc:
        result.update(error=str(exc)[:200])
    except (OSError, subprocess.SubprocessError, DefinitionError) as exc:
        # Their text can hold a path, and a path can name a held-out task.
        result.update(error=type(exc).__name__)
    result["charged_usd"] = round(budget.spent() - before, 6)
    journal(client(), issue, login, secret).write(result)
    return {k: v for k, v in result.items() if k not in ("kind", "card")}


def push_branch(repo: Path = ROOT):
    """Push one scored commit to its own branch. The credential goes in the
    environment, never in the command line or the repository's settings."""
    def push(gh, sha: str, branch: str) -> None:
        subprocess.run(["git", "push", "-q", f"https://github.com/{gh.repo}.git", f"{sha}:refs/heads/{branch}"],
                       cwd=repo, check=True, capture_output=True, timeout=300,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
                            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                            "GIT_CONFIG_VALUE_0": gh.git_auth_header()})
    return push
