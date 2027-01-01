"""One gate for every offer: VIP management, retention and bonuses all go through it."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date

from .protection import Flags, marketing_stop
from .rulebook import AskAPerson, Rulebook


@dataclass(frozen=True)
class Player:
    ref: str
    country: str | None
    flags: Mapping[str, Flags | None] = field(default_factory=dict)  # one answer per tool
    identity_checked: bool = False
    lifetime_deposits_eur: int | None = None
    fraud_checked: bool = False
    abuse_alert_open: bool = False
    opted_in: bool | None = None         # the player agreed to marketing
    offers_last_30_days: int = 0
    days_since_play: int = 0
    usual_gap_days: int = 7


@dataclass(frozen=True)
class Operator:
    """One operator's own setup."""
    licences: tuple[str, ...]
    tools: frozenset[str]            # everything that can reach a player
    offers_in_30_days: int = 2
    quiet_times: int = 3             # quiet after this many times the player's usual gap


def quiet(player: Player, operator: Operator) -> bool:
    return player.days_since_play >= operator.quiet_times * max(1, player.usual_gap_days)


def offer_problems(player: Player, operator: Operator, rulebook: Rulebook, today: date
                   ) -> tuple[list[str], tuple[str, ...]]:
    """What rules an offer out, and what a person must settle before approving one."""
    rules = rulebook.rules(operator.licences, player.country, today)
    problems, ask = [], list(rules.missing)
    stop = marketing_stop(operator.tools, player.flags)
    if stop:
        problems.append(stop)
    if rules.excluded:
        problems.append("the operator's licence excludes this country")
    try:
        limit = rules.get("identity_before_lifetime_deposits_eur")
        if not player.identity_checked and (
                player.lifetime_deposits_eur is None or player.lifetime_deposits_eur >= limit):
            problems.append("an identity check is due first")
    except AskAPerson as gap:
        ask.append(str(gap))
    if rules.values.get("marketing_needs_opt_in") and player.opted_in is not True:
        problems.append("the player hasn't agreed to marketing")
    if not player.fraud_checked:
        problems.append("no fraud check has been done")
    if player.abuse_alert_open:
        problems.append("a bonus abuse alert is open")
    if player.offers_last_30_days >= operator.offers_in_30_days:
        problems.append("this player has had enough offers this month")
    return problems, tuple(ask)


def recheck(fresh: Callable[[str], Player | None], operator: Operator, rulebook: Rulebook,
            today: Callable[[], date]):
    """For ``Cases.decide``: look at the player again at the moment of approval."""
    def check(proposal: dict) -> list[str]:
        player = fresh(proposal["subject"])
        if player is None or player.ref != proposal["subject"]:
            return ["the player's facts could not be read again"]
        problems, ask = offer_problems(player, operator, rulebook, today())
        return problems + [f"new question to settle: {q}" for q in ask
                           if q not in proposal["details"]["settle_first"]]
    return check
