"""QA fixes what it finds on another repository, only where AJ allows it, and a
person merges (AJ, 27 Dec 2026)."""
import json
from types import SimpleNamespace

import pytest

from runtime import qa, qa_repos
from runtime.github_app import AppAuthError
from runtime.qa_repos import Fix, fix_tools, git_token, parse_fixes, parse_targets, ready_image, review_client
from tests.test_qa import AJ, CHANGES, GH, HEAD1, HEAD2, LOGIN, PASS, SECRET, Model, pr
from tests.test_qa_ajllm import API, ENV, App, Layer, budget

REPO = "AJ78607860/Caliber"
OTHER = "AJ78607860/other"
DIGEST = "sha256:" + "a" * 64
PINNED = "ghcr.io/aj/tests@" + DIGEST
WRITER = {"metadata": "read", "contents": "write", "pull_requests": "write", "issues": "write", "checks": "read"}
TARGETS = parse_targets(REPO)


def test_nothing_is_fixed_elsewhere_by_default():
    assert parse_fixes("", TARGETS) == {} and parse_fixes("{}", TARGETS) == {}


def test_a_listed_repository_takes_the_defaults_or_its_own_settings():
    assert parse_fixes(json.dumps({REPO: {}}), TARGETS) == {REPO.lower(): Fix("python -m pytest -q", "")}
    own = {REPO: {"test": "make check", "image": PINNED}}
    assert parse_fixes(json.dumps(own), TARGETS) == {REPO.lower(): Fix("make check", PINNED)}


@pytest.mark.parametrize("raw", [
    "yes", "[]", json.dumps({OTHER: {}}), json.dumps({REPO: {}, REPO.lower(): {}}), json.dumps({REPO: "on"}),
    json.dumps({REPO: {"tests": "x"}}), json.dumps({REPO: {"test": " "}}), json.dumps({REPO: {"test": "a\nb"}}),
    json.dumps({REPO: {"image": "ghcr.io/aj/tests:latest"}}), json.dumps({REPO: {"image": "--privileged"}}),
    json.dumps({REPO: {"image": 1}})])
def test_an_unclear_setting_is_refused(raw):
    with pytest.raises(ValueError, match="LEDGERSLAB_QA_FIXES"):
        parse_fixes(raw, TARGETS)


def test_the_app_may_push_only_when_a_repository_allows_fixes():
    fixes = {REPO.lower(): Fix()}
    writer, reader = App(perms=WRITER), App()
    qa_repos.verify_qa_installation(writer, writer.installation(), TARGETS, fixes)
    qa_repos.verify_qa_installation(reader, reader.installation(), TARGETS)
    with pytest.raises(AppAuthError):
        qa_repos.verify_qa_installation(writer, writer.installation(), TARGETS)
    with pytest.raises(AppAuthError):
        qa_repos.verify_qa_installation(reader, reader.installation(), TARGETS, fixes)
    wide = App(perms={**WRITER, "actions": "write"})
    with pytest.raises(AppAuthError):
        qa_repos.verify_qa_installation(wide, wide.installation(), TARGETS, fixes)


def test_the_tokens_that_read_and_comment_still_cannot_change_code():
    app = App(perms=WRITER)
    review_client(app, app.installation(), REPO)
    assert [a["permissions"].get("contents") for a in app.asked] == ["read", None]


def test_the_push_token_is_for_git_alone_on_one_repository():
    app = App(perms=WRITER, repos=(REPO, OTHER))
    token = git_token(app, app.installation(), REPO, "write")
    assert app.asked == [{"permissions": {"contents": "write"}, "repositories": ["Caliber"]}]
    assert "ghs_" not in repr(token) and not hasattr(token, "write")
    for bad in (App(perms=WRITER, token_perms=WRITER), App(perms=WRITER, token_perms={"contents": "read"}),
                App(perms=WRITER, token_repos=[REPO, OTHER])):
        with pytest.raises(AppAuthError):
            git_token(bad, bad.installation(), REPO, "write")
    with pytest.raises(AppAuthError):       # asked for a token that can only read, given one that can push
        too_wide = App(perms=WRITER, token_perms={"contents": "write"})
        git_token(too_wide, too_wide.installation(), REPO, "read")


def test_only_a_pinned_image_is_fetched_and_without_this_jobs_secrets(monkeypatch):
    monkeypatch.setenv("AJ_LLM_LAYER_KEY", "secret")
    ran = []

    def run(cmd, env, **kw):
        ran.append((cmd, env))
        return SimpleNamespace(returncode=0)
    assert ready_image(DIGEST, run) == DIGEST and ran == []
    assert ready_image(PINNED, run) == PINNED
    assert ran[0][0] == ["docker", "pull", "-q", PINNED] and "AJ_LLM_LAYER_KEY" not in ran[0][1]
    with pytest.raises(ValueError):
        ready_image(PINNED, lambda *a, **kw: SimpleNamespace(returncode=1))


def test_the_checkout_is_isolated_guarded_and_its_token_is_redacted():
    app, hidden, asked = App(perms=WRITER), [], []

    def clone(url, branch, header, secrets):
        asked.append((url, branch, header))
        return SimpleNamespace()
    tools = fix_tools(app, app.installation(), REPO, Fix(), DIGEST, redact=hidden.extend, clone=clone)
    ws = tools["make_ws"]("claude/x")
    assert asked[0][:2] == (f"https://github.com/{REPO}.git", "claude/x")
    assert app.asked[-1]["permissions"] == {"contents": "write"}
    checked = tools["check_ws"]("claude/x")
    assert app.asked[-1]["permissions"] == {"contents": "read"}      # a check never needs to push
    assert checked.test_image == DIGEST and checked.governance("AGENTS.md")
    assert ws.test_image == DIGEST
    assert ws.governance("AGENTS.md") and ws.governance(".github/workflows/x.yml")
    assert not ws.governance("app/main.py")
    assert any(h.startswith("ghs_") for h in hidden)
    with pytest.raises(ValueError):
        fix_tools(app, app.installation(), REPO, Fix(), "")


def _private(gh, **kw):
    made = {}

    class Ws:
        def head(self):
            return gh.prs[7]["head"]["sha"]

        def changed(self):
            return ["app.py"]

        def commit_and_push(self, branch, message, expected_head=None):
            made.update(branch=branch, expected=expected_head)
            return HEAD2

        def remove(self):
            made["removed"] = True

    def make_agent(provider, ws):
        made["fixer"] = provider.vendor
        return SimpleNamespace(run=lambda *a: SimpleNamespace(status="finished", tests_passed=True, failure=None))
    c = qa.Context(gh, LOGIN, SECRET, [Model("anthropic"), Model("openai", [CHANGES])], {AJ}, private=True,
                   make_ws=lambda branch: Ws(), make_agent=make_agent, chain=qa.MAX_CHAIN, **kw)
    for p in c.providers:
        p.name, p.pin, p.data_class = "ajllm", p.vendor, "code"
    return c, made


def test_qa_pushes_its_fix_to_the_pull_requests_own_branch():
    gh = GH([pr(branch="claude/caliber-fix")])
    c, made = _private(gh, private_fixes=True)
    assert qa.run(c)[0]["status"] == "fix pushed"
    assert made == {"fixer": "openai", "branch": "claude/caliber-fix", "expected": HEAD1, "removed": True}


def test_without_the_setting_a_private_repository_is_never_pushed_to():
    gh = GH([pr(branch="claude/caliber-fix")])
    c, made = _private(gh)
    with pytest.raises(qa.QAError):
        qa.run(c)
    c.private_fixes, c.memory = True, object()        # and memory is never shared, with it or without
    with pytest.raises(qa.QAError):
        qa.run(c)
    assert made == {} and gh.comments == {}


def test_a_long_lived_branch_is_never_pushed_to():
    gh = GH([pr(branch="claude/trunk")])
    c, made = _private(gh, private_fixes=True, protected=frozenset({"claude/trunk"}))
    qa.run(c)
    assert "branch" not in made and "fixer" not in made


def _reviewed():
    """A private pull request reviewed as qa:changes and fixable, its fix left for a later pass."""
    gh = GH([pr(branch="claude/trunk")])
    c, made = _private(gh, private_fixes=True)
    c.chain = 0
    qa.run(c)
    assert "branch" not in made
    return c, made


def test_a_fix_left_for_a_later_pass_is_made_when_still_allowed():
    c, made = _reviewed()
    assert qa.run(c)[0]["status"] == "fix pushed" and made["branch"] == "claude/trunk"


def test_a_branch_protected_after_the_review_is_not_pushed_to():
    c, made = _reviewed()
    c.protected = frozenset({"claude/trunk"})
    assert qa.run(c)[0]["status"] == "changes requested" and made == {}


def test_a_repository_removed_from_the_setting_after_the_review_is_not_fixed():
    c, made = _reviewed()
    c.make_ws = c.make_agent = None
    c.private_fixes = False
    assert qa.run(c)[0]["status"] == "changes requested" and made == {}


def test_the_mutation_check_uses_the_checkout_that_cannot_push(monkeypatch):
    used = []
    monkeypatch.setattr(qa, "mutation", lambda make_ws, *a: used.append(make_ws))
    c, _ = _private(GH([pr(branch="claude/x")]), private_fixes=True, check_ws=lambda branch: None)
    c.providers = [p for p in c.providers if p.vendor == "openai"]
    c.providers[0].replies = [PASS]
    qa.run(c)
    assert used == [c.check_ws]


def test_one_sweep_allows_fixes_only_on_the_repository_named(monkeypatch):
    seen = {}

    def run(ctx, base=None, **kw):
        seen[ctx.gh.repo] = ctx
        return []
    monkeypatch.setattr(qa, "run", run)

    class Two(API):
        def __call__(self, method, url, headers, body, timeout):
            if url.endswith(f"/repos/{OTHER}"):
                return 200, json.dumps({"default_branch": "trunk"}).encode()
            return super().__call__(method, url, headers, body, timeout)
    app = App(perms=WRITER, repos=(REPO, OTHER), transport=Two())
    env = {**ENV, "LEDGERSLAB_QA_REPOS": f"{REPO},{OTHER}:release", "LEDGERSLAB_TEST_IMAGE": DIGEST,
           "LEDGERSLAB_QA_FIXES": json.dumps({OTHER: {}})}
    out = qa_repos.run_others(env, budget=budget(), trusted={AJ}, secret=SECRET, per_pr_usd=3.0, stopped=None,
                              gate=None, app=app, installation=app.installation(), transport=Layer())
    assert out == {REPO: [], OTHER: []}
    assert seen[REPO].make_ws is None and seen[REPO].private_fixes is False and seen[REPO].chain == 0
    assert seen[REPO].check_ws is None and seen[OTHER].check_ws
    assert seen[OTHER].make_ws and seen[OTHER].private_fixes and seen[OTHER].memory is None
    assert seen[OTHER].protected == {"release", "trunk"}


def test_the_workflow_passes_the_setting():
    text = open(".github/workflows/ledgerslab.yml").read()
    assert "LEDGERSLAB_QA_FIXES: ${{ vars.LEDGERSLAB_QA_FIXES }}" in text
