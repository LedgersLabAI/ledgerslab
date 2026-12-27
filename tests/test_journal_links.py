"""Signed journal records name the one before them, so a gap is found (#295)."""
import base64
import json
from dataclasses import replace

import pytest

from runtime import live_pilot
from runtime.handover import ENVELOPE, REFERENCE, Handover, Journal, JournalGap, canonical, task_digest
from runtime.live_pilot import STAGING, ensure_staging
from tests.test_autonomous import CI_GREEN, StagingAPI, cycle
from tests.test_caliber_agent import LOGIN, REPO, remote, writer  # noqa: F401
from tests.test_live_pilot import PROJECT, SECRET

DIGEST = "d" * 64


class Issue:
    """One issue's comments, as the App posts and GitHub lists them."""
    base, repo = f"/repos/{REPO}", REPO

    def __init__(self):
        self.comments = []

    def get(self, path):
        page = int(path.rsplit("page=", 1)[1])
        return self.comments[(page - 1) * 100:page * 100]

    def write(self, method, path, body):
        self.comments.append({"user": {"login": LOGIN}, "body": body["body"],
                              "created_at": "2026-12-27T06:00:00Z"})


def _journal(gh, digest=DIGEST, **kw):
    return Journal(gh, 7, digest, LOGIN, SECRET, **kw)


def _written(count=3):
    gh = Issue()
    journal = _journal(gh)
    for n in range(count):
        journal.write({"action": "start", "n": n})
    return gh, journal


def _unlinked(gh, record, digest=DIGEST):
    """A record as it was signed before records were linked."""
    journal = _journal(gh, digest)
    payload = canonical({**record, **journal.context})
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    gh.write("POST", journal.path, {"body": f"<!-- ll-pilot-v1 {encoded} {journal._mac(payload)} -->"})


def test_a_whole_journal_reads_in_order():
    gh, _ = _written(150)
    assert [r["n"] for r in _journal(gh).read()] == list(range(150))


@pytest.mark.parametrize("gone", [0, 1])
def test_a_missing_earlier_record_is_reported(gone):
    gh, _ = _written()
    del gh.comments[gone]
    with pytest.raises(JournalGap):
        _journal(gh).read()


def test_an_altered_record_is_reported_like_a_missing_one():
    gh, _ = _written()
    gh.comments[1]["body"] = gh.comments[1]["body"].replace("ll-pilot-v1 ", "ll-pilot-v1 A", 1)
    with pytest.raises(JournalGap):
        _journal(gh).read()


def test_a_new_run_cannot_write_after_a_gap():
    gh, _ = _written()
    del gh.comments[1]
    with pytest.raises(JournalGap):
        _journal(gh).write({"action": "start", "n": 3})
    assert len(gh.comments) == 2


def test_a_missing_last_record_is_reported_once_a_reference_names_it():
    gh, journal = _written()
    reference = journal.reference()
    _journal(gh).require([reference, "a person's review"])
    gh.comments.pop()
    assert len(_journal(gh).read()) == 2       # nothing inside the journal can show it
    with pytest.raises(JournalGap):
        _journal(gh).require([reference])
    _journal(gh).write({"action": "start", "n": 3})
    with pytest.raises(JournalGap):            # a later record doesn't hide it
        _journal(gh).require([reference])


def test_a_reference_that_the_runtime_did_not_sign_for_this_journal_is_ignored():
    gh, journal = _written()
    name, signature = REFERENCE.fullmatch(journal.reference()).groups()
    other = Issue()
    _journal(other, lane="a").write({"action": "start"})
    _journal(gh).require([f"<!-- ll-pilot-ref-v1 {'e' * 64} {signature} -->"])
    assert name != "e" * 64
    lane = _journal(other, lane="a")
    lane.read()
    _journal(gh).require([lane.reference()])   # another lane's record


def test_records_from_before_the_links_still_read_and_the_next_one_links_to_them():
    gh = Issue()
    _unlinked(gh, {"n": 0})
    _unlinked(gh, {"n": 1})
    assert [r["n"] for r in _journal(gh).read()] == [0, 1]
    _journal(gh).write({"n": 2})
    assert [r["n"] for r in _journal(gh).read()] == [0, 1, 2]
    del gh.comments[1]
    with pytest.raises(JournalGap):
        _journal(gh).read()


def test_links_run_across_edited_instructions_without_mixing_their_records():
    gh, _ = _written(2)
    edited = _journal(gh, "e" * 64)
    edited.write({"n": 9})
    assert [r["n"] for r in _journal(gh, "e" * 64).read()] == [9]
    assert [r["n"] for r in _journal(gh).read()] == [0, 1]
    del gh.comments[1]
    with pytest.raises(JournalGap):
        _journal(gh, "e" * 64).read()


def test_two_writers_at_once_are_not_a_gap():
    gh, _ = _written(1)
    first, second = _journal(gh), _journal(gh)
    first.read(), second.read()
    first.write({"n": 1})
    second.write({"n": 2})
    assert [r["n"] for r in _journal(gh).read()] == [0, 1, 2]


def test_a_list_that_is_not_up_to_date_does_not_unlink_the_last_record():
    gh, journal = _written()
    late = gh.comments.pop()
    journal.read()
    gh.comments.append(late)
    journal.write({"n": 3})
    del gh.comments[2]
    with pytest.raises(JournalGap):
        _journal(gh).read()


def test_spend_over_a_window_is_still_read_when_there_is_a_gap():
    gh, _ = _written()
    del gh.comments[1]
    assert [r["n"] for r, _ in _journal(gh).read(timed=True)] == [0, 2]


# ------------------------------------------------------------- the merge ---

def _records(api):
    return [c for c in api.comments[7] if ENVELOPE.fullmatch(c["body"])]


def _action(comment):
    encoded = ENVELOPE.fullmatch(comment["body"]).group(1)
    data = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    return data["stage"], data["action"]


def _cycle(remote, monkeypatch, before_check):  # noqa: F811
    api = StagingAPI(remote, checks=CI_GREEN)
    gh = writer(api)
    gh.merge_base = STAGING
    ensure_staging(gh, "ledger/core")
    original = live_pilot.PilotRunner.check_history

    def check(self, task):
        before_check(api)
        return original(self, task)
    monkeypatch.setattr(live_pilot.PilotRunner, "check_history", check)
    return api, lambda: cycle(api, remote, monkeypatch, replace(PROJECT, base_branch=STAGING), gh)


def test_a_whole_history_merges_and_every_review_names_its_record(remote, monkeypatch):  # noqa: F811
    api, run = _cycle(remote, monkeypatch, lambda api: None)
    assert run()[0]["merged_to_staging"] is True
    named = [REFERENCE.search(r["body"]).group(1) for r in api.reviews[100]]
    signed = {ENVELOPE.fullmatch(c["body"]).group(2): _action(c) for c in _records(api)}
    assert [signed[n] for n in named] == [("review:1", "passed"), ("redteam", "passed"),
                                          ("review:2", "passed")]
    issue = api.issues[7]
    journal = Journal(writer(api), 7, task_digest(REPO, issue), LOGIN, SECRET, task=issue)
    assert Handover(journal.read()).verified_head


@pytest.mark.parametrize("stage", ["review:1", "review:2"])
def test_a_missing_record_blocks_the_merge(remote, monkeypatch, stage):  # noqa: F811
    """``review:2`` is the last record: only the pull request's review names it."""
    def remove(api):
        gone = next(c for c in _records(api) if _action(c) == (stage, "passed"))
        api.comments[7].remove(gone)
    api, run = _cycle(remote, monkeypatch, remove)
    with pytest.raises(JournalGap):
        run()
    assert not any(path.endswith("/merge") for _, path in api.writes)
    assert not api.prs[100]["merged_at"] and api.issues[7]["state"] == "open"
