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
                                        (None, "private"),                  # the buttons weren't shown yet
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


def companies(monkeypatch, tmp_path, status=200, error=None, reply=None):
    monkeypatch.setattr("runtime.providers.RETRY_DELAYS", ())
    sent = []

    def transport(method, url, headers, body, timeout):
        sent.append(json.loads(body))
        if error:
            return status, json.dumps({"error": error}).encode()
        return status, json.dumps({"text": '{"answer": "Hello."}', "provider": "anthropic", "model": "claude-x",
                                   "selection": "proven", "cost_usd": 0.001, "usage": {}, **(reply or {})}).encode()
    return chat(tmp_path, transport), sent


def test_a_company_asked_for_by_name_is_the_only_one_asked(tmp_path, monkeypatch):
    j, sent = companies(monkeypatch, tmp_path)
    with choosing_models("all", "anthropic"):
        out = respond(j, "how are things going, in a word")
    assert sent[0]["providers"] == ["anthropic"] and sent[0]["model_pool"] == "all" and "model" not in sent[0]
    assert out["answered_by"] == {"company": "anthropic", "model": "claude-x", "how": "proven"}


@pytest.mark.parametrize("company", [None, "", "nobody", "Anthropic", ["anthropic"], 3])
def test_with_no_known_company_the_request_is_unchanged(tmp_path, monkeypatch, company):
    j, sent = companies(monkeypatch, tmp_path)
    with choosing_models("private", company):
        respond(j, "how are things going, in a word")
    respond(j, "how are things going, in a word")
    assert all("providers" not in s for s in sent)


def test_a_company_that_cannot_answer_is_named_with_the_way_back(tmp_path, monkeypatch):
    j, sent = companies(monkeypatch, tmp_path, 503, {"type": "not_configured"})
    with choosing_models("all", "xai"):
        said = respond(j, "how are things going, in a word")["reply"]
    assert "Grok couldn't answer" in said and "go back to automatic" in said and len(sent) == 1


def test_an_answer_from_another_company_than_the_one_asked_for_is_not_used(tmp_path, monkeypatch):
    j, sent = companies(monkeypatch, tmp_path)          # it says Claude answered
    with choosing_models("all", "xai"):
        out = respond(j, "how are things going, in a word")
    assert "Hello." not in out["reply"] and "another company answered instead of Grok" in out["reply"]
    assert "go back to automatic" in out["reply"] and not out.get("answered_by") and len(sent) == 1


def test_only_plain_values_about_who_answered_reach_the_page(tmp_path, monkeypatch):
    j, _ = companies(monkeypatch, tmp_path, reply={"model": "<img src=x>", "selection": "Bad Value"})
    with choosing_models("all"):
        assert respond(j, "in a word?")["answered_by"] == {"company": "anthropic", "model": None, "how": None}
