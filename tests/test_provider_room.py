"""OpenRouter's "no room beside the running requests" (HTTP 402) is waited out; any other 402 is not."""
import json
import logging

import pytest

from runtime import providers
from runtime.providers import OpenRouterProvider, ProviderError
from tests.test_providers import KEY, OPENAI_OK, budget


def refusal(source, reason="in_flight_budget_exhausted"):
    return 402, json.dumps({"error": {"code": 402, "message": "secret words", "metadata": {
        "limit_source": source, "reason": reason, "remedy_hint": "more secret words"}}}).encode()


OK = 200, json.dumps(OPENAI_OK).encode()


def ask(*answers, after=None):
    calls, slept, b = [], [], budget()

    def transport(*request):
        calls.append(request)
        providers._RETRY_AFTER.set(after)
        return answers[min(len(calls), len(answers)) - 1]
    p = OpenRouterProvider("google/gemini-3.6-flash", b, api_key=KEY, transport=transport, sleep=slept.append)
    try:
        return p.complete("s", "hi", 64), calls, slept, b
    except ProviderError as exc:
        return exc, calls, slept, b


@pytest.mark.parametrize("after,least,most", [("12", 12, 15), ("0", 5, 6.25), ("9999", 60, 75), (None, 20, 25),
                                              ("Wed, 21 Oct 2026 07:28:00 GMT", 20, 25)])
def test_no_room_waits_as_asked_and_sends_again_under_one_charge(after, least, most):
    done, calls, slept, b = ask(refusal(providers.IN_FLIGHT), OK, after=after)
    assert done.text == "OK" and len(calls) == 2 and least <= slept[0] <= most
    assert b.spent() == pytest.approx(done.cost_usd)


def test_the_wait_for_room_has_an_end():
    error, calls, slept, _ = ask(refusal(providers.IN_FLIGHT), after="30")
    assert error.status == 402 and error.limit == providers.IN_FLIGHT
    assert 3 <= len(slept) == len(calls) - 1 and sum(slept) <= providers.ROOM_WAIT_S


def test_no_wait_past_the_time_limit_of_the_call(monkeypatch):
    monkeypatch.setattr(providers, "MAX_REPLY_S", 10.0)
    error, calls, slept, _ = ask(refusal(providers.IN_FLIGHT), OK, after="30")
    assert error.status == 402 and len(calls) == 1 and slept == []


@pytest.mark.parametrize("answer", [refusal("openrouter_credits", "weight_exceeds_budget"),
                                    refusal("openrouter_key_limit"), (402, b"{}"), (402, b"not json"),
                                    (402, b'{"error": "text"}'), (402, b'{"error": {"metadata": {"limit_source": 5}}}')])
def test_any_other_refusal_of_payment_is_final(answer):
    error, calls, slept, _ = ask(answer, OK)
    assert error.status == 402 and len(calls) == 1 and slept == []


def test_the_log_names_the_limit_and_never_the_text(caplog):
    with caplog.at_level(logging.WARNING, "ledgerslab.providers"):
        ask(refusal("openrouter_credits", "weight_exceeds_budget"))
        ask(refusal("Your key is sk-1", "Free text"))
    assert "openrouter_credits, weight_exceeds_budget" in caplog.text
    assert "secret" not in caplog.text and "sk-1" not in caplog.text and "Free" not in caplog.text


@pytest.mark.parametrize("metadata,said", [
    ({"error_type": "permission_denied"}, "(403), permission_denied"),
    ({"reasons": ["secret words"], "flagged_input": "secret words"}, "(403), moderation"),
    ({"patterns": ["secret words"]}, "(403), guardrail"),
    ({"error_type": "secret words"}, "(403)"), ({"error_type": 5}, "(403)"), ("secret words", "(403)"), (None, "(403)")])
def test_the_log_says_what_kind_of_block_a_403_is(caplog, metadata, said):
    with caplog.at_level(logging.WARNING, "ledgerslab.providers"):
        error, *_ = ask((403, json.dumps({"error": {"code": 403, "message": "secret words",
                                                    "metadata": metadata}}).encode()))
    assert error.status == 403 and caplog.messages[-1].endswith(said) and "secret" not in caplog.text


def test_the_real_exchange_keeps_the_services_wait():
    import http.server
    import threading

    class Full(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(402)
            self.send_header("Retry-After", "7")
            self.end_headers()

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Full)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        assert providers.urllib_transport("GET", f"http://127.0.0.1:{server.server_port}/", {}, None, 5)[0] == 402
        assert providers.room_pause() == 7
    finally:
        server.server_close()
