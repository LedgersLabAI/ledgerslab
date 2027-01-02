"""What is looked at, and what each fault means. Only what a page already shows its visitors."""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit

from .gateway import Encryption, Reply

LEVELS = ("critical", "high", "medium", "low")


@dataclass(frozen=True)
class Rule:
    level: str
    title: str
    risk: str
    fix: str


RULES = {
    "WC-1": Rule("critical", "Browsers don't trust the site's certificate",
                 "Visitors see a warning, and can't tell the real site from a copy.",
                 "Install a valid certificate for this exact address, with its full chain."),
    "WC-2": Rule("medium", "The certificate is about to run out",
                 "When it runs out, every visitor is shown a warning and most will leave.",
                 "Renew it now and switch on automatic renewal."),
    "WC-3": Rule("high", "The site uses an old kind of encryption",
                 "Old versions have known weaknesses, so traffic could be read or changed.",
                 "Allow only TLS 1.2 and 1.3."),
    "WC-4": Rule("high", "The unencrypted address doesn't send visitors to the secure one",
                 "Someone on the same network can read or change what a visitor sees.",
                 "Redirect every http address to https."),
    "WC-5": Rule("medium", "Browsers aren't told to always use the secure address",
                 "A visitor's first request can still be caught before the redirect.",
                 "Send Strict-Transport-Security with a max-age of at least 15552000 (180 days)."),
    "WC-6": Rule("medium", "There is no content security policy",
                 "If someone slips a script into a page, nothing stops it running.",
                 "Send a Content-Security-Policy that lists where scripts may come from. Try report-only first."),
    "WC-7": Rule("medium", "Other sites can show this one inside a frame",
                 "A visitor can be tricked into pressing buttons they can't see.",
                 "Send frame-ancestors in Content-Security-Policy, or X-Frame-Options: DENY."),
    "WC-8": Rule("low", "Browsers may guess file types",
                 "An uploaded file could be run as a script.",
                 "Send X-Content-Type-Options: nosniff."),
    "WC-9": Rule("low", "Full page addresses are shared with other sites",
                 "Private details in an address can reach other companies.",
                 "Send Referrer-Policy: strict-origin-when-cross-origin, or stricter."),
    "WC-10": Rule("high", "A sign-in cookie is missing a protection",
                  "A stolen sign-in cookie lets someone else use the visitor's account.",
                  "Set Secure, HttpOnly and SameSite on it."),
    "WC-11": Rule("low", "A cookie can travel without encryption",
                  "Someone on the same network could read it.",
                  "Set Secure on it."),
    "WC-12": Rule("medium", "A public library has a known weakness",
                  "Attackers look for old versions, because the way in is already published.",
                  "Update to the version named in the evidence, or later."),
    "WC-13": Rule("high", "A page links to a file that looks private",
                  "Anyone can open it. Backups and logs often hold passwords or customer details.",
                  "Take the file down, remove the link, and change any password it held."),
    "WC-14": Rule("medium", "A folder shows its list of files",
                  "Visitors can find files nobody meant to publish.",
                  "Switch off directory listing on the web server."),
    "WC-15": Rule("high", "A secure page loads code or sends a form without encryption",
                  "The insecure part can be read or replaced on the way.",
                  "Use https for every script, style and form address."),
    "WC-16": Rule("low", "The site shows its server software and version",
                  "It tells an attacker which known weaknesses to try.",
                  "Hide the version in the server's settings."),
    "WC-17": Rule("medium", "Nothing says which servers may send the company's email",
                  "Others can send email that looks like it comes from the company.",
                  "Publish one SPF record that names the real senders and ends in -all or ~all."),
    "WC-18": Rule("high", "Fake email in the company's name isn't blocked",
                  "Staff and customers can be sent convincing fake messages.",
                  "Publish DMARC with p=quarantine, then p=reject once the reports look right."),
}


@dataclass(frozen=True)
class Fault:
    rule: str
    where: str
    evidence: str
    path: str = ""   # the exact file, for the defender to watch. Never shown: a site chose it


def clean(text: str, size: int = 120) -> str:
    """Text from the site, safe to show in a report: one line, with no marks a page could abuse."""
    return re.sub(r"[^\w .,:;/@=+()%'-]", "?", " ".join(text.split()))[:size]


def place(url: str) -> str:
    """An address without its query, which can hold private details."""
    parts = urlsplit(url)
    return clean(f"{parts.scheme}://{parts.netloc}{parts.path}")


def real_path(path: str) -> str:
    """The path with its encoding, dots and doubled or last slashes removed, as a server may read it."""
    for _ in range(10):
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    return posixpath.normpath("/" + re.sub("/+", "/", path).strip("/"))


def readings(path: str) -> tuple[str, ...]:
    """Every way a server may read this path. Some drop a last dot or space, or what follows a semicolon."""
    real = real_path(path)
    loose = real_path(re.sub(";[^/]*", "", real.replace("\\", "/")))
    return path, real, real_path("/".join(part.rstrip(". \t\r\n\0") for part in loose.split("/")))


def settled(path: str) -> bool:
    """False for a path too long, or encoded too many times over, to judge."""
    real = real_path(path) if len(path) <= 2000 else "%25"
    return unquote(real) == real


def addresses(base: str, found: list[str]) -> list[str]:
    """Full addresses, without any that no browser could open."""
    full = []
    for address in filter(None, map(str.strip, found)):
        try:
            joined = urljoin(base, address)
            urlsplit(joined).port  # raises on a bad one
        except ValueError:
            continue
        full.append(joined)
    return full


class Page(HTMLParser):
    """The addresses a browser would load, link to or send a form to."""

    def __init__(self, reply: Reply):
        super().__init__()
        self.url, self.title, self._in_title = reply.url, "", False
        self.links: list[str] = []
        self.loads: list[str] = []
        self.forms: list[str] = []
        self.feed(reply.body)

    def handle_starttag(self, tag, attrs):
        at = {k: v or "" for k, v in attrs}
        self._in_title = tag == "title" or self._in_title
        for tags, name, found in ((("a",), "href", self.links), (("script", "iframe"), "src", self.loads),
                                  (("form",), "action", self.forms)):
            if tag in tags and at.get(name):
                self._add(found, at[name])
        if tag == "link" and "stylesheet" in at.get("rel", "").lower() and at.get("href"):
            self._add(self.loads, at["href"])

    def _add(self, found, address):
        found += addresses(self.url, [address])

    def handle_endtag(self, tag):
        self._in_title = self._in_title and tag != "title"

    def handle_data(self, data):
        if self._in_title:
            self.title += data


# name: (first weak version, first repaired version, the published record).
# From npm's advisory service on 31 December 2026. A new weakness needs a new line here.
LIBRARIES = {
    "jquery": [((1, 2), (3, 5, 0), "GHSA-gxr4-xjj5-5px2")],
    "bootstrap": [((3,), (3, 4, 1), "GHSA-9v3m-8fp8-mj99"), ((4,), (4, 3, 1), "GHSA-9v3m-8fp8-mj99")],
    "lodash": [((4,), (4, 18, 0), "GHSA-r5fr-rjxr-66jc")],
    "moment": [((2, 18, 0), (2, 29, 4), "GHSA-wc69-rhjr-hc9g")],
}
LIBRARY = re.compile(r"(?:^|/)(%s)(?:\.js)?[@/-]v?(\d+(?:\.\d+){1,2})(?=[/.]|$)" % "|".join(LIBRARIES), re.I)
PRIVATE = re.compile(r"(?:\.(?:sql|bak|old|env|log|pem|key|pfx|sqlite|dump)(?:\.(?:gz|zip))?|/\.env)$|/\.git(?:/|$)", re.I)
SIGN_IN = re.compile(r"sess|sid$|auth|token|jwt|login", re.I)
VERSION = re.compile(r"/\d+\.\d+")


def _version(text) -> tuple:
    return tuple(int(n) for n in text.split("."))


def libraries(page: Page) -> list[Fault]:
    faults = []
    for address in page.loads:
        for name, text in LIBRARY.findall(urlsplit(address).path):
            for first, repaired, record in LIBRARIES[name.lower()]:
                if first <= _version(text) < repaired:
                    faults.append(Fault("WC-12", place(page.url), f"{name.lower()} {text}: {record}, "
                                        f"repaired in {'.'.join(map(str, repaired))}"))
    return faults


def cookies(reply: Reply) -> list[Fault]:
    faults = []
    for line in reply.all("Set-Cookie"):
        first, *rest = line.split(";")
        name, value = first.split("=", 1)[0].strip(), first.partition("=")[2].strip()
        marks = {part.split("=")[0].strip().lower() for part in rest}
        if not value:
            continue  # the site is clearing it
        # The value is never kept: it could be somebody's sign-in.
        if SIGN_IN.search(name):
            missing = [m for m in ("Secure", "HttpOnly", "SameSite") if m.lower() not in marks]
            if missing:
                faults.append(Fault("WC-10", place(reply.url),
                                    f"cookie {clean(name, 40)} has no {', '.join(missing)}"))
        elif "secure" not in marks:
            faults.append(Fault("WC-11", place(reply.url), f"cookie {clean(name, 40)} has no Secure"))
    return faults


def headers(reply: Reply) -> list[Fault]:
    found, where = [], place(reply.url)
    age = re.search(r"max-age\s*=\s*\"?(\d+)", reply.header("Strict-Transport-Security") or "", re.I)
    if not age or int(age[1]) < 15552000:
        found.append(Fault("WC-5", where, f"max-age is {age[1]}" if age else "the header is missing"))
    policy = (reply.header("Content-Security-Policy") or "").lower()
    if not policy:
        found.append(Fault("WC-6", where, "the header is missing"))
    if "frame-ancestors" not in policy and (reply.header("X-Frame-Options") or "").strip().upper() not in (
            "DENY", "SAMEORIGIN"):
        found.append(Fault("WC-7", where, "neither header is set"))
    if (reply.header("X-Content-Type-Options") or "").strip().lower() != "nosniff":
        found.append(Fault("WC-8", where, "the header is missing"))
    sharing = (reply.header("Referrer-Policy") or "").lower().split(",")[-1].strip()
    if sharing in ("", "unsafe-url", "no-referrer-when-downgrade", "origin-when-cross-origin"):
        found.append(Fault("WC-9", where, f"it is set to {sharing}" if sharing else "the header is missing"))
    for name in ("Server", "X-Powered-By"):
        shown = reply.header(name) or ""
        if VERSION.search(shown):
            found.append(Fault("WC-16", where, f"{name}: {clean(shown, 60)}"))
    return found


def page_faults(reply: Reply, page: Page) -> list[Fault]:
    faults = libraries(page) + cookies(reply)
    if page.title.strip().lower().startswith("index of /"):
        faults.append(Fault("WC-14", place(reply.url), "the page is a list of files"))
    if reply.url.startswith("https:"):
        faults += [Fault("WC-15", place(reply.url), f"uses {place(a)}")
                   for a in page.loads + page.forms if a.startswith("http:")]
    return faults


def encryption(where: str, seen: Encryption, now: float) -> list[Fault]:
    faults = []
    if seen.problem:
        faults.append(Fault("WC-1", where, clean(seen.problem)))
    elif seen.expires is not None and seen.expires - now < 21 * 86400:
        faults.append(Fault("WC-2", where, f"{max(0, int((seen.expires - now) // 86400))} days left"))
    if seen.version not in ("TLSv1.2", "TLSv1.3"):
        faults.append(Fault("WC-3", where, clean(seen.version)))
    return faults


def email(domain: str, records: list[str], policies: list[str]) -> list[Fault]:
    faults = []
    sender = [r for r in records if r.lower().split(" ")[0] == "v=spf1"]
    if len(sender) != 1 or not re.search(r"\s([-~]all|redirect=\S+)\s*$", sender[0], re.I):
        faults.append(Fault("WC-17", domain, f"{len(sender)} SPF records" if len(sender) != 1
                            else "the SPF record doesn't end in -all or ~all"))
    policy = [p for p in policies if p.lower().replace(" ", "").startswith("v=dmarc1")]
    set_to = re.search(r";\s*p\s*=\s*(\w+)", policy[0], re.I) if len(policy) == 1 else None
    if not set_to or set_to[1].lower() not in ("quarantine", "reject"):
        faults.append(Fault("WC-18", domain, f"the DMARC policy is {clean(set_to[1], 20)}" if set_to
                            else "there is no usable DMARC record"))
    return faults
