"""A link to Quadrahelm on another site, followed in a real browser."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

playwright = pytest.importorskip("playwright.sync_api")
from tests.test_jarvis_rendered import CHROME, dashboard  # noqa: E402,F401  (fixture)


@pytest.mark.skipif(not CHROME, reason="Chrome is not installed")
@pytest.mark.parametrize("signed_in", [True, False])
def test_a_link_elsewhere_opens_the_screen_it_names(dashboard, signed_in):  # noqa: F811
    base, cookie = dashboard

    class Elsewhere(BaseHTTPRequestHandler):
        def do_GET(self):
            body = f'<a href="{base}/#/qa">Open</a>'.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    other = ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
            context = browser.new_context()
            if signed_in:
                context.add_cookies([{"name": "ll_session", "value": cookie, "domain": "127.0.0.1", "path": "/",
                                      "sameSite": "Strict", "httpOnly": True}])
            page = context.new_page()
            page.goto(f"http://localhost:{other.server_address[1]}/")
            page.click("a")
            if signed_in:
                page.wait_for_selector("#ask-text", state="attached", timeout=10000)
                assert page.url == base + "/#/qa"
            else:
                page.wait_for_selector("#login-form", timeout=10000)
                page.wait_for_timeout(500)
                assert page.url == base + "/login#/qa"
            browser.close()
    finally:
        other.shutdown()
        other.server_close()
