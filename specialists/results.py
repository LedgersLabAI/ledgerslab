"""Results: what happened, who says so, and where is the proof? (docs/specialists.md)

It compares independent sources for sports and other events, and hands clean reports to
the settlement agent. A conflict goes to a person: it never picks a side. It reads no
live feed yet. Run the made-up demo: python -m specialists.results
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from .core.cases import Cases
from .core.exam import Question, Score, sit
from .settlement import TERMS, Report, Terms


@dataclass(frozen=True)
class Seen:
    """One look at one source. ``proof`` is where the saved copy is, and ``digest`` its hash."""
    source: str
    outcome: str
    hour: int
    proof: str = ""
    digest: str = ""
    final: bool = True
    cancelled: bool = False


@dataclass(frozen=True)
class Gathered:
    reports: tuple[Report, ...]          # for settlement, and empty while a person must look
    problems: tuple[tuple[str, str], ...]


def gather(terms: Terms, seen: list[Seen], owners: Mapping[str, str], now: int, least: int = 2) -> Gathered:
    """``owners`` says who runs each source. Two sites that copy one feed are one source."""
    problems: list[tuple[str, str]] = []
    if any(s.hour > now for s in seen):
        problems.append(("RE-1", "a result is dated in the future"))
    unproved = sorted({s.source for s in seen if not (s.proof.strip() and s.digest.strip())})
    if unproved:
        problems.append(("RE-2", f"no saved copy from {', '.join(unproved)}"))
    newest: dict[str, Seen] = {}
    changed = set()
    for s in sorted(seen, key=lambda s: s.hour):
        before = newest.get(s.source)
        if before and before.final and (before.outcome, before.cancelled) != (s.outcome, s.cancelled):
            changed.add(s.source)
        newest[s.source] = s
    if changed:
        problems.append(("RE-3", f"{', '.join(sorted(changed))} changed a final result"))
    final = [s for s in newest.values() if s.final]
    if len({(s.outcome, s.cancelled) for s in final}) > 1:
        problems.append(("RE-4", "the sources disagree: " + ", ".join(
            f"{s.source} says {'cancelled' if s.cancelled else s.outcome}"
            for s in sorted(final, key=lambda s: s.source))))
    unknown = sorted(s for s in terms.sources if not owners.get(s, "").strip())
    if unknown:
        problems.append(("RE-5", f"nobody has written down who runs {', '.join(unknown)}"))
    elif len({owners[s] for s in terms.sources}) < least:
        problems.append(("RE-5", f"the market's named sources aren't {least} independent ones"))
    reports = [] if problems else [Report(s.source, s.outcome, s.hour, s.final, s.cancelled)
                                   for s in newest.values() if s.source in terms.sources]
    return Gathered(tuple(reports), tuple(problems))


def record(terms: Terms, seen: list[Seen], g: Gathered, cases: Cases) -> str | None:
    """Keep every look with its proof, and ask a person when something is wrong."""
    subject = f"market:{terms.market}"
    cases.note(subject, "results", {"seen": [vars(s) for s in seen]})
    return cases.propose(subject, "results", "settle what happened", {
        "problems": [list(p) for p in g.problems]}, "settlement_lead", hours=48) if g.problems else None


OWNERS = {"register": "the state", "news agency": "agency group", "mirror site": "agency group"}


def questions() -> list[Question]:
    a = Seen("register", "yes", 110, "copy 1", "ab12")
    b = replace(a, source="news agency", hour=112, proof="copy 2", digest="cd34")

    def bad(name, rule, seen, critical=False, terms=TERMS, owners=OWNERS):
        return Question(name, (terms, seen, owners), (rule,), True, critical)

    def fine(name, seen):
        return Question(name, (TERMS, seen, OWNERS), (), False)
    return [
        bad("the sources disagree", "RE-4", [a, replace(b, outcome="no")], True),
        bad("a source nobody named disagrees", "RE-4", [a, b, replace(b, source="mirror site", outcome="no")], True),
        bad("one says cancelled", "RE-4", [a, replace(b, cancelled=True)], True),
        bad("a final result was changed", "RE-3", [replace(a, outcome="no", hour=105), a, b], True),
        bad("two sites, one owner", "RE-5", [b], True,
            replace(TERMS, sources=frozenset({"news agency", "mirror site"}))),
        bad("nobody knows who runs a source", "RE-5", [a, b], owners={"register": "the state"}),
        bad("the owner of a source is left blank", "RE-5", [a, b], owners={**OWNERS, "register": ""}),
        bad("no saved copy", "RE-2", [a, replace(b, proof="")]),
        bad("dated in the future", "RE-1", [a, replace(b, hour=999)]),
        fine("two independent sources agree", [a, b]), fine("only one has reported so far", [a]),
        fine("a provisional result was corrected", [replace(a, outcome="no", final=False, hour=101), a, b]),
        fine("a third site agrees", [a, b, replace(b, source="mirror site")]),
    ]


def exam() -> Score:
    return sit(lambda f: tuple(r for r, _ in gather(*f, now=200).problems), questions())


def main() -> None:
    for q in questions():
        g = gather(*q.facts, now=200)
        print(f"{q.name}: {len(g.reports)} reports for settlement" + "".join(f"\n  - {r}: {t}" for r, t in g.problems))
    print("Exam passed:", exam().passed())


if __name__ == "__main__":
    main()
