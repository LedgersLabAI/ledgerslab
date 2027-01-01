"""The health check: read a few pages the site links to, then rank what needs fixing."""
from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

from . import checks
from .checks import LEVELS, RULES, Fault, Page, place
from .gateway import NAME, Gateway
from .robots import Robots
from .scope import Refused

MAX_PAGES = 20
MAX_FILES = 5
MAX_LINKS = 2000
# A visitor pressing one of these would change something, so the check doesn't.
CHANGES = re.compile(r"log-?out|sign-?out|delete|remove|unsubscribe|cancel|confirm|withdraw|deposit", re.I)
# Looks up a domain's text records.
Records = Callable[[str], list[str]]


@dataclass(frozen=True)
class Report:
    host: str
    faults: tuple[Fault, ...]     # worst first
    not_checked: tuple[str, ...]  # never counted as fine
    pages: int

    def text(self) -> str:
        counts = [f"{n} {level}" for level in LEVELS
                  if (n := sum(RULES[r].level == level for r in {f.rule for f in self.faults}))]
        lines = [f"# Website health check: {self.host}", "",
                 f"{self.pages} pages read. To fix: {', '.join(counts) or 'nothing found'}."]
        for rule_id in dict.fromkeys(f.rule for f in self.faults):
            rule, found = RULES[rule_id], [f for f in self.faults if f.rule == rule_id]
            lines += ["", f"## {rule.level.capitalize()}: {rule.title} ({rule_id})", "",
                      f"- Risk: {rule.risk}", f"- Fix: {rule.fix}"]
            lines += [f"- Seen at {f.where}: {f.evidence}" for f in found[:5]]
            lines += [f"- And {len(found) - 5} more places."] if len(found) > 5 else []
        if self.not_checked:
            lines += ["", "## Not checked", ""] + [f"- {what}" for what in self.not_checked]
        return "\n".join(lines) + "\n"


def _plain(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


def check(gateway: Gateway, host: str, records: Records | None = None, clock=time.time) -> Report:
    """Check one listed site. Raises Refused if it may not be checked at all."""
    site = gateway.site(host)
    home = f"https://{host}" + ("" if site.https_port == 443 else f":{site.https_port}") + "/"
    faults: list[Fault] = []
    missed: list[str] = []

    def attempt(what, step):
        try:
            return step()
        except (Refused, OSError, ValueError) as why:
            reason = str(why) if isinstance(why, Refused) else "no usable answer"
            missed.append(f"{what}: {reason}")
        except Exception as why:  # a malformed reply is the site's fault, not a pass
            missed.append(f"{what}: unreadable answer ({type(why).__name__})")

    seen = attempt("Encryption", lambda: gateway.encryption(host))
    if seen:
        faults += checks.encryption(host, seen, clock())
        if seen.expires is None and not seen.problem:
            missed.append("Certificate end date: the site didn't give one")

    plain = f"http://{host}" + ("" if site.http_port == 80 else f":{site.http_port}") + "/"
    try:
        reply = gateway.read(plain)
        if not (300 <= reply.status < 400 and urljoin(plain, reply.header("Location") or "").startswith("https:")):
            faults.append(Fault("WC-4", place(plain), f"it answers with status {reply.status}"))
    except ConnectionRefusedError:
        pass  # nothing listens there, which is safe
    except Exception as why:
        missed.append(f"Unencrypted address: {why if isinstance(why, Refused) else 'no usable answer'}")

    asked = attempt("The site's rules for robots", lambda: gateway.read(home + "robots.txt"))
    if asked and asked.status == 200:
        robots = Robots(asked.body, NAME)
    else:  # no such file means no rules. Anything else can't be read, which is a no, except for the home page.
        robots = Robots("" if asked and 400 <= asked.status < 500 else "User-agent: *\nDisallow: /", NAME)

    pages, files = _read_pages(gateway, home, robots, attempt, missed, faults)
    for url, linked_from in list(files.items())[:MAX_FILES]:
        # Headers only: the file itself may hold private details, so it is never downloaded.
        reply = attempt(f"File {place(url)}", lambda: gateway.read(url, only_headers=True))
        if reply and reply.status == 200:
            faults.append(Fault("WC-13", place(linked_from), f"links to {place(url)}, which opens",
                                checks.real_path(urlsplit(url).path)))
    if len(files) > MAX_FILES:
        missed.append(f"{len(files) - MAX_FILES} more linked files that look private")

    if site.mail_domain:
        found = attempt("Email protection", lambda: (
            records(site.mail_domain), records("_dmarc." + site.mail_domain))) if records else None
        if found:
            faults += checks.email(site.mail_domain, *found)
        elif not records:
            missed.append("Email protection: no way to look up its records was given")
    else:
        missed.append("Email protection: the site list names no email domain")

    order = {rule: (LEVELS.index(r.level), n) for n, (rule, r) in enumerate(RULES.items())}
    ranked = sorted(dict.fromkeys(faults), key=lambda f: order[f.rule])
    report = Report(host, tuple(ranked), tuple(missed), pages)
    gateway.record(host, {"did": "report", "faults": [[f.rule, f.where, f.evidence] for f in ranked],
                          "not_checked": missed, "pages": pages})
    return report


def _read_pages(gateway, home, robots, attempt, missed, faults):
    """Follow the site's own links, in order, from its home page."""
    queue, known, files, read, origin = deque([home]), {home}, {}, 0, urlsplit(home).netloc
    kept_out, odd, full = {False: 0, True: 0}, 0, False
    while queue and read < MAX_PAGES:
        url = queue.popleft()
        reply = attempt(f"Page {place(url)}", lambda: gateway.read(url))
        if reply is None:
            continue
        if url == home and reply.status != 200 and not 300 <= reply.status < 400:
            missed.append(f"Home page: it answered with status {reply.status}")
        links = checks.addresses(url, [reply.header("Location") or ""])
        kind = (reply.header("Content-Type") or "").lower()
        if reply.status == 200 and "html" in kind:
            page = attempt(f"Page {place(url)}", lambda: Page(reply))
            if page is None:
                continue
            read += 1
            links += page.links
            faults += checks.page_faults(reply, page)
            if read == 1:
                faults += checks.headers(reply)
        else:
            faults += checks.cookies(reply)
        for link in map(_plain, links):
            parts = urlsplit(link)
            if parts.scheme != "https" or parts.netloc != origin or link in known:
                continue
            if len(known) >= MAX_LINKS:
                full = True
                break
            known.add(link)
            if not checks.settled(parts.path):
                odd += 1
                continue
            # Judged by every way a server may read it, however the address is written.
            ways = checks.readings(parts.path)
            private = any(map(checks.PRIVATE.search, ways))
            if not (robots.allows(parts.path) and robots.allows(ways[1])):
                kept_out[private] += 1
            elif private:
                files[link] = url
            elif not any(map(CHANGES.search, ways)):
                queue.append(link)
    if odd:
        missed.append(f"{odd} links whose address is too long or too oddly written to judge")
    if full:
        missed.append(f"Links after the first {MAX_LINKS}")
    for private, what in ((False, "pages"), (True, "files that look private")):
        if kept_out[private]:
            missed.append(f"{kept_out[private]} linked {what} that the site's rules for robots keep out")
    if not read:
        missed.append("Pages: none could be read, so headers, cookies and libraries were not checked")
    elif queue:
        missed.append(f"{len(queue)} more linked pages: the check stops after {MAX_PAGES}")
    return read, files
