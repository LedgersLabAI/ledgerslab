"""Quadrahelm's own browser for real, on practice sites on this machine (docs/long-jobs.md).

Needs Playwright and Chromium, so it is skipped where either is absent (CI installs neither).
Nothing leaves this machine: the browser's gate sends every name to the practice site.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from runtime.browser import Browser, Gate, Halt
from runtime.job_worker import Link, Worker
from runtime.jobs import Jobs

pytest.importorskip("playwright.sync_api")
CHROME = next((c for c in (os.environ.get("LEDGERSLAB_CHROMIUM"), shutil.which("google-chrome"), shutil.which("chromium"),
                           shutil.which("chromium-browser"), "/opt/pw-browsers/chromium") if c and os.path.exists(c)), None)
pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chromium here")
SECRET = b"s" * 32
ROOT = Path(__file__).resolve().parents[1]
HOME = """<h1>Practice site</h1><button onclick="document.getElementById('f').hidden=false">New invoice</button>
<form id=f hidden method=post action=/save><label>Customer <select name=c><option>-<option>Oak Ltd</select></label>
<label for=a>Amount</label><input id=a name=a><label><input type=checkbox name=vat> Add VAT</label><button>Save draft</button></form>
<button onclick="fetch('/paid')">Pay now</button><button>Twin</button><button>Twin</button>
<form method=post action=/in><label>User <input name=u></label><input type=password><button>Next</button></form>"""


@pytest.fixture
def site():
    saved, state = [], {"stock": "in stock", "hits": 0}

    class Handler(BaseHTTPRequestHandler):
        def _page(self, body):
            data = ("<!doctype html><meta charset=utf-8>" + body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            state["hits"] += self.path == "/stock"
            if self.path == "/paid":
                saved.append("PAID")
            if self.path == "/inside":
                return self._page("<img src='http://inside.example:81/x'><iframe src='http://127.0.0.1:%d/'></iframe>outside" % self.server.server_port)
            self._page(state["stock"] if self.path == "/stock" else HOME)

        def do_POST(self):
            saved.append(parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self._page("Saved as a draft")

        def log_message(self, *_):
            return
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.saved, server.state = saved, state
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def gate(site, limit=10**8):
    """A gate that takes every public-looking name to the practice site, and counts nothing else as public."""
    made = Gate(limit)
    dial = socket.create_connection

    def address(host, port):
        if not host.endswith(".example"):
            raise PermissionError("not public")
        return "127.0.0.1"
    made.address = address
    made.dial = lambda where, timeout: dial((where[0], site.server_port), timeout)
    return made


def browser(site, **kw):
    made = Browser(0, gate(site, **kw), CHROME)
    made.patience = 1.0
    return made


def test_it_fills_saves_and_stops_at_a_no(site):
    with browser(site) as b:
        b.open("http://shop.example/")
        b.press("New invoice", None)                                 # an ordinary button: nothing to ask
        b.fill("Customer", "Oak Ltd")
        b.fill("Amount", "4500")
        b.fill("Add VAT", "Yes")
        asked = []
        with pytest.raises(Halt, match="You said no"):
            b.press("Save draft", lambda q: asked.append(q) and False)
        assert asked == ["Shall I press “Save draft” on shop.example?"] and site.saved == []   # it sends a form, so it asks
        b.press("Save draft", lambda q: True)
        assert site.saved == [{"c": ["Oak Ltd"], "a": ["4500"], "vat": ["on"]}] and "Saved as a draft" in b.text()
        assert b.picture().startswith(b"\xff\xd8\xff")


def test_it_never_pays_signs_in_or_guesses(site):
    yes = lambda q: True
    with browser(site) as b:
        b.open("http://shop.example/")
        for act, why in ((lambda: b.press("Pay now", yes), "payment"), (lambda: b.press("Next", yes), "sign-in"),
                         (lambda: b.fill("User", "aj"), "sign-in"), (lambda: b.press("Twin", yes), "2 things"),
                         (lambda: b.press("Gone", yes), "couldn't find"), (lambda: b.press("New invoice", yes) or b.fill("Customer", "Elm"), "wouldn't take")):
            with pytest.raises(Halt, match=why):
                act()
        assert site.saved == []


def test_it_reaches_public_places_only(site):
    for url in ("http://127.0.0.1:%d/" % site.server_port, "http://localhost/", "http://10.0.0.1/", "http://inside.example:81/"):
        with browser(site) as b, pytest.raises(Halt):
            b.open(url)
    with browser(site) as b:
        b.open("http://shop.example/inside")                         # a page that looks inside gets nothing either
        assert b.text() == "outside" and "Practice" not in b.page.frames[-1].content() and b.gate.refused >= 2
    made = Gate(10**6)                                               # and with the real check, this machine is refused
    with Browser(0, made, CHROME) as b, pytest.raises(Halt):
        b.open("http://localhost/")


def test_it_keeps_nothing_and_stops_at_its_allowance(site):
    with browser(site) as b:
        b.open("http://shop.example/")
        b.page.evaluate("document.cookie = 'a=1'; localStorage.x = '1'")
    with browser(site) as b:
        b.open("http://shop.example/")
        assert b.page.evaluate("document.cookie + (localStorage.x || '')") == ""
        assert b.gate.used > 500
    with browser(site, limit=100) as b, pytest.raises(Halt):
        b.open("http://shop.example/")


def test_a_job_carries_on_after_its_server_is_killed(site, tmp_path):
    """The whole path: the Tower's list over HTTP, a worker in its own process, killed partway."""
    jobs = Jobs(str(tmp_path / "jobs.db"), SECRET)

    class Door(BaseHTTPRequestHandler):
        def do_POST(self):
            status, said = jobs.hear(self.rfile.read(int(self.headers["Content-Length"])), self.headers["X-Ledgerslab-Signature"])
            body = json.dumps(said).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            return
    door = ThreadingHTTPServer(("127.0.0.1", 0), Door)
    threading.Thread(target=door.serve_forever, daemon=True).start()
    run = f"""
import sys, logging
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from types import SimpleNamespace
from tests.test_jobs_browser import gate, CHROME, SECRET
from runtime.job_worker import Link, Worker
from runtime.providers import no_redirect_transport
site = SimpleNamespace(server_port={site.server_port})
Worker(Link("http://127.0.0.1:{door.server_port}", SECRET, no_redirect_transport), executable=CHROME, gate=lambda left: gate(site)).run()
"""
    start = lambda: subprocess.Popen([sys.executable, "-c", run], cwd=ROOT, start_new_session=True)

    def until(what, seconds=40):
        end = time.time() + seconds
        while not what():
            assert time.time() < end, jobs.job(1)
            time.sleep(0.2)
    jobs.start("watch", {"url": "http://shop.example/stock", "until": "sold out", "every": 5})
    jobs.db.execute("UPDATE jobs SET spec=?", (json.dumps({"url": "http://shop.example/stock", "until": "sold out", "every": 0.02}),))   # every second or so
    first = start()
    try:
        until(lambda: "Looked 2" in jobs.job(1)["note"])
        os.killpg(first.pid, signal.SIGKILL)
        first.wait()
        looked = site.state["hits"]
        jobs.db.execute("UPDATE jobs SET lease_until=0")              # as after two quiet minutes
        site.state["stock"] = "Sorry, sold out"
        second = start()
        try:
            until(lambda: jobs.job(1)["ended"])
            job = jobs.job(1)
            assert job["state"] == "done" and "sold out" in job["result"] and job["attempts"] == 2
            assert site.state["hits"] == looked + 1 and job["bytes"] > 0 and jobs.picture(1)
        finally:
            os.killpg(second.pid, signal.SIGKILL)
            second.wait()
    finally:
        if first.poll() is None:
            os.killpg(first.pid, signal.SIGKILL)
        door.shutdown()
