"""Work → QA reviews (runtime/qa_board.py). Synthetic repositories and records only."""
import json
import re

import pytest

from runtime import qa
from runtime.qa_board import MAX_COMMENT_PAGES, MAX_READS, REFRESH_SECONDS, RETRY_SECONDS, QABoard, standing
from tests.test_jarvis import PROJECT, _call, server  # noqa: F401  (fixture)

KEY = b"k" * 32
REPO = "acme/private-app"
NEW, OLD = "a" * 40, "b" * 40
T = 1_800_000_000.0
SECRET_TEXT = "SECRET_CODE_LINE"


def rec(kind="review", head=NEW, pr=1, repo=REPO, **more):
    return {"kind": kind, "head": head, "pr": pr, "repo": repo, "at": T - 60, **more}


def review(verdict="changes", **more):
    items = [{"id": "R1-F1", "severity": "major", "file": "src/secret_file.py", "problem": SECRET_TEXT, "fix": SECRET_TEXT},
             {"id": "R1-F2", "severity": "nit", "file": "src/secret_file.py", "problem": SECRET_TEXT}]
    return rec(**{"verdict": verdict, "qa_vendor": "openai", "qa_model": "openai/gpt-x", "cost_usd": 0.5,
                  "items": items if verdict == "changes" else [], **more})


def comment(record, key=KEY, user=None):
    return {"user": user or {"login": "qa-app[bot]", "type": "Bot"},
            "body": f"## Independent QA review\n{SECRET_TEXT}\n{qa.seal(key, record)}"}


class GitHub:
    def __init__(self, comments, pulls=None):
        self.comments, self.reads, self.fail, self.can = comments, [], set(), {}
        self.pulls = pulls or [self.pull(n) for n in comments]

    @staticmethod
    def pull(n, **more):
        return {"number": n, "title": f"Change {n}", "draft": False, "updated_at": "2027-01-15T08:00:00Z",
                "head": {"sha": NEW, "ref": "claude/secret-branch"}, "base": {"repo": {"full_name": REPO}}, **more}

    def get(self, project, suffix):
        self.reads.append(suffix)
        if project in self.fail:
            raise OSError("GitHub is down")
        if re.fullmatch(r"/pulls/[0-9]+", suffix):
            state = self.can.get(int(suffix[7:]))
            if state is None:
                raise OSError("GitHub is down")
            return {"mergeable_state": state}
        page = int(suffix.rsplit("page=", 1)[1])
        if suffix.startswith("/pulls?"):
            return self.pulls[(page - 1) * 100: page * 100]
        number = int(suffix.split("/")[2])
        if number in self.fail:
            raise OSError("GitHub is down")
        return self.comments.get(number, [])[(page - 1) * 100: page * 100]


def board(gh, key=KEY, now=None, projects=None):
    clock = now or [T]
    return QABoard(projects or {"Private": REPO}, gh.get, key, lambda: clock[0])


def only(gh, **kw):
    [view] = board(gh, **kw).board()["projects"]
    [row] = view["pulls"]
    return row


def test_a_row_shows_the_verdict_and_never_the_private_details():
    gh = GitHub({1: [comment(review())]})
    b = board(gh)
    out = b.board()
    [row] = out["projects"][0]["pulls"]
    assert (row["state"], row["vendor"], row["cost_usd"], row["rounds"]) == ("changes", "openai", 0.5, 1)
    assert row["findings"] == {"blocking": 1, "other": 1}
    assert row["url"] == f"https://github.com/{REPO}/pull/1"
    shown = json.dumps(out) + repr(b._rows)          # what is sent, and what stays in memory
    for private in (SECRET_TEXT, "secret_file", "secret-branch"):
        assert private not in shown
    assert NEW not in json.dumps(out)


@pytest.mark.parametrize("history, state, last", [
    ([], "not_reviewed", None),
    ([review("pass")], "passed", "passed"),
    ([review("advisory")], "advisory", "advisory"),
    ([review("pass", head=OLD)], "outdated", "passed"),          # an old pass never covers a new version
    ([review("changes", head=OLD), review("pass")], "passed", "passed"),
    ([review("pass"), rec("signoff", verdict="changes")], "changes", "changes"),
    ([rec("stop", reason="limit")], "person", None),
    ([rec("reserve")], "reviewing", None),
    ([rec("reserve", at=T - 7200)], "unfinished", None),
    ([rec("reserve"), rec("release")], "unfinished", None),
    ([review("nonsense")], "unknown", "unknown"),
])
def test_standing_on_the_current_version(history, state, last):
    got = standing(history, NEW, T)
    assert (got["state"], got["last_verdict"]) == (state, last)


def test_a_stop_after_a_verdict_keeps_the_verdict_and_says_a_person_decides():
    got = standing([review("changes"), rec("stop", reason="limit")], NEW, T)
    assert got["state"] == "changes" and got["person_decides"]


@pytest.mark.parametrize("word, said", [("clean", "ready"), ("blocked", "blocked"), ("behind", "behind"), ("dirty", "conflict"),
                                        ("something-new", "unknown"), (None, "unknown")])
def test_a_finished_review_says_whether_github_would_merge_it(word, said):
    gh = GitHub({1: [comment(review("pass"))]})
    gh.can = {1: word}
    assert only(gh)["merge"] == said


def test_an_unfinished_review_asks_nothing_about_merging():
    gh = GitHub({1: [comment(review())]})
    assert only(gh)["merge"] is None and "/pulls/1" not in gh.reads


@pytest.mark.parametrize("ref, goes", [("staging", "staging"), ("main", "live"), ("secret-branch", "other")])
def test_a_row_says_where_it_goes_and_never_a_branch_name(ref, goes):
    gh = GitHub({1: []}, [GitHub.pull(1, base={"ref": ref, "repo": {"full_name": REPO}})])
    assert only(gh)["goes_to"] == goes and "secret-branch" not in json.dumps(board(gh).board())


def test_an_unknown_cost_is_unknown_not_zero():
    assert standing([review("pass"), review("pass", cost_usd=None)], NEW, T)["cost_usd"] is None
    assert standing([rec("reserve")], NEW, T)["cost_usd"] is None      # begun, result not recorded
    assert standing([], NEW, T)["cost_usd"] == 0.0                      # never reviewed: nothing spent


@pytest.mark.parametrize("bad", [
    comment(review("pass"), key=b"x" * 32),                                   # forged
    comment(review("pass", pr=2)),                                            # copied from another pull request
    comment(review("pass", repo="acme/other")),                               # and from another repository
    comment(review("pass"), user={"login": "mallory", "type": "User"}),       # not posted by an App
])
def test_records_that_prove_nothing_are_ignored(bad):
    assert only(GitHub({1: [bad]}))["state"] == "not_reviewed"


def test_without_the_key_the_answer_says_signatures_are_not_checked():
    gh = GitHub({1: [comment(review("pass"), key=b"x" * 32)]})
    assert board(gh, key=None).board()["signatures"] == "not checked"
    assert board(gh).board()["signatures"] == "checked"


def test_a_repository_that_moved_is_recognised_by_githubs_own_name():
    gh = GitHub({1: [comment(review("pass"))]})
    assert only(gh, projects={"Private": "old-owner/private-app"})["state"] == "passed"


def test_one_failure_is_unknown_and_never_hides_the_rest():
    gh = GitHub({1: [comment(review("pass"))], 2: [comment(review("pass", pr=2))]})
    gh.fail = {2}
    [view] = board(gh).board()["projects"]
    assert [p["state"] for p in view["pulls"]] == ["passed", "unknown"]
    assert (view["unread"], view["waiting"]) == (1, 0)             # the page explains the unread row
    gh.fail = {"Down"}
    views = board(gh, projects={"Down": REPO, "Private": REPO, "Unset": None}).board()["projects"]
    assert [v["status"] for v in views] == ["unavailable", "connected", "not authorised"]


def test_a_malformed_answer_costs_only_its_own_row_or_project():
    gh = GitHub({1: [comment(review("pass"))], 2: [{"user": "odd", "body": 7}]})
    [view] = board(gh).board()["projects"]
    assert [p["state"] for p in view["pulls"]] == ["passed", "unknown"]
    good, bad = GitHub({1: []}), GitHub({}, pulls=[{"title": "no number"}])
    views = QABoard({"Bad": REPO, "Private": REPO}, lambda project, suffix:
                    (bad if project == "Bad" else good).get(project, suffix), KEY, lambda: T).board()["projects"]
    assert [v["status"] for v in views] == ["unavailable", "connected"]


def test_too_many_comments_to_read_is_counted_as_unread():
    gh = GitHub({1: [comment(review("pass"))] + [{}] * (MAX_COMMENT_PAGES * 100)})
    [view] = board(gh).board()["projects"]
    assert view["pulls"][0]["state"] == "unknown" and view["unread"] == 1


def test_a_malformed_comment_is_skipped():
    assert only(GitHub({1: [None, "x", comment(review("pass"))]}))["state"] == "passed"


def test_a_failed_read_is_retried_sooner_than_a_good_one():
    now, gh = [T], GitHub({1: []})
    b = board(gh, now=now)
    gh.fail = {"Private"}
    assert b.board()["projects"][0]["status"] == "unavailable"
    gh.fail = set()
    assert b.board()["projects"][0]["status"] == "unavailable"      # not on every press
    now[0] += RETRY_SECONDS + 1
    assert b.board()["projects"][0]["status"] == "connected"


def test_reads_are_bounded_and_repeated_only_for_what_changed():
    now, count = [T], MAX_READS + 5
    gh = GitHub({n: [] for n in range(1, count + 1)})
    b = board(gh, now=now)
    view = b.board()["projects"][0]
    states = [p["state"] for p in view["pulls"]]
    assert view["waiting"] == 5
    assert states.count("not_reviewed") == MAX_READS and states.count("unknown") == 5
    before = len(gh.reads)
    b.board()
    assert len(gh.reads) == before                    # within a minute: nothing is read again
    now[0] += REFRESH_SECONDS + 1
    gh.pulls[0]["updated_at"] = "2027-01-15T09:00:00Z"
    view = b.board()["projects"][0]
    rows = view["pulls"]
    assert view["waiting"] == 0
    assert all(p["state"] == "not_reviewed" for p in rows)
    assert len(gh.reads) - before == 1 + 1 + 5        # the list, the changed one, the five left over


def test_http_is_operator_only_and_refuses_unknown_projects(server):  # noqa: F811
    base, cookie = server
    assert _call(base, "/api/jarvis/qa")[0] == 401
    status, raw = _call(base, "/api/jarvis/qa", headers=cookie)
    assert status == 200 and {v["project"] for v in json.loads(raw)["projects"]} == {PROJECT, "Caliber"}
    assert _call(base, "/api/jarvis/qa?project=Nope", headers=cookie)[0] == 404
