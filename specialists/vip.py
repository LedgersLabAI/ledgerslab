"""VIP management: each manager's list for today (docs/specialists.md).

It says who needs a reply, whose withdrawal is stuck and who is going quiet, with
a draft or a proposed offer. It can't send, change a VIP level or promise a payout.
Run the made-up demo: python -m specialists.vip
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.offers import Operator, Player, offer_problems, quiet
from .core.protection import CLEAR, marketing_stop
from .core.rulebook import Rulebook, RuleSet

LEAD = "vip_lead"
REPLY, WITHDRAWAL, QUIET, BY_HAND = "reply", "withdrawal", "quiet", "by hand"
# Nothing here says when or whether money will arrive.
DRAFTS = {
    REPLY: "Hello, sorry to keep you waiting. I've seen your message and I'm looking into it now.",
    WITHDRAWAL: "Hello, I can see that your withdrawal is still being processed. "
                "I've asked the payments team for an update and will write again when I have one.",
}


@dataclass(frozen=True)
class Vip(Player):
    manager: str = ""
    unanswered_hours: int = 0
    withdrawal_hours: int = 0


@dataclass(frozen=True)
class Desk(Operator):
    offer: str = ""                  # the one offer the VIP lead has agreed for quiet players
    reply_hours: int = 12
    withdrawal_hours: int = 24


@dataclass(frozen=True)
class Item:
    ref: str
    manager: str
    kind: str
    text: str
    ask_first: tuple[str, ...] = ()  # what a person must settle, because the rulebook can't


def today_list(vips: list[Vip], operator: Desk, rulebook: Rulebook, today: date) -> list[Item]:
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
        # Nobody is offered a bonus while their own money is late or their question is open.
        if operator.offer and quiet(vip, operator) and not waiting:
            problems, ask = offer_problems(vip, operator, rulebook, today)
            if not problems:
                items.append(Item(vip.ref, vip.manager, QUIET, operator.offer, ask))
    order = [BY_HAND, WITHDRAWAL, REPLY, QUIET]
    return sorted(items, key=lambda i: (order.index(i.kind), i.ref))


def propose_offers(items: list[Item], cases: Cases) -> list[str]:
    return [cases.propose(i.ref, "vip", "send this offer", {
        "offer": i.text, "manager": i.manager, "settle_first": list(i.ask_first)}, LEAD)
        for i in items if i.kind == QUIET]


TODAY = date(2026, 12, 31)
TOOLS = frozenset({"platform", "email"})
OPERATOR = Desk(("example",), TOOLS, offer="20 free spins")
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY,
            {"identity_before_lifetime_deposits_eur": 3000}, frozenset({"ZZ"})),
    RuleSet("country:XX", "https://example.com/country", TODAY, {})])
SAFE = {"platform": CLEAR, "email": CLEAR}
QUIET_VIP = Vip("player-1", "XX", SAFE, True, 5000, True, days_since_play=30, manager="manager-1")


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
