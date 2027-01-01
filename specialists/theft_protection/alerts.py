"""Alerts, and the incident that a critical one opens.

An alert goes to the operator's alarms first and into the case file second, so a damaged file
can't silence it. Incidents, alerts that nobody accepted and counted repeats all survive a restart.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import asdict, dataclass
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


def _alert(rule: str, severity: str, subject: str, text: str, evidence, at: float) -> Alert:
    evidence = tuple(re.sub(r"[^\w-]", "", e)[:120] for e in evidence)
    return Alert(uuid.uuid4().hex, rule, severity, subject, text, evidence, at)


def _opens(found: dict) -> bool:
    """A summary only counts alerts that are already in the file, so it can't open an incident again."""
    return found.get("severity") == CRITICAL and not found.get("summary")


class Desk:
    """``closer`` is the one role that may close an incident. The host sets it once, here."""

    def __init__(self, cases: Cases, send: Send, clock=time.time, on_open: Callable[[], None] = lambda: None,
                 closer: str = "incident_lead"):
        if not closer.strip():
            raise ValueError("closing an incident needs a role")
        self.cases, self._send, self._clock, self.on_open, self.closer = cases, send, clock, on_open, closer
        self.unsent: list[Alert] = []
        self.unsaved: list[tuple[str, dict]] = []  # entries that the case file hasn't taken yet
        self._last: dict[tuple[str, str], tuple[float, int, str, str]] = {}  # time, held back, severity, text
        self.open = False
        self._reload()

    def _reload(self) -> None:
        """Pick up where the last run stopped: the incident, the alerts nobody accepted, and the repeats."""
        waiting: dict[str, Alert] = {}
        for kind, _, body in self.cases.history(SUBJECT):
            found = body.get("found", {})
            if "accepted" in found:
                waiting.pop(found["accepted"], None)
            elif kind == "finding":
                alert = Alert(found["id"], found["rule"], found["severity"], found["subject"], found["text"],
                              tuple(found["evidence"]), found["at"])
                key, last = (alert.rule, alert.subject), self._last.get((alert.rule, alert.subject))
                if found["held_back"]:
                    at, more = last[:2] if last else (alert.at, 0)
                    self._last[key] = (at, more + 1, alert.severity, alert.text)
                else:
                    waiting[alert.id] = alert
                    self._last[key] = (alert.at, 0, alert.severity, alert.text)
        self.unsent, self.open = list(waiting.values()), self._still_open()

    def _still_open(self) -> bool:
        """Open when a critical alert is newer than the last approved closing."""
        now_open = any(_opens(body) for _, body in self.unsaved)
        for kind, _, body in reversed(self.cases.history(SUBJECT)):
            if kind == "decision" and body["decision"] == APPROVE:
                break
            now_open |= kind == "finding" and _opens(body["found"])
        return now_open

    def raise_alert(self, rule: str, severity: str, subject: str, text: str, *evidence: str) -> None:
        now = float(self._clock())
        opened = severity == CRITICAL and not self.open
        if severity == CRITICAL:
            self.open = True  # before anything that can fail
        last = self._last.get((rule, subject))
        held_back = bool(last and now - last[0] < REPEAT_SECONDS and not opened)
        self._last[(rule, subject)] = (last[0], last[1] + 1, severity, text) if held_back else (now, 0, severity, text)
        alert = _alert(rule, severity, subject, text, evidence, now)
        self._tell(alert, held_back)
        if opened:
            self.on_open()

    def _tell(self, alert: Alert, held_back: bool = False, summary: bool = False) -> None:
        """Send first, then write down both the alert and whether it was accepted."""
        accepted = held_back or self._offer(alert)
        if not accepted:
            self.unsent.append(alert)
        self.record(SUBJECT, {**asdict(alert), "evidence": list(alert.evidence), "held_back": held_back,
                              "summary": summary})
        if accepted and not held_back:
            self.record(SUBJECT, {"accepted": alert.id})

    def _offer(self, alert: Alert) -> bool:
        try:
            return self._send(alert) is True
        except Exception:
            return False

    def record(self, subject: str, body: dict) -> None:
        """Write to the case file, in order. What it won't take is kept, the alarms are told, and
        ``unsaved`` stays full until it does, so the host knows not to move its feed on."""
        was_working = not self.unsaved
        self.unsaved.append((subject, body))
        if not self.save() and was_working:
            alert = _alert("TP-14", CRITICAL, "case file", "The case file can't be written, so withdrawals are "
                           "held. Repair it before restarting the agent.", (), float(self._clock()))
            if not self._offer(alert):
                self.unsent.append(alert)  # written down as soon as the file works, and opens no incident
                self.unsaved.append((SUBJECT, {**asdict(alert), "evidence": [], "held_back": False, "summary": True}))

    def save(self) -> bool:
        while self.unsaved:
            try:
                self.cases.note(self.unsaved[0][0], AGENT, self.unsaved[0][1])
            except Exception:
                return False
            self.unsaved.pop(0)
        return True

    def retry(self) -> None:
        """Offer every alert that hasn't been accepted. One failure doesn't stop the others."""
        for alert in list(self.unsent):
            if self._offer(alert):
                self.unsent.remove(alert)
                self.record(SUBJECT, {"accepted": alert.id})

    def tick(self) -> None:
        now = float(self._clock())
        self.save()
        self.retry()
        for (rule, subject), (at, more, severity, text) in list(self._last.items()):
            if now - at < REPEAT_SECONDS:
                continue
            del self._last[(rule, subject)]
            if more:
                self._last[(rule, subject)] = (now, 0, severity, text)
                latest = f"{more} more since the last alert. Latest: {text}"
                self._tell(_alert(rule, severity, subject, latest, (), now), summary=True)

    def ask_to_close(self, summary: str) -> str:
        """Ask a person to close the incident. Until they do, every withdrawal is held."""
        if not self.open:
            raise ValueError("no incident is open")
        return self.cases.propose(SUBJECT, AGENT, "close_incident",
                                  {"summary": summary, "request": uuid.uuid4().hex}, self.closer)

    def close(self, proposal: str, proof: object, decision: str, note: str) -> str:
        def recheck(asked):
            newest, newer = None, False
            for kind, _, body in self.cases.history(SUBJECT):
                if kind == "proposal":  # only alerts after the newest request count against it
                    newest, newer = body, False
                elif kind == "finding" and _opens(body["found"]):
                    newer = True
            if (asked["action"] != "close_incident" or newest is None
                    or newest["details"] != asked["details"] or asked["role"] != self.closer):
                yield "this isn't the newest request to close"
            if newer:
                yield "there has been a critical alert since this was asked"
            if self.unsent:
                yield "some alerts haven't been accepted yet"
            if self.unsaved:
                yield "the case file hasn't taken everything yet"

        entry = self.cases.decide(proposal, proof, decision, note, recheck)
        self.open = self._still_open()
        return entry
