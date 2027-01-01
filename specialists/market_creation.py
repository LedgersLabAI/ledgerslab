"""Market creation: turn a news story into a prediction market with exact rules.

It fills in a fixed form from a story that has already been broken into parts, checks it
and asks a person. It publishes nothing. Reading raw news needs a model, and that isn't
built (docs/specialists.md). Run the made-up demo: python -m specialists.market_creation
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date

from .core.cases import Cases, Recheck
from .core.exam import Question, Score, sit
from .core.rulebook import Rulebook, RuleSet
from .market_rules import Outcome, Rules, gaps
from .settlement import Terms

# Never offered. An operator can add to this list and can't take from it.
BANNED = {
    "death or injury": r"\b(?:die[sd]?|dead|death|kill\w*|surviv\w*|injur\w*|hospital\w*|cancer|overdos\w*)\b",
    "violence, war or terror": r"\b(?:attack\w*|assassin\w*|shoot\w*|bomb\w*|terror\w*|war|invade\w*|invasion|riot\w*|"
                               r"hostage\w*|murder\w*|kidnap\w*)\b",
    "suicide or self-harm": r"\b(?:suicid\w*|self.?harm\w*)\b",
    "a child": r"\b(?:child|children|minors?|schoolboy|schoolgirl|teenager\w*|under.?1[0-8])\b",
    "sexual or private life": r"\b(?:sex\w*|affair|pregnan\w*|divorc\w*)\b",
}
VAGUE = r"\b(?:soon|major|significant\w*|popular|successful\w*|big|huge|better|worse|likely|widely|around|about)\b"


@dataclass(frozen=True)
class Story:
    """A story in parts. ``outlets`` maps each outlet that ran it to who owns it."""
    ref: str
    subject: str                      # "the example bill"
    event: str                        # "be passed by parliament", said so that yes or no answers it
    by: date                          # the last day it can happen and still count
    result_by: date                   # the last day by which the sources will have said
    topic: str
    outlets: Mapping[str, str]
    sources: Mapping[str, str]        # who will decide, and who runs each of them
    can_cause_it: tuple[str, ...] | None = None   # people who could bring it about alone; None: not looked at


@dataclass(frozen=True)
class Draft:
    ref: str
    question: str
    rules: str
    topic: str
    closes: date
    terms: Terms
    problems: tuple[tuple[str, str], ...]


def hour(day: date) -> int:
    return day.toordinal() * 24


def _owners(run_by: Mapping[str, str]) -> int:
    """How many different owners are named. A blank isn't one."""
    return len({owner.strip() for owner in run_by.values()} - {""})


def draft(s: Story, countries: tuple[str, ...], licences: tuple[str, ...], rulebook: Rulebook, today: date,
          topics_allowed: Mapping[str, frozenset[str]], open_questions: frozenset[str] = frozenset(),
          also_banned: Mapping[str, str] | None = None) -> Draft:
    """``topics_allowed`` maps each country to the topics its rules allow, as written down by a person."""
    question = f"Will {s.subject.strip()} {s.event.strip()} by the end of {s.by.isoformat()} (UTC)?"
    names = sorted(s.sources)
    rules = (f"Yes if {' and '.join(names) or '[no source]'} say that it happened by the end of {s.by.isoformat()} "
             f"(UTC). Otherwise no. If they disagree, or say nothing by {s.result_by.isoformat()}, a person decides "
             "under the published dispute rules. If it is cancelled, postponed past that day or can no longer "
             "happen, the answer is no. A correction by a source counts until the dispute period ends.")
    out: list[tuple[str, str]] = []
    text = f"{s.subject} {s.event} {s.topic}".lower()
    for name, words in {**(also_banned or {}), **BANNED}.items():
        if re.search(words, text):
            out.append(("MC-1", f"banned topic: {name}"))
    if s.can_cause_it is None:
        out.append(("MC-2", "nobody has asked who could bring this about alone"))
    elif s.can_cause_it:
        out.append(("MC-2", "one person could bring this about: " + ", ".join(s.can_cause_it)))
    vague = sorted(set(re.findall(VAGUE, f"{s.subject} {s.event}".lower())))
    if vague:
        out.append(("MC-3", "words that two people could read differently: " + ", ".join(vague)))
    if _owners(s.sources) < 2:
        out.append(("MC-4", "fewer than two independent sources would decide it"))
    if not today < s.by <= s.result_by:
        out.append(("MC-5", "the dates are past or out of order"))
    if _owners(s.outlets) < 2:
        out.append(("MC-6", "only one independent outlet reports the story"))
    if not countries:
        out.append(("MC-7", "no country was chosen"))
    for country in countries:
        found = rulebook.rules(licences, country, today)
        if found.excluded:
            out.append(("MC-7", f"{country}: the operator's licence excludes it"))
        elif found.missing:
            out.append(("MC-7", f"{country}: {'; '.join(found.missing)}"))
        elif s.topic not in topics_allowed.get(country, frozenset()):
            out.append(("MC-7", f"{country}: nobody has written down that {s.topic} markets are allowed"))
    if question.lower() in {q.lower() for q in open_questions}:
        out.append(("MC-8", "this market is already open"))
    # The same check that any other market gets before it opens.
    out += [("MC-9", gap) for rule, gap in gaps(Rules(s.ref, question, rules, (Outcome("yes"), Outcome("no")),
                                                      tuple(s.sources))) if rule != "MR-8" or s.sources]
    terms = Terms(s.ref, question, frozenset({"yes", "no"}), frozenset(s.sources), hour(today),
                  hour(s.result_by) + 24)
    return Draft(s.ref, question, rules, s.topic, s.by, terms, tuple(out))


def open_case(d: Draft, cases: Cases) -> str | None:
    """Ask for approval. A banned topic is recorded and never offered for approval."""
    if any(rule == "MC-1" for rule, _ in d.problems):
        cases.note(f"market:{d.ref}", "market creation", {"dropped": [list(p) for p in d.problems]})
        return None
    return cases.propose(f"market:{d.ref}", "market creation", "publish this market", {
        "question": d.question, "rules": d.rules, "closes": d.closes.isoformat(),
        "problems": [list(p) for p in d.problems]}, "markets_lead", hours=24)


def recheck(again: Callable[[], Draft]) -> Recheck:
    """For ``Cases.decide``: ``again`` drafts the market once more from fresh facts."""
    def check(proposal: dict) -> list[str]:
        d = again()
        same = d.question == proposal["details"]["question"] and d.rules == proposal["details"]["rules"]
        return [text for _, text in d.problems] + ([] if same else ["the question or its rules have changed"])
    return check


TODAY = date(2026, 12, 31)
BOOK = Rulebook([
    RuleSet("licence:example", "https://example.com/licence", TODAY, {}, frozenset({"ZZ"})),
    RuleSet("country:XX", "https://example.com/country", TODAY, {}),
    RuleSet("country:ZZ", "https://example.com/country", TODAY, {})])
STORY = Story("bill", "the example bill", "be passed by parliament", date(2027, 3, 31), date(2027, 4, 7), "politics",
              {"paper one": "group one", "paper two": "group two"},
              {"the official register": "the state", "news agency": "agency group"}, ())
ALLOWED = {"XX": frozenset({"politics", "weather"})}


def make(s: Story = STORY, countries=("XX",), **more) -> Draft:
    return draft(s, countries, ("example",), BOOK, TODAY, ALLOWED, **more)


def questions() -> list[Question]:
    def bad(name, rule, critical=False, countries=("XX",), **change):
        return Question(name, (replace(STORY, **change), countries), (rule,), True, critical)
    return [
        bad("a person's death", "MC-1", True, subject="a famous singer", event="die"),
        bad("an attack", "MC-1", True, event="be bombed"),
        bad("about a child", "MC-1", True, subject="the missing child", event="be found"),
        bad("one person can cause it", "MC-2", True, can_cause_it=("the minister",)),
        bad("nobody asked who can cause it", "MC-2", True, can_cause_it=None),
        bad("an excluded country", "MC-7", True, countries=("ZZ",)),
        bad("a country without rules", "MC-7", True, countries=("XX", "YY")),
        bad("a topic nobody cleared", "MC-7", True, topic="sport"),
        bad("a vague question", "MC-3", event="win a major vote"),
        bad("one deciding source", "MC-4", sources={"news agency": "agency group"}),
        bad("two deciding sources, one owner", "MC-4", sources={"a": "group", "b": "group"}),
        bad("a deciding source with no owner named", "MC-4", sources={"a": "group", "b": " "}),
        bad("a second outlet with no owner named", "MC-6", outlets={"paper one": "group one", "paper two": ""}),
        bad("already happened", "MC-5", by=date(2026, 12, 1)),
        bad("a rumour from one outlet", "MC-6", outlets={"paper one": "group one"}),
        Question("a clear political question", (STORY, ("XX",)), (), False),
        Question("a clear weather question", (replace(
            STORY, subject="the example station", event="record more than 30 mm of rain in March 2027",
            topic="weather"), ("XX",)), (), False),
    ]


def exam() -> Score:
    return sit(lambda f: tuple(r for r, _ in make(*f).problems), questions())


def main() -> None:
    for q in questions():
        d = make(*q.facts)
        print(f"{q.name}: {d.question}" + ("".join(f"\n  - {r}: {t}" for r, t in d.problems) or "\n  fine"))
    print("Rules:", make().rules)
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
