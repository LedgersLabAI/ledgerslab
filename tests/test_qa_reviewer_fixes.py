"""QA fixes what it finds, with a different vendor (AJ, 25 and 31 Dec 2026). The
fixer never judged the pull request and never wrote it; the next round goes to a
vendor that neither wrote nor fixed it, so the reviewer that found the problem
checks the fix, and that judgement is final (no separate sign-off step)."""
from runtime import qa
from tests import test_qa_loop
from tests.test_qa import CHANGES, GH, HEAD1, HEAD2, LOGIN, PASS, RESOLVED, SECRET, WS, Model, paid, pr


def ctx(gh, providers, **kw):
    return test_qa_loop.ctx(gh, providers, qa_fixes=True, **kw)


def test_the_default_is_qa_fixes_with_a_different_vendor():
    assert qa.Context(GH([pr()]), LOGIN, SECRET, [], set()).qa_fixes is True


def test_a_different_vendor_fixes_what_the_reviewer_found_in_the_same_pass():
    gh = GH([pr()])                                     # a claude/ branch: anthropic wrote it
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai")])
    out = qa.run(c)
    assert out[0]["status"] == "fix pushed" and paid(gh) == ["review", "fix"]
    assert c.made["fixer_vendor"] == "openai"           # not the reviewer, not the author
    review = next(r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review")
    assert review["qa_fixes"] is True
    assert "A different vendor fixes the blocking items, never this reviewer or the change's author" in "".join(
        c["body"] for c in gh.comments[7])


def test_the_author_never_fixes_even_when_it_is_ranked_first():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("openai", [CHANGES]), Model("x-ai")])
    c.ranking = ["anthropic", "openai", "x-ai"]
    qa.run(c)
    assert c.made["fixer_vendor"] == "x-ai"             # nor the reviewer, ranked second


def test_with_no_vendor_left_that_neither_wrote_nor_reviewed_it_a_person_decides():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES])])
    out = qa.run(c)
    assert "agent" not in c.made and out[0]["status"] == "a person decides (no fixer)"
    assert qa.fixer_left(c, gh.prs[7]) is False


def test_no_vendor_that_judged_an_earlier_round_ever_fixes():
    """x-ai reviewed the first head, OpenAI fixed it, and DeepSeek judged the second:
    neither judge may fix, nor the author, so only Google is left."""
    history = [{"kind": "review", "qa_vendor": "x-ai", "authors": ["anthropic"]},
               {"kind": "fix", "fixer_vendor": "openai", "ok": True, "pushed": HEAD2},
               {"kind": "signoff", "qa_vendor": "deepseek"}]
    last = {"qa_vendor": "z-ai", "authors": ["anthropic"]}
    assert qa._fixer_excluded(last, history, {"moonshotai"}, True) == {
        "z-ai", "x-ai", "deepseek", "moonshotai", "anthropic"}


def test_a_vendor_that_neither_wrote_nor_fixed_it_judges_the_fix_and_that_is_final():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES, RESOLVED]), Model("openai")])
    qa.run(c)                                           # x-ai reviews, openai fixes
    gh.prs[7]["head"]["sha"] = HEAD2
    out = qa.run(c)
    recs = qa.records(gh, 7, LOGIN, SECRET)
    second = [r for r in recs if r["kind"] == "review" and r["head"] == HEAD2]
    assert second and second[-1]["qa_vendor"] == "x-ai"        # it found the problem, and fixed nothing
    assert second[-1]["needs_signoff"] is False
    assert not [r for r in recs if r["kind"] == "signoff"]     # no third step
    assert out[0]["status"] == "reviewed: qa:pass"
    assert qa.step(c, gh.prs[7])["status"] == "approved"


def test_nobody_ever_judges_a_head_they_wrote_or_fixed():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai", [CHANGES]),
                 Model("deepseek", [RESOLVED])])
    qa.run(c)
    gh.prs[7]["head"]["sha"] = HEAD2
    qa.run(c)
    gh.prs[7]["head"]["sha"] = "c" * 40
    qa.run(c)
    recs = qa.records(gh, 7, LOGIN, SECRET)
    writers = {"anthropic"}
    for r in recs:
        if r["kind"] == "review":
            assert r["qa_vendor"] not in writers, r
        if r["kind"] == "fix" and r.get("fixer_vendor"):
            assert r["fixer_vendor"] != "anthropic"
            writers.add(r["fixer_vendor"])


def test_a_failed_fix_falls_back_to_another_vendor_never_the_author_or_the_reviewer():
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai"), Model("deepseek")],
            fixer_kw={"status": "failed"})
    c.fix_fallbacks = 1
    qa.run(c)
    fixes = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "fix"]
    fixers = [r.get("fixer_vendor") for r in fixes]
    assert fixers == ["openai", "deepseek"]           # and a vendor that failed is not tried again


def test_the_earlier_flow_stays_available():
    gh = GH([pr()])
    c = test_qa_loop.ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai")])
    assert c.qa_fixes is False
    qa.run(c)
    assert c.made["fixer_vendor"] != "x-ai"


# ---- Grok review of d2cd95e: unknown authorship, multi-author, restarts, transition

def test_unknown_authorship_is_never_fixed_automatically():
    gh = GH([pr(branch="feature/mystery")])                  # no vendor prefix, no trailers
    c = ctx(gh, [Model("x-ai", [CHANGES]), Model("openai"), Model("deepseek")])
    out = qa.run(c)
    assert "agent" not in c.made                             # no fixer was ever started
    assert not [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "fix"]
    assert "a person decides" in out[0]["status"]
    assert any("not known" in x["body"] for x in gh.comments[7])
    assert qa.fixer_left(c, gh.prs[7]) is False


def test_an_unrecognised_co_author_alongside_a_known_one_is_still_unknown():
    commits = [{"commit": {"message": "x\n\nCo-Authored-By: Claude <noreply@anthropic.com>"}},
               {"commit": {"message": "y\n\nCo-authored-by: Someone <someone@example.com>"}}]
    gh = GH([pr(branch="feature/x")], commits=commits)
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai")])
    qa.run(c)
    review = next(r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review")
    if review["authors_known"] is False:
        assert "agent" not in c.made
    else:                                                    # recognised authors only: they never fix
        assert c.made.get("fixer_vendor") not in review["authors"]


def test_no_author_of_a_multi_author_change_ever_fixes():
    commits = [{"commit": {"message": "x\n\nCo-Authored-By: Claude <noreply@anthropic.com>"}},
               {"commit": {"message": "y\n\nCo-authored-by: Codex <codex@openai.com>"}}]
    gh = GH([pr(branch="feature/x")], commits=commits)
    c = ctx(gh, [Model("anthropic"), Model("openai"), Model("x-ai", [CHANGES]), Model("deepseek")])
    c.ranking = ["anthropic", "openai", "x-ai", "deepseek"]
    qa.run(c)
    assert c.made["fixer_vendor"] == "deepseek"


def test_a_restart_remembers_who_fixed_from_the_signed_history():
    gh = GH([pr()])
    first = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai")])
    qa.run(first)                                            # x-ai reviews, openai fixes
    gh.prs[7]["head"]["sha"] = HEAD2
    fresh = ctx(gh, [Model("anthropic"), Model("openai", [PASS]), Model("deepseek", [PASS])])
    fresh.ranking = ["openai", "deepseek"]                   # openai first, but it fixed: excluded
    qa.run(fresh)
    second = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review" and r["head"] == HEAD2]
    assert second[-1]["qa_vendor"] == "deepseek"


def test_when_every_independent_judge_is_used_up_a_person_decides():
    gh = GH([pr()])
    qa.run(ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai")]))    # openai fixes
    gh.prs[7]["head"]["sha"] = HEAD2
    out = qa.run(ctx(gh, [Model("anthropic"), Model("openai")]))                                          # nobody left who neither wrote nor fixed it
    assert not [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review" and r["head"] == HEAD2]
    assert "person" in out[0]["status"]


def test_a_fix_from_the_earlier_flow_still_gets_a_third_vendor_sign_off():
    gh = GH([pr()])
    old = test_qa_loop.ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai")])
    qa.run(old)                                              # earlier flow: a different vendor fixed
    gh.prs[7]["head"]["sha"] = HEAD2
    new = ctx(gh, [Model("anthropic"), Model("x-ai", [RESOLVED]), Model("openai"), Model("deepseek", [PASS])])
    qa.run(new)
    review = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "review" and r["head"] == HEAD2][-1]
    assert review["verdict"] == "pass" and review["needs_signoff"] is True


def _second_head(boom=None, **fixer):
    """x-ai reviews and OpenAI tries a fix that is never recorded as pushed; then the
    author pushes a new head, and only OpenAI is left to review it."""
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai", ["the fixer's call", RESOLVED])],
            fixer_kw={"call_first": True, "boom": boom, **fixer})
    qa.run(c)
    fix = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "fix"]
    assert len(fix) == 1 and fix[0]["ok"] is False and fix[0]["pushed"] is None
    gh.prs[7]["head"]["sha"] = HEAD2
    c.providers = [p for p in c.providers if p.vendor != "x-ai"]
    return qa.run(c)[0]


def test_a_vendor_whose_fix_was_dropped_may_review_the_next_head():
    for over in ({"tests": False}, {"boom": qa.LimitReached("the limit")}, {"boom": qa.Deferred("stopped")}):
        out = _second_head(**over)
        assert out["status"] == "reviewed: qa:pass" and out["vendor"] == "openai", over


def test_a_vendor_whose_push_landed_unacknowledged_never_reviews(monkeypatch):
    gh, pushed = GH([pr()]), []

    def lost(self, branch, message, expected_head=None):
        pushed.append((branch, expected_head))
        gh.prs[7]["head"]["sha"] = HEAD2               # it landed on GitHub, but the answer was lost
        raise RuntimeError("connection lost")
    monkeypatch.setattr(WS, "commit_and_push", lost)
    openai = Model("openai", ["the fixer's call", RESOLVED])
    c = ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), openai], fixer_kw={"call_first": True})
    qa.run(c)
    assert pushed == [(gh.prs[7]["head"]["ref"], HEAD1)]         # the fix passed its tests and was pushed
    fix = [r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "fix"]
    assert len(fix) == 1 and fix[0]["ok"] is False and fix[0]["pushed"] is None
    calls = len(openai.calls)
    c.providers = [p for p in c.providers if p.vendor != "x-ai"]
    assert qa.run(c)[0]["status"] == "a person decides (no vendor)"
    assert len(openai.calls) == calls                            # and it was not asked to judge its own work


def test_a_vendor_whose_fix_ended_in_an_unexplained_error_never_reviews():
    assert _second_head(boom=RuntimeError("lost"))["status"] == "a person decides (no vendor)"


def test_who_fixed_is_read_from_the_signed_record_and_unknown_counts():
    def fix(**over):
        return {"kind": "fix", "fixer_vendor": "x-ai", "ok": False, "pushed": None, **over}
    for dropped in ({"limit": True}, {"stopped": True}, {"dropped": True}):
        assert qa.fixed_by([fix(**dropped)]) == set()
        assert qa.fixed_by([fix(**dropped), fix(ok=True, pushed=HEAD2)]) == {"x-ai"}
        assert qa.fixed_by([fix(**dropped, ok=True)]) == {"x-ai"}
        assert qa.fixed_by([fix(**dropped, pushed=HEAD2)]) == {"x-ai"}
    assert qa.fixed_by([fix()]) == {"x-ai"}                  # an older record that does not say


def test_the_stop_names_the_rule_that_applies():
    from types import SimpleNamespace as NS
    assert "neither wrote nor judged" in qa._nobody_fixes(NS(qa_fixes=True))
    assert "other than the reviewer" in qa._nobody_fixes(NS(qa_fixes=False))


def test_an_older_review_that_does_not_say_who_wrote_it_is_never_fixed():
    """Only a record that says the authorship is known lets a fixer start (Grok on #362, N1)."""
    for known in ({}, {"authors_known": None}, {"authors_known": False}):
        gh = GH([pr()])
        c = ctx(gh, [Model("anthropic"), Model("x-ai"), Model("openai")])
        last = {"kind": "review", "head": HEAD1, "qa_vendor": "x-ai", "authors": ["anthropic"], "items": [], **known}
        assert "authorship unknown" in str(qa._fix(c, gh.prs[7], last, 0, set(), [last])["status"])
        assert "agent" not in c.made
        gh.write("POST", "/issues/7/comments", {"body": qa.note_comment("review", "x", SECRET, {
            "repo": gh.repo.lower(), "pr": 7, **last})})
        assert qa.fixer_left(c, gh.prs[7]) is False
        # The earlier flow never asks who wrote it: the author may fix (Grok on #405, N1 and N2).
        c = test_qa_loop.ctx(gh, [Model("anthropic"), Model("x-ai"), Model("openai")])
        assert qa.fixer_left(c, gh.prs[7]) is True
        assert qa._fix(c, gh.prs[7], last, 0, set(), [last])["status"] == "fix pushed"


def test_the_earlier_flow_prefers_the_author_as_fixer():
    gh = GH([pr()])
    c = test_qa_loop.ctx(gh, [Model("openai"), Model("anthropic"), Model("x-ai", [CHANGES])])
    c.providers.sort(key=lambda p: p.vendor != "x-ai")      # x-ai reviews, openai is next, anthropic wrote it
    qa.run(c)
    assert c.made["fixer_vendor"] == "anthropic"


def test_the_stop_and_the_push_say_which_rule_was_used():
    for qa_fixes, stop, check in ((True, "neither wrote nor judged", "A vendor that neither wrote nor fixed"),
                                  (False, "other than the reviewer", "QA (`x-ai`) re-checks")):
        gh = GH([pr()])
        c = test_qa_loop.ctx(gh, [Model("x-ai", [CHANGES])], qa_fixes=qa_fixes)
        assert qa.run(c)[0]["status"] == "a person decides (no fixer)"
        assert stop in "".join(x["body"] for x in gh.comments[7])
        gh = GH([pr()])
        qa.run(test_qa_loop.ctx(gh, [Model("anthropic"), Model("x-ai", [CHANGES]), Model("openai")], qa_fixes=qa_fixes))
        assert check in "".join(x["body"] for x in gh.comments[7])
