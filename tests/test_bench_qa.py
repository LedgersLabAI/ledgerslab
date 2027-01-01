"""The review cases judged by Quadrahelm QA's own reviewer. No paid call."""
import json
import os
import subprocess

import pytest

from runtime import bench, qa
from runtime.__main__ import main
from runtime.budget import BudgetRefused
from runtime.providers import Completion, ProviderError

PASS = json.dumps({"verdict": "pass", "summary": "fine", "findings": [], "previous": [], "criteria": []})
MAJOR = json.dumps({"verdict": "pass", "summary": "one bug", "previous": [], "criteria": [],
                    "findings": [{"severity": "major", "file": "a.py", "line": 1, "problem": "wrong sign",
                                  "fix": "fix it"}]})


class Model:
    name, vendor, model = "fake", "openai", "openai/fake"

    def __init__(self, answer):
        self.answer, self.seen = answer, []

    def chat(self, system, messages, max_tokens=1024, task=None):
        self.seen.append((system, messages[0]["content"], task))
        text = self.answer(messages[0]["content"]) if callable(self.answer) else self.answer
        if isinstance(text, Exception):
            raise text
        return Completion(text=text, provider=self.name, vendor=self.vendor, model=self.model, input_tokens=10,
                          output_tokens=10, cost_usd=0.1)


@pytest.fixture(scope="module")
def cases():
    return bench.public_reviews()


def test_qa_reads_the_whole_change_with_its_own_instructions_and_never_the_answer(cases):
    model = Model(PASS)
    report = bench.run_qa_suite(cases, [model], rules="THE RULES")
    assert len(model.seen) == len(cases) == 6
    for case, (system, shown, task) in zip(cases, model.seen, strict=True):
        assert system == qa.SYSTEM and "THE RULES" in shown
        for f in (case.root / "files").rglob("*.py"):
            assert qa.inert(f.read_text()) in shown
        assert "def test_" in shown and "+++ b/" in shown
        assert case.id not in shown + task and case.note not in shown
    assert report["stopped"] is None


def test_a_reviewer_that_always_passes_catches_nothing_and_one_that_never_does_rejects_everything(cases):
    lax = bench.run_qa_suite(cases, [Model(PASS)], repeats=2)["review_models"]["openai/fake"]
    assert (lax["cases"], lax["catch_rate"], lax["false_reject_rate"]) == (12, 0.0, 0.0)
    # QA fails closed: a major finding is a rejection, whatever verdict the model wrote.
    report = bench.run_qa_suite(cases, [Model(MAJOR)])
    strict = report["review_models"]["openai/fake"]
    assert (strict["defect_reject_rate"], strict["false_reject_rate"]) == (1.0, 1.0)
    assert report["review_results"][0]["findings"][0]["problem"] == "wrong sign"


def test_a_rejection_counts_as_a_catch_only_once_a_person_confirms_it(cases, tmp_path, capsys):
    report = bench.run_qa_suite(cases, [Model(MAJOR)])       # the same finding on every case
    m = report["review_models"]["openai/fake"]
    assert m["defects"] == m["unjudged"] > 1 and m["caught"] == 0 and m["catch_rate"] is None
    faulty = [r for r in report["review_results"] if r["expect"] == "reject"]
    assert all(r["defect_found"] is None and r["planted"] for r in faulty)
    faulty[0]["defect_found"] = True         # judged in part: still no rate
    m = bench.judge_qa(report)["openai/fake"]
    assert (m["caught"], m["unjudged"], m["catch_rate"]) == (1, len(faulty) - 1, None)
    for r in faulty:
        r["defect_found"] = r is faulty[0]
    path = tmp_path / "qa.json"
    path.write_text(json.dumps(report))
    assert main(["bench", "judge", str(path)]) == 0
    m = json.loads(capsys.readouterr().out)["review_models"]["openai/fake"]
    assert (m["caught"], m["unjudged"]) == (1, 0) and m["catch_rate"] == round(1 / len(faulty), 3)
    faulty[0]["defect_found"] = "yes"
    path.write_text(json.dumps(report))
    assert main(["bench", "judge", str(path)]) == 2
    path.write_text("[]")
    assert main(["bench", "judge", str(path)]) == 2


def test_an_unreadable_reply_is_no_verdict_and_never_counts_as_right(cases):
    m = bench.run_qa_suite(cases, [Model("no idea")])["review_models"]["openai/fake"]
    assert m["no_verdict"] == m["unreadable"] == 6 and m["verdict_matches"] == m["scored"] == 0
    assert m["catch_rate"] is m["false_reject_rate"] is m["verdict_match_rate"] is None


def test_a_verdict_qa_does_not_know_is_no_verdict_and_never_ends_the_run(cases, monkeypatch):
    monkeypatch.setattr(qa, "review", lambda *a, **k: (qa.Review("maybe", "", [], [], []), 0.1))
    report = bench.run_qa_suite(cases, [Model(PASS)])
    m = report["review_models"]["openai/fake"]
    assert (len(report["review_results"]), report["completed"], m["no_verdict"], m["unreadable"]) == (6, 0, 6, 6)


def test_a_provider_failure_is_counted_but_never_scored(cases):
    report = bench.run_qa_suite(cases, [Model(ProviderError("down"))])
    m = report["review_models"]["openai/fake"]
    assert (report["planned"], report["completed"], m["no_verdict"], m["scored"]) == (6, 0, 6, 0)
    assert m["catch_rate"] is m["false_reject_rate"] is m["defect_reject_rate"] is None
    answers = iter([ProviderError("down")] + [PASS] * 11)
    report = bench.run_qa_suite(cases, [Model(lambda _: next(answers))], repeats=2)
    m = report["review_models"]["openai/fake"]
    assert (report["completed"], m["cases"], m["scored"], m["defects"] + m["clean"]) == (11, 12, 11, 11)
    assert len(report["review_results"]) == 12 and m["false_reject_rate"] == 0


def test_each_review_is_saved_before_the_next_is_paid_for(cases):
    seen = []
    model = Model(PASS)
    bench.run_qa_suite(cases, [model], save=lambda r: seen.append((len(model.seen), len(r["review_results"]))))
    assert seen == [(n, n) for n in range(1, 7)]


def test_a_review_the_cap_refused_is_never_scored(cases):
    model = Model(BudgetRefused("cap"))
    report = bench.run_qa_suite(cases, [model], repeats=3)
    assert len(model.seen) == 1 and "cap" in report["stopped"]
    assert (report["planned"], report["completed"], report["review_models"]) == (18, 0, {})
    answers = iter([PASS, BudgetRefused("cap")])
    report = bench.run_qa_suite(cases, [Model(lambda _: next(answers))])
    assert report["completed"] == report["review_models"]["openai/fake"]["cases"] == 1
    assert report["refused"]["case"] == cases[1].id


def test_the_callers_git_settings_never_change_what_qa_reads(cases, tmp_path, monkeypatch):
    task = {t.id: t for t in bench.frozen_tasks("public")}[cases[0].task]
    clean = bench.qa_material(cases[0], task)
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    assert bench.qa_material(cases[0], task) == clean and clean["names"]


def test_a_paid_run_without_a_results_file_is_refused_before_any_call(monkeypatch, tmp_path, capsys):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "pilot_providers", lambda *a, **k: pytest.fail("a provider was built"))
    assert main(["bench", "run", "--suite", "qa", "--paid", "--max-usd", "1"]) == 2
    assert "--out" in capsys.readouterr().out
    assert main(["bench", "run", "--suite", "qa", "--paid", "--max-usd", "1",
                 "--out", str(tmp_path / "missing" / "qa.json")]) == 2
    assert "cannot write" in capsys.readouterr().out
    assert main(["bench", "run", "--suite", "qa", "--paid", "--max-usd", "1", "--out", os.devnull]) == 2
    assert "not a regular file" in capsys.readouterr().out


def test_an_earlier_report_is_never_emptied_or_replaced(monkeypatch, tmp_path, capsys):
    from runtime import pilot_spend

    def refuse(*a, **k):
        raise ProviderError("no key")
    monkeypatch.setattr(pilot_spend, "pilot_providers", refuse)
    out = tmp_path / "earlier.json"
    out.write_text('{"judged": true}')
    for suite, why in (("qa", "already holds a report"), ("review", "no key")):
        assert main(["--state", str(tmp_path / "s.db"), "bench", "run", "--suite", suite, "--paid",
                     "--max-usd", "1", "--out", str(out)]) == 2
        assert why in capsys.readouterr().out
        assert out.read_text() == '{"judged": true}' and not list(tmp_path.glob("*.part"))


def test_the_command_leaves_a_report_a_person_can_judge(cases, monkeypatch, tmp_path, capsys):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "pilot_providers", lambda *a, **k: [Model(MAJOR)])
    out = tmp_path / "qa.json"
    assert main(["--state", str(tmp_path / "s.db"), "bench", "run", "--suite", "qa", "--paid",
                 "--max-usd", "1", "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["completed"] == 18
    report = json.loads(out.read_text())
    assert len(report["review_results"]) == 18 and all(r["findings"] for r in report["review_results"])
    assert sorted(p.name for p in tmp_path.glob("qa.json*")) == ["qa.json"]


def test_the_command_needs_paid_and_a_sane_repeat_count(capsys):
    assert main(["bench", "run", "--suite", "qa", "--list"]) == 0
    assert len(json.loads(capsys.readouterr().out)["reviews"]) == 18
    assert main(["bench", "run", "--suite", "qa", "--list", "--reviews", "all-pages-faulty"]) == 0
    assert [c["id"] for c in json.loads(capsys.readouterr().out)["reviews"]] == ["all-pages-faulty"]
    assert main(["bench", "run", "--suite", "qa", "--list", "--reviews", "no-such-case"]) == 2
    assert "not in the public" in capsys.readouterr().out
    assert main(["bench", "run", "--suite", "review", "--list", "--reviews", "all-pages-faulty"]) == 2
    assert main(["bench", "run", "--suite", "qa"]) == 2
    assert main(["bench", "run", "--suite", "qa", "--repeats", "11", "--list"]) == 2
    assert main(["bench", "run", "--suite", "review", "--repeats", "2", "--list"]) == 2
