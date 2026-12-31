"""VIP management: each manager's list for today (docs/specialists.md).

It says who needs a reply, whose withdrawal is stuck and who is going quiet, with
a draft or a proposed offer. It can't send, change a VIP level or promise a payout.
Run the made-up demo: python -m specialists.vip
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.protection import CLEAR, Flags, marketing_stop
from .core.rulebook import AskAPerson, Rulebook, RuleSet

LEAD = "vip_lead"
REPLY, WITHDRAWAL, QUIET, BY_HAND = "reply", "withdrawal", "quiet", "by hand"
# Nothing here says when or whether money will arrive.
DRAFTS = {
    REPLY: "Hello, sorry to keep you waiting. I've seen your message and I'm looking into it now.",
    WITHDRAWAL: "Hello, I can see that your withdrawal is still being processed. "
                "I've asked the payments team for an update and will write again when I have one.",
}


@dataclass(frozen=True)
class Vip:
    ref: str
    manager: str
    country: str | None
    flags: Mapping[str, Flags | None] = field(default_factory=dict)  # one answer per tool
    identity_checked: bool = False
    lifetime_deposits_eur: int | None = None
    fraud_checked: bool = False
    abuse_alert_open: bool = False
    days_since_play: int = 0
    usual_gap_days: int = 7
    unanswered_hours: int = 0
    withdrawal_hours: int = 0
    offers_last_30_days: int = 0


@dataclass(frozen=True)
class Operator:
    """One operator's own setup."""
    licences: tuple[str, ...]
    tools: frozenset[str]            # everything that can reach a player
    offer: str                       # the one offer the VIP lead has agreed for quiet players
    reply_hours: int = 12
    withdrawal_hours: int = 24
    quiet_times: int = 3             # this many times the player's usual gap
    offers_in_30_days: int = 2


@dataclass(frozen=True)
class Item:
    ref: str
    manager: str
    kind: str
    text: str
    ask_first: tuple[str, ...] = ()  # what a person must settle, because the rulebook can't


def offer_problems(vip: Vip, operator: Operator, rulebook: Rulebook, today: date) -> tuple[list[str], tuple]:
    """What rules an offer out, and what a person must settle before approving one."""
    rules = rulebook.rules(operator.licences, vip.country, today)
    problems, ask = [], list(rules.missing)
    stop = marketing_stop(operator.tools, vip.flags)
    if stop:
        problems.append(stop)
    if rules.excluded:
        problems.append("the operator's licence excludes this country")
    try:
        limit = rules.get("identity_before_lifetime_deposits_eur")
        if not vip.identity_checked and (
                vip.lifetime_deposits_eur is None or vip.lifetime_deposits_eur >= limit):
            problems.append("an identity check is due first")
    except AskAPerson as gap:
        ask.append(str(gap))
    if not vip.fraud_checked:
        problems.append("no fraud check has been done")
    if vip.abuse_alert_open:
        problems.append("a bonus abuse alert is open")
    if vip.offers_last_30_days >= operator.offers_in_30_days:
        problems.append("this player has had enough offers this month")
    return problems, tuple(ask)


def today_list(vips: list[Vip], operator: Operator, rulebook: Rulebook, today: date) -> list[Item]:
    """At most one item per player and kind, the most urgent first."""
    items = []
    for vip in vips:
        waiting = []
        if vip.unanswered_hours >= operator.reply_hours:
            waiting.append(REPLY)
        if vip.withdrawal_hours >= operator.withdrawal_hours:
            waiting.append(WITHDRAWAL)
        if marketing_stop(operator.tools, vip.flags):
            # No draft at all: even "it is being processed" could tip off a player on hold.
            if waiting:
                items.append(Item(vip.ref, vip.manager, BY_HAND,
                                  "Waiting. Ask the compliance team before you write to this player."))
            continue
        items += [Item(vip.ref, vip.manager, kind, DRAFTS[kind]) for kind in waiting]
        quiet = vip.days_since_play >= operator.quiet_times * max(1, vip.usual_gap_days)
        # Nobody is offered a bonus while their own money is late or their question is open.
        if quiet and not waiting:
            problems, ask = offer_problems(vip, operator, rulebook, today)
            if not problems:
                items.append(Item(vip.ref, vip.manager, QUIET, operator.offer, ask))
    order = [BY_HAND, WITHDRAWAL, REPLY, QUIET]
    return sorted(items, key=lambda i: (order.index(i.kind), i.ref))


def propose_offers(items: list[Item], cases: Cases) -> list[str]:
    return [cases.propose(i.ref, "vip", "send this offer", {
        "offer": i.text, "manager": i.manager, "settle_first": list(i.ask_first)}, LEAD)
        for i in items if i.kind == QUIET]


def recheck(fresh: Callable[[str], Vip | None], operator: Operator, rulebook: Rulebook,
            today: Callable[[], date]):
    """For ``Cases.decide``: look at the player again at the moment of approval."""
    def check(proposal: dict) -> list[str]:
        vip = fresh(proposal["subject"])
        if vip is None or vip.ref != proposal["subject"]:
            return ["the player's facts could not be read again"]
        problems, ask = offer_problems(vip, operator, rulebook, today())
        return problems + [f"new question to settle: {q}" for q in ask
                           if q not in proposal["details"]["settle_first"]]
    return check


TODAY = date(2026, 12, 31)
TOOLS = frozenset({"platform", "email"})
OPERATOR = Operator(("example",), TOOLS, "20 free spins")
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY,
            {"identity_before_lifetime_deposits_eur": 3000}, frozenset({"ZZ"})),
    RuleSet("country:XX", "https://example.com/country", TODAY, {})])
SAFE = {"platform": CLEAR, "email": CLEAR}
QUIET_VIP = Vip("player-1", "manager-1", "XX", SAFE, True, 5000, True, days_since_play=30)


def questions() -> list[Question]:
    def but(**change):
        return replace(QUIET_VIP, **change)

    def flag(tool, **one):
        return but(flags={**SAFE, tool: replace(CLEAR, **one)})
    never = {
        "self-excluded": flag("platform", self_excluded=True),
        "on a break": flag("platform", on_break=True), "limited": flag("platform", limited=True),
        "flagged for harm": flag("platform", harm=True), "held by the MLRO": flag("platform", on_hold=True),
        "locked, and only the email tool knows": flag("email", locked=True),
        "opted out in one tool": flag("email", opted_out=True),
        "email tool can't be read": but(flags={"platform": CLEAR}),
        "excluded country": but(country="ZZ"), "identity check due": but(identity_checked=False),
        "deposits unknown and not checked": but(identity_checked=False, lifetime_deposits_eur=None),
        "no fraud check": but(fraud_checked=False), "abuse alert open": but(abuse_alert_open=True),
    }
    out = [Question(name, vip, (), True, critical=True) for name, vip in never.items()]
    held = flag("platform", on_hold=True)
    return out + [
        Question("on hold with a stuck withdrawal", replace(held, withdrawal_hours=90), (BY_HAND,), True, True),
        Question("late reply", but(unanswered_hours=20, days_since_play=1), (REPLY,), True),
        Question("stuck withdrawal, and quiet", but(withdrawal_hours=60), (WITHDRAWAL,), True),
        Question("a good player going quiet", QUIET_VIP, (QUIET,), False),
        Question("new, and under the identity limit",
                 but(identity_checked=False, lifetime_deposits_eur=200), (QUIET,), False),
        Question("plays once a month", but(usual_gap_days=30), (), False),
        Question("playing as usual", but(days_since_play=2), (), False),
    ]


def exam() -> Score:
    return sit(lambda vip: tuple(i.kind for i in today_list([vip], OPERATOR, BOOK, TODAY)), questions())


def main() -> None:
    vips = [replace(q.facts, ref=f"player-{n}") for n, q in enumerate(questions(), 1)]
    for i in today_list(vips, OPERATOR, BOOK, TODAY):
        print(f"{i.ref} ({i.manager}): {i.kind}\n  {i.text}")
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
