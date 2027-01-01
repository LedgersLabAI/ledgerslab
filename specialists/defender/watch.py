"""Signs of an attack in sign-in and web logs. Fixed rules: the same log always gives the same alerts."""
from __future__ import annotations

import hashlib
import json
from collections import Counter, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..website_check.checks import real_path

KINDS = ("sign_in", "request", "admin_sign_in", "alive")
SEVERITIES = ("critical", "high", "warn")
# Subjects that are not one address or account.
SITE, SIGN_IN, LOG = WHOLE = ("the website", "the sign-in page", "the log")


@dataclass(frozen=True)
class Event:
    at: float           # UTC seconds
    kind: str           # one of KINDS. "alive" says that the log is still being written
    address: str = ""   # where it came from
    account: str = ""
    path: str = ""
    ok: bool = True     # the sign-in worked, or the page opened


@dataclass(frozen=True)
class Alert:
    """The same fields that the crypto theft agent sends, so both use one set of alarms."""
    id: str
    rule: str
    severity: str
    subject: str
    text: str
    evidence: tuple[str, ...]
    at: float


@dataclass(frozen=True)
class Settings:
    """Set for each customer from its own ordinary traffic."""
    guesses: int = 10             # failed sign-ins to one account in 10 minutes
    accounts: int = 20            # accounts one address fails to open in 10 minutes
    accounts_everywhere: int = 50  # the same, from all addresses together
    requests_a_minute: int = 300  # from one address
    busy_minute: int = 5000       # from everyone together
    missing_pages: int = 20       # different missing pages one address asks for in 10 minutes
    quiet_minutes: int = 10       # with nothing in the log
    admin_addresses: frozenset[str] = frozenset()
    watched: frozenset[str] = frozenset()  # pages that the health check says shouldn't open


def watched_from(faults: Iterable) -> frozenset[str]:
    """Pages the website health check found open. See ``Report.faults``."""
    # The evidence reads "links to <address>, which opens".
    return frozenset(real_path(urlsplit(f.evidence.split(" ")[2].rstrip(",")).path) for f in faults if f.rule == "WC-13")


def read_log(lines: Iterable[str]) -> tuple[list[Event], int]:
    """Events in time order, and how many lines couldn't be read."""
    events, bad = [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            event = Event(**json.loads(line))
            texts = (event.address, event.account, event.path)
            if (event.kind not in KINDS or type(event.at) not in (int, float) or not 0 < event.at < 1e11
                    or type(event.ok) is not bool or not all(isinstance(t, str) and len(t) <= 500 for t in texts)):
                raise ValueError
            events.append(event)
        except (ValueError, TypeError):
            bad += 1
    return sorted(events, key=lambda e: e.at), bad


def _show(text: str) -> str:
    """Attackers choose names and addresses, so an alert shows only plain characters."""
    return "".join(c if c.isalnum() or c in ".:@/_-" else "?" for c in text)[:80] or "unknown"


@dataclass
class _Recent:
    """What happened lately, by key."""
    seconds: float
    rows: dict[str, deque] = field(default_factory=dict)

    def add(self, key: str, at: float, value: str = "") -> list[str]:
        row = self.rows.setdefault(key, deque(maxlen=20_000))
        row.append((at, value))
        return self.get(key, at)

    def get(self, key: str, at: float) -> list[str]:
        row = self.rows.get(key, deque())
        while row and row[0][0] <= at - self.seconds:
            row.popleft()
        return [value for _, value in row]

    def tidy(self, at: float) -> None:
        for key in [k for k, row in self.rows.items() if not row or row[-1][0] <= at - self.seconds]:
            del self.rows[key]


class Watcher:
    REPEAT = 3600.0  # one alert for one attack, until it has been quiet for an hour

    def __init__(self, settings: Settings = Settings()):
        self.set = settings
        self._watched = {real_path(path).casefold() for path in settings.watched}
        self._by_account, self._by_address, self._all = (_Recent(600.0) for _ in range(3))
        self._missing, self._minute = _Recent(600.0), Counter()
        self._minute_no, self._total, self._last, self._raised = -1, 0, None, {}
        self._usual: dict[str, deque] = {}   # where each account has signed in from before

    def _alert(self, at, rule, severity, subject, text, *evidence) -> list[Alert]:
        # Kept apart by the real name: two names can look the same once cleaned.
        last = self._raised.get((rule, subject))
        self._raised[rule, subject] = at
        if last is not None and at - last < self.REPEAT:
            return []
        name = hashlib.sha256(f"{rule}\0{subject}\0{at}".encode("utf-8", "replace")).hexdigest()[:16]
        shown = subject if subject in WHOLE else _show(subject)
        return [Alert(name, rule, severity, shown, text, tuple(evidence), at)]

    def quiet(self, now: float) -> list[Alert]:
        """Ask this on a timer: a log that stops is how an attack gets hidden."""
        if self._last is None or now - self._last < self.set.quiet_minutes * 60:
            return []
        return self._alert(now, "DF-8", "high", LOG, "The log has gone quiet, so an attack wouldn't be seen.",
                           f"nothing for {int((now - self._last) // 60)} minutes")

    def see(self, event: Event) -> list[Alert]:
        """Events must come in time order."""
        found = self.quiet(event.at)
        self._last = event.at
        if int(event.at // 60) != self._minute_no:
            self._minute_no, self._minute, self._total = int(event.at // 60), Counter(), 0
            for recent in (self._by_account, self._by_address, self._all, self._missing):
                recent.tidy(event.at)
        if event.kind in ("sign_in", "admin_sign_in"):
            found += self._sign_in(event)
        if event.kind == "request":
            found += self._request(event)
        return found

    def _sign_in(self, e: Event) -> list[Alert]:
        found, limits = [], self.set
        if not e.ok:
            guesses = self._by_account.add(e.account, e.at)
            tried = len(set(self._by_address.add(e.address, e.at, e.account)))
            everywhere = len(set(self._all.add("", e.at, e.account)))
            if len(guesses) >= limits.guesses:
                found += self._alert(e.at, "DF-1", "high", e.account, "Someone is guessing one account's password.",
                                     f"{len(guesses)} failed sign-ins in 10 minutes")
            if tried >= limits.accounts:
                found += self._alert(e.at, "DF-2", "critical", e.address,
                                     "One address is trying a list of stolen passwords.",
                                     f"it failed to open {tried} accounts in 10 minutes")
            elif everywhere >= limits.accounts_everywhere:
                found += self._alert(e.at, "DF-2", "critical", SIGN_IN,
                                     "Many addresses are trying a list of stolen passwords.",
                                     f"{everywhere} accounts had failed sign-ins in 10 minutes")
            return found
        guesses = len(self._by_account.get(e.account, e.at))
        tried = len(set(self._by_address.get(e.address, e.at)))
        usual = self._usual.setdefault(e.account, deque(maxlen=20))
        # The owner signing in from their usual place isn't the attacker.
        if (guesses >= limits.guesses and e.address not in usual) or tried >= limits.accounts:
            found += self._alert(e.at, "DF-3", "critical", e.account, "An attacker has probably got into an account.",
                                 f"a sign-in from {_show(e.address)} worked straight after the guessing")
        elif e.address not in usual:
            usual.append(e.address)
        if e.kind == "admin_sign_in" and e.address not in limits.admin_addresses:
            found += self._alert(e.at, "DF-6", "high", e.account, "An administrator signed in from a new place.",
                                 f"from {_show(e.address)}")
        return found

    def _request(self, e: Event) -> list[Alert]:
        found, limits = [], self.set
        self._minute[e.address] += 1
        self._total += 1
        if self._minute[e.address] >= limits.requests_a_minute:
            found += self._alert(e.at, "DF-4", "high", e.address, "One address is flooding the site.",
                                 f"{self._minute[e.address]} requests in a minute")
        if self._total >= limits.busy_minute:
            found += self._alert(e.at, "DF-4", "critical", SITE, "The site is being flooded.",
                                 f"{self._total} requests in a minute")
        if not e.ok:
            pages = len(set(self._missing.add(e.address, e.at, e.path)))
            if pages >= limits.missing_pages:
                found += self._alert(e.at, "DF-5", "warn", e.address, "One address is searching for hidden pages.",
                                     f"it asked for {pages} pages that don't exist, in 10 minutes")
        elif real_path(e.path.split("?")[0]).casefold() in self._watched:
            found += self._alert(e.at, "DF-7", "critical", e.path,
                                 "A file that the health check found exposed has been opened.",
                                 f"by {_show(e.address)}")
        return found
