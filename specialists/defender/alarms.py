"""Tells the right person, and the next one if nobody answers. The case file is its memory, so a restart loses nothing."""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

from ..core.cases import Cases, NotAllowed, Person
from .plans import advice
from .watch import SEVERITIES

AGENT = "alarms"
TEST = re.compile(r"test:[a-z0-9-]+")   # no real address looks like this
# Carries a message to an address and says whether it was delivered.
Channel = Callable[[str, str], bool]


@dataclass(frozen=True)
class Contact:
    person_id: str
    channel: str        # one of the channels that the customer chose
    address: str
    wait_minutes: float  # for an answer, before the next person is told


class Alarms:
    """``rota`` lists, for each severity, whom to tell and in what order."""

    def __init__(self, cases: Cases, rota: dict[str, list[Contact]], channels: dict[str, Channel],
                 sign_in: Callable[[object], Person | None], clock=time.time):
        if set(rota) != set(SEVERITIES) or not all(rota.values()):
            raise ValueError("every severity needs at least one person to tell")
        for contact in (c for people in rota.values() for c in people):
            if contact.channel not in channels or not 1 <= contact.wait_minutes <= 1440:
                raise ValueError("each person needs a known channel and a wait of 1 minute to 24 hours")
            # This stage never contacts anyone real, whatever the customer has set.
            if not TEST.fullmatch(contact.address):
                raise ValueError("real destinations are switched off: use test: and a plain name")
        self._cases, self._rota, self._channels = cases, rota, channels
        self._sign_in, self._clock = sign_in, clock

    def _notes(self, alert_id: str) -> list[tuple[float, dict]]:
        return [(at, body["found"]) for kind, at, body in self._cases.history(alert_id)
                if kind == "finding" and body["agent"] == AGENT]

    def accept(self, alert) -> bool:
        """Take an alert from any agent. True means that it is written down and will be followed up."""
        if alert.severity not in SEVERITIES or not alert.id.strip():
            return False
        if not self._notes(alert.id):
            self._cases.note(alert.id, AGENT, {"did": "raised", "severity": alert.severity,
                                               "alert": asdict(alert), "text": advice(alert)})
            self._tell(alert.id)
        return True

    def answer(self, alert_id: str, proof: object) -> Person:
        """A signed-in person takes it on, which stops the alarm from going further."""
        person, notes = self._sign_in(proof), self._notes(alert_id)
        if not isinstance(person, Person) or not notes:
            raise NotAllowed("only a signed-in person can answer, and only a real alarm")
        if person.id not in {c.person_id for c in self._rota[notes[0][1]["severity"]]}:
            raise NotAllowed("this person isn't on the list for this alarm")
        if not self._answered(notes):
            self._cases.note(alert_id, AGENT, {"did": "answered", "person_id": person.id})
        return person

    def tick(self) -> None:
        """Run every minute: chase each alarm that nobody has answered."""
        for alert_id in self._cases.subjects():
            notes = self._notes(alert_id)
            if notes and not self._answered(notes) and self._clock() >= self._due(notes):
                self._tell(alert_id)

    @staticmethod
    def _answered(notes) -> bool:
        return any(note["did"] == "answered" for _, note in notes)

    def _due(self, notes) -> float:
        told = [(at, note) for at, note in notes if note["did"] == "told"]
        return told[-1][0] + told[-1][1]["wait"] * 60 if told else 0.0

    def _tell(self, alert_id: str) -> None:
        """Tell the next person. If a message can't be delivered, go straight on to the one after."""
        notes = self._notes(alert_id)
        raised, people = notes[0][1], self._rota[notes[0][1]["severity"]]
        tries = sum(note["did"] in ("told", "not delivered") for _, note in notes)
        for n in range(tries, tries + len(people)):
            contact = people[n % len(people)]   # after the last person, start again
            try:
                delivered = self._channels[contact.channel](contact.address, raised["text"]) is True
            except Exception:
                delivered = False
            self._cases.note(alert_id, AGENT, {"did": "told" if delivered else "not delivered",
                                               "person_id": contact.person_id, "channel": contact.channel,
                                               "wait": contact.wait_minutes})
            if delivered:
                return
        # Nobody could be reached. With nothing "told", the next tick tries everyone again.
