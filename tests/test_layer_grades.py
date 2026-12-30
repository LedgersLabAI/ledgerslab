"""Quadrahelm tells the Layer which answers were right, only where there is evidence."""
import json

import pytest
from runtime.jarvis_brain import Brain
from runtime.jarvis_commands import Assistant, respond

from tests.test_ajllm_provider import KEY, URL, budget, layer
from tests.test_jarvis import Writer, make_jarvis

CALL = "call_" + "a" * 23


class LayerWithGrades:
    """Answers with the scripted replies, one call id each, and records grades."""

    def __init__(self, *replies, status=200, error=None):
        self.replies, self.status, self.error = list(replies), status, error
        self.asked, self.grades, self.auth = 0, [], []

    def __call__(self, method, url, headers, body, timeout):
        self.auth.append(headers["Authorization"])
        if url == URL + "/v1/feedback":
            self.grades.append(json.loads(body))
            if self.error:
                raise self.error
            return self.status, b"{}"
        self.asked += 1
        return 200, json.dumps({"text": json.dumps(self.replies.pop(0)), "provider": "openai", "model": "m",
                                "call_id": f"{CALL}{self.asked}", "cost_usd": 0.001,
                                "usage": {"input_tokens": 10, "output_tokens": 5}}).encode()


@pytest.fixture(autouse=True)
def grades_arrive_at_once(monkeypatch):
    """Run the background send in line, so a test sees every grade that was sent."""
    class Now:
        def __init__(self, target, daemon):
            assert daemon
            self.start = target
    monkeypatch.setattr("runtime.providers.threading.Thread", Now)


def chat(tmp_path, transport):
    j, _ = make_jarvis(tmp_path, writer=Writer())
    j.poll()
    j.assistant, j.brain = Assistant(layer(transport)), Brain(None)
    return j


def test_a_proposal_is_right_only_once_the_administrator_confirms_it(tmp_path):
    t = LayerWithGrades({"command": "pause #34"})
    j = chat(tmp_path, t)
    r = respond(j, "stop work on the explain task", can_write=True)
    assert r["proposal"] and t.grades == []                 # proposed is not yet right
    j.execute(r["proposal"]["token"])
    assert t.grades == [{"call_id": CALL + "1", "correct": True}]
    assert set(t.auth) == {f"Bearer {KEY}"}


def test_someone_elses_confirmation_grades_nothing(tmp_path):
    t = LayerWithGrades({"command": "pause #34"})
    j = chat(tmp_path, t)
    r = respond(j, "stop work on the explain task", can_write=True, owner="one")
    with pytest.raises(PermissionError):
        j.execute(r["proposal"]["token"], owner="two")
    assert t.grades == []


def test_a_command_that_does_not_exist_is_wrong_and_an_answer_is_not_graded(tmp_path):
    t = LayerWithGrades({"command": "merge #36 now"}, {"answer": "Only you can merge."})
    respond(chat(tmp_path, t), "merge the PR", can_write=True)
    assert t.asked == 2 and t.grades == [{"call_id": CALL + "1", "correct": False}]


@pytest.mark.parametrize("fault", [{"status": 409}, {"error": OSError("down")}])
def test_a_grade_that_fails_never_stops_the_action(tmp_path, fault):
    t = LayerWithGrades({"command": "pause #34"}, **fault)
    j = chat(tmp_path, t)
    r = respond(j, "stop work on the explain task", can_write=True)
    assert j.execute(r["proposal"]["token"])["ok"] and len(t.grades) == 1


def test_no_call_id_means_no_grade():
    t = LayerWithGrades()
    assert layer(t, budget=budget()).grade(None, True) is None and t.grades == []


def test_a_confirmed_action_that_fails_is_not_graded(tmp_path, monkeypatch):
    t = LayerWithGrades({"command": "pause #34"})
    j = chat(tmp_path, t)
    r = respond(j, "stop work on the explain task", can_write=True)

    def down(*a, **kw):
        raise RuntimeError("GitHub is down")
    monkeypatch.setattr(j.writer, "add_label", down)
    with pytest.raises(RuntimeError):
        j.execute(r["proposal"]["token"])
    assert t.grades == []
