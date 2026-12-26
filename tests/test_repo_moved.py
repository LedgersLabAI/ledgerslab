"""The repository moved to LedgersLabAI on 24 Dec 2026. From then every paid
pilot run was refused ("restricted to Ledger's Lab") because the gate only
knew the old name."""
import inspect

from runtime import __main__ as cli
from tests.test_caliber_agent import remote  # noqa: F401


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


# ---- History continuity (AJ, 26 Dec 2026): the new address is the same
# project under the old name. Nothing recorded before the move is renamed,
# migrated or recomputed; every key, digest and signed identity uses the name
# the history began under.
from runtime.handover import Journal, task_digest, task_scope
from runtime.projects import HISTORY_NAMES, Project, history_name, same_repo

OLD, NEW = "AJ78607860/ledgerslab", "LedgersLabAI/ledgerslab"
ISSUE = {"number": 7, "id": 70, "user": {"id": 5}, "title": "T", "body": "Do it.\n\nBudget: $3\n"}


def test_the_history_name_is_fixed_and_exact():
    assert HISTORY_NAMES == {"ledgerslabai/ledgerslab": "aj78607860/ledgerslab"}
    assert history_name(NEW) == history_name(OLD) == "aj78607860/ledgerslab"
    for other in ("someone/ledgerslab", "LedgersLabAI/ledgerslab ", "ledgerslabai/ledgerslab2",
                  "Caliber-AI-Work/Caliber"):
        assert history_name(other) == other.lower() and not same_repo(other, NEW), other
    assert same_repo(NEW, OLD) and same_repo(OLD, NEW) and not same_repo(None, OLD)


def test_approvals_digests_and_scopes_are_unchanged_by_the_move():
    assert task_digest(NEW, ISSUE) == task_digest(OLD, ISSUE)
    assert task_scope(NEW, ISSUE) == task_scope(OLD, ISSUE)
    assert task_digest("someone/ledgerslab", ISSUE) != task_digest(OLD, ISSUE)


def test_ledger_keys_stay_where_they_were():
    for name in (OLD, NEW):
        assert Project(name, "main", frozenset({"tests"})).key(7) == "aj78607860/ledgerslab#7"


def test_a_journal_signed_before_the_move_is_read_after_it_once(remote):  # noqa: F811
    from tests.test_budget_raise import START
    from tests.test_caliber_agent import LOGIN
    from tests.test_live_pilot import SECRET
    from tests.test_recovery import _staging
    api, gh = _staging(remote)
    issue = dict(api.issues[7])
    gh.repo = OLD
    Journal(gh, 7, task_digest(OLD, issue), LOGIN, SECRET, task=issue).write(START)
    gh.repo = NEW
    Journal(gh, 7, task_digest(NEW, issue), LOGIN, SECRET, task=issue).write({**START, "attempt": 2})
    read = Journal(gh, 7, task_digest(NEW, issue), LOGIN, SECRET, task=issue).read()
    assert [r["attempt"] for r in read] == [1, 2]
    # A record for another repository is never read, even on the same issue.
    gh.repo = "someone/ledgerslab"
    Journal(gh, 7, task_digest("someone/ledgerslab", issue), LOGIN, SECRET, task=issue).write(
        {**START, "attempt": 9})
    gh.repo = NEW
    assert [r["attempt"] for r in Journal(gh, 7, task_digest(NEW, issue), LOGIN, SECRET,
                                          task=issue).read()] == [1, 2]


def test_nothing_is_adopted_or_migrated():
    import runtime.store as store
    src = inspect.getsource(store)
    assert "adopt" not in src and "NameConflict" not in src
