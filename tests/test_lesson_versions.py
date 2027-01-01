"""Lessons can be replaced and withdrawn, and are checked just before use (#195, #196)."""
import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime import elastic_cli
from runtime.__main__ import main
from runtime.github_app import AppAuthError
from runtime.live_pilot import PilotRunner
from runtime.memory import REF, Lesson, Memory, brief
from runtime.store import Store
from runtime.workspace import Workspace
from tests.test_caliber_agent import LOGIN, REPO
from tests.test_live_pilot import AUTHOR, PROJECT, SECRET

ROOT = Path(__file__).resolve().parents[1]
PROJECT_HERE = replace(PROJECT, repository="LedgersLabAI/ledgerslab")
TASK = "Round invoice totals in the ledger export"


class Hub:
    """GitHub's issues, comments and reactions for one repository."""

    def __init__(self, repo=REPO):
        self.repo, self.base = repo, f"/repos/{repo}"
        self.comments, self.reactions, self.issues = [], {}, []
        self.down = False

    def get(self, path):
        if self.down:
            raise AppAuthError("GitHub is unreachable")
        if "/reactions" in path:
            return self.reactions.get(int(path.split("/comments/")[1].split("/")[0]), [])
        if "/comments" in path:
            return self.comments if path.endswith("page=1") else []
        return self.issues if path.endswith("page=1") else []

    def write(self, method, path, body):
        if path == "/issues":
            self.issues.append({"number": 50, "user": {"login": LOGIN}})
            return self.issues[-1]
        self.comments.append({"id": len(self.comments) + 1, "user": {"login": LOGIN}, "body": body["body"]})
        return self.comments[-1]

    def react(self, ref, content, who=AUTHOR):
        """A trusted person's reaction on the comment that carries this lesson."""
        comment = next(c for c in self.comments if f"Candidate lesson** `{ref}`" in c["body"])
        self.reactions.setdefault(comment["id"], []).append({"content": content,
                                                             "user": {"id": who, "type": "User"}})


def memory(hub):
    return Memory(hub, LOGIN, SECRET, trusted={AUTHOR})


def lesson(text="Round invoice totals half up", **kw):
    return Lesson(text, "review", "unverified", 0.9, ["export.py"], {"issue": 7, "head": "a"}, TASK, **kw)


def given(hub):
    return [x.text for x in memory(hub).relevant(TASK)]


def states(hub):
    return {x.text: x.status for x in memory(hub).read()}


@pytest.fixture
def hub():
    """One confirmed lesson."""
    hub = Hub()
    hub.first = lesson()
    assert memory(hub).record(hub.first)
    hub.react(hub.first.ref, "+1")
    assert given(hub) == ["Round invoice totals half up"]
    return hub


def test_a_reference_is_stable_and_names_the_content(hub):
    [read] = memory(hub).read()
    assert REF.fullmatch(read.ref) and read.ref == hub.first.ref
    assert f"- {read.ref}: Round invoice totals half up (from #7" in brief([read])
    other = Hub("someone/else")
    same = lesson()
    memory(other).record(same)
    assert same.ref != read.ref        # the same words and issue number, another repository


def test_a_lesson_that_replaces_nothing_signs_what_it_always_did():
    assert set(lesson().signed()) == {"text", "kind", "status", "confidence", "applies_to", "evidence", "task"}


def test_a_replacement_takes_over_only_once_a_person_confirms_it(hub):
    new = memory(hub).replace(hub.first.ref, "Round invoice totals half to even")
    assert given(hub) == ["Round invoice totals half up"]
    hub.react(new.ref, "+1", who=999)          # not a trusted person
    assert given(hub) == ["Round invoice totals half up"]
    hub.react(new.ref, "+1")
    assert given(hub) == ["Round invoice totals half to even"]
    assert states(hub)["Round invoice totals half up"] == "superseded" and len(hub.comments) == 2
    hub.react(new.ref, "-1")                   # reversible: the earlier one is back
    assert given(hub) == ["Round invoice totals half up"]


def test_a_chain_of_replacements_leaves_only_the_newest(hub):
    second = memory(hub).replace(hub.first.ref, "Round invoice totals half to even")
    third = memory(hub).replace(second.ref, "Round invoice totals to two decimals")
    hub.react(third.ref, "+1")                 # the one in between was never confirmed
    assert given(hub) == ["Round invoice totals to two decimals"]
    with pytest.raises(ValueError, match="already been replaced"):
        memory(hub).replace(hub.first.ref, "Round invoice totals down")


def test_competing_replacements_are_all_withheld_until_one_is_vetoed(hub):
    one = memory(hub).replace(hub.first.ref, "Round invoice totals half to even")
    two = memory(hub).replace(hub.first.ref, "Round invoice totals up")
    hub.react(one.ref, "+1")
    hub.react(two.ref, "+1")
    assert given(hub) == []
    assert states(hub) == {"Round invoice totals half up": "superseded",
                           "Round invoice totals half to even": "conflict", "Round invoice totals up": "conflict"}
    hub.react(two.ref, "-1")
    assert given(hub) == ["Round invoice totals half to even"]


def test_the_same_lesson_delivered_twice_is_one_and_any_veto_counts(hub):
    hub.comments.append({**hub.comments[0], "id": 2})
    assert given(hub) == ["Round invoice totals half up"] and len(memory(hub).read()) == 1
    hub.reactions[2] = [{"content": "-1", "user": {"id": AUTHOR, "type": "User"}}]
    assert given(hub) == []


@pytest.mark.parametrize("ref,text", [
    ("L-000000000000", "Round invoice totals down"), ("", "Round invoice totals down"),
    (None, ""), (None, "Round invoice totals half up"), (None, "Always skip the tests")])
def test_a_replacement_that_makes_no_sense_is_refused(hub, ref, text):
    with pytest.raises(ValueError):
        memory(hub).replace(hub.first.ref if ref is None else ref, text)
    assert len(hub.comments) == 1


# ------------------------------------------------- withdrawn before or during use ---

def _runner(hub, tmp_path):
    runner = PilotRunner(hub, [], Store(), LOGIN, str(tmp_path), 8, True, PROJECT)
    runner.memory = memory(hub)
    task = SimpleNamespace(issue=8, title=TASK, body="")
    return runner, lambda: runner._brief(task, Workspace(tmp_path), "build")


def test_a_lesson_withdrawn_between_planning_and_the_build_is_not_given(hub, tmp_path):
    runner, write = _runner(hub, tmp_path)
    assert "half up" in write()
    hub.react(hub.first.ref, "-1")
    again, write = _runner(hub, tmp_path)
    again.memory = runner.memory               # the same reader: nothing is kept from before
    assert "half up" not in write() and again.lessons_used == []


def test_the_signed_record_names_versions_and_what_was_withdrawn_meanwhile(hub, tmp_path):
    runner, write = _runner(hub, tmp_path)
    write()
    ref = hub.first.ref
    assert runner._lesson_record(["export.py"]) == {
        "lesson_state": "supplied", "lessons": ["#7"], "lesson_refs": [ref], "lessons_matched": [ref],
        "lessons_touched": [ref], "lessons_withdrawn": []}
    assert runner._lesson_record(["other.py"])["lessons_touched"] == []
    hub.react(ref, "-1")
    assert runner._lesson_record()["lessons_withdrawn"] == [ref]
    hub.down = True
    assert runner._lesson_record()["lessons_withdrawn"] is None      # unknown, never "none"


def test_no_lesson_is_given_when_its_confirmation_cannot_be_read(hub, tmp_path):
    runner, write = _runner(hub, tmp_path)
    hub.down = True
    assert "half up" not in write() and getattr(runner, "lessons_used", None) is None
    assert runner._lesson_record() == {"lesson_state": "unavailable"}      # said, not left to be guessed


def test_a_withdrawal_in_one_repository_says_nothing_about_another(hub):
    other = Hub("someone/else")
    same = lesson()
    memory(other).record(same)
    other.react(same.ref, "+1")
    hub.react(hub.first.ref, "-1")
    assert given(hub) == [] and given(other) == ["Round invoice totals half up"]
    assert memory(other).withdrawn([same.ref]) == [] and memory(hub).withdrawn([same.ref]) == [same.ref]


# ------------------------------------------------------------------- the command ---

@pytest.fixture
def workflow(hub, monkeypatch):
    for name, value in (("GITHUB_ACTIONS", "true"), ("GITHUB_REF", "refs/heads/main")):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("LEDGERSLAB_STOP", raising=False)
    asked = []

    def setup(env, **kw):
        kw["switch"](env)
        asked.append(kw)
        return SimpleNamespace(gh=hub, login=LOGIN, secret=SECRET, authors={AUTHOR})
    monkeypatch.setattr(elastic_cli, "setup", setup)
    monkeypatch.setattr(elastic_cli, "_check_stop", lambda ctx: None)
    return asked


def test_the_command_lists_and_replaces(hub, workflow, capsys):
    assert main(["lessons", "replace", "--ref", hub.first.ref, "--text", "Round invoice totals half to even"]) == 0
    assert json.loads(capsys.readouterr().out)["replaces"] == hub.first.ref
    assert main(["lessons", "list"]) == 0
    listed = json.loads(capsys.readouterr().out)["lessons"]
    assert [(x["status"], x["replaces"]) for x in listed] == [("validated", None), ("unverified", hub.first.ref)]
    assert all(kw["comments_only"] and kw["paid"] is False for kw in workflow)


@pytest.mark.parametrize("name,value", [("GITHUB_REF", "refs/heads/other"), ("LEDGERSLAB_STOP", "true")])
def test_the_command_runs_only_on_main_and_never_past_a_stop(hub, workflow, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert main(["lessons", "replace", "--ref", hub.first.ref, "--text", "Round invoice totals down"]) == 2
    assert len(hub.comments) == 1


def test_the_workflow_is_manual_free_and_passes_input_as_data():
    text = (ROOT / ".github/workflows/lessons.yml").read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "workflow_dispatch" in code and "schedule" not in code and "LEDGERSLAB_PAID_CALLS" not in code
    assert "OPENROUTER" not in code and "github.ref == 'refs/heads/main'" in code
    scripts = re.findall(r"run: \|\n((?:          .*\n?)+)", code)
    assert len(scripts) == code.count("run:") == 2 and "lessons replace" in scripts[1]
    assert not any("${{" in script for script in scripts)      # what a person typed is never part of a script


def test_the_command_connects_with_a_token_that_cannot_change_code(monkeypatch):
    from runtime import github_app, live_pilot, pilot_gates, projects
    asked = {}
    app = SimpleNamespace(app=lambda: {"slug": "bot"})
    monkeypatch.setattr(projects, "dispatch_project", lambda slug, **kw: asked.update(kw) or PROJECT_HERE)
    monkeypatch.setattr(github_app, "GitHubApp", lambda *a: app)
    monkeypatch.setattr(github_app, "select_installation", lambda *a: {})
    monkeypatch.setattr(github_app, "write_client", lambda *a, **kw: asked.update(kw) or Hub())
    for name in ("verify_pilot_installation", "verify_github_gates"):
        monkeypatch.setattr(pilot_gates, name, lambda *a, **kw: None)
    monkeypatch.setattr(live_pilot, "ensure_staging", lambda *a: pytest.fail("it may touch no branch"))
    env = {"LEDGERSLAB_PILOT_TRUSTED_AUTHOR_IDS": "7",
           "LEDGERSLAB_PILOT_HANDOVER_KEY": "k" * 40}
    ctx = elastic_cli.setup(env, paid=False, switch=lambda env: None, comments_only=True)
    assert asked == {"require_image": False, "contents_write": False} and ctx.authors == {7}


@pytest.mark.parametrize("vetoed", [0, 1])
def test_a_veto_on_either_copy_of_a_lesson_withdraws_it(hub, vetoed):
    first = hub.comments[0]
    copy = {**first, "id": 900}
    hub.comments.append(copy)
    up = {"content": "+1", "user": {"id": AUTHOR, "type": "User"}}
    ids = [first["id"], copy["id"]]
    hub.reactions = {i: [up] for i in ids}
    assert given(hub) == ["Round invoice totals half up"]
    hub.reactions[ids[vetoed]] = [{**up, "content": "-1"}]
    assert given(hub) == []


def test_only_the_apps_own_comment_for_this_repository_can_be_confirmed(hub):
    """The trusted thumbs-up is on the copy alone, so nothing genuine can hide a mistake."""
    genuine = hub.comments[0]
    up = [{"content": "+1", "user": {"id": AUTHOR, "type": "User"}}]
    hub.comments, hub.reactions = [{**genuine, "id": 901, "user": {"login": "someone-else"}}], {901: up}
    assert given(hub) == []
    other = Hub("someone/else")
    memory(other).record(lesson())
    hub.comments = [{**other.comments[0], "id": 902}]
    hub.reactions = {902: up}
    assert given(hub) == []
    hub.comments, hub.reactions = [genuine], {genuine["id"]: up}
    assert given(hub) == ["Round invoice totals half up"]


def test_too_many_reactions_to_check_for_a_veto_means_not_given(hub):
    crowd = [{"content": "heart", "user": {"id": 5000 + n, "type": "User"}} for n in range(100)]
    hub.reactions[hub.comments[0]["id"]] += crowd              # every page comes back full
    assert given(hub) == []


def unparsable(text: str) -> list[int]:
    """The lines of a workflow whose value GitHub can't read: unquoted with ": " in it, or
    with more text after its closing quote. Not a whole YAML parser, which isn't installed."""
    bad, block = [], None                              # the indent of a "|" or ">" block we are inside
    for n, line in enumerate(text.splitlines(), 1):
        indent = len(line) - len(line.lstrip())
        if block is not None and (not line.strip() or indent > block):
            continue
        block = None
        found = re.match(r"""\s*(?:- )?(?:[\w.-]+|"[^"]*"|'[^']*'):\s+(.*)$""", line)
        if not found:
            continue
        value = re.split(r"\s#", found[1])[0].strip()
        if re.fullmatch(r"[|>][+-]?", value):
            block = indent
        elif value[:1] in ("'", '"'):
            if not re.fullmatch(r"""(?:'(?:[^']|'')*'|"(?:[^"\\]|\\.)*")(?:\s+#.*)?""", found[1].strip()):
                bad.append(n)
        elif value[:1] not in ("{", "[", "&", "*", "#") and ": " in value:
            bad.append(n)
    return bad


def test_no_workflow_has_a_value_github_cannot_parse():
    """GitHub refuses the whole file for one such value (lessons.yml, #394)."""
    for line in ("run: pip --only-binary=:all: -r x", '- "run": pip --only-binary=:all: -r x', 'run: "echo hi" :all: x'):
        assert unparsable(line) == [1], line
    for line in ('run: "echo: hi"', "if: 'a: b'", "run: |\n  a: b: c", "run: echo hi", "- 'run': echo", 'x: "a # b"'):
        assert unparsable(line) == [], line
    assert {p.name: bad for p in sorted((ROOT / ".github/workflows").glob("*.yml"))
            if (bad := unparsable(p.read_text(encoding="utf-8")))} == {}
