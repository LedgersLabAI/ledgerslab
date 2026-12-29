"""A reply that trickles in must end: one slow model may not hold a whole QA pass."""
import http.client
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from runtime import providers


class Slow(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/late-headers":             # the status line itself trickles in
            try:
                for letter in b"HTTP/1.1 200 OK" + b" " * 100:
                    self.wfile.write(bytes([letter]))
                    self.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass
            return
        if self.path == "/late-end":                 # all the data, then the end only after the limit
            self.send_response(200)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"{}")
            self.wfile.flush()
            time.sleep(0.8)
            self.close_connection = True
            return
        self.send_response(500 if self.path == "/slow-error" else 200)
        if self.path == "/short":                    # announces more than it sends
            self.send_header("Content-Length", "50")
            self.end_headers()
            self.wfile.write(b"{}")
            self.close_connection = True
            return
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for _ in range(100 if self.path in ("/trickle", "/slow-error") else 3):
                self.wfile.write(b"1\r\n \r\n")       # a keep-alive blank
                self.wfile.flush()
                time.sleep(0.05)
            self.wfile.write(b"2\r\n{}\r\n0\r\n\r\n")
        except OSError:
            pass


@pytest.fixture
def url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("path", ["/trickle", "/slow-error", "/late-headers", "/late-end"])
@pytest.mark.parametrize("transport", [providers.urllib_transport, providers.no_redirect_transport])
def test_a_slow_exchange_ends_at_the_limit(url, transport, path, monkeypatch):
    monkeypatch.setattr(providers, "MAX_REPLY_S", 0.4)
    started = time.monotonic()
    with pytest.raises(TimeoutError):               # each wait is far below the 2 second timeout
        transport("POST", url + path, {}, b"{}", 2.0)
    assert time.monotonic() - started < 0.7


@pytest.mark.parametrize("transport", [providers.urllib_transport, providers.no_redirect_transport])
def test_a_slow_reply_inside_the_limit_is_read_whole(url, transport):
    assert transport("POST", url + "/fine", {}, b"{}", 2.0) == (200, b"   {}")


def test_a_reply_cut_short_is_still_an_error(url):
    with pytest.raises(http.client.IncompleteRead):
        providers.urllib_transport("POST", url + "/short", {}, b"{}", 2.0)


def test_a_reply_past_the_limit_counts_as_possibly_billed():
    from runtime.budget import Budget, BudgetPolicy
    from runtime.store import Store

    def late(*a):
        raise TimeoutError("the reply took too long")
    budget = Budget(Store(), BudgetPolicy(total_usd=1.0), enabled=True, env={})
    provider = providers.OpenAIProvider("gpt-6.2-sol", budget, api_key="k" * 20, transport=late)
    with pytest.raises(providers.ProviderError) as err:     # one failed call, to every caller
        provider.chat("s", [{"role": "user", "content": "x"}], 10)
    assert err.value.possibly_billed is True and isinstance(err.value, TimeoutError)


def test_a_late_reply_counts_its_worst_case_through_the_real_transport(url, monkeypatch):
    from runtime import qa
    from runtime.budget import Budget, BudgetPolicy
    from runtime.store import Store
    from tests.test_qa import GH, LOGIN, PASS, SECRET, Model, ctx, pr
    monkeypatch.setattr(providers, "MAX_REPLY_S", 0.3)
    budget = Budget(Store(), BudgetPolicy(total_usd=50.0), enabled=True, env={})
    slow = providers.OpenAIProvider("gpt-6.2-sol", budget, api_key="k" * 20, transport=lambda m, u, h, b, t:
                                    providers.urllib_transport(m, url + "/trickle", h, b, 2.0))
    gh = GH([pr()])
    c = ctx(gh, [Model("anthropic"), slow, Model("x-ai", [PASS])])
    assert qa.run(c)[0]["status"].startswith("reviewed")
    late = next(r for r in qa.records(gh, 7, LOGIN, SECRET) if r["kind"] == "attempt")
    assert late["vendor"] == "openai" and late["cost_usd"] is None and late["counted_usd"] > 0
    assert budget.spent() > 0
