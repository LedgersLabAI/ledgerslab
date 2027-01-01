"""Alerts, and the incident that a critical one opens.

An alert goes to the operator's alarms first and into the case file second, so a damaged file
can't silence it. An incident stays open across a restart until a named person closes it.
"""
from __future__ import annotations

import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from typing import Callable

from specialists.core.cases import APPROVE, Cases

AGENT = "theft-protection"
CRITICAL, HIGH, WARN = "critical", "high", "warn"
SUBJECT = "incident"
REPEAT_SECONDS = 600


@dataclass(frozen=True)
class Alert:
    id: str
    rule: str
    severity: str
    subject: str
    text: str
    evidence: tuple[str, ...]
    at: float


Send = Callable[[Alert], bool]  # True only when the operator's alarms have accepted it


class Desk:
    def __init__(self, cases: Cases, send: Send, clock=time.time, on_open: Callable[[], None] = lambda: None):
        self.cases, self._send, self._clock, self.on_open = cases, send, clock, on_open
        self.unsent: list[Alert] = []
        self._last: dict[tuple[str, str], tuple[float, int, str, str]] = {}  # time, held back, severity, text
        self.open = self._still_open()

    def _still_open(self) -> bool:
        """Open when a critical alert is newer than the last approved closing."""
        now_open = False
        for kind, _, body in self.cases.history(SUBJECT):
            if kind == "finding" and body["found"].get("severity") == CRITICAL:
                now_open = True
            elif kind == "decision" and body["decision"] == APPROVE:
                now_open = False
        return now_open

    def raise_alert(self, rule: str, severity: str, subject: str, text: str, *evidence: str) -> None:
        now = float(self._clock())
        opened = severity == CRITICAL and not self.open
        if severity == CRITICAL:
            self.open = True  # before anything that can fail
        last = self._last.get((rule, subject))
        if last and now - last[0] < REPEAT_SECONDS and not opened:
            self._last[(rule, subject)] = (last[0], last[1] + 1, severity, text)
        else:
            self._last[(rule, subject)] = (now, 0, severity, text)
            self._deliver(rule, severity, subject, text, evidence, now)
        if opened:
            self.on_open()
        self.cases.note(SUBJECT, AGENT, {"rule": rule, "severity": severity, "subject": subject,
                                         "text": text, "evidence": list(evidence)})

    def _deliver(self, rule, severity, subject, text, evidence, now) -> None:
        name = hashlib.sha256(repr((rule, subject, text, evidence, now)).encode()).hexdigest()[:16]
        self.unsent.append(Alert(name, rule, severity, subject, text,
                                 tuple(re.sub(r"[^\w-]", "", e)[:120] for e in evidence), now))
        self.retry()

    def retry(self) -> None:
        """Offer every alert that hasn't been accepted. One failure doesn't stop the others."""
        kept = []
        for alert in self.unsent:
            try:
                accepted = self._send(alert) is True
            except Exception:
                accepted = False
            if not accepted:
                kept.append(alert)
        self.unsent = kept

    def tick(self) -> None:
        now = float(self._clock())
        for (rule, subject), (at, more, severity, text) in list(self._last.items()):
            if now - at < REPEAT_SECONDS:
                continue
            if more:
                self._last[(rule, subject)] = (now, 0, severity, text)
                self._deliver(rule, severity, subject, f"{more} more since the last alert. Latest: {text}",
                              (), now)
            else:
                del self._last[(rule, subject)]
        self.retry()

    def ask_to_close(self, role: str, summary: str) -> str:
        """Ask a person to close the incident. Until they do, every withdrawal is held."""
        if not self.open:
            raise ValueError("no incident is open")
        return self.cases.propose(SUBJECT, AGENT, "close_incident",
                                  {"summary": summary, "request": uuid.uuid4().hex}, role)

    def close(self, proposal: str, proof: object, decision: str, note: str) -> str:
        def recheck(asked):
            newest, newer = None, False
            for kind, _, body in self.cases.history(SUBJECT):
                if kind == "proposal":  # only alerts after the newest request count against it
                    newest, newer = body, False
                elif kind == "finding" and body["found"].get("severity") == CRITICAL:
                    newer = True
            if (asked["action"] != "close_incident" or newest is None
                    or newest["details"] != asked["details"]):
                yield "this isn't the newest request to close"
            if newer:
                yield "there has been a critical alert since this was asked"
            if self.unsent:
                yield "some alerts haven't been accepted yet"

        entry = self.cases.decide(proposal, proof, decision, note, recheck)
        self.open = self._still_open()
        return entry
