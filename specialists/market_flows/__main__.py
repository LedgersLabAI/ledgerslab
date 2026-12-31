"""python -m specialists.market_flows scan|report. See docs/market-flows.md."""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

from . import analysis, chain, flows, labels, report, store


def _one(day: str, label_file: str, exchange_file: str | None, out: str) -> str:
    book = labels.load(label_file, exchange_file)
    transfers, price = chain.read_day(day, book.addresses(chain.CHAIN))
    store.write(out, flows.measure(day, transfers, price, book), price)
    return day


def scan(a: argparse.Namespace) -> int:
    first, last = date.fromisoformat(a.first), date.fromisoformat(a.last)
    days = [str(first + timedelta(n)) for n in range((last - first).days + 1)]
    todo = [d for d in days if not (Path(a.out) / f"{d}.json").exists()]
    failed = 0
    with ProcessPoolExecutor(a.workers) as pool:
        jobs = {pool.submit(_one, d, a.labels, a.exchanges, a.out): d for d in todo}
        for job in as_completed(jobs):
            try:
                job.result()
            except Exception as e:  # one bad day must not lose the others; it stays missing and is reported
                failed += 1
                print(f"{jobs[job]}: not measured ({type(e).__name__}: {e})", file=sys.stderr)
    print(f"{len(todo) - failed} days read, {len(days) - len(todo)} already there, {failed} not measured")
    return 1 if failed else 0


def write_report(a: argparse.Namespace) -> int:
    book = labels.load(a.labels)
    found = analysis.series(store.read(a.days))
    if not found:
        print("no days have been read yet", file=sys.stderr)
        return 1
    end = a.end or max(s.last for s in found.values())
    published = json.loads(Path(a.published).read_text(encoding="utf-8")) if a.published else {}
    if a.records:
        Path(a.records).write_text(json.dumps(analysis.records(found, book, end, published), indent=1), encoding="utf-8")
    print(report.write(found, book, end, published))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m specialists.market_flows")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scan", help="read public Ethereum data and keep daily company totals")
    s.add_argument("--labels", required=True)
    s.add_argument("--exchanges")
    s.add_argument("--first", required=True)
    s.add_argument("--last", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--workers", type=int, default=3)
    r = sub.add_parser("report", help="write the report from the daily totals")
    r.add_argument("--labels", required=True)
    r.add_argument("--days", required=True)
    r.add_argument("--end")
    r.add_argument("--published", help="JSON: company, then month, then someone else's deposit total")
    r.add_argument("--records", help="also write the shared records here")
    a = p.parse_args(argv)
    return scan(a) if a.command == "scan" else write_report(a)


if __name__ == "__main__":
    raise SystemExit(main())
