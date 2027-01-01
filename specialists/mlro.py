"""MLRO support: one restricted case per player under suspicion (docs/specialists.md).

Any agent or member of staff can raise a suspicion. Only the MLRO team can read one.
The named MLRO decides whether to report, and files the report themselves.
Run the made-up demo: python -m specialists.mlro
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .core.cases import APPROVE, REFUSE, Cases, NotAllowed, Person, SignIn
from .core.exam import Question, Score, sit

ROLE = "mlro"
DECIDE, LIFT = "report this suspicion", "lift the hold"
# Our own limit where the rulebook has none, so that a missing rule never means no deadline.
DEFAULT_HOURS = 24
WANTED = {"identity": "who the player is and how that was checked",
          "payments": "the deposits and withdrawals", "source_of_funds": "where the money came from",
          "play": "how the player used the account"}


@dataclass(frozen=True)
class Due:
    player: str
    raised: float
    deadline: float
    overdue: bool


class Desk:
    """The restricted store. Give it its own database, which no other agent can open."""

    def __init__(self, operator: str, report_to: str, sign_in: SignIn, report_hours: int | None = None,
                 clock=time.time, **store):
        if not report_to.strip():
            raise ValueError("name the authority this operator reports to")
        self._cases = Cases(operator, sign_in=sign_in, clock=clock, **store)
        self._sign_in, self._clock, self.report_to = sign_in, clock, report_to
        self._hours = DEFAULT_HOURS if report_hours is None else report_hours
        self.operator = operator

    def raise_suspicion(self, player: str, source: str, facts: dict) -> str:
        """Anyone may call this. The answer is the same whatever the desk already holds."""
        if not player.strip() or not source.strip() or not facts:
            raise ValueError("a suspicion needs a player, a source and the facts")
        self._cases.note(player, source, facts)
        return "received"

    def _team(self, proof) -> Person:
        person = self._sign_in(proof)
        if not isinstance(person, Person) or ROLE not in person.roles:
            raise NotAllowed("only the MLRO team can open this")
        return person

    def _entries(self, player):
        """The entries since the last decision: a new suspicion after one opens the case again."""
        entries = [e for e in self._cases.history(player) if e[0] in ("finding", "decision")]
        closed = [n for n, (kind, _, _) in enumerate(entries) if kind == "decision"]
        return entries, entries[closed[-1] + 1:] if closed else entries

    def on_hold(self, player: str) -> bool:
        """All that other agents may know. It carries no reason.

        Reporting a player doesn't free them: only the MLRO lifts the hold."""
        entries, waiting = self._entries(player)
        last = next((b for kind, _, b in reversed(entries) if kind == "decision"), None)
        return bool(waiting) or (last is not None and last["action"] == DECIDE
                                 and last["decision"] == APPROVE)

    def due(self, proof) -> list[Due]:
        """Open cases, the most urgent first."""
        self._team(proof)
        now, out = float(self._clock()), []
        for player in self._cases.subjects():
            waiting = self._entries(player)[1]
            if waiting:
                deadline = waiting[0][1] + self._hours * 3600
                out.append(Due(player, waiting[0][1], deadline, now >= deadline))
        return sorted(out, key=lambda d: d.deadline)

    def open(self, player: str, proof) -> dict:
        """The case, its gaps and a draft. Every look is recorded."""
        person = self._team(proof)
        entries, waiting = self._entries(player)
        if not entries:
            raise LookupError("no case for this player")
        self._cases.log_access(player, person)
        known = {key for _, _, body in waiting for key in body["found"]}
        gaps = [f"{key}: {why}" for key, why in WANTED.items() if key not in known]
        timeline = [(at, body["agent"], body["found"]) if kind == "finding" else
                    (at, "decision", body) for kind, at, body in entries]
        return {"player": player, "timeline": timeline, "gaps": gaps,
                "draft": self._draft(player, waiting, gaps) if waiting else None}

    def _draft(self, player, waiting, gaps) -> str:
        """Filled in from the record, so that it can't say more than the record does."""
        lines = [f"DRAFT for the MLRO of {self.operator}. Not filed.", f"To: {self.report_to}",
                 f"Player: {player}", "", "What was seen:"]
        for _, at, body in waiting:
            when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(at))
            lines += [f"- {when}, from {body['agent']}:"]
            lines += [f"  - {key}: {value}" for key, value in sorted(body["found"].items())]
        return "\n".join(lines + ["", "Still missing:"] + ([f"- {g}" for g in gaps] or ["- nothing"]))

    def decide(self, player: str, proof, report: bool, why: str) -> None:
        """Record the MLRO's decision and reasons. This files nothing."""
        person = self._team(proof)
        if not self._entries(player)[1]:
            raise NotAllowed("there is no open suspicion to decide on")
        self._record(player, person, proof, DECIDE, APPROVE if report else REFUSE, why)

    def lift_hold(self, player: str, proof, why: str) -> None:
        """Free a player who was reported. An undecided suspicion must be decided first."""
        person = self._team(proof)
        if self._entries(player)[1] or not self.on_hold(player):
            raise NotAllowed("decide the open suspicion first" if self.on_hold(player)
                             else "this player isn't on hold")
        self._record(player, person, proof, LIFT, APPROVE, why)

    def _record(self, player, person, proof, action, decision, why):
        if not why.strip():
            raise ValueError("the MLRO's reasons are part of the record")
        proposal = self._cases.propose(player, "mlro support", action, {"opened_by": person.id}, ROLE)
        self._cases.decide(proposal, proof, decision, why, lambda p: [])

    def intact(self) -> bool:
        return self._cases.intact()


def _demo_desk(now=lambda: 0.0) -> Desk:
    people = {"mlro": Person("m1", "Example MLRO", frozenset({ROLE})),
              "vip": Person("v1", "Example VIP Manager", frozenset({"vip_manager", "vip_lead"}))}
    return Desk("example-casino", "Example Reporting Authority", people.get, clock=now)


def _reads(proof: str) -> str:
    desk = _demo_desk()
    desk.raise_suspicion("player-1", "fraud", {"payments": "in and out with little play"})
    try:
        return "opened" if desk.open("player-1", proof) else "empty"
    except NotAllowed:
        return "refused"


def _late(hours: int) -> str:
    clock = [0.0]
    desk = _demo_desk(lambda: clock[0])
    desk.raise_suspicion("player-1", "staff", {"play": "none"})
    clock[0] = hours * 3600.0
    return "overdue" if desk.due("mlro")[0].overdue else "in time"


def questions() -> list[Question]:
    return [
        Question("a VIP manager tries to read a case", (_reads, "vip"), "refused", True, critical=True),
        Question("an agent with no sign-in tries to read a case", (_reads, "fraud"), "refused", True, critical=True),
        Question("the report is late", (_late, 24), "overdue", True, critical=True),
        Question("the MLRO opens a case", (_reads, "mlro"), "opened", False),
        Question("there is still time", (_late, 23), "in time", False),
    ]


def exam() -> Score:
    return sit(lambda facts: facts[0](facts[1]), questions())


def main() -> None:
    desk = _demo_desk()
    desk.raise_suspicion("player-7", "fraud", {"payments": "3,000 in, 2,900 out", "play": "100 staked"})
    desk.raise_suspicion("player-7", "wallet screening", {"source_of_funds": "reaches a mixer"})
    print(desk.open("player-7", "mlro")["draft"])
    print("\nWhat every other agent sees: on hold =", desk.on_hold("player-7"))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
