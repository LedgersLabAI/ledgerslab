"""The three buttons in Quadrahelm's chat: which models may answer."""
import json

import pytest
from runtime.jarvis_brain import Brain
from runtime.jarvis_commands import Assistant, respond
from runtime.providers import MODEL_CHOICES, choosing_models

from tests.test_ajllm_provider import layer
from tests.test_jarvis import Writer, make_jarvis

SENT = {"all": ("non_personal", "all"), "open": ("non_personal", "open"), "private": ("personal", "private")}


class Layer:
    def __init__(self, status=200, error=None):
        self.status, self.error, self.sent = status, error, []

    def __call__(self, method, url, headers, body, timeout):
        sent = json.loads(body)
        self.sent.append((sent["data_class"], sent.get("model_pool")))
        if self.error:
            return self.status, json.dumps({"error": self.error}).encode()
        return self.status, json.dumps({"text": '{"answer": "Hello."}', "provider": "openai", "model": "m",
                                        "cost_usd": 0.001, "usage": {"input_tokens": 9, "output_tokens": 5}}).encode()


def chat(tmp_path, transport):
    j, _ = make_jarvis(tmp_path, writer=Writer())
    j.poll()
    j.assistant, j.brain = Assistant(layer(transport, person_chooses=True)), Brain(None)
    return j


@pytest.mark.parametrize("asked,used", [("all", "all"), ("open", "open"), ("private", "private"),
                                        (None, "all"),                      # everyone starts on every model
                                        ("", "private"), ("ALL", "private"), (["all"], "private"), (1, "private")])
def test_the_choice_decides_what_the_layer_is_told(tmp_path, asked, used):
    t = Layer()
    j = chat(tmp_path, t)
    with choosing_models(asked):
        respond(j, "how are things going, in a word")
        respond(j, "", attachment={"name": "a.txt", "text": "some text"})
    assert t.sent == [SENT[used]] * 2


def test_the_choice_ends_with_the_request_and_nothing_else_is_opened_up():
    t = Layer()
    with choosing_models("all"):
        layer(t).complete("s", "hi")                                        # a call that isn't the chat's
        layer(t, data_class="code").complete("s", "hi")
    layer(t, person_chooses=True).complete("s", "hi")                       # outside a chat request
    assert t.sent == [("personal", None), ("code", None), SENT["private"]]


@pytest.mark.parametrize("status,error,why", [(422, "invalid_request", "open source models aren't available yet"),
                                              (503, {"type": "not_configured"}, "no open source model could answer")])
def test_when_open_source_cannot_answer_it_is_said_and_nothing_else_does(tmp_path, monkeypatch, status, error, why):
    monkeypatch.setattr("runtime.providers.RETRY_DELAYS", ())
    t = Layer(status, error)
    j = chat(tmp_path, t)
    with choosing_models("open"):
        assert why in respond(j, "how are things going, in a word")["reply"]
    assert t.sent == [SENT["open"]]
    with choosing_models("all"):
        assert "open source" not in respond(j, "how are things going, in a word")["reply"]


def test_a_refused_answer_is_not_called_unavailable(tmp_path):
    j = chat(tmp_path, Layer(422, {"type": "refused"}))
    with choosing_models("open"):
        assert "available yet" not in respond(j, "how are things going, in a word")["reply"]


def test_the_page_gets_the_labels_and_only_where_there_is_a_choice():
    shown = Assistant(layer(Layer(), person_chooses=True)).model_choices()
    assert [c["id"] for c in shown] == ["all", "open", "private"] == [c["id"] for c in MODEL_CHOICES]
    assert all(set(c) == {"id", "label", "note"} and c["label"] and c["note"] for c in shown)
    assert "keep or train" in shown[0]["note"] and "keep or train" in shown[1]["note"]
    assert Assistant(layer(Layer())).model_choices() is None
