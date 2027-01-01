"""A pull request a person put on ``hold``: QA pays for nothing on it."""
from __future__ import annotations

import pytest
from runtime import qa

from tests.test_qa import CHANGES, GH, HEAD1, PASS, Model, ctx, paid, pr

HELD = [{"name": "built-by-claude"}, {"name": "hold"}]


def test_a_held_pull_request_is_left_alone_and_the_next_one_is_reviewed():
    gh = GH([{**pr(7), "labels": HELD}, pr(8)])
    m = Model("openai", [PASS])
    out = qa.run(ctx(gh, [Model("anthropic"), m]))
    assert [o["status"] for o in out] == [qa.ON_HOLD, "reviewed: qa:pass"]
    assert len(m.calls) == 1 and gh.all_bodies(7) == []


def test_it_goes_on_when_the_label_is_taken_off():
    gh = GH([{**pr(), "labels": HELD}])
    c = ctx(gh, [Model("anthropic"), Model("openai", [PASS])])
    qa.run(c)
    gh.prs[7]["labels"] = []
    assert qa.run(c)[0]["status"] == "reviewed: qa:pass"


def test_a_hold_added_while_the_change_is_read_stops_the_review_before_it_is_paid_for():
    gh = GH([pr()])
    gh.on_files = lambda: gh.prs.update({7: {**gh.prs[7], "labels": HELD}})
    m = Model("openai", [PASS])
    out = qa.run(ctx(gh, [Model("anthropic"), m]))
    assert out[0]["status"] == f"deferred: {qa.ON_HOLD}"
    assert m.calls == [] and gh.all_bodies() == []


def test_a_hold_added_after_the_review_stops_the_fix():
    gh = GH([pr()])
    reviewer, fixer = Model("openai", [CHANGES]), Model("x-ai")
    c = ctx(gh, [reviewer, fixer], qa_fixes=True)
    make = c.make_ws

    def held_meanwhile(branch):
        gh.prs[7] = {**gh.prs[7], "labels": HELD}
        return make(branch)
    c.make_ws, c.chain = held_meanwhile, 1
    qa.run(c)
    assert c.made["ws"], "the fix had started to get ready"
    assert "agent" not in c.made and paid(gh) == ["review"]


def test_labels_that_cant_be_read_cost_nothing():
    gh = GH([pr()])
    real = gh.get
    state = {"read": False}

    def get(url):
        if url.endswith("/pulls/7") and state["read"]:
            raise OSError("down")
        return real(url)
    gh.get = get
    spend = qa.Spend(1.0)
    state["read"] = True
    with pytest.raises(qa.Deferred, match="labels"):
        qa._reserve(ctx(gh, [Model("openai")]), 7, HEAD1, "review", spend, [])
    assert gh.all_bodies() == [] and spend.nonce is None
