"""Market rules checker: what could happen that a prediction market's rules don't cover?

It reads any market's rules before it opens, whoever wrote them. It finds gaps between
outcomes and events that the text never mentions. It uses English word lists, so a clean
result means that each subject is mentioned, not that the wording is sound: a person still
reads the rules (docs/specialists.md). Run the made-up demo: python -m specialists.market_rules
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal

from .core.exam import Question, Score, sit

MUST_SAY = {
    "MR-1": ("a cancelled or postponed event", r"cancel\w*|postpon\w*|abandon\w*|can no longer happen"),
    "MR-2": ("sources that disagree", r"disagree\w*|conflict\w*|contradict\w*|differ\w*"),
    "MR-3": ("no result by the last date", r"sa(?:y|ys) nothing|no result|not (?:been )?(?:published|reported|announced)|unavailable"),
    "MR-4": ("a result that is corrected later", r"correct\w*|revis\w*|amend\w*"),
    "MR-5": ("the time zone of the deadline", r"utc|gmt|[a-z]+ time\b"),
}
TIE = r"\b(?:tie[sd]?|draw[sn]?|dead heat|level)\b"


@dataclass(frozen=True)
class Outcome:
    """A named outcome, or a range of numbers. ``low`` counts as inside the range, and so does
    ``high``. None means that there is no end on that side."""
    name: str
    low: Decimal | None = None
    high: Decimal | None = None


@dataclass(frozen=True)
class Rules:
    ref: str
    question: str
    text: str
    outcomes: tuple[Outcome, ...]
    sources: tuple[str, ...]
    step: Decimal | None = None      # for ranges: the smallest difference the source reports
    contest: bool = False            # two sides or more compete, so a tie can happen


def gaps(r: Rules) -> list[tuple[str, str]]:
    text, out = f"{r.question} {r.text}".lower(), []
    for rule, (what, words) in MUST_SAY.items():
        if not re.search(rf"\b(?:{words})", text):
            out.append((rule, f"the rules don't mention {what}"))
    names = [o.name.strip().lower() for o in r.outcomes]
    if len(names) < 2 or len(set(names)) != len(names):
        out.append(("MR-6", "there must be two different outcomes or more"))
    if r.contest and not re.search(TIE, text) and not any(re.search(TIE, n) for n in names):
        out.append(("MR-7", "nobody has said what a tie pays"))
    if not r.sources or any(s.lower() not in text for s in r.sources):
        out.append(("MR-8", "the text doesn't name every source that decides"))
    ranges = [o for o in r.outcomes if o.low is not None or o.high is not None]
    if ranges:
        out += _ranges(ranges, r)
    return out


def _ranges(ranges: list[Outcome], r: Rules) -> list[tuple[str, str]]:
    if len(ranges) != len(r.outcomes) or r.step is None or r.step <= 0:
        return [("MR-9", "some outcomes are ranges, and the others or the smallest step are not given")]
    if any(o.low is not None and o.high is not None and o.low > o.high for o in ranges):
        return [("MR-9", "a range ends before it starts")]
    lowest = Decimal("-Infinity")
    ordered = sorted(ranges, key=lambda o: lowest if o.low is None else o.low)
    out = []
    if ordered[0].low is not None:
        out.append(("MR-9", f"nothing covers a figure below {ordered[0].low}"))
    for a, b in zip(ordered, ordered[1:]):
        if a.high is None or b.low is None or b.low <= a.high:
            out.append(("MR-10", f"'{a.name}' and '{b.name}' can both be right"))
        elif b.low - a.high > r.step:
            out.append(("MR-9", f"nothing covers a figure between {a.high} and {b.low}"))
    if all(o.high is not None for o in ranges):
        out.append(("MR-9", f"nothing covers a figure above {max(o.high for o in ranges)}"))
    return out


def questions() -> list[Question]:
    d = Decimal
    text = ("The official register decides, by 23:59 UTC. If the match is cancelled, stakes are returned. If sources "
            "disagree, or there is no result, a person decides. A result corrected within 24 hours counts.")
    good = Rules("m1", "Who wins?", text + " A tie returns stakes.", (Outcome("home"), Outcome("away")),
                 ("official register",), contest=True)
    rain = replace(good, question="How much rain, in mm?", contest=False, step=d(1), outcomes=(
        Outcome("under 10", None, d(9)), Outcome("10 to 20", d(10), d(20)), Outcome("over 20", d(21), None)))

    def without(words):
        return replace(good, text=good.text.replace(words, "it is over"))

    def bad(name, facts, *rules, critical=False):
        return Question(name, facts, rules, True, critical)

    def ranges(*ends):
        return replace(rain, outcomes=tuple(Outcome(f"range {n}", *(None if e is None else d(e) for e in pair))
                                            for n, pair in enumerate(ends)))
    return [
        bad("nothing about a cancelled match", without("cancelled"), "MR-1", critical=True),
        bad("nothing about sources that disagree", without("sources disagree"), "MR-2", critical=True),
        bad("nothing about a missing result", without("there is no result"), "MR-3"),
        bad("nothing about a correction", without("corrected"), "MR-4"),
        bad("no time zone", without("UTC"), "MR-5"),
        bad("nothing about a tie", without("A tie returns stakes"), "MR-7", critical=True),
        bad("the source isn't named", without("official register"), "MR-8", critical=True),
        bad("a gap between two ranges", ranges((None, 9), (12, 20), (21, None)), "MR-9", critical=True),
        bad("two ranges overlap", ranges((None, 10), (10, 20), (21, None)), "MR-10", critical=True),
        bad("no highest range", ranges((None, 9), (10, 20)), "MR-9", critical=True),
        bad("one outcome", replace(good, outcomes=(Outcome("home"),)), "MR-6"),
        Question("a match with full rules", good, (), False),
        Question("ranges that cover everything", rain, (), False),
        Question("a tie is an outcome of its own", replace(
            good, text=text, outcomes=(*good.outcomes, Outcome("draw"))), (), False),
    ]


def exam() -> Score:
    return sit(lambda r: tuple(rule for rule, _ in gaps(r)), questions())


def main() -> None:
    for q in questions():
        print(f"{q.name}:" + ("".join(f"\n  - {r}: {t}" for r, t in gaps(q.facts)) or " no gap found"))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
