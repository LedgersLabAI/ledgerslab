"""The repository moved to LedgersLabAI on 24 Dec 2026. From then every paid
pilot run was refused ("restricted to Ledger's Lab") because the gate only
knew the old name."""
import inspect

from runtime import __main__ as cli


def test_both_names_are_ledgers_lab_and_nothing_else_is():
    for name in ("LedgersLabAI/ledgerslab", "ledgerslabai/ledgerslab", "AJ78607860/ledgerslab"):
        assert cli.is_ledgerslab(name), name
    for name in ("someone/ledgerslab", "LedgersLabAI/Caliber", "Caliber-AI-Work/Caliber", "", None):
        assert not cli.is_ledgerslab(name), name


def test_the_pilot_uses_the_gate():
    src = inspect.getsource(cli.cmd_dispatch)
    assert "is_ledgerslab(project.repository)" in src and "aj78607860/ledgerslab" not in src.lower()


def test_defaults_name_the_new_home():
    import runtime.control as control
    assert "LedgersLabAI/ledgerslab" in inspect.getsource(control)
    assert "AJ78607860" not in inspect.getsource(control)


# --------------------------------------------------------------------------
# Continuity across the move (Codex review of 0af0c4d): history signed or
# stored under the old name must still count, once, and only for this
# repository.
import base64
import json

import pytest

from runtime.control import project_of
from runtime.handover import Handover, Journal, canonical, task_digest, task_scope
from runtime.projects import FORMER_NAMES, repo_names, same_repo
from runtime.store import NameConflict, Store

OLD, NEW = "AJ78607860/ledgerslab", "LedgersLabAI/ledgerslab"
LOGIN, SECRET = "ledger-s-lab-pilot[bot]", b"k" * 32
ISSUE = {"number": 154, "id": 9001, "user": {"id": 7}, "title": "Docs", "body": "Do it.\nBudget: $3\n"}
START = {"action": "start", "stage": "ready", "head": None, "attempt": 1, "vendor": "openai", "peer": "p"}


class GH:
    """Comments shared between names, as GitHub keeps them when a repository moves."""
    base = ""

    def __init__(self, repo, comments):
        self.repo, self.comments = repo, comments

    def get(self, path):
        route, _, query = path.partition("?")
        return self.comments.setdefault(route, []) if "page=1" in query or not query else []

    def write(self, method, path, body):
        self.comments.setdefault(path, []).append(
            {"user": {"login": LOGIN}, "body": body["body"], "created_at": "2026-12-20T10:00:00Z"})


def journal(repo, comments, issue=ISSUE, **more):
    gh = GH(repo, comments)
    return Journal(gh, issue["number"], task_digest(repo, issue), LOGIN, SECRET, task=issue, **more)


def test_the_known_names_are_one_exact_list():
    assert repo_names(NEW) == repo_names(OLD) == {"aj78607860/ledgerslab", "ledgerslabai/ledgerslab"}
    assert cli.is_ledgerslab(NEW) and set(FORMER_NAMES) == {"ledgerslabai/ledgerslab"}
    from runtime.qa_repos import LEDGERSLAB_REPOS
    assert LEDGERSLAB_REPOS == repo_names(NEW)
    assert same_repo(NEW, OLD) and same_repo(OLD, NEW) and same_repo("a/b", "A/B")
    for other in ("someone/ledgerslab", "LedgersLabAI/Caliber", "ledgerslabai/ledgerslab ", " " + OLD,
                  OLD + "/", OLD + ".git", "https://github.com/" + OLD, "ledgerslabai/ledgers1ab", "", None):
        assert not same_repo(NEW, other), other
        assert repo_names(other) == {(other or "").lower()}


def test_the_signed_journal_is_the_same_journal_after_the_move():
    comments = {}
    before = journal(OLD, comments)
    before.write(START)
    before.write({"action": "failed", "stage": "ready", "head": "a" * 40, "attempt": 1,
                  "vendor": "openai", "reason": "tests failed", "usd": 0.25})
    seen_before = before.read()
    after = journal(NEW, comments)
    assert after.read() == seen_before and len(seen_before) == 2
    # The attempt that was started still counts against the task's budget.
    assert Handover(after.read()[:1]).charged_usd == Handover(seen_before[:1]).charged_usd > 0
    # New records are written under the new name, and both read as one history, each once.
    after.write({**START, "attempt": 2})
    assert [r["repo"] for r in after.read()] == ["aj78607860/ledgerslab"] * 2 + ["ledgerslabai/ledgerslab"]
    assert len(journal(OLD, comments).read()) == 3          # the old name redirects: same history


def test_a_budget_change_and_the_move_together_keep_the_journal():
    comments = {}
    journal(OLD, comments).write(START)
    raised = {**ISSUE, "body": "Do it.\nBudget: $9\n"}
    assert len(journal(NEW, comments, issue=raised).read()) == 1        # same scope under the old name
    # Records from before scopes existed carry only the digest of the text at the time.
    legacy = canonical({**START, "repo": OLD.lower(), "issue": 154, "digest": task_digest(OLD, ISSUE)})
    j = journal(OLD, {})
    encoded = base64.urlsafe_b64encode(legacy).decode().rstrip("=")
    old_style = {"/issues/154/comments": [{"user": {"login": LOGIN}, "created_at": "2026-12-01T10:00:00Z",
                                           "body": f"<!-- ll-pilot-v1 {encoded} {j._mac(legacy)} -->"}]}
    assert len(journal(NEW, old_style, issue=raised).read()) == 1
    assert len(journal(NEW, old_style).read()) == 1


def test_nothing_else_is_read_as_this_task():
    def signed_as(repo, issue=ISSUE, **change):
        comments = {}
        j = journal(repo, comments, issue=issue)
        j.context.update(change)
        j.write(START)
        return comments

    reads = lambda comments, issue=ISSUE: len(journal(NEW, comments, issue=issue).read())
    assert reads(signed_as(OLD)) == 1 and reads(signed_as(NEW)) == 1
    assert reads(signed_as("someone/ledgerslab")) == 0                  # an unlisted repository
    assert reads(signed_as("LedgersLabAI/Caliber")) == 0
    assert reads(signed_as(OLD, issue={**ISSUE, "id": 9002})) == 0      # another issue with this number
    assert reads(signed_as(OLD, issue={**ISSUE, "user": {"id": 8}})) == 0
    assert reads(signed_as(OLD, issue={**ISSUE, "title": "Other"})) == 0  # other instructions
    assert reads(signed_as(OLD), issue={**ISSUE, "body": "Do something else."}) == 0
    assert reads(signed_as(OLD, lane="b")) == 0                         # another lane
    # A record that names the old repository but carries the new name's digest is not this task's.
    forged = signed_as(OLD, digest=task_digest(NEW, ISSUE), scope=None)
    body = forged["/issues/154/comments"][0]["body"]
    payload = json.loads(base64.urlsafe_b64decode(body.split()[2] + "=="))
    assert payload["repo"] == OLD.lower() and payload["scope"] == task_scope(OLD, ISSUE)
    # Without the issue nothing can be recomputed for a former name: only the exact digest counts.
    bare = Journal(GH(NEW, signed_as(OLD)), 154, task_digest(NEW, ISSUE), LOGIN, SECRET)
    assert bare.read() == []
    # Wrong key or wrong author: never.
    assert Journal(GH(NEW, signed_as(OLD)), 154, task_digest(NEW, ISSUE), LOGIN, b"x" * 32, task=ISSUE).read() == []
    other = signed_as(OLD)
    other["/issues/154/comments"][0]["user"]["login"] = "someone-else"
    assert reads(other) == 0


def test_qa_spend_recorded_before_the_move_still_counts():
    from runtime import qa

    def comment(repo, **record):
        return {"user": {"login": LOGIN}, "body": "note\n\n" + qa.seal(SECRET, {"repo": repo, "pr": 5, **record})}

    reserve = comment(OLD.lower(), kind="reserve", nonce="n1", usd=1.5, head="h", at=1_800_000_000)
    comments = {"/issues/5/comments": [reserve, reserve,                       # re-posted: counted once
                                       comment("someone/ledgerslab", kind="reserve", nonce="n2", usd=9, head="h"),
                                       comment(NEW.lower(), kind="reserve", nonce="n3", usd=0.5, head="h")]}
    seen = qa.records(GH(NEW, comments), 5, LOGIN, SECRET)
    assert [r["nonce"] for r in seen] == ["n1", "n3"]
    assert qa.records(GH(OLD, comments), 5, LOGIN, SECRET) == seen
    assert qa.records(GH("LedgersLabAI/Caliber", comments), 5, LOGIN, SECRET) == []


def test_a_lesson_signed_before_the_move_is_still_remembered():
    from runtime.memory import Lesson, Memory

    class Volumes(GH):
        def get(self, path):
            if path.startswith("/issues?"):
                return [{"number": 60, "user": {"login": LOGIN}}] if "page=1" in path else []
            return super().get(path)

        def write(self, method, path, body):
            if path == "/issues":
                return {"number": 60}
            return super().write(method, path, body)

    comments = {}
    assert Memory(Volumes(OLD, comments), LOGIN, SECRET).record(
        Lesson("Run the docs tests too", "review", "unverified", 0.6, evidence={"issue": 154}))
    assert [lesson.text for lesson in Memory(Volumes(NEW, comments), LOGIN, SECRET).read()] == ["Run the docs tests too"]
    assert Memory(Volumes("LedgersLabAI/Caliber", comments), LOGIN, SECRET).read() == []
    # Not recorded a second time under the new name.
    assert not Memory(Volumes(NEW, comments), LOGIN, SECRET).record(
        Lesson("Run the docs tests too", "review", "unverified", 0.6, evidence={"issue": 154}))


def test_spend_under_the_old_name_is_still_this_projects():
    repos = {"ledgerslab": NEW, "caliber": "LedgersLabAI/Caliber"}
    assert project_of("aj78607860/ledgerslab#154", repos) == "ledgerslab"
    assert project_of("ledgerslabai/ledgerslab#154", repos) == "ledgerslab"
    assert project_of("ledgerslabai/caliber#3", repos) == "caliber"
    assert project_of("someone/ledgerslab#154", repos) is None
    assert project_of("aj78607860/ledgerslab#154", {"ledgerslab": OLD}) == "ledgerslab"


def test_the_dashboard_reads_records_signed_under_the_old_name():
    from runtime.jarvis import decode_journal
    comments = {}
    journal(OLD, comments).write(START)
    listed = [{**c, "user": {"login": LOGIN, "type": "Bot"}} for c in comments["/issues/154/comments"]]
    assert len(decode_journal(listed, SECRET, 154, repo=NEW)) == 1
    assert len(decode_journal(listed, SECRET, 154, repo=OLD)) == 1
    assert decode_journal(listed, SECRET, 154, repo="LedgersLabAI/Caliber") == []


def _ledger(tmp_path):
    store = Store(str(tmp_path / "state.db"), clock=lambda: 1_800_000_000.0)
    old = "aj78607860/ledgerslab"
    store.upsert_task(f"{old}#153")
    store.upsert_task(f"{old}#154", depends_on=[f"{old}#153", "ledgerslabai/caliber#3"])
    store.upsert_task("ledgerslabai/caliber#3")
    with store._lock:
        db = store.db
        db.execute("UPDATE tasks SET attempts=2, held=1, lease_owner='w1', lease_expires=1800000900, fence=4"
                   " WHERE key=?", (f"{old}#154",))
        db.execute("INSERT INTO touches(key,peer,vendor,stage,ts) VALUES (?,?,?,?,?)", (f"{old}#154", "p", "openai", "ready", 1))
        db.execute("INSERT INTO spend(ts,day,provider,model,task,reserved_usd,actual_usd,status) VALUES (1,'d','openai','m',?,1.0,0.75,'done')",
                   (f"{old}#154",))
        db.execute("INSERT INTO spend(ts,day,provider,model,task,reserved_usd,actual_usd,status) VALUES (1,'d','openai','m',?,1.0,0.5,'done')",
                   ("ledgerslabai/caliber#3",))
        db.execute("INSERT INTO worker_runs(task,agent_id,function,provider,vendor,model,started_at,heartbeat_at)"
                   " VALUES (?,?,?,?,?,?,?,?)", (f"{old}#154", "a", "build", "openai", "openai", "m", 1, 1))
    return store


def test_the_local_ledger_carries_over_with_its_attempts_lease_and_spend(tmp_path):
    store = _ledger(tmp_path)
    new = "ledgerslabai/ledgerslab"
    assert store.task(f"{new}#154") is None
    changed = store.adopt_names(NEW, ["AJ78607860/ledgerslab"])
    assert changed > 0
    task = store.task(f"{new}#154")
    assert (task.attempts, task.held, task.fence) == (2, True, 4)
    assert set(task.depends_on) == {f"{new}#153", "ledgerslabai/caliber#3"}
    row = store.db.execute("SELECT lease_owner, lease_expires FROM tasks WHERE key=?", (f"{new}#154",)).fetchone()
    assert tuple(row) == ("w1", 1800000900.0)                         # the lease is still held
    assert store.task("aj78607860/ledgerslab#154") is None and store.task("ledgerslabai/caliber#3") is not None
    assert store.touches(f"{new}#154")
    spend = dict(store.db.execute("SELECT task, SUM(actual_usd) FROM spend GROUP BY task").fetchall())
    assert spend == {f"{new}#154": 0.75, "ledgerslabai/caliber#3": 0.5}   # moved, not copied
    assert store.db.execute("SELECT task FROM worker_runs").fetchone()[0] == f"{new}#154"
    assert store.db.execute("SELECT COUNT(*) FROM audit WHERE action='repository-renamed'").fetchone()[0] == 1
    assert store.adopt_names(NEW, ["AJ78607860/ledgerslab"]) == 0       # nothing left to carry
    assert store.db.execute("SELECT COUNT(*) FROM audit WHERE action='repository-renamed'").fetchone()[0] == 1
    assert Store(":memory:").adopt_names(NEW, ["AJ78607860/ledgerslab"]) == 0


def test_two_histories_for_one_task_are_never_merged(tmp_path):
    store = _ledger(tmp_path)
    store.upsert_task("ledgerslabai/ledgerslab#154")
    before = [tuple(r) for r in store.db.execute("SELECT key, attempts, lease_owner FROM tasks ORDER BY key")]
    spend = [tuple(r) for r in store.db.execute("SELECT task FROM spend ORDER BY id")]
    with pytest.raises(NameConflict):
        store.adopt_names(NEW, ["AJ78607860/ledgerslab"])
    assert [tuple(r) for r in store.db.execute("SELECT key, attempts, lease_owner FROM tasks ORDER BY key")] == before
    assert [tuple(r) for r in store.db.execute("SELECT task FROM spend ORDER BY id")] == spend   # nothing half done


def test_a_ledger_on_disk_is_carried_over_before_it_is_used(tmp_path, monkeypatch):
    store = _ledger(tmp_path)
    monkeypatch.setenv("LEDGERSLAB_REPOSITORY", NEW)
    assert cli._adopt(store).task("ledgerslabai/ledgerslab#154").attempts == 2
    # Every place that opens a ledger file goes through it.
    src = inspect.getsource(cli)
    opened = [line.strip() for line in src.splitlines() if "Store(args.state" in line or "Store(state_path)" in line]
    paid = [line for line in opened if "rsi" not in line and "return Budget(Store(state)" not in line]
    assert all("_adopt(" in line for line in paid if "lease_ttl" in line or "_store" in line or "state_path" in line), paid
