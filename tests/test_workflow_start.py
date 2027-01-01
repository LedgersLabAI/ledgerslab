"""Every workflow that starts the team's own work gives it all it needs to start.

The lessons, big-team and self-improvement workflows had never named the repository, and a big
team's budget was never read, so each would have stopped before doing anything. The commands'
own tests passed, because they supplied what the workflows did not. These use each step's real
settings, and the real checks a start makes. Only GitHub is stood in for."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime import elastic_cli, github_app, live_pilot, pilot_gates
from runtime.__main__ import main

ROOT = Path(__file__).resolve().parent.parent
VALUES = {"LEDGERSLAB": '{"on": true, "weekly_usd": 400, "agents_weekly_usd": 250, "trusted_ids": [7]}',
          "LEDGERSLAB_PILOT_BUDGET": '{"weekly_usd": 300}', "LEDGERSLAB_PILOT_TRUSTED_AUTHOR_IDS": "7",
          "LEDGERSLAB_REPOSITORY": "LedgersLabAI/ledgerslab", "LEDGERSLAB_ELASTIC": "on",
          "LEDGERSLAB_SELF_IMPROVE": "on", "LEDGERSLAB_PILOT_HANDOVER_KEY": "k" * 40, "LEDGERSLAB_STOP": "",
          "LEDGERSLAB_TEST_IMAGE": "sha256:" + "a" * 64, "LEDGERSLAB_PAID_CALLS": "enabled"}


class Started(Exception):
    """The start checks all passed."""


def steps(workflow):
    """Each step that runs the runtime, as (command, the names in its env)."""
    text = (ROOT / ".github/workflows" / workflow).read_text()
    for step in re.split(r"\n      - ", text):
        names = re.findall(r"^          ([A-Z_]+): ", step.partition("\n        run:")[0], re.M)
        for command in re.findall(r"python -m runtime (?:--state \S+ )?(\w+ \w+)", step):
            yield command, names


COMMANDS = {"elastic fanout": ["--issue", "1", "--out", "x"], "elastic lane": ["--plan", "x", "--sids", "s1", "--job", "1"],
            "elastic merge": ["--plan", "x", "--results", "x"], "lessons list": [], "rsi cycle": ["--issue", "265"],
            "lessons add": ["--text", "x", "--number", "1"], "lessons replace": ["--ref", "L-0123456789ab", "--text", "x"]}
CASES = [(w, command, names) for w in ("elastic.yml", "lessons.yml", "self-improve.yml") for command, names in steps(w)]


def test_every_command_of_these_workflows_is_covered():
    assert {command for _, command, _ in CASES} == set(COMMANDS) and len(CASES) == len(COMMANDS)


@pytest.mark.parametrize("workflow,command,names", CASES, ids=[c[1] for c in CASES])
def test_the_workflow_gives_its_command_all_it_needs_to_start(monkeypatch, tmp_path, workflow, command, names):
    from runtime import bench
    for name in {*VALUES, "LEDGERSLAB_BUDGET", "LEDGERSLAB_PILOT_MODELS", "LEDGERSLAB_PILOT_KEY_LABEL"}:
        monkeypatch.setenv(name, "")        # apply() writes some of these: monkeypatch puts them back
        if name not in names:
            monkeypatch.delenv(name)
    for name in names:
        monkeypatch.setenv(name, VALUES.get(name, ""))
    for name, value in {"ACTIONS": "true", "REF": "refs/heads/main", "RUN_ID": "1", "RUN_ATTEMPT": "1"}.items():
        monkeypatch.setenv(f"GITHUB_{name}", value)      # GitHub sets these itself
    monkeypatch.setattr(bench, "verify_freeze", lambda *a, **kw: None)
    monkeypatch.setattr(github_app, "GitHubApp", lambda *a: SimpleNamespace(app=lambda: {"slug": "bot"}))
    monkeypatch.setattr(github_app, "select_installation", lambda *a: {})
    monkeypatch.setattr(github_app, "write_client", lambda *a, **kw: SimpleNamespace(secret_values=list))
    for name in ("verify_pilot_installation", "verify_github_gates"):
        monkeypatch.setattr(pilot_gates, name, lambda *a, **kw: None)
    monkeypatch.setattr(live_pilot, "ensure_staging", lambda *a: None)
    real = elastic_cli.setup

    def started(*a, **kw):
        ctx = real(*a, **kw)
        assert ctx.authors == {7} and ctx.project.repository == VALUES["LEDGERSLAB_REPOSITORY"]
        assert ctx.policy.weekly_cap == 400
        raise Started
    monkeypatch.setattr(elastic_cli, "setup", started)
    if command == "elastic fanout" and "LEDGERSLAB_TEST_IMAGE" not in names:
        monkeypatch.setenv("LEDGERSLAB_TEST_IMAGE", VALUES["LEDGERSLAB_TEST_IMAGE"])     # its job builds none yet
    with pytest.raises(Started):
        main(["--state", str(tmp_path / "x.db"), *command.split(), *COMMANDS[command]])
