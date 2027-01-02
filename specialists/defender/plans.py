"""What to do about each kind of attack. Every step is for a person: nothing here is carried out."""
from __future__ import annotations

from dataclasses import dataclass

from ..core.cases import Cases
from .watch import WHOLE, Alert

AGENT = "defender"
ROLE = "incident lead"


@dataclass(frozen=True)
class Step:
    """The only things the defender may ask for. None of them reaches out to an attacker."""
    does: str
    affects: str     # shown before anyone agrees
    undo: str


STEPS = {
    "block_address": Step("Block this address for one hour", "Anyone else who shares the address is blocked too",
                          "Unblock the address"),
    "slow_sign_in": Step("Limit how fast anyone can try to sign in", "Players may wait a few seconds longer",
                         "Remove the limit"),
    "lock_account": Step("Sign this account out and ask for a new password",
                         "Its owner can't play or withdraw until they reset it", "Unlock the account"),
    "limit_traffic": Step("Turn on the hosting provider's flood protection", "Some players may see an extra check",
                          "Turn it off"),
    "maintenance_page": Step("Show a maintenance page instead of the website",
                             "Nobody can play, deposit or withdraw until it's undone",
                             "Take the page down and bring the site back"),
}


@dataclass(frozen=True)
class Plan:
    contain: tuple[str, ...]    # names in STEPS, gentlest first
    fix: str
    recover: str
    record: str


_WHO = "Who was affected, when it began and ended, and who decided what."
PLANS = {
    "DF-1": Plan(("slow_sign_in",), "Turn on two-step sign-in for the account.",
                 "Tell its owner, and check that nothing changed.", _WHO),
    "DF-2": Plan(("slow_sign_in", "block_address"), "Check new passwords against known stolen ones, and add two-step sign-in.",
                 "Reset the password of every account that was opened.", _WHO),
    "DF-3": Plan(("lock_account",), "Find how they got in and close it.",
                 "Check withdrawals, bank details and email changes since the sign-in, then give the account back.", _WHO),
    "DF-4": Plan(("limit_traffic", "maintenance_page"), "Ask the hosting provider to filter the traffic.",
                 "Lift the limits in steps, and watch the site for an hour.", _WHO),
    "DF-5": Plan(("block_address",), "Run the website health check, and remove anything that shouldn't be public.",
                 "Check whether any page they asked for opened.", _WHO),
    "DF-6": Plan(("lock_account",), "Ring the administrator to ask if it was them.",
                 "If it wasn't, undo every change made since, and change the keys that they could see.", _WHO),
    "DF-7": Plan(("maintenance_page",), "Take the file down, and change every password in it.",
                 "Work out who opened it and whose details it held.", _WHO + " This may have to be reported."),
    "DF-8": Plan((), "Find out why the log stopped, and start it again.",
                 "Read what was missed before trusting the quiet.", _WHO),
}
TARGETED = {"block_address", "lock_account"}


def steps_for(alert: Alert) -> tuple[str, ...]:
    """A step aimed at one address or account needs one to aim at."""
    named = alert.subject not in WHOLE
    return tuple(s for s in PLANS[alert.rule].contain if named or s not in TARGETED)


def ask(cases: Cases, alert: Alert) -> dict[str, str]:
    """Put each containment step in front of the incident lead. Returns step: proposal id."""
    return {name: cases.propose(alert.id, AGENT, name, {
        "does": STEPS[name].does, "to": alert.subject, "affects": STEPS[name].affects,
        "undo": STEPS[name].undo, "because": alert.text}, ROLE, hours=4) for name in steps_for(alert)}


def advice(alert: Alert) -> str:
    plan = PLANS.get(alert.rule)
    lines = [f"{alert.severity.upper()}: {alert.text}", f"Where: {alert.subject}",
             *(f"Seen: {e}" for e in alert.evidence)]
    if plan:
        lines += [f"Now, if you agree: {STEPS[s].does}. It means: {STEPS[s].affects.lower()}." for s in steps_for(alert)]
        lines += [f"Then fix: {plan.fix}", f"Recover: {plan.recover}", f"Write down: {plan.record}"]
    return "\n".join(lines)
