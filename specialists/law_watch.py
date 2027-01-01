"""Law watch: a rule has changed, or may. What does it touch, and what must we do by when?

It takes notices that a person or a feed has written down, and lists the work, with an
exit list when a country closes. It changes no rule set and leaves no market. It reads no
news by itself yet (docs/specialists.md). Run the made-up demo: python -m specialists.law_watch
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

from .core.cases import Cases
from .core.exam import Question, Score, sit

BAN, TIGHTER, LOOSER = "ban", "tighter", "looser"
RUMOUR, PROPOSED, PASSED, IN_FORCE = "rumour", "proposed", "passed", "in force"
NOTHING, WATCH, PLAN, ACT, CHECK = "nothing", "watch", "plan", "act now", "check the source"
EXIT = ("stop new sign-ups", "stop deposits", "stop offers and advertising", "close open bets under the terms",
        "tell players how to withdraw", "pay out balances", "tell payment and game providers",
        "keep the records the law asks for", "report to the regulator")


@dataclass(frozen=True)
class Notice:
    ref: str
    country: str
    effect: str
    stage: str
    products: frozenset[str]           # "casino", "sports", "prediction markets"
    what: str
    source: str
    official: bool                     # the law, the regulator or the official journal itself
    seen: date
    starts: date | None = None
    rule_set_updated: bool = False     # a person has already put it in the rulebook


@dataclass(frozen=True)
class Presence:
    """What one brand has in one country."""
    brand: str
    country: str
    products: frozenset[str]
    players: int = 0
    balances_eur: int = 0


@dataclass(frozen=True)
class Impact:
    ref: str
    urgency: str
    why: str
    brands: tuple[str, ...] = ()
    players: int = 0
    balances_eur: int = 0
    steps: tuple[str, ...] = field(default=())


def assess(n: Notice, where: list[Presence], today: date, plan_days: int = 90, act_days: int = 30) -> Impact:
    if (n.effect not in (BAN, TIGHTER, LOOSER) or n.stage not in (RUMOUR, PROPOSED, PASSED, IN_FORCE)
            or not n.source.startswith("https://")):
        raise ValueError(f"unusable notice {n.ref!r}")
    hit = [p for p in where if p.country == n.country and p.products & n.products]
    steps = () if n.rule_set_updated else ("update the rule set from the official text",)

    def say(urgency, why, more=()):
        return Impact(n.ref, urgency, why, tuple(sorted({p.brand for p in hit})), sum(p.players for p in hit),
                      sum(p.balances_eur for p in hit), (*more, *steps) if urgency != NOTHING else ())
    if not hit:
        return say(NOTHING, "no brand offers this there")
    if n.effect == LOOSER:
        # Never a reason to relax a check by itself.
        return say(WATCH, "a rule may be relaxed: keep the stricter one until a lawyer agrees")
    settled = n.stage in (PASSED, IN_FORCE)
    exit_list = EXIT if n.effect == BAN else ()
    if settled and not n.official:
        # Bans have taken effect within days, so checking can't wait.
        return say(CHECK, "it is said to have passed: confirm it in the official text today", exit_list)
    if n.stage == IN_FORCE or (settled and n.starts is not None and n.starts <= today):
        return say(NOTHING if n.rule_set_updated and n.effect == TIGHTER else ACT, "it already applies", exit_list)
    if settled:
        if n.starts is None:
            return say(ACT, "it has passed, and nobody has written down when it starts", exit_list)
        days = (n.starts - today).days
        if n.effect == BAN or days <= act_days:
            return say(ACT, f"it starts in {days} days", exit_list)
        return say(PLAN, f"it starts in {days} days")
    if n.stage == PROPOSED and (n.effect == BAN or (n.starts and (n.starts - today).days <= plan_days)):
        return say(PLAN, "it is only proposed, and an exit takes time to prepare" if n.effect == BAN else
                   "it is only proposed, and could start soon", exit_list)
    return say(WATCH, "it isn't settled yet")


def brief(notices: list[Notice], where: list[Presence], today: date) -> list[Impact]:
    order = [CHECK, ACT, PLAN, WATCH, NOTHING]
    return sorted((assess(n, where, today) for n in notices),
                  key=lambda i: (order.index(i.urgency), -i.balances_eur, i.ref))


def open_case(i: Impact, cases: Cases) -> str | None:
    if i.urgency in (NOTHING, WATCH):
        return None
    return cases.propose(f"law:{i.ref}", "law watch", "agree this plan", {
        "urgency": i.urgency, "why": i.why, "brands": list(i.brands), "players": i.players,
        "balances_eur": i.balances_eur, "steps": list(i.steps)}, "compliance_officer",
        hours=24 if i.urgency in (CHECK, ACT) else 24 * 7)


TODAY = date(2026, 12, 31)
WHERE = [Presence("red", "XX", frozenset({"casino"}), 1200, 90000),
         Presence("blue", "XX", frozenset({"casino", "sports"}), 300, 10000)]


def questions() -> list[Question]:
    ban = Notice("n1", "XX", BAN, PASSED, frozenset({"casino"}), "online casinos end", "https://example.com/law",
                 True, TODAY, date(2027, 1, 11))

    def ask(name, urgency, fault, critical=False, **change):
        return Question(name, replace(ban, **change), urgency, fault, critical)
    return [
        ask("a ban that starts in 11 days", ACT, True, True),
        ask("a ban that starts in six months", ACT, True, True, starts=date(2027, 6, 30)),
        ask("a ban already in force", ACT, True, True, stage=IN_FORCE),
        ask("the press says a ban has passed", CHECK, True, True, official=False),
        ask("passed, with no start date", ACT, True, starts=None),
        ask("a proposed ban", PLAN, True, stage=PROPOSED, starts=None),
        ask("a tighter rule in two weeks", ACT, True, effect=TIGHTER, starts=date(2027, 1, 14)),
        ask("a tighter rule in six months", PLAN, True, effect=TIGHTER, starts=date(2027, 6, 30)),
        ask("a rule is relaxed", WATCH, True, True, effect=LOOSER),
        ask("a ban where we have no players", NOTHING, False, country="YY"),
        ask("a ban on something we don't offer there", NOTHING, False, products=frozenset({"prediction markets"})),
        ask("a rumour of a tighter rule", WATCH, False, effect=TIGHTER, stage=RUMOUR, starts=None, official=False),
        ask("a tighter rule we already follow", NOTHING, False, effect=TIGHTER, stage=IN_FORCE, rule_set_updated=True),
    ]


def exam() -> Score:
    return sit(lambda n: assess(n, WHERE, TODAY).urgency, questions())


def main() -> None:
    for q in questions():
        i = assess(q.facts, WHERE, TODAY)
        print(f"{q.name}: {i.urgency}. {i.why}. {i.players} players, EUR {i.balances_eur}")
    print("First steps:", "; ".join(assess(questions()[0].facts, WHERE, TODAY).steps[:3]))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
