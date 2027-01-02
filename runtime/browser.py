"""Quadrahelm's own browser: what it may reach, and what it may press (docs/long-jobs.md).

The browser starts empty for every job and keeps nothing: no sign-ins, cookies or downloads.
It is not AJ's browser and it signs in nowhere. Until agents have their own identity and
permissions (#297 to #303) it refuses passwords and sign-in buttons. It never pays.

No model chooses what to do here. A job's steps were shown to a person, who said yes, and
things on the page are found by the words on them, as in the "show it once" test.

Everything the browser loads goes through ``Gate``, a small proxy in this process that
connects only to public addresses. The check is made on the number actually dialled, so a
name that points inside Render's network, or changes between two lookups, is refused too.
"""
from __future__ import annotations

import ipaddress
import re
import select
import socket
import threading
import time
from urllib.parse import urlsplit

_MONEY = re.compile(r"\b(pay|payment|payout|transfer|withdraw|withdrawal|deposit|buy|purchase|refund|checkout|check out|donate|tip|bet|stake"
                    r"|(?:place|complete|confirm|submit)(?: (?:my|your|the|this))? order|order now|subscribe now|start (?:free )?trial)\b", re.I)
_SIGN_IN = re.compile(r"\b(sign[\s-]?(?:in|up|on)|log[\s-]?(?:in|on)|register|create (?:an |your |my )?account"
                      r"|(?:continue|connect|sign) with|authori[sz]e|grant access|allow access)\b", re.I)
_ASK = re.compile(r"\b(send|submit|delete|remove|approve|confirm|publish|post|email|invite|accept|agree|book|apply|cancel|share|reply|subscribe)\b", re.I)
_SECRET = re.compile(r"password|passcode|passphrase|\bpin\b|card number|\bcvv\b|\bcvc\b|security code|secret|one[\s-]?time code|\bsort code\b"
                     r"|account number|\biban\b", re.I)
VIEW = {"width": 1280, "height": 800}
PAGE_TEXT = 200_000


def refused_press(label) -> str | None:
    """Why this is never pressed, whoever says yes. None when it may be."""
    if _MONEY.search(label):
        return f"“{label[:80]}” looks like a payment. I never press those"
    if _SIGN_IN.search(label):
        return f"“{label[:80]}” looks like signing in. I can't do that yet"
    return None


def asks_first(label) -> bool:
    return bool(_ASK.search(label))


def secret_box(label) -> bool:
    return bool(_SECRET.search(label))


class Halt(Exception):
    """The job can't or may not go on. The words are ours and safe to show."""


# ------------------------------------------------------------------- network ---

def public_address(host, port) -> str:
    """The number to dial for this name, only if every number it has is public."""
    found = {info[4][0] for info in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)}
    for number in found:
        ip = ipaddress.ip_address(number)
        if not ip.is_global or ip.is_multicast:
            raise PermissionError("not a public address")
    return sorted(found)[0]


class Gate:
    """A proxy on this machine for the browser alone: ports 80 and 443 on public addresses,
    at most ``limit`` bytes in all. ``address`` is replaced only in tests."""

    def __init__(self, limit, address=public_address, ports=(80, 443)):
        self.limit, self.address, self.ports, self.used, self.refused = limit, address, ports, 0, 0
        self.dial = socket.create_connection
        self._lock = threading.Lock()
        self._listener = socket.create_server(("127.0.0.1", 0), backlog=128)
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}"
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self.limit = -1                # ends every transfer still going
        self._listener.close()

    def _serve(self):
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(client,), daemon=True).start()

    def _count(self, n):
        with self._lock:
            self.used += n
            return self.used <= self.limit

    def _one(self, client):
        upstream = None
        try:
            client.settimeout(30)
            head = b""
            while b"\r\n\r\n" not in head:
                part = client.recv(65536)
                if not part or len(head) > 131072:
                    return
                head += part
            head, rest = head.split(b"\r\n\r\n", 1)
            first, *lines = head.split(b"\r\n")
            method, target, version = first.decode("latin-1").split(" ")
            if method == "CONNECT":
                parts, first_out = urlsplit("//" + target), rest
            else:                      # plain http: one request a connection, asked for as the site expects it
                parts = urlsplit(target)
                if parts.scheme != "http":
                    raise PermissionError("scheme")
                path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
                kept = [l for l in lines if l.split(b":")[0].strip().lower() not in (b"connection", b"proxy-connection", b"keep-alive")]
                first_out = b"\r\n".join([f"{method} {path} {version}".encode("latin-1"), *kept, b"Connection: close"]) + b"\r\n\r\n" + rest
            port = parts.port or (443 if method == "CONNECT" else 80)
            if port not in self.ports or not parts.hostname or not self._count(0):
                raise PermissionError("port or limit")
            upstream = self.dial((self.address(parts.hostname, port), port), timeout=20)
            if method == "CONNECT":
                client.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            if first_out:
                self._count(len(first_out))
                upstream.sendall(first_out)
            self._carry(client, upstream)
        except PermissionError:
            self.refused += 1
            self._say_no(client, b"403 Forbidden")
        except (OSError, ValueError):
            if upstream is None:
                self._say_no(client, b"502 Bad Gateway")
        finally:
            for s in (client, upstream):
                if s is not None:
                    s.close()

    @staticmethod
    def _say_no(client, status):
        try:
            client.sendall(b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        except OSError:
            pass

    def _carry(self, a, b):
        idle = time.monotonic() + 300
        while time.monotonic() < idle:
            ready, _, _ = select.select([a, b], [], [], 5)
            if not self._count(0):
                return
            for s in ready:
                data = s.recv(65536)
                if not data or not self._count(len(data)):
                    return
                (b if s is a else a).sendall(data)
                idle = time.monotonic() + 300


# ------------------------------------------------------------------- browser ---

class Browser:
    """One fresh Chromium behind a ``Gate``. Use it as a context manager."""
    patience = 8.0                 # seconds to wait for something to appear

    def __init__(self, limit, gate=None, executable=None):
        self.gate, self.executable, self.sandbox = gate or Gate(limit), executable, True

    def __enter__(self):
        from playwright.sync_api import Error, sync_playwright
        self._pw = sync_playwright().start()
        try:
            # Nothing of this server's own settings is passed on, so the browser never holds the jobs secret.
            options = {"env": {"HOME": "/tmp", "PATH": "/usr/bin:/bin", "LANG": "en_GB.UTF-8"}, "executable_path": self.executable,
                       # "<-loopback>" takes away Chromium's own exception, which would let this machine be reached round the gate.
                       "proxy": {"server": self.gate.url, "bypass": "<-loopback>"},
                       "args": ["--disable-dev-shm-usage", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]}
            try:
                self._chrome = self._pw.chromium.launch(chromium_sandbox=True, **options)
            except Error:              # some hosts don't allow Chromium's own sandbox; the worker reports which it is
                self.sandbox = False
                self._chrome = self._pw.chromium.launch(chromium_sandbox=False, **options)
            self.context = self._chrome.new_context(viewport=VIEW, accept_downloads=False, locale="en-GB", service_workers="block")
            self.context.set_default_timeout(15_000)
            self.context.set_default_navigation_timeout(45_000)
            self.context.new_page()
        except BaseException:
            self._pw.stop()
            self.gate.close()
            raise
        return self

    def __exit__(self, *_):
        try:
            self._chrome.close()
        finally:
            self._pw.stop()
            self.gate.close()

    @property
    def page(self):
        return self.context.pages[-1]          # a press can open a new window: that is the one to look at

    def open(self, url):
        from playwright.sync_api import Error
        before = self.gate.refused
        try:
            answer = self.page.goto(url, wait_until="domcontentloaded")
        except Error:
            raise Halt(f"{urlsplit(url).hostname} didn't open") from None
        if self.gate.refused > before and answer is not None and answer.status == 403:
            raise Halt(f"{urlsplit(url).hostname} isn't a public website, so I didn't open it")
        if answer is not None and answer.status >= 400:
            raise Halt(f"{urlsplit(url).hostname} answered with error {answer.status}")
        self.settle()

    def settle(self):
        from playwright.sync_api import Error
        try:
            self.page.wait_for_load_state("networkidle", timeout=5_000)
        except Error:
            pass                       # many pages never go quiet

    def text(self) -> str:
        from playwright.sync_api import Error
        try:
            said = self.page.evaluate("(n) => (document.body ? document.body.innerText : '').slice(0, n)", PAGE_TEXT)
        except Error:
            raise Halt("I couldn't read the page") from None
        return " ".join(str(said).split())

    def picture(self) -> bytes | None:
        from playwright.sync_api import Error
        try:
            return self.page.screenshot(type="jpeg", quality=55, timeout=10_000)
        except Error:
            return None

    # -- finding things by the words on them --------------------------------
    def _named(self, kind, label):
        page = self.page
        if kind == "press":
            places = [page.get_by_role(role, name=label, exact=True) for role in ("button", "link", "tab", "menuitem")]
        else:
            places = [page.get_by_role(role, name=label, exact=True) for role in ("textbox", "searchbox", "combobox", "listbox", "spinbutton", "checkbox", "radio")]
            places += [page.locator("input,select,textarea").and_(place(label, exact=True)) for place in (page.get_by_label, page.get_by_placeholder)]
        every = places[0]
        for place in places[1:]:
            every = every.or_(place)       # all of them together, each thing once: two of a name are never mistaken for one
        return [e for e in every.all()[:50] if e.is_visible() and e.is_enabled()]

    def find(self, kind, label):
        """The one thing with this name. None or several is a stop, never a guess."""
        end = time.monotonic() + self.patience
        while True:
            seen = self._named(kind, label)
            if len(seen) == 1:
                return seen[0]
            if time.monotonic() >= end:
                raise Halt(f"I found {len(seen)} things called “{label}” on the page, so I stopped" if seen
                           else f"I couldn't find “{label}” on the page, so I stopped")
            time.sleep(0.25)

    def press(self, label, ask):
        """Press it. ``ask(question)`` waits for a person and returns their yes or no."""
        from playwright.sync_api import Error
        thing = self.find("press", label)
        # The button's own form decides too: a form that holds a password is a sign-in, whatever its button says.
        about = thing.evaluate("""e => { const f = e.form || e.closest('form'); return {
            secret: !!(f && f.querySelector('input[type=password],input[autocomplete^=cc-]')),
            sends: !!(f && f.method !== 'get' && (e.type === 'submit' || e.type === 'image')),
            words: (e.innerText || e.value || '').slice(0, 200)}; }""")
        for words in (label, about["words"]):
            if why := refused_press(words):
                raise Halt(why)
        if about["secret"]:
            raise Halt(f"“{label}” belongs to a sign-in or card form. I can't use those yet")
        if (asks_first(label) or asks_first(about["words"]) or about["sends"]) and not ask(
                f"Shall I press “{label}” on {urlsplit(self.page.url).hostname}?"):
            raise Halt(f"You said no, so I didn't press “{label}”")
        try:
            thing.click()
        except Error:
            raise Halt(f"“{label}” couldn't be pressed") from None
        self.settle()

    def fill(self, label, value):
        from playwright.sync_api import Error
        box = self.find("fill", label)
        about = box.evaluate("""e => ({tag: e.tagName, type: e.type || '', auto: e.autocomplete || '',
            secret: !!(e.form && e.form.querySelector('input[type=password],input[autocomplete^=cc-]'))})""")
        if about["type"] == "password" or about["auto"].startswith("cc-") or about["secret"] or secret_box(label):
            raise Halt(f"“{label}” belongs to a sign-in or card form. I can't use those yet")
        try:
            if about["tag"] == "SELECT":
                box.select_option(label=value)
                now = box.evaluate("e => e.options[e.selectedIndex].text.trim()")
            elif about["type"] in ("checkbox", "radio"):
                if value not in ("Yes", "No"):
                    raise Halt(f"“{label}” is a tick box: it takes Yes or No")
                box.set_checked(value == "Yes")
                now = "Yes" if box.is_checked() else "No"
            else:
                box.fill(value)
                now = box.input_value()
        except Error:
            raise Halt(f"“{label}” wouldn't take “{value[:80]}”, so I stopped") from None
        if now != value:
            raise Halt(f"“{label}” wouldn't take “{value[:80]}”, so I stopped")
