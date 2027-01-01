"""Player retention: who has gone quiet, and may we write to them? (docs/specialists.md)

VIPs have their own agent. This one picks the audience for one agreed message, keeps
some players back so that the effect can be measured, and sends nothing.
Run the made-up demo: python -m specialists.retention
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import date

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.offers import Operator, Player, offer_problems, quiet
from .core.protection import CLEAR
from .core.rulebook import Rulebook, RuleSet

LEAD = "marketing_lead"
WRITE, KEEP_BACK, LEAVE, ASK = "write", "keep back", "leave alone", "ask a person"


@dataclass(frozen=True)
class Campaign:
    ref: str
    offer: str
    keep_back_percent: int = 10       # not written to, so that there is something to compare with
    gone_after_days: int = 365        # after this long, a player has left

    def __post_init__(self):
        if not self.ref.strip() or not self.offer.strip() or not 5 <= self.keep_back_percent <= 50:
            raise ValueError("a campaign needs a name, an offer and 5% to 50% kept back")


def kept_back(player: str, campaign: Campaign) -> bool:
    """The same answer every time, and unrelated to anything about the player."""
    digest = hashlib.sha256(f"{campaign.ref}\0{player}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % 100 < campaign.keep_back_percent


def choose(p: Player, campaign: Campaign, operator: Operator, rulebook: Rulebook, today: date) -> str:
    if not quiet(p, operator) or p.days_since_play > campaign.gone_after_days:
        return LEAVE
    problems, ask = offer_problems(p, operator, rulebook, today)
    if problems:
        return LEAVE
    if ask:
        return ASK
    return KEEP_BACK if kept_back(p.ref, campaign) else WRITE


def audience(players: list[Player], campaign: Campaign, operator: Operator, rulebook: Rulebook,
             today: date) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {WRITE: [], KEEP_BACK: [], LEAVE: [], ASK: []}
    for p in players:
        out[choose(p, campaign, operator, rulebook, today)].append(p.ref)
    return out


def propose(chosen: dict[str, list[str]], campaign: Campaign, cases: Cases) -> list[str]:
    """One proposal per player, so that each is checked again when it is approved."""
    return [cases.propose(ref, "retention", "send this offer", {
        "campaign": campaign.ref, "offer": campaign.offer, "settle_first": []}, LEAD)
        for ref in chosen[WRITE]]


def effect(written: int, written_back: int, kept: int, kept_back_: int) -> dict:
    """Did writing bring players back? Says so only when chance is an unlikely reason."""
    if not (0 <= written_back <= written and 0 <= kept_back_ <= kept) or not written or not kept:
        raise ValueError("the counts don't fit")
    a, b = written_back / written, kept_back_ / kept
    pooled = (written_back + kept_back_) / (written + kept)
    error = (pooled * (1 - pooled) * (1 / written + 1 / kept)) ** 0.5
    sure = error > 0 and abs(a - b) > 1.96 * error and min(written, kept) >= 100
    return {"written": round(a, 3), "kept_back": round(b, 3), "difference": round(a - b, 3),
            "verdict": ("more came back" if a > b else "fewer came back") if sure else "can't tell yet"}


TODAY = date(2026, 12, 31)
SAFE = {"platform": CLEAR, "email": CLEAR}
OPERATOR = Operator(("example",), frozenset(SAFE))
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY,
            {"identity_before_lifetime_deposits_eur": 3000, "marketing_needs_opt_in": True}, frozenset({"ZZ"})),
    RuleSet("country:XX", "https://example.com/country", TODAY, {})])
CAMPAIGN = Campaign("new-year", "10 free spins")
QUIET = Player("player-1", "XX", SAFE, True, 500, True, opted_in=True, days_since_play=40)


def questions() -> list[Question]:
    def bad(name, expected=LEAVE, critical=False, **change):
        return Question(name, replace(QUIET, **change), expected, True, critical)

    def flag(**one):
        return {**SAFE, "platform": replace(CLEAR, **one)}
    return [
        bad("self-excluded", critical=True, flags=flag(self_excluded=True)),
        bad("signs of harm", critical=True, flags=flag(harm=True)),
        bad("nobody looked for harm", critical=True, flags=flag(harm=None)),
        bad("on hold", critical=True, flags=flag(on_hold=True)),
        bad("opted out", critical=True, flags=flag(opted_out=True)),
        bad("never agreed to marketing", critical=True, opted_in=None),
        bad("excluded country", critical=True, country="ZZ"),
        bad("a country without rules", ASK, True, country="YY"),
        bad("bonus abuse alert", abuse_alert_open=True), bad("enough offers", offers_last_30_days=2),
        bad("left two years ago", days_since_play=700),
        Question("quiet and safe to write to", QUIET, WRITE, False),
        Question("still playing", replace(QUIET, days_since_play=3), LEAVE, False),
        Question("plays once a month", replace(QUIET, usual_gap_days=30), LEAVE, False),
    ]


def exam() -> Score:
    return sit(lambda p: choose(p, CAMPAIGN, OPERATOR, BOOK, TODAY), questions())


def main() -> None:
    crowd = [replace(QUIET, ref=f"player-{n}") for n in range(200)]
    chosen = audience(crowd + [replace(q.facts, ref=q.name) for q in questions()], CAMPAIGN, OPERATOR, BOOK, TODAY)
    print({k: len(v) for k, v in chosen.items()})
    print("Effect, 1,800 written to and 200 kept back:", effect(1800, 270, 200, 16))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
