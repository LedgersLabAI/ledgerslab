"""The rules. The same facts always give the same decision, and no model is asked.

``clear`` means that no rule was met. It is not an approval and pays nothing.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, fields
from decimal import Decimal, InvalidOperation

from .records import LEVELS, OK, Payout, Report, is_sanctions
from .tracing import Trace

CLEAR, HOLD, ESCALATE = "clear", "hold", "escalate"
RISKY_SOURCES = ("mixer", "mixing", "tumbler", "darknet", "ransom", "hack", "theft", "stolen",
                 "exploit", "scam", "fraud", "terror", "abuse", "malware", "illicit", "privacy",
                 "special measures")
PROVIDERS = ("chainalysis", "arkham", "trm")


@dataclass(frozen=True)
class Policy:
    """What the compliance officer may set. The sanctions rules, and holding
    until every provider in use has answered, are not settings. Chainalysis is
    always in use; leaving another out is a choice that every case records."""
    hold_level: str = "high"
    source_check_usd: Decimal = Decimal(10000)
    min_explained_pct: int = 70
    providers: tuple[str, ...] = PROVIDERS

    def __post_init__(self):
        if self.hold_level not in ("low", "medium", "high"):
            raise ValueError("hold_level must be low, medium or high")
        if not self.source_check_usd.is_finite() or self.source_check_usd < 0:
            raise ValueError("source_check_usd must be zero or more")
        if type(self.min_explained_pct) is not int or not 0 <= self.min_explained_pct <= 100:
            raise ValueError("min_explained_pct must be a whole number from 0 to 100")
        if (type(self.providers) is not tuple or "chainalysis" not in self.providers
                or not all(name in PROVIDERS for name in self.providers)
                or len(set(self.providers)) != len(self.providers)):
            raise ValueError("providers must be chainalysis, alone or with arkham and trm, once each")

    @classmethod
    def load(cls, text: str) -> "Policy":
        """Read private settings. An unknown or malformed setting is refused."""
        data = json.loads(text)
        if not isinstance(data, dict) or set(data) - {f.name for f in fields(cls)}:
            raise ValueError("unknown setting in the screening policy")
        if "source_check_usd" in data:
            try:
                data["source_check_usd"] = Decimal(str(data["source_check_usd"]))
            except InvalidOperation:
                raise ValueError("source_check_usd must be a number") from None
        if "providers" in data:
            if not isinstance(data["providers"], list):
                raise ValueError("providers must be a list")
            data["providers"] = tuple(data["providers"])
        return cls(**data)


@dataclass(frozen=True)
class Reason:
    rule: str
    outcome: str
    text: str


@dataclass(frozen=True)
class Link:
    """Another customer who shares a wallet, an owner group or a payer."""
    customer: str
    how: str


def decide(policy: Policy, payout: Payout, reports: list[Report], traces: list[Trace],
           links: list[Link]) -> tuple[str, list[Reason]]:
    found: list[Reason] = []

    def add(rule, outcome, text):
        found.append(Reason(rule, outcome, text))

    answered = {r.provider: r for r in reports}
    for name in policy.providers:
        report = answered.get(name)
        if report is None or report.status != OK:
            add("WS-1", HOLD, f"{name} has no finished answer"
                + (f" ({report.detail})" if report and report.detail else ""))
    for report in reports:
        contact = [e for e in report.exposures if e.sanctions]
        if (any(e.direct is not False for e in contact)
                or is_sanctions(report.owner, report.owner_type)):
            add("WS-2", ESCALATE, f"{report.provider} reports sanctions exposure that is direct, "
                "or does not say that it is indirect")
        elif contact:
            add("WS-3", HOLD, f"{report.provider} reports indirect sanctions exposure")
        if report.status == OK and LEVELS.index(report.level) >= LEVELS.index(policy.hold_level):
            add("WS-4", HOLD, f"{report.provider} rates the wallet {report.level}")
    for t in traces:
        if t.failed:
            add("WS-1", HOLD, "the trace could not be finished")
        if any(is_sanctions(*origin) for origin in t.origins):
            add("WS-5", ESCALATE, "the trace reaches a sanctioned source")
        risky = sorted({name for name, kind in t.origins
                        if any(word in f"{name} {kind}".lower() for word in RISKY_SOURCES)})
        if risky:
            add("WS-8", HOLD, "the trace reaches a high-risk source: " + ", ".join(risky))
    if not traces:  # without a trace, the providers' own view of the sources has to do
        for report in reports:
            names = [e.category for e in report.exposures] + [report.owner or "", report.owner_type or ""]
            risky = sorted({n for n in names if any(word in n.lower() for word in RISKY_SOURCES)})
            if risky:
                add("WS-8", HOLD, f"{report.provider} reports a high-risk source: " + ", ".join(risky))
    if payout.usd >= policy.source_check_usd:
        if not traces:
            add("WS-6", HOLD, "no source of funds trace for a withdrawal of this size")
        for t in traces:
            if t.explained * 100 < policy.min_explained_pct:
                add("WS-6", HOLD, f"only {float(t.explained * 100):.0f}% of the money in "
                    f"{t.address} has a known source")
            elif t.cut_short:
                add("WS-6", HOLD, "the trace met a wallet with too many payments to read them all")
    if links:
        people = len({link.customer for link in links})
        add("WS-7", HOLD, f"wallets are shared with {people} other customer"
            + ("s" if people != 1 else ""))
    outcomes = {r.outcome for r in found}
    return (ESCALATE if ESCALATE in outcomes else HOLD if HOLD in outcomes else CLEAR), found
