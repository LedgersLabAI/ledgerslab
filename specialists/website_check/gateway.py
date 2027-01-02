"""The only way out. Ordinary code, no model: every request is checked first and recorded.

It reads pages the way a visitor's browser does. It has no way to submit a form, send a
cookie, log in or follow a redirect by itself.
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ..core.cases import Cases
from .scope import Refused, Site, allowed

AGENT = "website-check"
NAME = "LedgersLab-website-check"   # what a site sees, and can name in its rules for robots
MAX_BYTES = 1_000_000
TIMEOUT = 10.0
SLOW = 5.0          # a site this slow is left alone
MAX_FAILURES = 3    # so is one that fails this many times in a row
DAY = 86400


@dataclass(frozen=True)
class Reply:
    url: str
    status: int
    headers: tuple[tuple[str, str], ...]
    body: str

    def header(self, name: str) -> str | None:
        found = self.all(name)
        return found[0] if found else None

    def all(self, name: str) -> list[str]:
        return [v for k, v in self.headers if k.lower() == name.lower()]


@dataclass(frozen=True)
class Encryption:
    """What the site's certificate and connection look like. ``problem`` is why it isn't trusted."""
    version: str
    problem: str | None
    expires: float | None


def _addresses(host: str, port: int) -> list[str]:
    return sorted({row[4][0] for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})


class Gateway:
    """One per site list. ``read_list`` and ``stopped`` are asked again before every request."""

    def __init__(self, read_list: Callable[[], str], key: bytes, log: Cases,
                 stopped: Callable[[], bool], *, trust: ssl.SSLContext | None = None,
                 addresses=_addresses, clock=time.time, sleep=time.sleep):
        self._read_list, self._key, self._log, self._stopped = read_list, key, log, stopped
        self._trust = trust or ssl.create_default_context()
        self._addresses, self._clock, self._sleep = addresses, clock, sleep
        self._failures: dict[str, int] = {}
        self._paused: dict[str, str] = {}

    # -- before a request ---------------------------------------------------
    def site(self, host: str) -> Site:
        if self._stopped():
            raise Refused("the stop switch is on")
        today = datetime.fromtimestamp(self._clock(), timezone.utc).date()
        site = allowed(self._read_list(), self._key, host, today)
        if host in self._paused:
            raise Refused(f"paused until a person looks: {self._paused[host]}")
        return site

    def _permit(self, host: str, port: int, what: str) -> str:
        """Every rule, then the record, and only then an address to connect to."""
        site = self.site(host)
        if port not in (site.https_port, site.http_port):
            raise Refused("this port is not on the list")
        found = self._addresses(host, port)
        # This stage checks our own practice site and nothing else, whatever a signed list says.
        if not found or not all(ipaddress.ip_address(a).is_loopback for a in found):
            raise Refused("real sites are switched off: this stage only reaches this machine")
        # The log is the count, so a restart doesn't give a site a second allowance.
        sent = [at for kind, at, body in self._log.history(host)
                if kind == "finding" and body["found"].get("did") == "request"]
        if sum(at > self._clock() - DAY for at in sent) >= site.daily_requests:
            raise Refused("today's limit for this site is used up")
        if sent:
            wait = sent[-1] + site.seconds_between - self._clock()
            if wait > site.seconds_between + 60:
                raise Refused("the clock has gone back, so the wait can't be trusted")
            if wait > 0:
                self._sleep(wait)
            self.site(host)  # the switch or the list may have changed during the wait
        self._log.note(host, AGENT, {"did": "request", "what": what})
        return found[0]

    def _guard(self, host: str, port: int, what: str) -> str:
        try:
            return self._permit(host, port, what)
        except Refused as why:
            self._log.note(host or "unknown", AGENT, {"did": "refused", "what": what, "why": str(why)})
            raise

    def _watch(self, host: str, started: float, failed: bool) -> None:
        self._failures[host] = self._failures.get(host, 0) + 1 if failed else 0
        if time.monotonic() - started > SLOW:
            self._paused[host] = "it answered slowly"
        elif self._failures[host] >= MAX_FAILURES:
            self._paused[host] = "it kept failing"

    def record(self, host: str, body: dict) -> None:
        self._log.note(host, AGENT, body)

    # -- the only two things it can do --------------------------------------
    def read(self, url: str, *, only_headers: bool = False) -> Reply:
        """Read one page. ``only_headers`` shows that a file opens without downloading it."""
        parts = urlsplit(url)
        host = parts.hostname or ""
        secure = parts.scheme == "https"
        method, path = "HEAD" if only_headers else "GET", parts.path or "/"
        if parts.scheme not in ("http", "https") or parts.username or parts.query or not path.isascii() \
                or not path.isprintable() or " " in path:
            self._log.note(host or "unknown", AGENT, {"did": "refused", "what": method,
                                                      "why": "not a plain page address"})
            raise Refused("not a plain page address")
        port = parts.port or (443 if secure else 80)
        address = self._guard(host, port, f"{method} {parts.scheme} {path}")
        started, failed = time.monotonic(), True
        try:
            try:
                reply = self._send(method, host, address, port, path, self._trust if secure else None, url)
            except ssl.SSLCertVerificationError:
                # Reported as a fault by the encryption check. Nothing private is sent, so reading on is safe.
                reply = self._send(method, host, address, port, path, _unverified(), url)
            failed = reply.status >= 500
            return reply
        finally:
            self._watch(host, started, failed)

    def encryption(self, host: str) -> Encryption:
        """Open one encrypted connection and look at it, without asking for a page."""
        port = self.site(host).https_port
        address = self._guard(host, port, "connect https")
        started, failed = time.monotonic(), True
        try:
            try:
                found = self._handshake(host, address, port, self._trust, None)
            except ssl.SSLCertVerificationError as exc:
                found = self._handshake(host, address, port, _unverified(), exc.verify_message)
            failed = False
            return found
        finally:
            self._watch(host, started, failed)

    @staticmethod
    def _handshake(host, address, port, context, problem) -> Encryption:
        with socket.create_connection((address, port), TIMEOUT) as raw, \
                context.wrap_socket(raw, server_hostname=host) as conn:
            ends = (conn.getpeercert() or {}).get("notAfter")
            return Encryption(conn.version() or "unknown", problem,
                              ssl.cert_time_to_seconds(ends) if ends else None)

    @staticmethod
    def _send(method, host, address, port, path, context, url) -> Reply:
        # Connect to the address that was checked, so a changed name can't lead elsewhere.
        conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
        sock = socket.create_connection((address, port), TIMEOUT)
        try:
            conn.sock = context.wrap_socket(sock, server_hostname=host) if context else sock
            conn.request(method, path, headers={"User-Agent": f"{NAME}/1"})
            got = conn.getresponse()
            body = got.read(MAX_BYTES).decode("utf-8", "replace")
            return Reply(url, got.status, tuple(got.getheaders()), body)
        finally:
            conn.close()
            sock.close()


def _unverified() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    return context
