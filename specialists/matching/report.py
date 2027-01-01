"""Says in plain words what matched and what didn't."""
from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal

from .engine import Result

SHOWN = 50


def plain(text, most=80) -> str:
    """A value from a file, made safe to show: one short line with no markup."""
    return re.sub(r"[^\w .,:/#+()'?-]", "?", str(text))[:most]


def money(gap) -> str:
    return ", ".join(f"{plain(c)} {v:+,f}".strip() for c, v in gap) or "no difference in the total"


def report(result: Result) -> str:
    sure = [f for f in result.findings if not f.unsure]
    unsure = [f for f in result.findings if f.unsure]
    unread = [(b.name, *u) for b in (result.ours, result.theirs) for u in b.unread]
    out = [f"{result.matched:,} payments match. {len(sure):,} don't, {len(unsure):,} I can't be sure about, "
           f"and {len(unread):,} rows couldn't be read."]
    gaps = [(c, v) for c, v in result.differences().items() if v]
    out.append("Difference, the provider's total less ours: " + (money(gaps) if gaps else "none") + ".")
    for title, rows in (("Doesn't match", sure), ("Not sure", unsure)):
        if not rows:
            continue
        kinds = ", ".join(f"{n} {k}" for k, n in Counter(f.kind for f in rows).most_common())
        out += ["", f"{title} ({kinds}):"]
        rows = sorted(rows, key=lambda f: -max((abs(v) for _, v in f.gap), default=Decimal(0)))
        out += [f"- {plain(f.ref)}: {f.text}" + (f"; {f.unsure}" if f.unsure else "") + f" ({money(f.gap)})"
                for f in rows[:SHOWN]]
        if len(rows) > SHOWN:
            out.append(f"- and {len(rows) - SHOWN:,} more")
    if unread:
        out += ["", "Couldn't be read:"] + [f"- {plain(name)}, row {n}: {plain(why)}" for name, n, _, why in unread[:SHOWN]]
        if len(unread) > SHOWN:
            out.append(f"- and {len(unread) - SHOWN:,} more")
    skipped = result.ours.skipped + result.theirs.skipped
    notes = result.notes + ([f"Fee rows left out: {skipped:,}."] if skipped else [])
    notes.append(f"Matched on {plain(result.columns[0])} in {plain(result.ours.name)} and "
                 f"{plain(result.columns[1])} in {plain(result.theirs.name)}.")
    return "\n".join(out + [""] + [plain(n, 300) for n in notes])
