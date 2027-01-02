"""A large change reviewed by several vendors at once (runtime/qa_team.py). No paid call."""
import json
from itertools import count
import re
import threading
import time
from types import SimpleNamespace

import pytest

from runtime import qa, qa_team
from tests.test_qa import GH, HEAD1, LOGIN, SECRET, WS, AJ, answer, pr
from tests.test_qa_no_credit import refused


def patch(lines, start=1, hunks=1):
    return "\n".join(f"@@ -{start + h * 500},0 +{start + h * 500},{lines} @@\n"
                     + "\n".join(f"+value_{h}_{i} = {i}  # {'x' * 60}" for i in range(lines)) for h in range(hunks))


def big(count=4, lines=250):
    return [{"filename": f"runtime/m{i}.py", "status": "modified", "additions": lines, "deletions": 0,
             "patch": patch(lines) + f"\n+def outward_{i}(a, b):"} for i in range(count)]


class Vendor:
    """Answers each request with ``reply(prompt)``; keeps how many ran at once."""

    now, most, lock = 0, 0, threading.Lock()

    def __init__(self, vendor, reply=None, cost=0.1, pause=0.0):
        self.vendor, self.name, self.model = vendor, "openrouter", f"{vendor}/m1"
        self.reply, self.cost, self.pause, self.calls = reply or (lambda text: answer()), cost, pause, []

    def chat(self, system, messages, max_tokens, task):
        text = messages[0]["content"]
        with Vendor.lock:
            Vendor.now += 1
            Vendor.most = max(Vendor.most, Vendor.now)
            self.calls.append(text)
        try:
            time.sleep(self.pause)
            out = self.reply(text)
            if isinstance(out, Exception):
                raise out
            return SimpleNamespace(text=out, vendor=self.vendor, model=self.model, cost_usd=self.cost, measured=True)
        finally:
            with Vendor.lock:
                Vendor.now -= 1


def part_of(text):
    found = re.search(r"You have part (\d+) of", text)
    return found.group(1) if found else "fit"


def setup(vendors, files=None, **kw):
    Vendor.now = Vendor.most = 0
    gh = GH([pr()], files=files if files is not None else big())
    ctx = qa.Context(gh, LOGIN, SECRET, vendors, {AJ}, team=True,
                     make_ws=lambda branch: WS(gh, 7), **kw)
    return gh, ctx


def recs(gh, kind=None):
    return [r for r in qa.records(gh, 7, LOGIN, SECRET) if kind in (None, r["kind"])]


def three(**kw):
    return [Vendor(v, **kw) for v in ("openai", "x-ai", "deepseek", "z-ai")]


# ---------------------------------------------------------------- splitting ---

@pytest.mark.parametrize("files", [
    big(1), big(4), big(30, 100), big(60, 40),
    [{"filename": "a.js", "status": "added", "patch": patch(200, hunks=9)}],
    [{"filename": "a.js", "status": "added", "patch": patch(4000)}, *big(3, 10)],
])
def test_every_line_of_the_diff_is_in_exactly_one_part(files):
    parts = qa_team.split(files)
    assert 1 <= len(parts) <= qa_team.MAX_PARTS
    text = "\n".join(p["diff"] for p in parts)
    given = [ln for f in files for ln in f["patch"].splitlines()]
    kept = [ln for ln in text.splitlines() if ln and not ln.startswith("--- ")]
    assert sorted(kept) == sorted(given)
    assert {n for p in parts for n in p["names"]} == {f["filename"] for f in files}


def test_a_file_stays_next_to_its_test_and_hunks_stay_whole():
    small = [{"filename": n, "status": "modified", "patch": patch(200)}
             for n in ("runtime/alpha.py", "runtime/beta.py", "tests/test_alpha.py", "tests/test_beta.py")]
    assert [p["names"] for p in qa_team.split(small)] == [["runtime/alpha.py"], ["tests/test_alpha.py"],
                                                          ["runtime/beta.py"], ["tests/test_beta.py"]] or \
        all({qa_team._family(n) for n in p["names"]} != {"alpha", "beta"} for p in qa_team.split(small))
    long = [{"filename": "a.js", "status": "added", "patch": patch(200, hunks=6)}]
    parts = qa_team.split(long)
    assert len(parts) > 1
    assert all(re.search(r"piece \d of \d\)\n@@ ", p["diff"]) for p in parts)      # each keeps its line numbers


def test_the_outline_names_every_file_and_what_others_can_depend_on():
    files = [*big(2), {"filename": "logo.png", "status": "added"}]
    text = qa_team.outline(files, qa_team.split(files))
    assert "+def outward_0(a, b):" in text and "logo.png (added" in text and "no text diff" in text
    assert "value_0_7" not in text
    many = [{"filename": f"f{i}.py", "status": "added", "patch": "+def f():\n" * 900} for i in range(9)]
    assert "cut short" in qa_team.outline(many, []) and len(qa_team.outline(many, [])) < qa_team.OUTLINE_CHARS + 500


# --------------------------------------------------------------- the review ---

def test_off_by_default_and_a_small_change_keeps_one_reviewer():
    gh, ctx = setup(three())
    ctx.team = False
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    assert sum(len(p.calls) for p in ctx.providers) == 1 and "team" not in recs(gh, "review")[0]
    gh, ctx = setup(three(), files=big(1, 20))
    qa.step(ctx, pr())
    assert sum(len(p.calls) for p in ctx.providers) == 1
    gh, ctx = setup(three(), once="2027-01-08")
    qa.step(ctx, pr())
    assert sum(len(p.calls) for p in ctx.providers) == 1


def test_a_large_change_is_reviewed_by_three_vendors_at_once():
    gh, ctx = setup(three(pause=0.1))
    out = qa.step(ctx, pr())
    assert out["status"] == "reviewed: qa:pass"
    record = recs(gh, "review")[0]
    asked = [part_of(t) for p in ctx.providers for t in p.calls]
    assert sorted(asked) == ["1", "2", "3", "4", "fit"]
    assert Vendor.most >= 3
    assert record["qa_vendors"] == ["deepseek", "openai", "x-ai"]       # z-ai stays free to fix
    assert [t["part"] for t in record["team"]] == ["1", "2", "3", "4", "fit"]
    assert all(re.fullmatch(r"[0-9a-f]{16}", t["digest"]) for t in record["team"])     # exactly what each one read
    assert record["cost_usd"] == pytest.approx(0.5) and record["counted_usd"] == pytest.approx(0.5)
    assert qa._counted(recs(gh)) == pytest.approx(0.5)
    comment = next(b for b in gh.bodies() if "by a team" in b)
    assert "**5 reviews at the same time**" in comment and "Across all parts" in comment


def test_the_author_never_reviews_a_part():
    author = Vendor("anthropic")
    gh, ctx = setup([author, *three()])
    qa.step(ctx, pr())
    assert author.calls == [] and "anthropic" not in recs(gh, "review")[0]["qa_vendors"]


def test_one_part_with_a_bug_is_enough_to_ask_for_changes():
    bug = {"severity": "blocker", "file": "runtime/m2.py", "line": 3, "problem": "Loses money.", "fix": "Do not."}
    gh, ctx = setup(three(reply=lambda t: answer("changes", [bug]) if part_of(t) == "3" else answer()))
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:changes"
    record = recs(gh, "review")[0]
    assert [i["problem"] for i in record["items"]] == ["Loses money."]
    assert record["items"][0]["by"] == record["team"][2]["vendor"]        # who raised it
    assert [t["verdict"] for t in record["team"]] == ["pass", "pass", "changes", "pass", "pass"]


def test_nobody_who_reviewed_a_part_may_fix_or_sign_off():
    gh, ctx = setup(three(reply=lambda t: answer("changes"), pause=0.05))
    qa.step(ctx, pr())
    last = recs(gh, "review")[0]
    assert qa._fixer_excluded(last, recs(gh), set(), True) >= set(last["qa_vendors"])
    assert qa.pick(ctx.providers, qa._fixer_excluded(last, recs(gh), set(), True)).vendor == "z-ai"


# ---------------------------------------------------------------- failures ---

def test_only_the_failed_part_goes_to_another_vendor():
    fails = Vendor("openai", reply=lambda t: "")
    gh, ctx = setup([fails, *three()[1:]])
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    lost = [part_of(t) for t in fails.calls]
    asked = [part_of(t) for p in ctx.providers if p is not fails for t in p.calls]
    assert sorted(asked) == ["1", "2", "3", "4", "fit"]
    assert len(lost) == len(set(lost))
    assert {r["part"] for r in recs(gh, "attempt")} == set(lost)


def test_a_vendor_that_is_down_costs_one_request_not_one_per_part():
    down = Vendor("openai", reply=lambda t: type("E", (Exception,), {"possibly_billed": True})())
    gh, ctx = setup([down, *three()[1:]])
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    assert len(down.calls) == 1


def test_one_outage_does_not_rule_a_vendor_out_two_do():
    once = []

    def flaky(text):
        if not once:
            once.append(1)
            return RuntimeError("down for a moment")
        return answer()
    only = Vendor("openai", reply=flaky)
    gh, ctx = setup([only, Vendor("deepseek", reply=lambda t: "" if part_of(t) == "2" else answer(), pause=0.02)])
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"        # it still reads what the other could not
    down = Vendor("openai", reply=lambda t: RuntimeError("down"))
    gh, ctx = setup([down, Vendor("deepseek", reply=lambda t: "")])
    with pytest.raises(qa.Deferred, match="not every part"):
        qa.step(ctx, pr())
    assert len(down.calls) <= 2


def test_a_head_that_moves_during_the_review_gets_no_verdict():
    vendors = three()
    gh, ctx = setup(vendors)

    def move(text):
        gh.prs[7] = pr(head="b" * 40)
        return answer()
    for p in vendors:
        p.reply = move
    assert "head moved" in qa.step(ctx, pr())["status"]
    assert not recs(gh, "review") and qa._counted(recs(gh)) == pytest.approx(0.5)


def test_a_slow_vendor_holds_only_one_part():
    slow = Vendor("openai", pause=0.6)
    gh, ctx = setup([slow, *three(pause=0.01)[1:]])
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    assert len(slow.calls) == 1


def test_an_unread_part_means_no_verdict_and_the_rest_is_not_paid_for_twice():
    gh, ctx = setup(three(reply=lambda t: "" if part_of(t) == "2" else answer()))
    out = qa.step(ctx, pr())
    assert "is incomplete" in " ".join(gh.bodies()) and not recs(gh, "review")
    assert "reviewed" not in out["status"]
    kept = {r["part"] for r in recs(gh, "part")}
    assert kept and "2" not in kept
    paid = sum(len(p.calls) for p in ctx.providers) * 0.1
    assert qa._counted(recs(gh)) == pytest.approx(paid) == pytest.approx(qa._measured(recs(gh)))


def part_notes(gh):
    """Each ``part`` comment without its signed record: what a person can read."""
    return {m.group(1): b.split("<!--")[0] for b in gh.bodies() if (m := re.match(r"\*\*Quadrahelm QA: part (\w+) read", b))}


def test_without_a_verdict_each_part_still_shows_a_person_what_it_found():
    bug = {"severity": "major", "file": "runtime/m0.py", "line": 7, "problem": "drops | the <b>last</b> row @someone",
           "fix": "keep it"}

    def reply(text):
        part = part_of(text)
        return "" if part == "2" else answer("changes", findings=[bug]) if part == "1" else answer()
    gh, ctx = setup(three(reply=reply))
    qa.step(ctx, pr())
    notes = part_notes(gh)
    assert "| major | `runtime/m0.py`:7 |" in notes["1"] and "keep it" in notes["1"]
    assert "<b>" not in notes["1"] and "drops \\| the" in notes["1"]     # as inert as in a verdict
    assert "It reported no problems" in notes["3"] and "| major |" not in notes["3"]
    assert not recs(gh, "review") and {r["part"] for r in recs(gh, "part")} == set(notes)


def test_a_part_comment_with_many_long_findings_stays_under_githubs_limit_and_keeps_its_record():
    review = qa.Review(verdict="changes", summary="", vendor="openai", model="openai/m1", cost_usd=0.1, criteria=[],
                       previous=[], asked_for_changes=True,
                       findings=[{"severity": "major", "file": "a.py", "line": i, "problem": "p" * 2000, "fix": "f" * 2000}
                                 for i in range(3 * qa.MAX_FINDINGS)])
    body = qa.fit(qa_team._part_lines("1", review), ["", qa.seal(SECRET, {"kind": "part", "part": "1"})])
    assert len(body) <= qa.MAX_COMMENT and "left out to fit" in body and "qh-qa-v1" in body


def test_a_part_says_which_criterion_it_found_unmet_and_when_it_gave_no_reason():
    base = dict(verdict="changes", summary="", vendor="openai", model="openai/m1", cost_usd=0.1, findings=[],
                asked_for_changes=True)
    unmet = qa.Review(**base, previous=[{"id": "R1-F1", "severity": "major", "status": "unresolved", "note": "still there",
                                         "problem": "x"}],
                      criteria=[{"id": "C1", "criterion": "Logs are kept", "status": "not met", "evidence": "deleted in a.py"}])
    text = "\n".join(qa_team._part_lines("1", unmet))
    assert "- Logs are kept: not met. deleted in a.py" in text and "- `R1-F1` still open: still there" in text
    bare = "\n".join(qa_team._part_lines("1", qa.Review(**base, previous=[], criteria=[])))
    assert "gave no reason that blocks" in bare
    small = {"severity": "minor", "file": "a.py", "line": 1, "problem": "a typo", "fix": "x"}
    only = "\n".join(qa_team._part_lines("1", qa.Review(**{**base, "findings": [small]}, previous=[], criteria=[])))
    assert "a typo" in only and "gave no reason that blocks" in only


def test_what_is_posted_for_a_part_is_inert_and_fits():
    bug = {"severity": "major", "file": "runtime/m0.py", "line": 7, "fix": "f" * 3000,
           "problem": "see https://evil.example/a and www.evil.example ![x](https://evil.example/p.png) " + "p" * 3000}

    def reply(text):
        part = part_of(text)
        return "" if part == "2" else answer("changes", findings=[{**bug, "line": i} for i in range(1, 30)])
    gh, ctx = setup(three(reply=reply))
    qa.step(ctx, pr())
    body = part_notes(gh)["1"]
    assert "evil.example" in body and not re.search(r"://|www\.|!\[|\]\(", body)
    assert all(len(b) <= qa.MAX_COMMENT for b in gh.bodies())


def test_a_later_pass_goes_on_from_the_parts_already_read():
    stopped = []
    vendors = three()
    gh, ctx = setup(vendors, stopped=lambda: len([1 for p in vendors for _ in p.calls]) >= 3 and not stopped)
    with pytest.raises(qa.Deferred):
        qa.step(ctx, pr())
    kept = {r["part"] for r in recs(gh, "part")}
    assert len(kept) == 3
    before = qa._counted(recs(gh))
    assert before == pytest.approx(0.3)                      # the reservation is resolved
    stopped.append("go on")
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    asked = [part_of(t) for p in vendors for t in p.calls]
    assert sorted(asked) == ["1", "2", "3", "4", "fit"]      # none of them twice
    assert recs(gh, "review")[0]["cost_usd"] == pytest.approx(0.2)
    assert qa._counted(recs(gh)) == pytest.approx(0.5)


def test_a_part_nobody_can_read_is_not_paid_for_again():
    vendors = three(reply=lambda t: "" if part_of(t) == "2" else answer())
    gh, ctx = setup(vendors)
    m = qa.material(gh, pr(), HEAD1, {AJ})

    def ask():
        return qa_team.ask(ctx, pr(), m, "passed", lambda: "", True, [], {"anthropic"}, None, HEAD1, 0.0,
                           qa.Spend(1.0), history=recs(gh))
    assert ask() is None
    calls = sum(len(p.calls) for p in vendors)
    assert ask() is None and sum(len(p.calls) for p in vendors) == calls


def test_each_part_reads_the_lessons_again_so_a_withdrawn_one_is_not_given(monkeypatch):
    reads = count(1)              # the parts run in threads: each read needs its own number
    monkeypatch.setattr(qa, "_lessons", lambda *a: f"LESSON READ {next(reads)}.")
    vendors = three()
    gh, ctx = setup(vendors)
    qa.step(ctx, pr())
    texts = [str(c) for p in vendors for c in p.calls]
    # A request held back by the limit reads them once more when it goes out, so a number can be skipped.
    seen = [re.search(r"LESSON READ (\d+)\.", t).group(1) for t in texts]
    assert len(seen) == len(set(seen)) > 1


def test_a_saved_part_does_not_count_for_a_changed_diff_or_another_head():
    vendors = three()
    gh, ctx = setup(vendors, stopped=lambda: len([1 for p in vendors for _ in p.calls]) >= 3)
    with pytest.raises(qa.Deferred):
        qa.step(ctx, pr())
    parts = qa_team.plan(ctx, qa.material(gh, pr(), HEAD1, {AJ}), HEAD1, [])
    allowed = {"openai", "x-ai", "deepseek"}
    assert len(qa_team._saved(recs(gh), HEAD1, parts, allowed)) == 3
    assert not qa_team._saved(recs(gh), "b" * 40, parts, allowed)
    assert not qa_team._saved(recs(gh), HEAD1, [{**p, "digest": "x"} for p in parts], allowed)
    assert not qa_team._saved(recs(gh), HEAD1, parts, {"z-ai"})


# ------------------------------------------------------------------- limits ---

def priced(vendors, worst):
    """Every request could cost ``worst`` by the price list."""
    for p in vendors:
        p.budget = SimpleNamespace(price=lambda name, model: (0.0, 0.0))
    return vendors


def test_requests_in_flight_never_pass_the_limit_together(monkeypatch):
    monkeypatch.setattr(qa, "worst_case", lambda *a: 1.0)
    vendors = three(pause=0.05, cost=0.2)
    gh, ctx = setup(vendors, per_pr_usd=2.5)
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    assert Vendor.most == 2                                   # a third could have cost past $2.50
    assert qa._counted(recs(gh)) == pytest.approx(1.0)


def test_the_limit_stops_a_team_and_keeps_what_was_read(monkeypatch):
    monkeypatch.setattr(qa, "worst_case", lambda *a: 1.0)
    gh, ctx = setup(three(cost=0.6), per_pr_usd=2.0)
    assert "limit" in qa.step(ctx, pr())["status"]
    assert len(recs(gh, "part")) == 2 and not recs(gh, "review")
    assert qa._counted(recs(gh)) == pytest.approx(1.2)


# ---------------------------------------------------- criteria and checklist ---

def review(verdict="pass", findings=(), previous=(), criteria=(), vendor="openai", asked=False):
    return qa.Review(verdict, "Checked.", list(findings), list(previous), list(criteria), vendor, f"{vendor}/m1",
                     0.1, asked)


def joined(reviews, previous=(), ids=()):
    parts = [{"key": str(i), "names": ["a.py"]} for i in range(len(reviews))]
    return qa_team.combine({"criteria_ids": list(ids)}, parts, {str(i): r for i, r in enumerate(reviews)},
                           list(previous), {str(i) for i in range(len(reviews))})


@pytest.mark.parametrize("said, verdict", [
    (("unclear", "met"), "pass"), (("unclear", "unclear"), "changes"), (("met", "not met"), "changes")])
def test_a_criterion_needs_one_reviewer_who_confirms_it_and_none_who_denies_it(said, verdict):
    rs = [review(criteria=[{"id": "C1", "criterion": "Works", "status": s, "evidence": ""}]) for s in said]
    assert joined(rs, ids=["C1"]).verdict == verdict


ITEM = {"id": "R1-F1", "severity": "blocker", "file": "", "line": None, "problem": "Old bug.", "fix": ""}


@pytest.mark.parametrize("said, verdict", [
    ((("unresolved", ""), ("resolved", "gone")), "pass"),              # left out by one, closed by the other
    ((("unresolved", ""), ("unresolved", "")), "changes"),             # nobody settled it
    ((("resolved", "gone"), ("unresolved", "still there")), "changes")])
def test_an_earlier_finding_needs_one_reviewer_who_closes_it_and_none_who_does_not(said, verdict):
    rs = [review("changes", previous=[{**ITEM, "status": s, "note": n}]) for s, n in said]
    assert joined(rs, previous=[ITEM]).verdict == verdict


def test_a_reviewer_who_asks_for_changes_without_a_finding_still_blocks():
    assert joined([review(), review("changes", asked=True)]).verdict == "changes"
    assert qa.parse(json.dumps({"verdict": "changes", "findings": []})).asked_for_changes is True


def test_an_objection_without_a_blocking_reason_is_marked_unexplained():
    """The findings check may drop a finding; it must know when that was not the only reason."""
    bug = {"severity": "blocker", "file": "a.py", "line": 1, "problem": "Bug.", "fix": ""}
    unmet = {"id": "C1", "criterion": "Works", "status": "not met", "evidence": ""}
    met = {**unmet, "status": "met"}
    left_open = {**ITEM, "status": "unresolved", "note": "still there"}
    explained = review("changes", findings=[bug], asked=True)
    assert joined([review(), explained]).unexplained is False
    assert joined([review("changes", previous=[left_open], asked=True)], previous=[ITEM]).unexplained is False
    assert joined([review("changes", criteria=[unmet], asked=True)], ids=["C1"]).unexplained is False
    # Another part's reason does not explain this one, nor does a minor finding.
    assert joined([explained, review("changes", asked=True)]).unexplained is True
    assert joined([review("changes", findings=[{**bug, "severity": "minor"}], asked=True)]).unexplained is True
    # An earlier item left to the others is no reason.
    assert joined([review("changes", previous=[{**left_open, "note": ""}], criteria=[met], asked=True)],
                  previous=[ITEM], ids=["C1"]).unexplained is True


def test_the_live_command_reads_the_setting():
    from pathlib import Path
    source = Path("runtime/__main__.py").read_text()
    assert 'team=os.environ.get("LEDGERSLAB_QA_TEAM", "").strip().lower() == "on"' in source
    assert qa.Context(None, "", b"", [], set()).team is False


# ------------------------------------------- what Quadrahelm is told meanwhile ---

def test_each_part_reports_its_own_lane_and_never_a_verdict(tmp_path):
    from runtime import qa_progress
    from tests.test_qa_progress import ENV, Server, only_run
    path = tmp_path / "t.db"
    down = Vendor("openai", reply=lambda t: type("E", (Exception,), {"possibly_billed": True})())
    gh, ctx = setup([down, *three(pause=0.05)[1:]])
    with qa_progress.reporting(ENV, 3000, Server(path)):
        out = qa.run(ctx)
    assert [r["status"] for r in out] == ["reviewed: qa:pass"]
    ends = {lane["part"]: lane["outcome"] for lane in only_run(path)["lanes"]}
    assert ends == {"": "passed", **{k: "part_done" for k in ("1", "2", "3", "4", "fit")}}
    steps = qa_progress.recent_steps(path)["steps"]
    lost = [s for s in steps if s["outcome"] == "not_finished"]
    assert len(lost) == len(down.calls) and all(s["part"] for s in lost)     # then taken up by another vendor
    assert all(s["outcome"] != "passed" for s in steps if s["part"])


# ------------------------------------------------ gaps an independent review found ---

def test_a_major_finding_blocks_even_when_its_reviewer_says_pass():
    for severity, verdict in (("blocker", "changes"), ("major", "changes"), ("minor", "pass")):
        f = {"severity": severity, "file": "a.py", "line": 1, "problem": "p", "fix": "f"}
        assert joined([review(findings=[f]), review(vendor="x-ai")]).verdict == verdict


def test_a_change_in_two_parts_is_also_checked_across_them():
    gh, ctx = setup(three(), files=big(2))
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    assert [t["part"] for t in recs(gh, "review")[0]["team"]] == ["1", "2", "fit"]


def test_a_team_starts_above_its_size_not_at_it():
    ctx = SimpleNamespace(team=True, once=False)
    assert not qa_team.wanted(ctx, {"diff": "x" * qa_team.TEAM_FROM})
    assert qa_team.wanted(ctx, {"diff": "x" * (qa_team.TEAM_FROM + 1)})


def test_a_saved_part_does_not_settle_the_reservation_of_a_step_that_died():
    """A crash after a part was signed: what the step reserved still counts in full."""
    held = {"kind": "reserve", "nonce": "n1", "counted_usd": 2.0}
    part = {"kind": "part", "reserve": "n1", "counted_usd": 0.3}
    assert qa._counted([held, part]) == pytest.approx(2.0)


def test_nobody_on_the_team_may_give_the_final_sign_off():
    vendors = three()
    gh, ctx = setup(vendors)
    before = [{"kind": "review", "qa_vendor": "deepseek", "counted_usd": 0.1,
               "qa_vendors": ["openai", "x-ai", "deepseek"]},
              {"kind": "fix", "fixer_vendor": "google", "counted_usd": 0.1}]
    qa._signoff(ctx, pr(), {"authors": ["anthropic"], "round": 2}, before)
    assert {v.vendor: bool(v.calls) for v in vendors} == {
        "openai": False, "x-ai": False, "deepseek": False, "z-ai": True}


def test_one_vendor_stays_free_to_fix():
    vendors = three(pause=0.02)[:3]
    gh, ctx = setup(vendors)
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    assert len(recs(gh, "review")[0]["qa_vendors"]) == 2


def test_parts_refused_for_the_limit_end_the_review_and_never_loop(monkeypatch):
    """Each refused part is tried again only after another request really ended."""
    monkeypatch.setattr(qa, "worst_case", lambda *a: 1.0)
    tries, afford = count(), qa_team._Purse.afford
    asked = []

    def counted(self, key, reserve):
        asked.append(next(tries))
        assert len(asked) < 60, "the same parts are refused again and again"
        return afford(self, key, reserve)
    monkeypatch.setattr(qa_team._Purse, "afford", counted)
    for limit in (0.5, 1.0, 1.5, 2.0):
        asked.clear()
        gh, ctx = setup(three(pause=0.01, cost=0.45), files=big(8), per_pr_usd=limit)
        assert "limit" in qa.step(ctx, pr())["status"]
        assert not recs(gh, "review")


# ----------------------------------------------------------- refused payment ---

@pytest.mark.rule("QH-5")
def test_a_limit_on_the_key_ends_a_team_and_no_new_request_is_sent():
    refusing = Vendor("openai", reply=lambda t: refused(limit="openrouter_key_limit"))
    others = three(pause=0.1)[1:]
    gh, ctx = setup([refusing, *others], files=big(8))
    with pytest.raises(qa.NoCredit):
        qa.step(ctx, pr())
    running = 1 + len(others)
    assert len(refusing.calls) == 1 and sum(len(p.calls) for p in others) < running
    assert not recs(gh, "review") and not recs(gh, "stop")
    assert qa.misses([recs(gh)], 1000.0) == {}


@pytest.mark.rule("QH-5")
def test_a_part_only_refused_payment_waits_and_is_not_given_to_a_person():
    clock = [1000.0]
    vendors = [Vendor(v, reply=lambda t: refused(billed=0.0, limit="openrouter_credits"))
               for v in ("openai", "x-ai")]
    gh, ctx = setup(vendors, clock=lambda: clock[0])
    with pytest.raises(qa.Deferred, match="not every part"):
        qa.step(ctx, pr())
    calls = sum(len(p.calls) for p in vendors)
    assert calls and not recs(gh, "stop") and qa.misses([recs(gh)], clock[0]) == {}
    clock[0] += 60                               # a pass within the hour waits too
    try:
        assert not qa.step(ctx, pr())["status"].startswith("a person decides")
    except qa.Deferred:
        pass
    assert not recs(gh, "stop")
    for p in vendors:
        p.reply = lambda t: answer()
    clock[0] += max(qa.PAYMENT_WAIT_S, qa.BUDGET_WAIT_S) + 1
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"


def test_a_refused_part_goes_to_another_vendor():
    short = Vendor("openai", reply=lambda t: refused(limit="openrouter_credits"))
    gh, ctx = setup([short, *three()[1:]])
    assert qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    assert len(short.calls) == 1


def test_a_part_counts_what_the_others_hold_but_not_its_own():
    purse = SimpleNamespace(lock=threading.Lock(), spend=SimpleNamespace(counted=0.5), held={"1": 0.3, "2": 0.4})
    assert qa_team._PartSpend(purse, "1").counted == pytest.approx(0.9)


def test_the_parts_a_vendor_did_read_count_later_although_it_could_not_read_one():
    first = {"3": True}

    def once_unreadable(text):
        return "" if part_of(text) == "3" and first.pop("3", None) else answer()
    a, b = Vendor("openai", reply=once_unreadable), Vendor("x-ai", reply=lambda t: RuntimeError("down"))
    gh, ctx = setup([a, b])
    with pytest.raises(qa.Deferred):
        qa.step(ctx, pr())
    read = {r["digest"] for r in recs(gh, "part") if r["qa_vendor"] == "openai"}
    a.calls.clear()
    b.calls.clear()
    b.reply = lambda t: answer()
    assert read and qa.step(ctx, pr())["status"] == "reviewed: qa:pass"
    team = recs(gh, "review")[0]["team"]
    assert len(a.calls) + len(b.calls) == len(team) - len(read)              # none is paid for twice
    assert "3" not in {part_of(t) for t in a.calls} and "3" in {part_of(t) for t in b.calls}


def test_the_status_comment_names_every_vendor_of_the_team():
    from runtime import pr_status
    gh, ctx = setup(three(pause=0.05))
    qa.step(ctx, pr())
    shown = pr_status.summary(recs(gh), HEAD1, 3.0, 0.5)["roles"]["reviewed"]
    assert {v.strip() for v in shown.split(",")} == set(recs(gh, "review")[0]["qa_vendors"])
