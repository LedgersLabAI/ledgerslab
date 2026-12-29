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
        self.send_response(200)
        if self.path == "/short":                    # announces more than it sends
            self.send_header("Content-Length", "50")
            self.end_headers()
            self.wfile.write(b"{}")
            self.close_connection = True
            return
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for _ in range(100 if self.path == "/trickle" else 3):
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


@pytest.mark.parametrize("transport", [providers.urllib_transport, providers.no_redirect_transport])
def test_a_trickling_reply_ends_at_the_limit(url, transport, monkeypatch):
    monkeypatch.setattr(providers, "MAX_REPLY_S", 0.4)
    started = time.monotonic()
    with pytest.raises(TimeoutError):               # each wait is far below the 2 second timeout
        transport("POST", url + "/trickle", {}, b"{}", 2.0)
    assert time.monotonic() - started < 2.0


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
    with pytest.raises(Exception) as err:
        provider.chat("s", [{"role": "user", "content": "x"}], 10)
    assert getattr(err.value, "possibly_billed", False) is True
