"""Do confirmed lessons help? The same held-out tasks, with memory and without it (#188).

``compare`` retrieves lessons exactly as a live build does (``Memory.relevant``), so an
unconfirmed, withdrawn, replaced or other project's lesson never takes part. Each pair is
the same task, builder, reviewer, allowance and agent version; only the builder's brief
differs. A task no lesson matches would be the same run twice, so it is reported and
nothing is paid for it.

- Outcomes come from an independent reviewer and the hidden tests, never from the builder.
- An unknown result or cost stays unknown: it is not a pass, a failure or zero.
- It only reports. It writes nothing to memory and confirms, flags or withdraws no lesson.
- No command calls it yet: a paid run is a person's decision.
"""
from __future__ import annotations

import math
import secrets
import shutil
import tempfile
from pathlib import Path

from . import bench, rsi
from .agent_definition import Definition, policy
from .budget import BudgetRefused
from .live_pilot import model_text
from .memory import MIN_PAIRS, Lesson, Memory, brief, regressions

MAX_RUNS = 20
MAX_CHANCE = 0.05  # how likely a result may be by luck and still count as shown
FORMAT = "quadrahelm-lesson-comparison-v1"


def retrieve(memory: Memory, tasks: list, ref: str | None = None) -> list[list[Lesson]]:
    """What memory gives the builder for each task: everything it would get live, or only
    the lesson ``ref``."""
    found = []
    for task in tasks:
        lessons = [x for x in memory.relevant(task.brief) if ref in (None, x.ref)]
        for x in lessons:
            if rsi._names_held_out("\n".join([x.text, x.task, *map(str, x.applies_to)])):
                raise rsi.Refused("RSI-4", f"{x.ref} names a held-out benchmark task")
        found.append(lessons)
    return found


def _side(cell: rsi.Cell) -> dict:
    """What ``regressions`` judges. A defect was missed when the reviewer passed work
    that the hidden tests then failed."""
    if cell.success is None:
        return {"accepted": None, "missed": None}
    return {"accepted": cell.success, "missed": int(not cell.success and cell.rounds < rsi.MAX_ROUNDS)}


def _total(values) -> float | None:
    values = list(values)
    return sum(values) if rsi._known(values) else None


def _figures(cells: list[rsi.Cell]) -> dict:
    """One side's totals. Cost includes the review; one unknown part makes a total unknown."""
    sides = [_side(c) for c in cells]
    return {"accepted": _total(s["accepted"] for s in sides), "missed": _total(s["missed"] for s in sides),
            "retries": _total(c.rounds for c in cells), "usd": _total(c.usd for c in cells)}


def effect(pairs: list[tuple[rsi.Cell, rsi.Cell]]) -> dict:
    """Whether memory changed the outcome, over (without, with) pairs. Only pairs whose two
    sides differ say anything; ``chance`` is how often luck alone would split them at least
    this unevenly in the same direction (an exact sign test)."""
    known = [(a.success, b.success) for a, b in pairs if a.success is not None and b.success is not None]
    helped, hurt = known.count((False, True)), known.count((True, False))
    n, most = helped + hurt, max(helped, hurt)
    chance = min(1.0, sum(math.comb(n, k) for k in range(most, n + 1)) / 2 ** n)
    shown = len(known) >= MIN_PAIRS and chance <= MAX_CHANCE
    return {"pairs": len(known), "unknown": len(pairs) - len(known), "helped": helped, "hurt": hurt,
            "chance": chance,
            "verdict": "insufficient" if len(known) < MIN_PAIRS else "no effect shown" if not shown
            else "helps" if helped > hurt else "harms"}


def compare(memory: Memory, version: Definition, providers: list, budget: rsi.EvaluationBudget, *,
            runs: int, ref: str | None = None, evaluator: str | None = None,
            allowance: float | None = None, test_image: str | None = None, tasks: list | None = None) -> dict:
    """Run every matched held-out task ``runs`` times with memory and without it."""
    if type(runs) is not int or not 1 <= runs <= MAX_RUNS:
        raise rsi.Refused("RSI-2", f"a comparison needs 1 to {MAX_RUNS} runs of each side")
    rule = policy("evaluation")
    most = rule["cell_allowance_usd"]
    allowance = most if allowance is None else allowance
    if not 0 < allowance <= most:
        raise rsi.Refused("QH-6", f"one run may use at most ${most:.2f}")
    tasks = bench.frozen_tasks("held_out") if tasks is None else tasks
    given = retrieve(memory, tasks, ref)
    matched = [i for i, lessons in enumerate(given) if lessons]
    report = {"format": FORMAT, "benchmark": rsi.benchmark(tasks), "agent_version": version.digest,
              "runs": runs, "matched_tasks": len(matched), "unmatched_tasks": len(tasks) - len(matched),
              "lessons_given": sorted({x.ref for lessons in given for x in lessons})}
    cells: dict[str, list[rsi.Cell]] = {"without": [], "with": []}
    rows, reserved = [], 0.0
    if matched:
        vendors = {id(p): rsi._vendor(p.vendor, "model") for p in providers}
        judge = next((p for p in providers if evaluator in (None, vendors[id(p)])), None)
        builders = [p for p in providers if judge is not None and vendors[id(p)] != vendors[id(judge)]]
        if not builders:
            raise rsi.Refused("QH-2", "a comparison needs a reviewer and a builder from another company")
        reserved = 2 * runs * len(matched) * allowance
        rsi.check_caps([judge, *builders], reserved)
        report["vendors"] = {"build": [b.vendor for b in builders], "review": judge.vendor}
        name = "lessons-" + secrets.token_hex(6)
        folder = Path(tempfile.mkdtemp(prefix="lessons-"))
        try:
            copies = bench.snapshot(tasks, folder)
            budget.open(name, reserved, rule["weekly_share_usd"], allowance)
            try:
                for run in range(runs):
                    for i in matched:
                        builder = builders[(run + i) % len(builders)]     # the same for both sides
                        for side, told in (("without", ""), ("with", model_text(brief(given[i])))):
                            cells[side].append(rsi.run_cell(
                                copies[i], version, version, builder, judge, run=run, told=told,
                                key=f"rsi:{name}:{side}:{run}:{i}", budget=budget, allowance=allowance,
                                test_image=test_image))
                        if len(given[i]) == 1:       # with several, nothing says which one did it
                            rows.append({"ref": given[i][0].ref, "task": bench.id_hash(tasks[i].id), "seed": run,
                                         **{s: _side(cells[s][-1]) for s in cells}})
            except BudgetRefused:      # a stop switch or the weekly limit, part of the way through
                pairs = len(cells["with"])
                if not pairs:
                    raise
                # What finished was paid for, so it is reported. Half a pair compares nothing.
                report["stopped_early"] = True
                if extra := cells["without"][pairs:]:
                    report["unfinished_pair_usd"] = _figures(extra)["usd"]      # paid, and in neither side's cost
                del cells["without"][pairs:]
            finally:
                budget.close()
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    return rsi._shown({**report, "reserved_usd": reserved, **{s: _figures(c) for s, c in cells.items()},
                       "effect": effect(list(zip(cells["without"], cells["with"]))),
                       "lessons": regressions(rows)})
