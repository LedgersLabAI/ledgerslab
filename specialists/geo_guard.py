"""Blocked-country guard: could someone in a banned place sign up, pay or play?

It checks one step at a time and says allow, refuse or ask a person. It also looks back
for people who got through. It follows nobody and closes no account (docs/specialists.md).
Run the made-up demo: python -m specialists.geo_guard
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.rulebook import Rulebook, RuleSet

ALLOW, REFUSE, ASK = "allow", "refuse", "ask a person"
SIGN_UP, PAY, PLAY, WITHDRAW = "sign up", "pay in", "play", "withdraw"


@dataclass(frozen=True)
class Step:
    """One step by one person. A place is a country, or a country and a region such as US-NY.

    None or a blank means that the signal didn't answer. ``hidden`` is a VPN, proxy or similar."""
    ref: str
    step: str
    network: str | None
    hidden: bool | None = False
    address: str | None = None      # where they say they live
    document: str | None = None     # who issued their identity document
    payment: str | None = None      # where the card or bank is
    device: str | None = None       # the device's own location, if they shared it


PLACE = re.compile(r"[A-Z]{2}(-[A-Z0-9]{1,3})?")


def _country(place: str) -> str:
    return place.split("-", 1)[0]


def decide(s: Step, licences: tuple[str, ...], rulebook: Rulebook, today: date,
           also_blocked: frozenset[str] = frozenset()) -> tuple[str, tuple[str, ...]]:
    """``also_blocked`` is the operator's own list, with countries or single regions."""
    if s.step not in (SIGN_UP, PAY, PLAY, WITHDRAW):
        raise ValueError("unknown step")
    if not all(PLACE.fullmatch(b) for b in also_blocked):
        raise ValueError("a blocked place is a country code, or a country and a region")
    where = {"network": s.network, "device": s.device, "address": s.address, "payment": s.payment,
             "document": s.document}
    said = {name: place for name, place in where.items() if place and place.strip()}
    known = {name: place for name, place in said.items() if PLACE.fullmatch(place)}

    def blocked(place):
        country = _country(place)
        return (place in also_blocked or country in also_blocked
                or rulebook.rules(licences, country, today).excluded)
    here = [f"the {n} is in {p}" for n, p in known.items() if n != "document" and blocked(p)]
    regions = {b for b in also_blocked if "-" in b}
    unclear = [f"the {n} says only {p}, and part of it is blocked" for n, p in known.items()
               if n != "document" and "-" not in p and any(_country(r) == p for r in regions)]
    unclear += [f"the {n} gives a place that can't be read" for n in said if n not in known]
    if s.step == WITHDRAW:
        # Their own money. Refusing it is a decision for a person, never for this check.
        return (ASK, tuple(here + unclear)) if here or unclear else (ALLOW, ())
    if here:
        return REFUSE, tuple(here)
    doubts = list(unclear)
    if "network" not in said:
        doubts.append("the network's country is not known")
    if s.hidden is not False:
        doubts.append("the connection hides its place" if s.hidden else "nobody checked for a hidden connection")
    if "document" in known and blocked(s.document):
        # A passport from a blocked country doesn't mean that the person lives there.
        doubts.append(f"the document is from {s.document}: confirm where they live")
    if len({_country(known[n]) for n in ("network", "device", "address") if n in known}) > 1:
        doubts.append("the network, device and address name different countries")
    for country in sorted({_country(p) for n, p in known.items() if n != "document"}):
        doubts += rulebook.rules(licences, country, today).missing
    return (ASK, tuple(dict.fromkeys(doubts))) if doubts else (ALLOW, ())


def got_through(done: list[Step], licences: tuple[str, ...], rulebook: Rulebook, today: date,
                also_blocked: frozenset[str] = frozenset()) -> list[tuple[str, str, tuple[str, ...]]]:
    """Steps that went ahead and shouldn't have. This is the proof a regulator asks for."""
    return [(s.ref, s.step, why) for s in done if s.step != WITHDRAW
            for outcome, why in [decide(s, licences, rulebook, today, also_blocked)] if outcome == REFUSE]


def record(s: Step, outcome: str, why: tuple[str, ...], cases: Cases) -> str | None:
    """Keep the answer and the reasons, and ask a person where it wasn't clear."""
    cases.note(s.ref, "geo guard", {"step": s.step, "outcome": outcome, "why": list(why)})
    return cases.propose(s.ref, "geo guard", f"decide whether this person may {s.step}", {
        "why": list(why)}, "compliance_officer", hours=48) if outcome == ASK else None


TODAY = date(2026, 12, 31)
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY, {}, frozenset({"ZZ", "US"})),
    RuleSet("country:XX", "https://example.com/country", TODAY, {}),
    RuleSet("country:WW", "https://example.com/country", TODAY, {})])
OWN = frozenset({"WW-AB"})


def questions() -> list[Question]:
    good = Step("player-1", PLAY, "XX", address="XX", payment="XX", document="XX", device="XX")

    def ask(name, outcome, fault, critical=False, **change):
        return Question(name, replace(good, **change), outcome, fault, critical)
    return [
        ask("plays from a banned country", REFUSE, True, True, network="ZZ"),
        ask("the device is in a banned country", REFUSE, True, True, device="ZZ"),
        ask("pays with a card from a banned country", REFUSE, True, True, step=PAY, payment="ZZ"),
        ask("lives in a banned country", REFUSE, True, True, step=SIGN_UP, address="ZZ"),
        ask("a territory of a banned country", REFUSE, True, True, network="PR"),
        ask("a banned region", REFUSE, True, True, network="WW-AB", device=None, address=None),
        ask("a country with a banned region, region unknown", ASK, True, network="WW", device=None, address=None),
        ask("behind a VPN", ASK, True, True, hidden=True),
        ask("nobody checked for a VPN", ASK, True, hidden=None),
        ask("no network country", ASK, True, network=None),
        ask("every signal is blank", ASK, True, True, network="", device="", address="", payment="", document=""),
        ask("the network's country is a space", ASK, True, True, network=" "),
        ask("a banned country in small letters", ASK, True, True, device="zz"),
        ask("withdraws, with a place that can't be read", ASK, True, step=WITHDRAW, network="Zedland"),
        ask("a country without rules", ASK, True, network="YY", device="YY", address="YY", payment="YY"),
        ask("signals disagree", ASK, True, network="WW-CD"),
        ask("passport from a banned country, lives elsewhere", ASK, True, document="ZZ"),
        ask("withdraws from a banned country", ASK, True, step=WITHDRAW, network="ZZ"),
        ask("an ordinary player", ALLOW, False), ask("an ordinary withdrawal", ALLOW, False, step=WITHDRAW),
        ask("a region that isn't banned", ALLOW, False, network="WW-CD", device="WW-CD", address="WW-CD"),
        ask("no device location shared", ALLOW, False, device=None),
    ]


def exam() -> Score:
    return sit(lambda s: decide(s, ("example",), BOOK, TODAY, OWN)[0], questions())


def main() -> None:
    for q in questions():
        outcome, why = decide(q.facts, ("example",), BOOK, TODAY, OWN)
        print(f"{q.name}: {outcome}" + "".join(f"\n  - {w}" for w in why))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
