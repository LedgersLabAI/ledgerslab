"""The preflight command: every configuration problem in one pass, none raised.

Each of the four trips that activated the Caliber pilot one failure per run
(25 Dec 2026) must be named by ONE preflight pass over the same environment.
"""
import json

import pytest

from runtime import preflight, qa_repos
from runtime.github_app import AppAuthError


GOOD = {
    "LEDGERSLAB": json.dumps({"on": True, "trusted_ids": [1], "weekly_usd": 300,
                              "agents_weekly_usd": 250}),
    "LEDGERSLAB_QA_PROVIDER": "ajllm",
    "LEDGERSLAB_QA_REPOS": "Caliber-AI-Work/Caliber:ledger/core:test (postgres)",
    "LEDGERSLAB_QA_APP_ID": "6390432",
    "LEDGERSLAB_QA_APP_PRIVATE_KEY": "pem",
    "LEDGERSLAB_QA_INSTALLATION_ID": "197303327",
    "AJ_LLM_LAYER_URL": "https://layer.example",
    "AJ_LLM_LAYER_KEY": "layer-key",
    "LEDGERSLAB_PILOT_OPENROUTER_KEY": "sk-or-v1-abcd1234efgh5678",
    "LEDGERSLAB_PILOT_KEY_LABEL": "AJ-Finance 2",
    "LEDGERSLAB_REPOSITORY": "LedgersLabAI/ledgerslab",
}

KEY_META = {"label": "AJ-Finance 2", "limit": 250, "limit_remaining": 110,
            "usage_weekly": 140, "byok_usage_weekly": 0,
            "include_byok_in_limit": True, "limit_reset": "weekly"}


class Installed:
    """A review App whose installation matches the configuration exactly."""

    def __init__(self, perms=None, selection="selected"):
        self.perms = perms or {"metadata": "read", "contents": "read", "pull_requests": "write",
                               "issues": "write", "checks": "read"}
        self.selection = selection

    def installation(self):
        return {"id": 5, "repository_selection": self.selection, "permissions": self.perms}

    def installation_repositories(self, installation):
        return [{"full_name": "Caliber-AI-Work/Caliber"}]


def transport_for(key_meta, layer_status=200):
    def transport(method, url, headers, body, timeout):
        if "openrouter.ai/api/v1/key" in url:
            return 200, json.dumps({"data": key_meta}).encode()
        if "layer.example" in url:
            return layer_status, b"ok"
        raise AssertionError(f"unexpected request {url}")
    return transport


@pytest.fixture
def wired(monkeypatch):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(dict(KEY_META)))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda env: (app, app.installation()))
    return app


def test_a_correct_environment_has_no_problems(wired):
    assert preflight.problems(dict(GOOD)) == []


def test_every_trip_of_25_december_is_named_in_one_pass(monkeypatch):
    """The four failures that each cost one run are all in one list."""
    from runtime import pilot_spend
    meta = dict(KEY_META, include_byok_in_limit=False)        # trip 4: the key flag
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(meta, layer_status=503))

    def refused(env):
        raise AppAuthError("GitHub POST app returned HTTP 404")
    monkeypatch.setattr(qa_repos, "review_app", refused)
    env = dict(GOOD)
    env["LEDGERSLAB"] = json.dumps({"on": True, "trusted_ids": [1]})   # trips 1+3: no budget, no share
    found = preflight.problems(env)
    text = "\n".join(found)
    assert "weekly_usd is not stated" in text
    assert "agents_weekly_usd" in text
    assert "BYOK" in text
    assert "the Layer looks down or suspended" in text                 # trip 2: suspended Layer
    assert "qa-app" in text and "404" in text
    assert len(found) >= 5


def test_problems_are_collected_not_raised(monkeypatch):
    env = dict(GOOD, LEDGERSLAB="{not json")
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(dict(KEY_META)))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    found = preflight.problems(env)
    assert any("LEDGERSLAB is not valid JSON" in p for p in found)


def test_key_and_label_must_match(monkeypatch):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport",
                        transport_for(dict(KEY_META, label="Other", name="Other")))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    found = preflight.problems(dict(GOOD))
    assert any("does not match LEDGERSLAB_PILOT_KEY_LABEL" in p for p in found)


def test_a_limit_above_the_share_warns_and_stops_nothing(monkeypatch, capsys):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport",
                        transport_for(dict(KEY_META, limit=300, limit_remaining=160)))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    warned = []
    assert preflight.problems(dict(GOOD), warned) == []
    assert len(warned) == 1 and "limit is above agents_weekly_usd" in warned[0] and "$250" in warned[0]
    import runtime.__main__ as m
    for name, value in {**GOOD, "GITHUB_ACTIONS": "true"}.items():
        monkeypatch.setenv(name, value)
    assert m.cmd_preflight(None) == 0
    shown = capsys.readouterr()
    assert json.loads(shown.out) == {"ok": True, "problems": [], "warnings": warned}
    assert shown.err == f"::warning title=Quadrahelm settings::{warned[0]}\n"


def test_without_a_share_the_limit_is_compared_with_the_weekly_budget(monkeypatch):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport",
                        transport_for(dict(KEY_META, limit=900, limit_remaining=760)))
    out, warned = [], []
    env = {k: v for k, v in GOOD.items() if k != "LEDGERSLAB_QA_REPOS"}
    env["LEDGERSLAB"] = json.dumps({k: v for k, v in json.loads(GOOD["LEDGERSLAB"]).items()
                                    if k not in ("agents_weekly_usd", "missions_weekly_usd")})
    out = preflight.problems(env, warned)
    assert not [p for p in out if p.startswith("openrouter")]
    assert len(warned) == 1 and "limit is above weekly_usd" in warned[0] and "agents_weekly_usd" not in warned[0]


@pytest.mark.parametrize("share", [True, False])
@pytest.mark.parametrize("in_round", [True, False])
def test_a_missing_key_is_a_problem_only_where_a_share_or_a_round_needs_it(monkeypatch, share, in_round):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(dict(KEY_META)))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    settings = json.loads(GOOD["LEDGERSLAB"])
    if not share:
        del settings["agents_weekly_usd"]
    env = {k: v for k, v in GOOD.items() if k != "LEDGERSLAB_PILOT_OPENROUTER_KEY"}
    env["LEDGERSLAB"] = json.dumps(settings)
    if in_round:
        env["LEDGERSLAB_QA_NO_STORAGE_ROUND"] = "Caliber-AI-Work/Caliber:2027-01-08"
    said = [p for p in preflight.problems(env, []) if p.startswith("openrouter")]
    assert ("agents_weekly_usd is stated" in "".join(said)) is share
    assert ("a no-storage round needs" in "".join(said)) is (in_round and not share)
    assert len(said) == int(share or in_round)


def test_a_limit_inside_the_share_gives_no_warning(monkeypatch):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(dict(KEY_META)))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    warned = []
    assert preflight.problems(dict(GOOD), warned) == [] and warned == []


def test_wrong_app_permissions_are_named(monkeypatch):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(dict(KEY_META)))
    app = Installed(perms={"metadata": "read", "contents": "write", "pull_requests": "write",
                           "issues": "write", "checks": "read"})
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    found = preflight.problems(dict(GOOD))
    assert any("read and comment" in p for p in found)


def test_an_empty_environment_is_quiet():
    """Nothing configured, nothing to run, nothing to report."""
    assert preflight.problems({}) == []


def test_a_network_failure_on_the_key_check_is_listed_and_does_not_end_the_pass(wired, monkeypatch):
    from runtime import pilot_spend

    def offline(method, url, *_):
        raise OSError("network unreachable")
    monkeypatch.setattr(pilot_spend, "urllib_transport", offline)
    found = preflight.problems(dict(GOOD))
    assert any(f.startswith("openrouter: OSError") for f in found)
    assert any(f.startswith("layer: OSError") for f in found)      # the later checks still ran


def test_other_repositories_need_the_layer_whatever_route_ledgers_lab_uses(monkeypatch):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(dict(KEY_META)))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    mixed = dict(GOOD, LEDGERSLAB_QA_PROVIDER="openrouter")
    assert preflight.problems(mixed) == []
    del mixed["AJ_LLM_LAYER_KEY"]
    assert any("AJ_LLM_LAYER_KEY is not set" in p for p in preflight.problems(mixed))


def test_allowed_fixes_are_checked_against_the_apps_permissions(monkeypatch):
    from runtime import pilot_spend
    monkeypatch.setattr(pilot_spend, "urllib_transport", transport_for(dict(KEY_META)))
    fixes = dict(GOOD, LEDGERSLAB_QA_FIXES=json.dumps({"Caliber-AI-Work/Caliber": {}}))
    app = Installed()
    monkeypatch.setattr(qa_repos, "review_app", lambda e: (app, app.installation()))
    assert any("write access to contents" in p for p in preflight.problems(fixes))
    app.perms = dict(app.perms, contents="write")
    assert preflight.problems(fixes) == []


# --------------------------------------------- administrator controls (#293) ---

KEY = "k" * 32
CONTROLS = {"LEDGERSLAB_CONTROL_ISSUE": "23", "LEDGERSLAB_CONTROL_TRUSTED_IDS": "9",
            "LEDGERSLAB_CONTROL_KEY": KEY, "LEDGERSLAB_CONTROL_REQUIRED": "true"}


@pytest.fixture
def control_issue(wired, monkeypatch):
    """The control issue as GitHub serves it, holding one signed record."""
    from runtime import providers
    from runtime.control import control_comment, default_state, validate
    issue = {"locked": True, "models": ["ajllm/standard"], "unlisted_models": "deny", "requests": []}

    def github(method, url, headers, body, timeout):
        issue["requests"].append(method)
        if "/comments" not in url:
            return 200, json.dumps({"locked": issue["locked"]}).encode()
        state = {**default_state(), "unlisted_models": issue["unlisted_models"],
                 "master_stop": issue.get("master_stop", False),
                 "models": {m: {"enabled": True} for m in issue["models"]}}
        comment = control_comment(validate(state), 1, KEY.encode(), "models")
        return 200, json.dumps([{"user": {"id": 9}, "body": comment}]).encode()
    monkeypatch.setattr(providers, "urllib_transport", github)
    return issue


def test_readable_controls_that_name_every_model_are_clean_and_only_read(control_issue):
    env = dict(GOOD, **CONTROLS)
    before = dict(env)
    assert preflight.problems(env) == []
    assert env == before and set(control_issue["requests"]) == {"GET"}


def test_required_controls_with_no_source_name_every_missing_setting(wired):
    found = preflight.problems(dict(GOOD, LEDGERSLAB_CONTROL_REQUIRED="true"))
    assert len(found) == 1 and "docs/hosting.md" in found[0]
    for name in ("LEDGERSLAB_CONTROL_ISSUE", "LEDGERSLAB_CONTROL_TRUSTED_IDS", "LEDGERSLAB_CONTROL_KEY"):
        assert name in found[0]


@pytest.mark.parametrize("required", ["true", ""])
def test_controls_that_cannot_be_read_are_named_with_the_reason(control_issue, required):
    control_issue["locked"] = False
    found = preflight.problems(dict(GOOD, **{**CONTROLS, "LEDGERSLAB_CONTROL_REQUIRED": required}))
    assert len(found) == 1 and "must be locked" in found[0] and "docs/hosting.md" in found[0]


def test_a_network_failure_on_the_controls_is_listed(control_issue, monkeypatch):
    from runtime import providers

    def offline(*_):
        raise OSError("network unreachable")
    monkeypatch.setattr(providers, "urllib_transport", offline)
    found = preflight.problems(dict(GOOD, **CONTROLS))
    assert len(found) == 1 and found[0].startswith("controls: can't be read")


def test_every_unregistered_model_is_named(control_issue):
    control_issue["models"] = ["openrouter/openai/gpt-6.2-sol"]
    control = {**json.loads(GOOD["LEDGERSLAB"]), "models": ["openai/gpt-6.2-sol", "google/gemini-x"]}
    env = dict(GOOD, **CONTROLS, LEDGERSLAB=json.dumps(control), LEDGERSLAB_WORKFORCE_MODELS="x-ai/grok-x")
    found = preflight.problems(env)
    assert [f.split(" is not in ")[0] for f in found] == [
        "controls: model openrouter/google/gemini-x", "controls: model openrouter/x-ai/grok-x",
        "controls: model ajllm/standard"]
    control_issue["unlisted_models"] = "allow"
    assert preflight.problems(env) == []


def test_qa_models_are_checked_when_qa_runs_on_openrouter(control_issue):
    control_issue["models"] = []
    env = {**CONTROLS, "LEDGERSLAB_QA_MODELS": "openai/gpt-6.2-sol"}
    assert any("openrouter/openai/gpt-6.2-sol is not in" in p for p in preflight.problems(env))


def test_a_stop_that_is_on_is_not_a_wrong_setting(control_issue):
    control_issue["master_stop"] = True
    assert preflight.problems(dict(GOOD, **CONTROLS)) == []
# -- started by hand (.github/workflows/preflight.yml) ---------------------------

def _env(text):
    import re
    return dict(re.findall(r"^ {10}([A-Z_]+): (.+)$", text, re.M))


def test_the_check_can_be_started_by_hand_without_starting_anything_else():
    from pathlib import Path
    folder = Path(__file__).parents[1] / ".github" / "workflows"
    code = "\n".join(line for line in (folder / "preflight.yml").read_text().splitlines()
                     if not line.lstrip().startswith("#"))
    triggers = code.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert triggers.strip() == "workflow_dispatch: {}"
    assert code.count("python -m runtime") == 1 and "python -m runtime preflight" in code
    assert "LEDGERSLAB_PAID_CALLS" not in code and ": write" not in code
    # Exactly the settings the qa job has, so a clean result means the same there.
    qa = (folder / "ledgerslab.yml").read_text().split("\n  qa:\n", 1)[1].split("\n  qa-pending:\n", 1)[0]
    paid = {k: v for k, v in _env(qa).items()
            if k not in ("QA_PR", "QA_OTHERS", "LEDGERSLAB_TEST_IMAGE", "LEDGERSLAB_PAID_CALLS",
                         # Only where the run reports its progress. Preflight never reads them, so
                         # the job that can be started by hand isn't given the signing secret.
                         "LEDGERSLAB_TOWER_INGEST_URL", "LEDGERSLAB_TOWER_INGEST_SECRET")}
    assert "TOWER_INGEST" not in (folder.parents[1] / "runtime" / "preflight.py").read_text()
    # And the two that send the agents through the AJ LLM Layer, as the agents' own job has them.
    work = _env((folder / "ledgerslab.yml").read_text().split("\n  work:\n", 1)[1].split("\n  qa:\n", 1)[0])
    agents = {k: work[k] for k in ("LEDGERSLAB_AGENTS_PROVIDER", "LEDGERSLAB_AGENTS_LAYER_MODELS")}
    assert _env(code) == {**paid, **agents} and len(paid) > 20


def test_the_layer_model_is_checked_for_other_repositories_too(control_issue):
    control_issue["models"] = []
    env = dict(GOOD, **CONTROLS, LEDGERSLAB_QA_PROVIDER="openrouter", LEDGERSLAB_QA_MODELS="openai/gpt-6.2-sol")
    found = preflight.problems(env)
    for model in ("ajllm/standard", "openrouter/openai/gpt-6.2-sol"):
        assert any(f"model {model} is not in" in p for p in found)
