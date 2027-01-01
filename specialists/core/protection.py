"""The player-protection block. Nobody it stops may be sent marketing, in any country.

Every tool that can reach a player must answer: the platform and each marketing
tool. One flag anywhere stops marketing, and so does one tool that can't be read.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields

# The same words whatever the flag, so that a hold under investigation can't be told apart.
STOPPED = "do not contact this player about offers; ask the compliance team"
UNREADABLE = "the player's protection flags could not be read, so marketing is stopped"


@dataclass(frozen=True)
class Flags:
    """What one tool says about one player. None means it doesn't say, which stops marketing."""
    self_excluded: bool | None = None
    on_break: bool | None = None
    limited: bool | None = None
    harm: bool | None = None
    locked: bool | None = None
    opted_out: bool | None = None
    on_hold: bool | None = None


CLEAR = Flags(*(False,) * len(fields(Flags)))


def marketing_stop(tools: frozenset[str], answers: Mapping[str, Flags | None]) -> str | None:
    """Why this player may not be sent marketing, or None if they may.

    ``tools`` is the operator's full list, so a tool that stays silent is noticed."""
    if not tools:
        return UNREADABLE
    said = [getattr(a, f.name) for a in answers.values() if isinstance(a, Flags) for f in fields(Flags)]
    if any(value is True for value in said):
        return STOPPED
    if any(not isinstance(answers.get(t), Flags) for t in tools) or any(v is not False for v in said):
        return UNREADABLE
    return None
