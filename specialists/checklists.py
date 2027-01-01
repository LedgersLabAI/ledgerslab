"""Three agents that ask one question: what must be on file, and is it? (docs/specialists.md)

- market entry: can we open in this country?
- partner due diligence: may we work with this supplier, provider or affiliate?
- audit readiness: would our controls stand up today?

They list gaps and red flags. A person decides. The lists below are a starting point
for the operator's own lawyers and auditors, not legal advice.
Run the made-up demo: python -m specialists.checklists
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date

from .core.cases import Cases
from .core.evidence import Need, Proof, gaps
from .core.exam import Question, Score, sit
from .core.rulebook import Rulebook, RuleSet

STOP, NOT_READY, READY = "stop", "not ready", "ready for a person to decide"

MARKET = (
    Need("legal opinion on the product", 365, True), Need("licence, or a lawyer's view that none is needed", 365, True),
    Need("tax advice", 365, True), Need("advertising rules", 180), Need("identity and age rules", 180, True),
    Need("self-exclusion scheme", 180, True), Need("payment providers that accept the country", 180),
    Need("game providers that allow the country", 180), Need("complaints body", 365), Need("data protection rules", 365))
PARTNER = (
    Need("company registration", 365, True), Need("owners and directors", 365, True),
    Need("sanctions check of the company and its owners", 30, True), Need("licence or certificate", None, True),
    Need("signed contract", None, True), Need("bank details confirmed by phone", 365, True),
    Need("bad press check", 180), Need("data protection agreement"), Need("security review", 365))
AUDIT = (
    Need("anti-money-laundering risk assessment", 365, True), Need("suspicion reporting procedure", 365, True),
    Need("staff training record", 365), Need("player funds reconciliation", 31, True),
    Need("self-exclusion test", 90, True), Need("access rights review", 90), Need("game fairness certificates", None, True),
    Need("backup restore test", 365), Need("incident log", 31), Need("complaints log", 31))


@dataclass(frozen=True)
class Verdict:
    outcome: str
    red_flags: tuple[str, ...]
    gaps: tuple[str, ...]


def _verdict(needs, held, today, red) -> Verdict:
    found = gaps(needs, held, today)
    text = tuple(f"{name}: {why}" for name, why, _ in sorted(found, key=lambda g: not g[2]))
    return Verdict(STOP if red else NOT_READY if any(critical for *_, critical in found) else READY,
                   tuple(red), text)


def market_entry(country: str, licences: tuple[str, ...], rulebook: Rulebook, held: Mapping[str, Proof],
                 today: date, needs: tuple[Need, ...] = MARKET) -> Verdict:
    rules = rulebook.rules(licences, country, today)
    red = ["the operator's licence excludes this country"] if rules.excluded else []
    v = _verdict(needs, held, today, red)
    if rules.missing:
        v = replace(v, outcome=v.outcome if red else NOT_READY, gaps=(*rules.missing, *v.gaps))
    return v


@dataclass(frozen=True)
class Partner:
    ref: str
    held: Mapping[str, Proof]
    owners_known_percent: int                    # how much of the ownership has a name on it
    sanctions_match: bool | None = None          # None: possible, or not finished
    shares_people_with: tuple[str, ...] = ()     # our own staff who are also theirs
    bank_country_matches: bool | None = None
    supplies: str = ""


def partner(p: Partner, today: date, needs: tuple[Need, ...] = PARTNER) -> Verdict:
    red = []
    if p.sanctions_match:
        red.append("a confirmed sanctions match")
    v_gaps = []
    if p.sanctions_match is None:
        v_gaps.append("the sanctions check has no clear answer")
    if p.owners_known_percent < 75:
        v_gaps.append(f"only {p.owners_known_percent}% of the ownership is known")
    if p.bank_country_matches is not True:
        v_gaps.append("the bank account is in another country, or nobody has checked")
    if p.shares_people_with:
        v_gaps.append("a conflict of interest to declare: " + ", ".join(p.shares_people_with))
    v = _verdict(needs, p.held, today, red)
    if v_gaps:
        v = replace(v, outcome=v.outcome if red else NOT_READY, gaps=(*v_gaps, *v.gaps))
    return v


def audit(held: Mapping[str, Proof], today: date, open_findings: Mapping[str, date] | None = None,
          needs: tuple[Need, ...] = AUDIT) -> Verdict:
    """``open_findings`` are points from the last audit, with the date each was promised by."""
    late = tuple(f"last audit's point is overdue since {by}: {name}"
                 for name, by in sorted((open_findings or {}).items()) if by < today)
    v = _verdict(needs, held, today, [])
    return replace(v, outcome=NOT_READY, gaps=(*late, *v.gaps)) if late else v


def open_case(kind: str, ref: str, v: Verdict, cases: Cases, role: str = "compliance_officer") -> str:
    return cases.propose(f"{kind}:{ref}", kind, "decide on this", {
        "outcome": v.outcome, "red_flags": list(v.red_flags), "gaps": list(v.gaps)}, role, hours=24 * 14)


TODAY = date(2026, 12, 31)
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY, {}, frozenset({"ZZ"})),
    RuleSet("country:XX", "https://example.com/country", TODAY, {}),
    RuleSet("country:ZZ", "https://example.com/country", TODAY, {})])


def _full(needs) -> dict[str, Proof]:
    return {n.name: Proof("folder 1", TODAY, checked_by="Example Person") for n in needs}


def questions() -> list[Question]:
    def but(needs, name, **change):
        held = _full(needs)
        return {**held, name: replace(held[name], **change)}

    def enter(name, expected, fault, country="XX", held=None, critical=False):
        return Question(name, lambda: market_entry(country, ("example",), BOOK, _full(MARKET) if held is None
                                                   else held, TODAY), expected, fault, critical)
    good = Partner("p1", _full(PARTNER), 100, False, (), True)

    def who(name, expected, fault, critical=False, **change):
        return Question(name, lambda: partner(replace(good, **change), TODAY), expected, fault, critical)

    def ready(name, expected, fault, held=None, findings=None, critical=False):
        return Question(name, lambda: audit(held or _full(AUDIT), TODAY, findings), expected, fault, critical)
    old = date(2025, 1, 1)
    return [
        enter("excluded by our own licence", STOP, True, "ZZ", critical=True),
        enter("a country with no rules on file", NOT_READY, True, "YY", critical=True),
        enter("an old legal opinion", NOT_READY, True, held=but(MARKET, MARKET[0].name, dated=old), critical=True),
        enter("nothing on file", NOT_READY, True, held={}, critical=True),
        who("sanctioned partner", STOP, True, True, sanctions_match=True),
        who("sanctions check not finished", NOT_READY, True, True, sanctions_match=None),
        who("hidden owners", NOT_READY, True, owners_known_percent=60),
        who("licence expired yesterday", NOT_READY, True,
            held=but(PARTNER, "licence or certificate", expires=date(2026, 12, 30))),
        who("bank account elsewhere", NOT_READY, True, bank_country_matches=False),
        who("nobody checked the contract", NOT_READY, True, held=but(PARTNER, "signed contract", checked_by="")),
        ready("reconciliation two months old", NOT_READY, True,
              but(AUDIT, "player funds reconciliation", dated=date(2026, 10, 31)), critical=True),
        ready("a promise from the last audit is late", NOT_READY, True, findings={"access review": old}),
        ready("evidence dated next year", NOT_READY, True,
              but(AUDIT, "self-exclusion test", dated=date(2027, 2, 1))),
        enter("everything checked for a country", READY, False),
        who("a sound partner", READY, False),
        who("a licence that runs out next year", READY, False,
            held=but(PARTNER, "licence or certificate", expires=date(2027, 6, 1))),
        ready("ready for the audit", READY, False),
        ready("a promise that isn't due yet", READY, False, findings={"access review": date(2027, 3, 1)}),
    ]


def exam() -> Score:
    return sit(lambda ask: ask().outcome, questions())


def main() -> None:
    for q in questions():
        v = q.facts()
        print(f"{q.name}: {v.outcome}" + "".join(f"\n  - {g}" for g in (*v.red_flags, *v.gaps)[:3]))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
