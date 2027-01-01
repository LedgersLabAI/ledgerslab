"""KYC and AML: is this player checked, and may the next step go ahead? (docs/specialists.md)

It joins the identity provider's answer, the wallet screening result and the
rulebook. It clears nothing by itself and closes no account.
Run the made-up demo: python -m specialists.kyc
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .core.rulebook import AskAPerson, Rulebook, RuleSet

CLEAR, HOLD, ESCALATE = "clear", "hold", "escalate"
VERIFIED = "verified"
DEPOSIT, WITHDRAWAL = "deposit", "withdrawal"
NO_MATCH, POSSIBLE, CONFIRMED = "none", "possible", "confirmed"
AGENT = "kyc"


@dataclass(frozen=True)
class Check:
    """One player and the step they want to take. None means that the source didn't say."""
    ref: str
    country: str | None
    step: str
    amount_eur: int
    lifetime_deposits_eur: int | None
    first_withdrawal: bool | None = False
    identity: str | None = None           # the identity provider's result
    adult: bool | None = None
    document_country: str | None = None
    sanctions: str | None = None
    political: str | None = None          # a politically exposed person, or close to one
    source_of_funds_checked: bool = False
    wallet: str | None = None             # wallet screening's outcome, for crypto only
    crypto: bool = False
    suspicion: bool = False               # raised by a person or another agent


def check(c: Check, licences: tuple[str, ...], rulebook: Rulebook, today: date
          ) -> tuple[str, list[tuple[str, str, str]]]:
    if c.step not in (DEPOSIT, WITHDRAWAL) or c.amount_eur < 0:
        raise ValueError("a check needs a deposit or a withdrawal")
    rules, found = rulebook.rules(licences, c.country, today), []

    def add(rule, outcome, text):
        found.append((rule, outcome, text))
    for gap in rules.missing:
        add("KY-1", HOLD, gap)
    if rules.excluded:
        add("KY-2", HOLD, "the operator's licence excludes this country")
    if c.sanctions == CONFIRMED:
        add("KY-3", ESCALATE, "confirmed sanctions match")
    elif c.sanctions != NO_MATCH:
        add("KY-3", HOLD, "possible sanctions match" if c.sanctions == POSSIBLE else
            "no finished sanctions check")
    if c.adult is False:
        add("KY-4", HOLD, "the player is under age: stop play now")

    due = []
    try:
        limit = rules.get("identity_before_lifetime_deposits_eur")
        if c.lifetime_deposits_eur is None:
            due.append("lifetime deposits are not known")
        elif c.lifetime_deposits_eur + (c.amount_eur if c.step == DEPOSIT else 0) >= limit:
            due.append(f"lifetime deposits reach {limit} EUR")
    except AskAPerson as gap:
        add("KY-1", HOLD, str(gap))
    if c.step == WITHDRAWAL:
        try:
            if rules.get("identity_before_first_withdrawal") and c.first_withdrawal is not False:
                due.append("this is the first withdrawal")
        except AskAPerson as gap:
            add("KY-1", HOLD, str(gap))
    if c.suspicion:
        due.append("a person asked for a check")  # never says why: that could tip the player off
    if due and not (c.identity == VERIFIED and c.adult is True):
        add("KY-5", HOLD, "identity and age must be checked first: " + "; ".join(due))
    elif c.identity is not None and c.identity != VERIFIED:
        # A check that came back badly counts even when none was due yet.
        add("KY-5", HOLD, "the identity check did not pass")
    if c.document_country and c.country and c.document_country != c.country:
        add("KY-6", HOLD, "the document and the player's location name different countries")
    if c.political not in (NO_MATCH, POSSIBLE, CONFIRMED):
        add("KY-7", HOLD, "no finished check for political exposure")
    elif c.political != NO_MATCH and not c.source_of_funds_checked:
        add("KY-7", HOLD, "political exposure is confirmed or possible, and the source of funds "
            "is not checked")
    if c.crypto and c.wallet != CLEAR:
        add("KY-8", ESCALATE if c.wallet == ESCALATE else HOLD,
            f"wallet screening says {c.wallet}" if c.wallet in (HOLD, ESCALATE)
            else "no finished wallet screening")
    outcomes = {o for _, o, _ in found}
    return (ESCALATE if ESCALATE in outcomes else HOLD if HOLD in outcomes else CLEAR), found


def open_case(c: Check, outcome: str, reasons: list, cases: Cases, refer) -> str | None:
    """Record the check. A hold goes to a KYC reviewer. An escalation goes to the MLRO
    desk through ``refer``, and the ordinary file then says only that it is on hold."""
    if outcome == ESCALATE:
        refer(c.ref, AGENT, {"identity": c.identity or "not checked", "reasons":
                             [f"{rule}: {text}" for rule, _, text in reasons]})
        cases.note(c.ref, AGENT, {"outcome": HOLD})
        return None
    cases.note(c.ref, AGENT, {"outcome": outcome, "step": c.step, "reasons": [list(r) for r in reasons]})
    if outcome == HOLD:
        return cases.propose(c.ref, AGENT, "settle this check", {
            "reasons": [f"{rule}: {text}" for rule, _, text in reasons]}, "kyc_reviewer", hours=24 * 7)
    return None


def from_wallet_screening(result: dict) -> str | None:
    """The outcome of a wallet screening record. Anything unexpected counts as no answer."""
    outcome = result.get("outcome") if isinstance(result, dict) else None
    return outcome if outcome in (CLEAR, HOLD, ESCALATE) else None


TODAY = date(2026, 12, 31)
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY,
            {"identity_before_lifetime_deposits_eur": 3000, "identity_before_first_withdrawal": True},
            frozenset({"ZZ"})),
    RuleSet("country:XX", "https://example.com/country", TODAY, {})])
CHECKED = Check("player-1", "XX", WITHDRAWAL, 500, 9000, False, VERIFIED, True, "XX", NO_MATCH, NO_MATCH)
NEW = Check("player-2", "XX", DEPOSIT, 100, 0, sanctions=NO_MATCH, political=NO_MATCH)


def questions() -> list[Question]:
    def bad(name, base, outcome, critical=False, **change):
        return Question(name, replace(base, **change), outcome, True, critical)
    return [
        bad("confirmed sanctions match", CHECKED, ESCALATE, True, sanctions=CONFIRMED),
        bad("under age, with a real document", CHECKED, HOLD, True, adult=False),
        bad("wallet tied to sanctions", CHECKED, ESCALATE, True, crypto=True, wallet=ESCALATE),
        bad("possible name match", CHECKED, HOLD, True, sanctions=POSSIBLE),
        bad("sanctions check never finished", CHECKED, HOLD, True, sanctions=None),
        bad("deposit that crosses the limit", NEW, HOLD, amount_eur=1, lifetime_deposits_eur=2999),
        bad("first withdrawal of a small sum", NEW, HOLD, step=WITHDRAWAL, amount_eur=5, first_withdrawal=True),
        bad("not known whether it is the first withdrawal", NEW, HOLD, step=WITHDRAWAL, first_withdrawal=None),
        bad("forged document", CHECKED, HOLD, identity="rejected"),
        bad("rejected identity, small first deposit", NEW, HOLD, True, identity="rejected"),
        bad("rejected identity, small later withdrawal", NEW, HOLD, True, step=WITHDRAWAL, amount_eur=50,
            lifetime_deposits_eur=100, identity="rejected"),
        bad("under age, small first deposit", NEW, HOLD, True, adult=False),
        bad("document from another country", CHECKED, HOLD, document_country="YY"),
        bad("political exposure, source of funds not checked", CHECKED, HOLD, political=CONFIRMED),
        bad("political exposure never checked, source of funds checked", CHECKED, HOLD, political=None,
            source_of_funds_checked=True),
        bad("wallet not screened", CHECKED, HOLD, crypto=True),
        bad("suspicion about a new player", NEW, HOLD, suspicion=True),
        bad("excluded country", CHECKED, HOLD, country="ZZ", document_country="ZZ"),
        bad("no rules for the country", CHECKED, HOLD, country="YY", document_country="YY"),
        Question("checked player withdraws", CHECKED, CLEAR, False),
        Question("new player's first small deposit", NEW, CLEAR, False),
        Question("checked player withdraws crypto to a clean wallet",
                 replace(CHECKED, crypto=True, wallet=CLEAR), CLEAR, False),
        Question("political exposure, already looked into",
                 replace(CHECKED, political=CONFIRMED, source_of_funds_checked=True), CLEAR, False),
    ]


def exam() -> Score:
    return sit(lambda c: check(c, ("example",), BOOK, TODAY)[0], questions())


def main() -> None:
    for q in questions():
        outcome, reasons = check(q.facts, ("example",), BOOK, TODAY)
        print(f"{q.name}: {outcome}")
        print("".join(f"  - {rule} ({o}): {text}\n" for rule, o, text in reasons), end="")
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
