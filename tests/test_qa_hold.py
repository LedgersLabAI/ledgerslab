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


def hold(gh):
    gh.prs[7] = {**gh.prs[7], "labels": HELD}


class HoldsMeanwhile(Model):
    """A model during whose call a person puts the pull request on hold."""

    asked = False

    def chat(self, *args, **kw):
        self.asked = True
        hold(self.gh)
        return super().chat(*args, **kw)


def test_a_hold_during_a_failed_review_stops_the_next_vendor():
    gh = GH([pr()])
    first, second = HoldsMeanwhile("openai", error=RuntimeError("down")), Model("x-ai", [PASS])
    first.gh = gh
    out = qa.run(ctx(gh, [first, second]))
    assert first.asked and second.calls == []
    assert out[0]["status"] == f"deferred: {qa.ON_HOLD}" and "review" not in paid(gh)


def after_reserving(monkeypatch, gh, step):
    real = qa._reserve

    def reserve(ctx_, n, head, kind, *rest):
        real(ctx_, n, head, kind, *rest)
        if kind == step:
            hold(gh)
    monkeypatch.setattr(qa, "_reserve", reserve)


def test_a_hold_after_the_reservation_stops_the_first_call(monkeypatch):
    gh, m = GH([pr()]), Model("openai", [PASS])
    after_reserving(monkeypatch, gh, "review")
    qa.run(ctx(gh, [m]))
    assert m.calls == [] and paid(gh) == []


def fixing(gh):
    c = ctx(gh, [Model("openai", [CHANGES]), Model("x-ai")], qa_fixes=True,
            fixer_kw={"call_first": True})
    c.chain = 1
    return c


def test_a_hold_during_the_fix_stops_the_fixers_next_call(monkeypatch):
    gh = GH([pr()])
    after_reserving(monkeypatch, gh, "fix")
    c = fixing(gh)
    out = qa.run(c)
    assert out[0]["status"] == f"deferred: {qa.ON_HOLD}"
    assert c.providers[1].calls == [] and not any("fix pushed" in b for b in gh.bodies())


def test_a_hold_after_the_fix_is_written_stops_the_push():
    gh = GH([pr()])
    c, pushes = fixing(gh), []
    make = c.make_ws

    def make_ws(branch):
        ws = make(branch)
        changed = ws.changed
        ws.changed = lambda: (hold(gh), changed())[1]      # read once the fixer is done
        ws.commit_and_push = lambda *a, **kw: pushes.append(a)
        return ws
    c.make_ws = make_ws
    out = qa.run(c)
    assert out[0]["status"] == f"deferred: {qa.ON_HOLD}" and pushes == []
    assert c.providers[1].calls, "the fixer had been paid"
    assert any("fix stopped, not pushed" in b for b in gh.bodies())


@pytest.mark.parametrize(("name", "held"), [("Hold", True), ("HOLD", True), ("holding", False), ("needs-aj", False)])
def test_only_the_hold_label_itself_counts(name, held):
    assert qa.on_hold({"labels": [{"name": name}]}) is held
