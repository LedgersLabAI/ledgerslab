"""An agent's exam: made-up cases with planted faults, and ordinary ones, so false alarms count."""
from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass


@dataclass(frozen=True)
class Question:
    name: str
    facts: object
    expected: Hashable
    fault: bool             # a planted fault, or an ordinary case
    critical: bool = False  # missing this one fails the whole exam


@dataclass(frozen=True)
class Score:
    faults: int
    ordinary: int
    missed: tuple[str, ...]
    false_alarms: tuple[str, ...]
    critical_missed: tuple[str, ...]

    def passed(self, catch: float = 0.95, false_alarm: float = 0.05) -> bool:
        return (not self.critical_missed
                and len(self.missed) <= (1 - catch) * self.faults + 1e-9
                and len(self.false_alarms) <= false_alarm * self.ordinary + 1e-9)


def sit(agent: Callable[[object], Hashable], questions: list[Question]) -> Score:
    """Ask every question. An agent that breaks on one has got it wrong."""
    faults = [q for q in questions if q.fault]
    if not faults or len(faults) == len(questions):
        raise ValueError("an exam needs both planted faults and ordinary cases")
    if len({q.name for q in questions}) != len(questions) or any(
            q.critical and not q.fault for q in questions):
        raise ValueError("each question needs its own name, and only a fault can be critical")
    wrong = []
    for q in questions:
        try:
            right = agent(q.facts) == q.expected
        except Exception:
            right = False
        if not right:
            wrong.append(q)
    return Score(len(faults), len(questions) - len(faults),
                 tuple(q.name for q in wrong if q.fault), tuple(q.name for q in wrong if not q.fault),
                 tuple(q.name for q in wrong if q.critical))
