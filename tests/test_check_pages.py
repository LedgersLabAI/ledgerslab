"""A merge decision reads every check on the commit, not only the first page (#296)."""
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from runtime import caliber
from runtime.store import MERGE_READY, READY, REVIEW1, REVIEW2, Store

SHA = "a" * 40


def check(n, conclusion="success", status="completed"):
    return {"id": n, "name": "tests" if n == 1 else f"check-{n}", "status": status,
            "conclusion": conclusion, "app": {"slug": "github-actions"}}


class Paged:
    """GitHub's check-runs endpoint: pages of 100 and a stated total."""
    base = "/repos/acme/app"

    def __init__(self, checks, total=None, pages=None):
        self.checks, self.pages = checks, pages or {}
        self.total = len(checks) if total is None else total
        self.asked = []

    def get(self, path):
        if "/check-runs" in path:
            page = int(parse_qs(urlsplit(path).query).get("page", ["1"])[0])
            self.asked.append(page)
            if page in self.pages:
                return self.pages[page]
            return {"total_count": self.total, "check_runs": self.checks[(page - 1) * 100:page * 100]}
        if "/issues?labels=" in path:
            return []
        if "/pulls/" in path:
            return {"state": "open", "mergeable": True, "base": {"ref": "staging"}, "head": {"sha": SHA},
                    "labels": []}
        return {"number": 14, "state": "open", "labels": [{"name": "agent-task"}, {"name": "ready"}]}


def green(gh):
    store = SimpleNamespace(
        db=None, task=lambda key: SimpleNamespace(stage=MERGE_READY, head_sha=SHA),
        touches=lambda key: [("p1", "anthropic", READY), ("p2", "openai", REVIEW1), ("p3", "google", REVIEW2)],
        stopped=lambda *scopes: False, _ci_state=lambda db, sha: "success")
    gate = caliber.merge_gate(gh, store, "k", SimpleNamespace(issue=14, pr={"number": 15}),
                              SimpleNamespace(base_branch="staging", checks={"tests"}))
    assert gate["ready_for_human_approver"] is gate["checks"]["repository_checks_green"]
    return gate["ready_for_human_approver"]


def wait(gh):
    ticks = []
    return caliber.wait_for_ci(gh, Store(), SHA, timeout=0, grace=-1, poll=0,
                               sleep=ticks.append, required={"tests"})


PASSING = [check(n) for n in range(1, 101)]


@pytest.mark.parametrize("count", [1, 99, 100, 101, 250])
def test_all_passing_checks_open_the_gate_whatever_their_number(count):
    checks = [check(n) for n in range(1, count + 1)]
    assert green(Paged(checks)) is True
    assert wait(Paged(checks)) == "success"


@pytest.mark.parametrize("late", [check(101, "failure"), check(101, "cancelled"), check(101, None)])
def test_a_check_that_did_not_pass_on_the_second_page_blocks(late):
    assert green(Paged([*PASSING, late])) is False
    assert wait(Paged([*PASSING, late])) == "failure"


def test_a_check_still_running_on_the_second_page_blocks():
    checks = [*PASSING, check(101, None, "in_progress")]
    assert green(Paged(checks)) is False
    assert wait(Paged(checks)) == "pending"


@pytest.mark.parametrize("page", [
    None, [], {}, {"check_runs": None},
    *({"total_count": 101, "check_runs": [run]}
      for run in (None, "x", {}, {**check(101), "id": None}, {**check(101), "id": [1]})),
    *({"total_count": total, "check_runs": [check(101)]} for total in (None, -1, "101", True)),
    {"check_runs": [check(101)]}])
def test_a_page_that_cannot_be_read_blocks(page):
    gh = lambda: Paged([*PASSING, check(101)], pages={2: page})  # noqa: E731
    assert green(gh()) is False
    assert wait(gh()) == "pending"


def test_fewer_checks_than_github_states_blocks():
    assert green(Paged(PASSING[:50], total=51)) is False
    assert wait(Paged(PASSING[:50], total=51)) == "pending"


def test_a_check_seen_on_two_pages_does_not_hide_a_missing_one():
    # 101 runs are returned, but one is a repeat: 100 of the stated 101 were seen.
    gh = Paged([*PASSING, check(100)], total=101)
    assert caliber.all_check_runs(gh, SHA) is None


def test_an_endless_list_blocks_and_stops_reading(monkeypatch):
    monkeypatch.setattr(caliber, "MAX_CHECK_PAGES", 2)
    gh = Paged([check(n) for n in range(1, 301)])
    assert caliber.all_check_runs(gh, SHA) is None
    assert gh.asked == [1, 2]


def test_the_wait_reads_again_after_an_incomplete_list():
    gh = Paged([*PASSING, check(101)], pages={2: None})
    result = caliber.wait_for_ci(gh, Store(), SHA, timeout=60, grace=60, poll=0,
                                 sleep=lambda _: gh.pages.clear(), required={"tests"})
    assert result == "success"
    assert gh.asked == [1, 2, 1, 2]


@pytest.mark.parametrize("last", [{"total_count": 100, "check_runs": []}, {"check_runs": []}])
def test_a_later_page_cannot_lower_the_total_an_earlier_page_stated(last):
    gh = lambda: Paged(PASSING, total=101, pages={2: last})  # noqa: E731
    assert green(gh()) is False
    assert wait(gh()) == "pending"


def test_a_full_page_that_reaches_the_total_ends_the_list():
    gh = Paged(PASSING, pages={2: None})
    assert green(gh) is True and wait(gh) == "success"
    assert set(gh.asked) == {1}


def test_a_list_that_fills_every_allowed_page_is_complete():
    gh = Paged([check(n) for n in range(1, 2001)])
    assert len(caliber.all_check_runs(gh, SHA)) == 2000
    assert gh.asked == list(range(1, 21))
    assert caliber.all_check_runs(Paged([check(n) for n in range(1, 2002)]), SHA) is None
