"""The signed project context snapshot (#191): offline, synthetic fixtures only."""
import base64
from dataclasses import asdict

import pytest

from runtime.context import ContextError, ContextLog, capture, parse
from runtime.handover import canonical

SECRET = b"s" * 32
LOGIN = "pilot[bot]"
BASE = "a" * 40
BLOB = "b" * 40
WORDS = "Rework the ledger so that it balances"


class FakeGitHub:
    def __init__(self, repo="acme/books", files=None, truncated=False):
        self.repo, self.base = repo, f"/repos/{repo}"
        self.files = files if files is not None else {
            "AGENTS.md": BLOB, "runtime/ledger.py": "c" * 40, "tests/test_ledger.py": "d" * 40}
        self.truncated, self.comments = truncated, []

    def get(self, path):
        if "/git/trees/" in path:
            return {"truncated": self.truncated, "tree": [
                {"path": "runtime", "type": "tree", "sha": BLOB},
                *({"path": p, "type": "blob", "sha": s} for p, s in self.files.items())]}
        page = int(path.rsplit("page=", 1)[1])
        return self.comments[(page - 1) * 100:page * 100]

    def write(self, method, path, body):
        assert (method, path) == ("POST", "/issues/7/comments")
        self.comments.append({"user": {"login": LOGIN}, "body": body["body"]})


def issue(body=f"{WORDS}. Change `runtime/ledger.py` and add `runtime/new.py`. See #12 and #7."):
    return {"number": 7, "id": 70, "user": {"id": 1}, "title": "Balance", "body": body}


def post(gh, data, login=LOGIN, secret=SECRET):
    payload = canonical(data)
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    mac = ContextLog(gh, 7, LOGIN, secret)._mac(payload)
    gh.comments.append({"user": {"login": login}, "body": f"<!-- ll-context-v1 {encoded} {mac} -->"})


def test_a_snapshot_survives_a_restart():
    gh = FakeGitHub()
    snapshot = capture(gh, issue(), BASE)
    assert ContextLog(gh, 7, LOGIN, SECRET).save(snapshot)
    assert ContextLog(gh, 7, LOGIN, SECRET).load() == snapshot
    assert snapshot.base == BASE
    assert snapshot.files == {"runtime/ledger.py": "c" * 40, "runtime/new.py": None}
    assert snapshot.tests == ["tests/test_ledger.py"]
    assert snapshot.decisions == [12]


def test_no_words_from_the_issue_are_stored():
    gh = FakeGitHub()
    ContextLog(gh, 7, LOGIN, SECRET).save(capture(gh, issue(), BASE))
    encoded = gh.comments[0]["body"].split()[2]
    stored = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
    assert "runtime/ledger.py" in stored
    assert not any(word in stored for word in ("Rework", "balances", "Balance"))


def test_the_newest_snapshot_counts_and_an_unchanged_one_is_not_posted_again():
    gh = FakeGitHub()
    log = ContextLog(gh, 7, LOGIN, SECRET)
    first = capture(gh, issue(), BASE)
    assert log.save(first) and not log.save(first)
    gh.files["AGENTS.md"] = "e" * 40
    second = capture(gh, issue(), "f" * 40)
    assert second.policy_version != first.policy_version
    assert log.save(second)
    assert log.load() == second and len(gh.comments) == 2


def test_a_removed_rule_file_changes_the_policy_version():
    gh = FakeGitHub()
    before = capture(gh, issue(), BASE).policy_version
    del gh.files["AGENTS.md"]
    assert capture(gh, issue(), BASE).policy_version != before


@pytest.mark.parametrize("field", ["version", "repo", "issue", "base", "issue_digest",
                                   "policy_version", "files", "tests", "decisions"])
def test_a_signed_snapshot_with_a_missing_field_is_refused(field):
    gh = FakeGitHub()
    good = asdict(capture(gh, issue(), BASE))
    post(gh, good)
    post(gh, {k: v for k, v in good.items() if k != field})
    with pytest.raises(ContextError, match="missing"):
        ContextLog(gh, 7, LOGIN, SECRET).load()  # never falls back to the older one


@pytest.mark.parametrize("change", [{"repo": "acme/other"}, {"issue": 8}])
def test_a_snapshot_from_another_project_or_issue_is_refused(change):
    gh = FakeGitHub()
    post(gh, {**asdict(capture(gh, issue(), BASE)), **change})
    with pytest.raises(ContextError, match="another project"):
        ContextLog(gh, 7, LOGIN, SECRET).load()


@pytest.mark.parametrize("change", [
    {"version": 2}, {"version": True}, {"base": "main"}, {"issue_digest": "x"},
    {"policy_version": None}, {"files": {"a.py": "main"}}, {"files": {"a b": BLOB}},
    {"files": []}, {"tests": [1]}, {"decisions": [True]}, {"decisions": ["12"]}])
def test_a_malformed_snapshot_is_refused(change):
    gh = FakeGitHub()
    with pytest.raises(ContextError, match="malformed"):
        parse({**asdict(capture(gh, issue(), BASE)), **change}, gh.repo, 7)


def test_an_unknown_field_is_refused():
    gh = FakeGitHub()
    with pytest.raises(ContextError, match="unknown"):
        parse({**asdict(capture(gh, issue(), BASE)), "prompt": "text"}, gh.repo, 7)


def test_other_peoples_and_unsigned_comments_are_ignored():
    gh = FakeGitHub()
    data = asdict(capture(gh, issue(), BASE))
    post(gh, data, login="someone")
    post(gh, data, secret=b"x" * 32)
    gh.comments.append({"user": None, "body": None})
    assert ContextLog(gh, 7, LOGIN, SECRET).load() is None


def test_a_snapshot_after_the_first_page_of_comments_is_found():
    gh = FakeGitHub()
    gh.comments = [{"user": {"login": "someone"}, "body": "hello"}] * 150
    snapshot = capture(gh, issue(), BASE)
    ContextLog(gh, 7, LOGIN, SECRET).save(snapshot)
    assert ContextLog(gh, 7, LOGIN, SECRET).load() == snapshot


def test_an_issue_too_long_to_read_is_refused():
    gh = FakeGitHub()
    gh.comments = [{"user": {"login": "someone"}, "body": "hello"}] * 1000
    with pytest.raises(ContextError, match="pagination"):
        ContextLog(gh, 7, LOGIN, SECRET).load()


def test_an_incomplete_file_list_or_a_branch_name_is_refused():
    with pytest.raises(ContextError, match="complete"):
        capture(FakeGitHub(truncated=True), issue(), BASE)
    with pytest.raises(ContextError, match="exact base"):
        capture(FakeGitHub(), issue(), "main")


def test_too_many_references_are_refused():
    body = " ".join(f"#{n}" for n in range(100, 200))
    with pytest.raises(ContextError, match="too many"):
        capture(FakeGitHub(), issue(body), BASE)


def test_a_short_secret_is_refused():
    with pytest.raises(ValueError):
        ContextLog(FakeGitHub(), 7, LOGIN, b"short")
