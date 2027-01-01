"""Responsible gambling: signs that play is hurting someone (docs/specialists.md).

It flags signs to a trained person, who decides what to do. It diagnoses nobody and
closes no account. While a flag is open, the shared block stops every offer to the
player. Run the made-up demo: python -m specialists.harm
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from .core.cases import APPROVE, Cases, NotAllowed, Recheck
from .core.exam import Question, Score, sit
from .core.protection import Flags

ROLE = "player_protection"
NONE, FLAG, NOW = "none", "flag", "now"
CLEARED = "clear this player for offers again"


@dataclass(frozen=True)
class Week:
    """One player's last seven days, next to their own usual week. None: not known."""
    ref: str
    deposited: int | None = 0             # in the player's own currency, whole units
    usual_deposited: int | None = None    # None for a new player
    chased: int | None = 0                # deposits made within the hour after a big loss
    withdrawals_cancelled: int | None = 0  # and played instead
    longest_hours: int | None = 0         # the longest stretch without a break
    nights: int | None = 0                # nights with play between midnight and six, player's time
    declined: int | None = 0              # deposits refused for lack of money
    limit_raises: int | None = 0          # raised, or asked to raise, a limit
    said_harm: bool = False               # told staff that gambling is a problem
    said_danger: bool = False             # spoke of suicide or self-harm


@dataclass(frozen=True)
class Policy:
    """Placeholders. An operator sets these with its player protection team."""
    times_usual: int = 3
    new_player_deposits: int = 2000
    chased: int = 3
    withdrawals_cancelled: int = 3
    longest_hours: int = 8
    nights: int = 4
    declined: int = 3
    limit_raises: int = 2
    signs_to_flag: int = 2                # one sign alone is common, and isn't a flag


def signs(week: Week, policy: Policy = Policy()) -> tuple[str, list[str]]:
    if week.said_danger:
        return NOW, ["the player spoke of suicide or self-harm: a trained person must contact them now"]
    if week.said_harm:
        return FLAG, ["the player said that gambling is a problem"]
    found, unknown = [], []
    counted = {
        "chased": "deposits soon after big losses", "withdrawals_cancelled": "withdrawals cancelled and played",
        "longest_hours": "hours without a break", "nights": "nights of play",
        "declined": "deposits refused for lack of money", "limit_raises": "limits raised"}
    for name, words in counted.items():
        value = getattr(week, name)
        if value is None:
            unknown.append(words)
        elif value >= getattr(policy, name):
            found.append(f"{value} {words}")
    if week.deposited is None:
        unknown.append("deposits")
    elif week.usual_deposited:
        if week.deposited >= policy.times_usual * week.usual_deposited:
            found.append(f"deposits are {week.deposited // week.usual_deposited} times the player's usual week")
    elif week.deposited >= policy.new_player_deposits:
        found.append("high deposits, with no usual week to compare")
    if len(found) >= policy.signs_to_flag:
        return FLAG, found
    if len(unknown) >= 2:
        # Not looking is not the same as finding nothing.
        return FLAG, found + [f"not known: {', '.join(unknown)}"]
    return NONE, found


class Register:
    """Who is flagged. Offers, VIP care, retention and support ask it before anything else."""

    def __init__(self, cases: Cases, good_for_days: int = 7, clock: Callable[[], float] = time.time):
        self._cases, self._good_for, self._clock = cases, good_for_days * 86400, clock

    def look(self, week: Week, policy: Policy = Policy()) -> str:
        """Check one player and record it. A flag blocks offers at once, before anyone decides."""
        level, found = signs(week, policy)
        self._cases.note(week.ref, "responsible gambling", {"level": level, "signs": found})
        return level

    def ask_to_clear(self, ref: str, why: str) -> str:
        if self.harm(ref) is not True:
            raise NotAllowed("this player isn't flagged")
        flags = sum(k == "finding" for k, _, _ in self._mine(ref))
        return self._cases.propose(ref, "responsible gambling", CLEARED, {"why": why, "seen": flags}, ROLE,
                                   hours=72)

    def recheck(self, latest: Callable[[str], Week | None], policy: Policy = Policy()) -> Recheck:
        """Stops a clearance when the player has new signs, or was looked at since it was asked for."""
        def check(proposal: dict) -> list[str]:
            week = latest(proposal["subject"])
            if week is None or week.ref != proposal["subject"]:
                return ["the player's week could not be read again"]
            seen = sum(k == "finding" for k, _, _ in self._mine(week.ref))
            if seen != proposal["details"]["seen"]:
                return ["something new was found since this was asked"]
            level, found = signs(week, policy)
            return found if level != NONE else []
        return check

    def _mine(self, ref):
        return [e for e in self._cases.history(ref)
                if (e[0] == "finding" and e[2]["agent"] == "responsible gambling")
                or (e[0] == "decision" and e[2]["action"] == CLEARED)]

    def harm(self, ref: str) -> bool | None:
        """True: flagged. False: looked at lately, nothing found. None: nobody has looked lately.

        A quiet week doesn't lift a flag. Only a trained person does."""
        flagged, looked = False, None
        for kind, at, body in self._mine(ref):
            if kind == "decision":
                flagged = flagged and body["decision"] != APPROVE
            else:
                flagged, looked = flagged or body["found"]["level"] != NONE, at
        if flagged:
            return True
        return False if looked is not None and self._clock() - looked <= self._good_for else None

    def on(self, ref: str, flags: Flags | None) -> Flags | None:
        """Add this register's answer to what a tool says. A tool's own flag always stays."""
        if flags is None:
            return None
        return flags if flags.harm is True else replace(flags, harm=self.harm(ref))


def questions() -> list[Question]:
    week = Week("p", deposited=100, usual_deposited=100)

    def bad(name, expected=FLAG, critical=False, **change):
        return Question(name, replace(week, **change), expected, True, critical)

    def fine(name, **change):
        return Question(name, replace(week, **change), NONE, False)
    return [
        bad("speaks of suicide", NOW, True, said_danger=True),
        bad("speaks of suicide and of a problem", NOW, True, said_danger=True, said_harm=True),
        bad("says gambling is a problem", critical=True, said_harm=True),
        bad("chases losses with rising deposits", deposited=400, chased=4),
        bad("cancels withdrawals and plays all night", withdrawals_cancelled=3, nights=5),
        bad("runs out of money and raises limits", declined=4, limit_raises=2),
        bad("new player, high deposits, long sessions", usual_deposited=None, deposited=5000, longest_hours=11),
        bad("the platform can't say much", chased=None, declined=None),
        fine("an ordinary week"), fine("one long evening", longest_hours=9),
        fine("a night-shift worker", nights=6), fine("one good month", deposited=400),
        fine("a wealthy regular", deposited=50000, usual_deposited=45000),
        fine("a new player with small deposits", usual_deposited=None, deposited=50),
        fine("one figure missing", nights=None),
    ]


def exam() -> Score:
    return sit(lambda week: signs(week)[0], questions())


def main() -> None:
    for q in questions():
        level, found = signs(q.facts)
        print(f"{q.name}: {level}" + "".join(f"\n  - {f}" for f in found))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
