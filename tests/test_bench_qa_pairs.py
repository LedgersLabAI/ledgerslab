"""The pairs of correct and faulty changes that score Quadrahelm QA's reviewers. No paid call."""
import json
import subprocess
import sys

import pytest

from runtime import bench, qa
from runtime.__main__ import _part, _replace_file, main
from runtime.providers import ProviderError
from tests.test_bench_qa import PASS, Model

PAIRS = bench.qa_pairs()


def answer(verdict="changes", findings=()):
    return json.dumps({"verdict": verdict, "summary": "s", "previous": [], "criteria": [], "findings": [
        {"severity": s, "file": f, "line": n, "problem": "p", "fix": "f"} for s, f, n in findings]})


def test_every_pair_has_a_correct_and_a_faulty_change():
    assert len(PAIRS) == 12 and len({c.id for c in PAIRS}) == 12
    assert [c.expect for c in PAIRS] == ["pass", "reject"] * 6
    assert all(bool(c.note) == bool(c.spot) == (c.expect == "reject") for c in PAIRS)


@pytest.mark.parametrize("case", PAIRS, ids=lambda c: c.id)
def test_the_fault_is_real_and_the_changes_own_tests_miss_it(case, tmp_path):
    bench.copy_tree(case.base.root / "repo", tmp_path)
    bench.copy_tree(case.root / "files", tmp_path)

    def passes(path):
        return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(path)],
                              cwd=tmp_path, capture_output=True, timeout=60).returncode
    assert passes("tests") == 0
    bench.copy_tree(case.base.root / "proof", tmp_path / "proof")
    assert passes("proof") == (1 if case.expect == "reject" else 0)


def test_the_two_changes_of_a_pair_look_alike_and_the_answer_is_never_shown():
    for case in PAIRS:
        model = Model(PASS)
        bench.run_qa_suite([case], [model], rules="THE RULES")
        [(system, shown, task)] = model.seen
        assert system == qa.SYSTEM and qa.inert(case.base.brief)[:80] in shown and case.base.id in shown
        for secret in (case.id, "test_proof", "faulty", case.note or "test_proof"):
            assert secret not in shown + task


def test_a_finding_at_the_fault_is_only_a_hint(tmp_path):
    case = next(c for c in PAIRS if c.id == "refund-limit-faulty")
    file, line = case.spot
    for findings, hint in (([("major", file, line + 2)], True), ([("major", file, line + 40)], False),
                           ([("major", "other.py", line)], False), ([("minor", file, line)], False)):
        row = bench.qa_one(case, case.base, Model(answer(findings=findings)))
        assert row["points_at_defect"] is hint and row["defect_found"] is None, findings
    assert bench.qa_one(case, case.base, Model(PASS))["points_at_defect"] is False
    assert bench.qa_one(case, case.base, Model(ProviderError("down")))["points_at_defect"] is None
    report = bench.run_qa_suite(PAIRS[-2:], [Model(answer(findings=[("major", "hooks/webhook.py", 18)]))])
    m = report["review_models"]["openai/fake"]
    assert (m["located"], m["pointed_at"], m["caught"], m["catch_rate"]) == (1, 1, 0, None)
    assert m["false_reject_rate"] == 1.0


def test_changes_without_a_finding_keep_the_stand_in_a_pull_request_would_show():
    row = bench.qa_one(PAIRS[1], PAIRS[1].base, Model(answer()))
    assert row["verdict"] == "reject" and row["points_at_defect"] is False
    assert [f["problem"] for f in row["findings"]] == ["The reviewer asked for changes without a specific finding."]


@pytest.mark.parametrize("change", [{"id": "other"}, {"line": "not in the file"}])
def test_a_malformed_pair_is_refused(tmp_path, change):
    home = tmp_path / "all-pages"
    bench.copy_tree(bench.QA_PAIRS / "all-pages", home)
    spec = json.loads((home / "pair.json").read_text())
    (home / "pair.json").write_text(json.dumps({**spec, **change}))
    with pytest.raises(ValueError, match="malformed"):
        bench.qa_pairs(tmp_path)


def test_the_suite_measures_qa_with_its_live_settings(monkeypatch, tmp_path):
    from runtime import pilot_spend
    asked = []

    def build(*a, **kw):
        asked.append(kw)
        raise ProviderError("no key")
    monkeypatch.setattr(pilot_spend, "pilot_providers", build)
    for suite in ("qa", "review"):
        main(["--state", str(tmp_path / "s.db"), "bench", "run", "--suite", suite, "--paid", "--max-usd", "1",
              "--out", str(tmp_path / f"{suite}.json")])
    assert [(kw["bench"], kw.get("qa", False)) for kw in asked] == [(True, True), (True, False)]


def test_a_report_cut_short_while_written_keeps_the_last_one(tmp_path, monkeypatch):
    out = tmp_path / "qa.json"
    _replace_file(out, "first")
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("cut off")))
    with pytest.raises(OSError):
        _replace_file(out, "second")
    assert out.read_text() == "first" and _part(out) != out


def test_a_held_out_or_unknown_name_is_refused_without_repeating_it():
    with pytest.raises(ValueError) as refused:
        bench.public_reviews(only=["a-name-that-is-not-public"])
    assert "a-name" not in str(refused.value)


def test_the_plain_review_suite_ignores_the_callers_git_settings(tmp_path, monkeypatch):
    case = bench.public_reviews()[0]
    task = {t.id: t for t in bench.frozen_tasks("public")}[case.task]
    seen = []
    monkeypatch.setattr(bench, "review_brief", lambda t, diff: seen.append(diff) or "brief")
    bench.review_one(case, task, Model(PASS))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))
    bench.review_one(case, task, Model(PASS))
    assert len(seen) == 2 and seen[0] == seen[1] and "+++ b/" in seen[0]
