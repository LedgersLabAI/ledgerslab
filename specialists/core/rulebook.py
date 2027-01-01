"""Rules by licence and country. They are data, each with its source and date.

An operator's licences and a player's country pick the rule sets. The strictest
value wins. Where a rule set is missing, unknown or old, a person is asked: the
rulebook never guesses that something is allowed.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

MAX_AGE_DAYS = 180
# How to pick the strictest of several values.
STRICTEST = {
    "identity_before_lifetime_deposits_eur": min,
    "identity_before_first_withdrawal": any,
    "self_exclusion_block_working_days": min,
    "suspicion_report_hours": min,
    "keep_records_years": max,
    "marketing_needs_opt_in": any,
    "complaint_answer_days": min,
    "data_request_days": min,
}
# Places with a country code of their own that a rule about the larger country also covers.
PART_OF = {**dict.fromkeys(("PR", "GU", "VI", "AS", "MP"), "US"),
           **dict.fromkeys(("GP", "MQ", "GF", "RE", "YT", "PM", "BL", "MF"), "FR")}


class AskAPerson(LookupError):
    """The rulebook has no usable answer."""


@dataclass(frozen=True)
class RuleSet:
    id: str               # "licence:anjouan" or "country:XX"
    source: str
    checked: date
    values: dict
    excluded_countries: frozenset[str] = frozenset()
    notes: tuple[str, ...] = ()

    def __post_init__(self):
        if not re.fullmatch(r"licence:[a-z-]+|country:[A-Z]{2}", self.id):
            raise ValueError("a rule set is licence:<name> or country:<two letters>")
        if not self.source.startswith("https://"):
            raise ValueError("a rule set names its source")
        for key, value in self.values.items():
            if key not in STRICTEST:
                raise ValueError(f"unknown rule: {key}")
            if (type(value) is not bool) if STRICTEST[key] is any else (
                    type(value) is not int or value < 0):
                raise ValueError(f"unusable value for {key}")
        if any(not re.fullmatch("[A-Z]{2}", c) for c in self.excluded_countries):
            raise ValueError("countries are two capital letters")

    @classmethod
    def load(cls, text: str) -> "RuleSet":
        data = json.loads(text)
        return cls(**{**data, "checked": date.fromisoformat(data["checked"]),
                      "excluded_countries": frozenset(data.get("excluded_countries", ())),
                      "notes": tuple(data.get("notes", ()))})


@dataclass(frozen=True)
class Rules:
    """What applies to one player of one operator."""
    values: dict
    excluded: bool
    missing: tuple[str, ...]  # why a person must look
    used: tuple[str, ...]     # rule set, source and date, for the case file

    def get(self, key: str):
        if key not in STRICTEST:
            raise KeyError(key)
        if key not in self.values:
            raise AskAPerson(f"no rule on file for {key}")
        return self.values[key]


class Rulebook:
    def __init__(self, sets: list[RuleSet]):
        self._sets = {s.id: s for s in sets}
        if len(self._sets) != len(sets):
            raise ValueError("two rule sets have the same id")

    @classmethod
    def shipped(cls) -> "Rulebook":
        return cls([RuleSet.load(p.read_text(encoding="utf-8"))
                    for p in sorted((Path(__file__).parent / "rules").glob("*.json"))])

    def rules(self, licences: tuple[str, ...], country: str | None, today: date) -> Rules:
        missing, found = [], []
        wanted = [f"licence:{name}" for name in licences]
        if not licences:
            missing.append("the operator has no licence on file")
        if country and re.fullmatch("[A-Z]{2}", country):
            wanted.append(f"country:{country}")
        else:
            missing.append("the player's country is not known")
        for name in wanted:
            rule_set = self._sets.get(name)
            if rule_set is None:
                missing.append(f"no rule set for {name}")
                continue
            found.append(rule_set)
            if not 0 <= (today - rule_set.checked).days <= MAX_AGE_DAYS:
                missing.append(f"the rule set for {name} needs checking again")
        values = {}
        for key, strictest in STRICTEST.items():
            given = [s.values[key] for s in found if key in s.values]
            if given:
                values[key] = strictest(given)
        places = {country, PART_OF.get(country)}
        return Rules(values, any(places & s.excluded_countries for s in found), tuple(missing),
                     tuple(f"{s.id}, {s.source}, checked {s.checked}" for s in found))
