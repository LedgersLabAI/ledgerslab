"""Our own practice site: an invented casino on this machine, with any set of weaknesses planted."""
from __future__ import annotations

import secrets
import ssl
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path

from ..core.cases import Cases
from .checker import Report, check
from .checks import RULES
from .gateway import Gateway
from .scope import Site, sign

HOST, MAIL = "localhost", "casino.example"
# An old connection can't be served by today's encryption library, so WC-3 is tested on its own.
PLANTABLE = tuple(rule for rule in RULES if rule != "WC-3")
SAFE_HEADERS = {
    "WC-5": ("Strict-Transport-Security", "max-age=31536000"),
    "WC-8": ("X-Content-Type-Options", "nosniff"),
    "WC-9": ("Referrer-Policy", "strict-origin-when-cross-origin"),
}


def _certificate(folder: Path, days: int) -> tuple[Path, Path]:
    """A made-up authority and a certificate from it, for this machine only."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = datetime.now(timezone.utc)
    keys = [ec.generate_private_key(ec.SECP256R1()) for _ in range(2)]
    names = [x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, n)]) for n in ("Practice authority", HOST)]

    def issue(who, last_day, extensions):
        made = (x509.CertificateBuilder().subject_name(names[who]).issuer_name(names[0])
                .public_key(keys[who].public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=last_day)))
        for extension, critical in extensions:
            made = made.add_extension(extension, critical)
        return made.sign(keys[0], hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    ca_id = x509.SubjectKeyIdentifier.from_public_key(keys[0].public_key())
    usage = x509.KeyUsage(True, False, False, False, False, True, True, False, False)
    authority, site = folder / "authority.pem", folder / "site.pem"
    authority.write_bytes(issue(0, 365, [(x509.BasicConstraints(True, None), True), (usage, True), (ca_id, False)]))
    site.write_bytes(issue(1, days, [
        (x509.SubjectAlternativeName([x509.DNSName(HOST), x509.IPAddress(ip_address("127.0.0.1"))]), False),
        (x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_id), False)])
        + keys[1].private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()))
    return authority, site


def _pages(plants) -> dict[str, tuple[str, str]]:
    def page(title, body):
        return "text/html; charset=utf-8", f"<!doctype html><title>{title}</title>{body}"

    library = "jquery-1.12.4" if "WC-12" in plants else "jquery-3.7.1"
    links = ["/games", "/promotions/", "/log-out", "/account/delete"]
    links += ["/backup/players.sql"] if "WC-13" in plants else []
    form = "http://localhost/join" if "WC-15" in plants else "/join"
    index = "Index of /promotions" if "WC-14" in plants else "Promotions"
    return {
        "/": page("Example Casino", f'<script src="/js/{library}.min.js"></script>'
                  + "".join(f'<a href="{a}">{a}</a>' for a in links)
                  + f'<form action="{form}" method="post"><input name="email"></form>'
                  '<a href="https://elsewhere.example/">partner</a>'),
        "/games": page("Games", '<a href="/">home</a>'),
        "/promotions/": page(index, "<p>Made-up offers</p>"),
        "/log-out": page("Signed out", ""),
        "/account/delete": page("Deleted", ""),
        "/backup/players.sql": ("application/sql", "-- made-up data, never downloaded"),
        "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /private\n"),
    }


class Practice:
    def __init__(self, folder: Path, plants):
        self.plants = frozenset(plants)
        if self.plants - set(PLANTABLE):
            raise ValueError("unknown weakness")
        self.seen: list[tuple[str, str]] = []  # what visitors asked for
        self.authority, certificate = _certificate(folder, 10 if "WC-2" in self.plants else 300)
        self._servers = [self._serve(None), self._serve(certificate)]
        self.http_port, self.https_port = (s.server_address[1] for s in self._servers)

    def _serve(self, certificate):
        practice, pages = self, _pages(self.plants)

        class Handler(BaseHTTPRequestHandler):
            def version_string(self):
                return "example-server/1.2.3" if "WC-16" in practice.plants else "example-server"

            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.answer(False)

            def do_GET(self):
                self.answer(True)

            def do_POST(self):
                practice.seen.append(("POST", self.path))
                self.send_error(405)

            def answer(self, with_body):
                practice.seen.append((self.command, self.path))
                if certificate is None and "WC-4" not in practice.plants:
                    self.send_response(301)
                    self.send_header("Location", f"https://{HOST}:{practice.https_port}{self.path}")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                kind, text = pages.get(self.path, ("text/plain", "not found"))
                body = text.encode()
                self.send_response(200 if self.path in pages else 404)
                for name, value in practice.headers():
                    self.send_header(name, value)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if with_body:
                    self.wfile.write(body)

        class Server(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass  # a visitor that rejects the certificate hangs up, as it should

        server = Server(("127.0.0.1", 0), Handler)
        if certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate)
            server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        return server

    def headers(self):
        found = [pair for rule, pair in SAFE_HEADERS.items() if rule not in self.plants]
        policy = [] if "WC-7" in self.plants else ["frame-ancestors 'none'"]
        if "WC-6" not in self.plants:
            found.append(("Content-Security-Policy", "; ".join(["default-src 'self'", *policy])))
        elif policy:
            found.append(("X-Frame-Options", "DENY"))
        found.append(("Set-Cookie", "session_id=made-up-secret; Path=/; Secure; SameSite=Lax"
                      + ("" if "WC-10" in self.plants else "; HttpOnly")))
        found.append(("Set-Cookie", "language=en" + ("" if "WC-11" in self.plants else "; Secure")))
        return found

    def records(self, name: str) -> list[str]:
        """What a name lookup would answer for the made-up email domain."""
        if name == "_dmarc." + MAIL:
            return ["v=DMARC1; p=none" if "WC-18" in self.plants else "v=DMARC1; p=reject"]
        return [] if "WC-17" in self.plants else ["v=spf1 include:mail.example -all"]

    def trust(self) -> ssl.SSLContext:
        return ssl.create_default_context(cafile=None if "WC-1" in self.plants else str(self.authority))

    def site(self, **changes) -> Site:
        today = datetime.now(timezone.utc).date()
        return Site(**{"host": HOST, "authorised_by": "Ledger's Lab", "permission": "our own practice site",
                       "hosting": "this machine", "since": str(today), "until": str(today + timedelta(days=1)),
                       "https_port": self.https_port, "http_port": self.http_port, "mail_domain": MAIL, **changes})

    def close(self):
        for server in self._servers:
            server.shutdown()
            server.server_close()


@contextmanager
def practice(plants=()):
    with tempfile.TemporaryDirectory() as folder:
        site = Practice(Path(folder), plants)
        try:
            yield site
        finally:
            site.close()


def health_check(plants=()) -> Report:
    """Check a fresh practice site, without waiting a second between requests."""
    with practice(plants) as site:
        key = secrets.token_bytes(32)
        text = sign([site.site()], key)
        gateway = Gateway(lambda: text, key, Cases("Ledger's Lab"), lambda: False,
                          trust=site.trust(), sleep=lambda seconds: None)
        return check(gateway, HOST, site.records)


def main() -> None:
    print("The practice site with every weakness planted:\n")
    # An untrusted certificate hides its end date, so the two can't show at once.
    print(health_check(set(PLANTABLE) - {"WC-2"}).text())
    print("The same site, repaired:\n")
    print(health_check().text())
