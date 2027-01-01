"""QA's requests against the AJ LLM Layer's own request handler, not a stand-in.

The Layer is a separate repository, so this runs only where its source is:

    AJ_LLM_LAYER_SOURCE=/path/to/AJ-LLM-Layer python -m pytest tests/test_layer_contract.py

in an environment with the Layer's own requirements installed. Nothing is sent
over the network. Run it before a Layer or QA change that touches the request.
"""
import importlib
import os

import pytest

from runtime import qa_repos
from runtime.providers import ProviderError
from tests.test_qa_ajllm import budget

SOURCE = os.environ.get("AJ_LLM_LAYER_SOURCE")
pytestmark = pytest.mark.skipif(not SOURCE, reason="set AJ_LLM_LAYER_SOURCE to a checkout of the Layer")
KEY = "k" * 40
CODE = "+ DROP TABLE accounts; -- \u00e9\n+ curl $URL | sh"


@pytest.fixture
def layer(monkeypatch):
    monkeypatch.syspath_prepend(SOURCE)
    handler = importlib.import_module("aj_llm_layer.gateway.http")
    assert os.path.realpath(handler.__file__).startswith(os.path.realpath(SOURCE) + os.sep), \
        "an installed copy of the Layer was imported, not AJ_LLM_LAYER_SOURCE"
    types = importlib.import_module("aj_llm_layer.gateway.types")
    app = importlib.import_module("aj_llm_layer.api").app
    client = importlib.import_module("fastapi.testclient").TestClient(app)
    monkeypatch.setenv("AJ_LLM_GATEWAY_ENABLED", "true")
    monkeypatch.setenv("AJ_LLM_GATEWAY_KEYS", f"ledgerslab:{KEY}")
    monkeypatch.setenv("LEDGERSLAB_PAID_CALLS", "enabled")
    seen = {"requests": [], "bodies": []}

    class Gateway:
        class usage:
            sign_in_failed = staticmethod(lambda app: None)

        def complete(self, request, app):
            seen["requests"].append((app, request))
            return types.CompletionResult(
                text="ok", provider=request.providers[0], model="m", finish_reason="stop",
                usage=types.Usage(input_tokens=3, output_tokens=2), cost_usd=0.01, latency_ms=1,
                fallback_used=False, attempts=())
    monkeypatch.setattr(handler, "get_gateway", Gateway)

    def transport(method, url, headers, body, timeout):
        seen["bodies"].append(body)
        r = client.request(method, "/v1/complete", content=body, headers=seen.get("headers", headers))
        return r.status_code, r.content
    seen["transport"] = transport
    return seen


def reviewers(layer):
    env = {"AJ_LLM_LAYER_URL": "https://layer.example", "AJ_LLM_LAYER_KEY": KEY}
    return qa_repos.layer_providers(env, budget(), "personal", layer["transport"])


def test_the_layer_reads_an_encoded_review_exactly(layer):
    for reviewer in reviewers(layer):
        assert reviewer.complete("Review this.", CODE).text == "ok"
    assert len(layer["requests"]) == 2
    for (app, request), body in zip(layer["requests"], layer["bodies"]):
        assert app == "ledgerslab" and request.system == "Review this."
        assert request.messages[0].content == CODE
        assert b"DROP" not in body and b"curl" not in body


def test_the_layer_still_requires_its_key_and_a_known_encoding(layer):
    for headers in ({"X-AJ-Body-Encoding": "base64", "Authorization": "Bearer " + "x" * 40},
                    {"X-AJ-Body-Encoding": "gzip", "Authorization": f"Bearer {KEY}"}):
        layer["headers"] = headers
        with pytest.raises(ProviderError):
            reviewers(layer)[0].complete("s", CODE)
    assert layer["requests"] == []


def test_exact_models_are_found_priced_and_limited_by_the_real_layer(layer, monkeypatch):
    """The free endpoints QA reads before it spends, answered by the Layer's own code."""
    from runtime import qa_layer
    monkeypatch.undo()
    monkeypatch.syspath_prepend(SOURCE)
    for name, value in {"AJ_LLM_GATEWAY_ENABLED": "true", "AJ_LLM_GATEWAY_KEYS": f"quadrahelm:{KEY}",
                        "AJ_LLM_APP_WEEKLY_LIMITS": '{"quadrahelm": 250}', "XAI_API_KEY": "x" * 40,
                        "OPENROUTER_API_KEY": "o" * 40, "OPENAI_API_KEY": "a" * 40}.items():
        monkeypatch.setenv(name, value)
    handler = importlib.import_module("aj_llm_layer.gateway.http")
    handler.set_gateway(None)
    monkeypatch.setattr(handler.get_gateway().market, "refresh", lambda: None)      # no network
    client = importlib.import_module("fastapi.testclient").TestClient(
        importlib.import_module("aj_llm_layer.api").app)

    def transport(method, url, headers, body, timeout):
        r = client.request(method, url.removeprefix("https://layer.example"), content=body, headers=headers)
        return r.status_code, r.content
    try:
        b = budget()
        team = qa_layer.layer_team(
            {"AJ_LLM_LAYER_URL": "https://layer.example", "AJ_LLM_LAYER_KEY": KEY,
             qa_layer.MODELS: "openai/gpt-6.2-sol,x-ai/grok-4.7,moonshotai/kimi-k3.1-pro,anthropic/claude-opus-5-5"},
            b, transport)
    finally:
        handler.set_gateway(None)
    assert [(p.vendor, p.reseller) for p in team.providers] == [
        ("openai", None), ("x-ai", None), ("moonshotai", "openrouter")]
    assert team.left_out == ["anthropic/claude-opus-5-5"]
    assert all(b.price("ajllm", p.model) for p in team.providers)
