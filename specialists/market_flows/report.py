"""A plain written report. Every figure comes from analysis.py; no model writes any of it."""
from __future__ import annotations

from datetime import date, timedelta

from . import analysis as a
from .labels import Book

SHOWS = ("**What these numbers are.** Crypto paid into and out of wallets publicly labelled as each company's, on "
         "Ethereum. They are not revenue, profit or betting volume: the same money can be deposited, bet many times "
         "and withdrawn. They leave out other blockchains, cards, banks and wallets nobody has labelled. The low "
         "figure drops single transfers of $250,000 or more, the main one $1 million or more, and the high one "
         "nothing. The range does not cover wallets we don't know about.")


def money(x: float) -> str:
    sign, x = "-" if x < 0 else "", abs(x)
    return f"{sign}${x / 1e9:.2f}bn" if x >= 1e9 else f"{sign}${x / 1e6:.1f}m" if x >= 1e5 else f"{sign}${x:,.0f}"


def spread(r: a.Range | None, show) -> str:
    return "unknown" if r is None else f"{show(r.value)} ({show(r.low)} to {show(r.high)})"


def percent(x: float) -> str:
    return f"{100 * x:.0f}%"


def write(all_series: dict[str, a.Series], book: Book, end: str,
          published: dict[str, dict[str, float]] | None = None) -> str:
    published = published or {}
    first = str(date.fromisoformat(end) - timedelta(a.WINDOW - 1))
    part = a.shares(all_series, end)
    sure = {c: a.confidence(s, book, a.compare(s, published.get(c, {}))) for c, s in all_series.items()}
    seen = sorted((c for c in part if sure[c] != "not enough"), key=lambda c: -part[c].value)
    lines = [f"# Market flows, {first} to {end}", "", SHOWS, "",
             "| Company | Deposits | Withdrawals | Net flow | Share of these | Change on the 30 days before | Confidence |",
             "|---|---|---|---|---|---|---|"]
    for c in seen:
        s = all_series[c]
        days = s.window(end, a.WINDOW)
        lines.append(f"| {c} | {spread(a.total(days, 'deposits'), money)} | {money(a.total(days, 'withdrawals').value)} "
                     f"| {money(a.net(days).value)} | {percent(part[c].value)} | {spread(a.growth(s, end), percent)} "
                     f"| {sure[c]} |")
    quiet = [c for c in all_series if sure[c] == "not enough"]
    gaps = [c for c in all_series if c not in seen and c not in quiet]
    if quiet:
        lines += ["", f"**Not enough to measure:** {', '.join(quiet)}. Their labelled wallets are too quiet to be "
                      "where customers pay, so no figure is given."]
    if gaps:
        lines += ["", f"**Too many days missing:** {', '.join(gaps)}. Some days could not be read, so no figure is given."]
    lines += ["", "## Deposits by month", "", "| Month | " + " | ".join(seen) + " |", "|---|" + "---|" * len(seen)]
    by_month = {c: a.months(all_series[c]) for c in seen}
    for m in sorted({m for v in by_month.values() for m in v}):
        lines.append(f"| {m} | " + " | ".join(
            money(a.total(by_month[c][m], "deposits").value) if m in by_month[c] else "unknown" for c in seen) + " |")
    lines += ["", "## Patterns", ""]
    for c in seen:
        week = a.weekly_pattern(all_series[c])
        real = {d: x for d, (x, sure_) in (week or {}).items() if sure_}
        lines.append(f"- **{c}:** " + (
            "too few weeks to tell." if week is None else "no weekday stands out from chance." if not real else
            ", ".join(f"{d} {'+' if x > 0 else ''}{percent(x)}" for d, x in real.items()) + " against the week around it."))
    lines += ["", "A yearly season needs at least two years of days, so none is claimed.", "", "## Big changes", ""]
    since = str(date.fromisoformat(end) - timedelta(89))
    changes = [x for x in a.alerts(all_series, since) if x.subject in seen or x.rule.startswith("coverage")]
    lines += [f"- {x.at}, {x.severity}: {x.text}" + (f" ({'; '.join(x.evidence)})" if x.evidence else "")
              for x in changes] or ["- None in the last 90 days."]
    checked = {c: a.compare(all_series[c], published[c]) for c in seen if c in published}
    if any(checked.values()):
        lines += ["", "## Check against published figures", ""]
        for c, r in checked.items():
            if r:
                lines.append(f"- **{c}:** we see " + (
                    f"{percent(min(r.values()))} to {percent(max(r.values()))} of the published total over {len(r)} months."
                    if len(r) > 1 else f"{percent(*r.values())} of the published total, in one month."))
    return "\n".join(lines) + "\n"
