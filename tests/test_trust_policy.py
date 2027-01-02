"""Allow, deny or ask a person (#301)."""
import ast
import copy
import inspect
import itertools
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from runtime import agent_definition
from runtime.github_app import WriteClient
from runtime.qa_repos import ReviewClient
from runtime.trust import actions, policy
from runtime.trust.policy import FIXED, NO_POLICY, PolicyError, evaluate, load
from runtime.trust.records import Action, ActionClass, Agent, Outcome, is_payment
from runtime.trust.registry import Standing
from tests.test_agent_entry_points import commands, in_code, posts

ROOT = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000
AGENT = Agent("qa", 1, "aj", "own", "reviewer", NOW + 100)
SHIPPED = load((ROOT / "agents/policy/trust.json").read_text())


def act(name="issue.comment", given=None, **more):
    return Action(**{"agent": AGENT.digest, "tenant": "own", "project": "org/repo", "task": "issue-1", "name": name,
                     "target": "org/repo#1", "inputs": "b" * 64, "action_class": given or actions.class_of(name), **more})


def rules(*some):
    return load({"record": "policy/v1", "rules": [
        {"id": f"T-{n}", "outcome": outcome, "actions": ["*"], **({"scope": scope} if scope else {})}
        for n, (outcome, scope) in enumerate(some)]})


def ask(a, p=SHIPPED, agent=AGENT, standing=Standing.CURRENT, at=NOW):
    d = evaluate(p, agent, standing, a, at)
    return d.outcome.value, d.rules


def test_the_same_input_always_gives_the_same_decision():
    first = evaluate(SHIPPED, AGENT, Standing.CURRENT, act(), NOW)
    assert (first.outcome, first.rules, first.policy) == (Outcome.ALLOW, ("TR-WORK",), SHIPPED.digest)
    for _ in range(3):
        again = load(json.dumps(json.loads((ROOT / "agents/policy/trust.json").read_text()), indent=7))
        assert evaluate(again, AGENT, Standing.CURRENT, act(), NOW).digest == first.digest
    imported = {n.module or "" for n in ast.walk(ast.parse(inspect.getsource(policy))) if isinstance(n, ast.ImportFrom)}
    assert imported == {"__future__", "dataclasses", "actions", "records", "registry"}
    assert not re.search(r"\b(time|random|os|open|environ)\b\s*[.(]", inspect.getsource(policy))


@pytest.mark.parametrize("bad", [None, {}, "", "allow", {"rules": []}, SHIPPED.rules])
def test_a_missing_or_malformed_policy_denies(bad):
    d = evaluate(bad, AGENT, Standing.CURRENT, act("github.read"), NOW)
    assert (d.outcome, d.rules, d.policy) == (Outcome.DENY, ("TR-POLICY",), NO_POLICY)


GOOD = {"record": "policy/v1", "rules": [{"id": "T-1", "outcome": "allow", "actions": ["*"]}]}


@pytest.mark.parametrize("change", [
    {"record": "policy/v2"}, {"rules": []}, {"rules": {}}, {"extra": 1}, {"rules": [1]}, {"rules": GOOD["rules"] * 2},
    *({"rules": [{**GOOD["rules"][0], **c}]} for c in (
        {"id": "x"}, {"id": "TR-NEVER"}, {"outcome": "maybe"}, {"outcome": ["allow"]}, {"actions": []}, {"actions": "*"},
        {"actions": ["Pay"]}, {"actions": [1]}, {"classes": []}, {"classes": ["A9"]}, {"scope": []}, {"scope": {"team": "x"}},
        {"scope": {"tenant": "*"}}, {"scope": {"tenant": None}}, {"note": "x"}, {"why": 1}))])
def test_a_policy_with_anything_wrong_is_refused_whole(change):
    assert load(GOOD)
    with pytest.raises(PolicyError):
        load({**copy.deepcopy(GOOD), **change})
    with pytest.raises(PolicyError):
        load('{"record":"policy/v1","rules":[],"rules":' + json.dumps(GOOD["rules"]) + "}")


def test_the_strictest_rule_wins_in_any_order():
    for some in itertools.permutations([("allow", {}), ("needs_approval", {"project": "org/repo"}), ("deny", {"role": "reviewer"})]):
        assert ask(act(), rules(*some))[0] == "deny"
        two = [r for r in some if r[0] != "deny"]
        assert ask(act(), rules(*two))[0] == "needs_approval"


@pytest.mark.parametrize("scope", [{"tenant": "own"}, {"project": "org/repo"}, {"role": "reviewer"}, {"agent": "qa"},
                                   {"tenant": "own", "agent": "qa"}])
def test_a_narrower_rule_can_tighten_and_never_loosen(scope):
    for wide, narrow, answer in (("allow", "deny", "deny"), ("deny", "allow", "deny"),
                                 ("needs_approval", "allow", "needs_approval"), ("allow", "allow", "allow")):
        assert ask(act(), rules((wide, {}), (narrow, scope)))[0] == answer
    assert ask(act(), rules(("allow", scope))) == ("deny", ("TR-DEFAULT",))       # no platform rule speaks
    assert ask(act(), rules(("allow", {}), ("deny", {**scope, next(iter(scope)): "other"})))[0] == "allow"


def test_paying_is_denied_whatever_the_policy_says():
    everything = load({"record": "policy/v1", "rules": [
        {"id": "T-1", "outcome": "allow", "actions": ["*"]},
        {"id": "T-2", "outcome": "allow", "actions": ["payment.*", "payment.release"], "classes": ["A4"]}]})
    for name in ("payment.approve", "payment.release", "payment.send", "invoice.pay"):
        assert ask(act(name), everything) == ("deny", ("TR-NEVER",))


def test_a_person_decides_what_has_no_class_or_is_theirs():
    everything = rules(("allow", {}))
    assert ask(act("server.reboot"), everything) == ask(act("control.change"), everything) == ("needs_approval", ("TR-PERSON",))


def test_a_label_on_the_action_cannot_loosen_our_class():
    assert ask(act("server.reboot", "A0"), rules(("allow", {})))[0] == "needs_approval"
    d = evaluate(SHIPPED, AGENT, Standing.CURRENT, act("pull_request.merge", "A0"), NOW)
    assert (d.outcome, d.action_class) == (Outcome.NEEDS_APPROVAL, ActionClass.HUMAN_ONLY)
    assert evaluate(SHIPPED, AGENT, Standing.CURRENT, act("issue.comment", "A3"), NOW).outcome is Outcome.NEEDS_APPROVAL


@pytest.mark.parametrize("more", [
    *({"standing": s} for s in [*Standing, None, "current"] if s is not Standing.CURRENT),
    {"agent": None}, {"agent": replace(AGENT, role="admin")}, {"at": AGENT.expires_at}])
def test_only_a_current_registered_agent_is_allowed_anything(more):
    assert ask(act("github.read"), **more) == ("deny", ("TR-AGENT",))


def test_an_agent_stays_in_its_tenant():
    assert ask(act("github.read", tenant="customer")) == ("deny", ("TR-TENANT",))


def test_there_is_nowhere_to_put_an_explanation():
    assert list(inspect.signature(evaluate).parameters) == ["policy", "agent", "standing", "action", "at"]
    assert not {"reason", "explanation", "note", "why"} & {*Action.__dataclass_fields__, *Agent.__dataclass_fields__}


def test_the_policy_we_ship_asks_a_person_where_the_rules_do():
    expected = {n: "allow" for n, c in actions.CLASSES.items() if c in (ActionClass.READ, ActionClass.REVERSIBLE)}
    expected |= {"model.call": "allow", "work.stop": "allow", "branch.restore": "allow", "pull_request.merge_staging": "allow"}
    assert {n: ask(act(n))[0] for n in actions.CLASSES} == {n: expected.get(n, "needs_approval") for n in actions.CLASSES}
    assert not {r.id for r in SHIPPED.rules} & set(FIXED)


# -- every action path -------------------------------------------------------
SAMPLES = ("/pulls", "/pulls/1/reviews", "/pulls/1/requested_reviewers", "/pulls/1/merge", "/issues", "/issues/1",
           "/issues/1/comments", "/issues/comments/1", "/issues/1/labels", "/issues/1/labels/needs-human",
           "/issues/1/labels/needs-aj", "/issues/1/labels/working%3Aledgerslab", "/issues/1/labels/qa%3Apass",
           "/issues/1/labels/review%3A1", "/statuses/" + "a" * 40, "/git/refs", "/git/refs/heads/agent/issue-1")


def test_every_request_an_agent_may_make_has_a_name_and_none_can_pay():
    for client in (WriteClient, ReviewClient):
        for method, pattern in client.ALLOWED:
            hits = [s for s in SAMPLES if pattern.match(s)]
            assert hits, f"add a sample and a name for {method} {pattern.pattern}"
            assert all(actions.github(method, s) in actions.CLASSES for s in hits)
    assert set(actions.TOOLS) == set(agent_definition.TOOLS)
    names = {name for *_, name in actions.GITHUB} | {*actions.TOOLS.values(), *actions.QUADRAHELM.values()}
    assert names <= set(actions.CLASSES) and not any(map(is_payment, actions.CLASSES))
    assert actions.github("POST", "/actions/workflows/1/dispatches") == actions.github("DELETE", "/pulls") == actions.UNKNOWN
    assert actions.class_of(actions.UNKNOWN) is ActionClass.HUMAN_ONLY


def test_every_order_quadrahelm_carries_out_has_a_name():
    source = (ROOT / "runtime/jarvis.py").read_text()
    body = source.split("def _carry_out(", 1)[1].split("\n    def ", 1)[0]
    kinds = set(re.findall(r'kind == "(\w+)"', body)) | {
        k for group in re.findall(r"kind in \(([^)]*)\)", body) for k in re.findall(r'"(\w+)"', group)}
    assert kinds and kinds <= set(actions.QUADRAHELM)


def test_no_listed_entry_point_or_write_is_a_payment():
    """Every path in docs/agent-entry-points.md (#297), by its own name."""
    places = [*commands(), *posts(), *(f"{file} {where}" for file, where in in_code())]
    assert len(places) > 150
    for place in places:
        words = re.findall(r"[a-z]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", place).lower())
        assert not is_payment("x." + "_".join(words)), f"{place} looks like a way to pay"
