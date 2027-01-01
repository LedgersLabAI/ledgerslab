"""python -m specialists.matching ours.csv provider.csv [--settings private.json]

With no files it runs the made-up demo, free and offline.
"""
import argparse
import json
import os
import sys

from .engine import match
from .reader import Ask, Table
from .report import plain, report

OURS = """Order reference,Customer,Date,Type,Amount,Currency
ORD-1,C-10,2030-03-02,payment,120.00,GBP
ORD-2,C-11,2030-03-03,payment,80.00,GBP
ORD-3,C-12,2030-03-04,payment,45.50,GBP
ORD-4,C-13,2030-03-04,refund,20.00,GBP
ORD-5,C-14,2030-03-05,payment,60.00,GBP
ORD-5,C-14,2030-03-05,payment,60.00,GBP
ORD-6,C-15,2030-03-06,payment,33.00,GBP
ORD-7,C-16,2030-03-09,payment,15.00,GBP
"""
THEIRS = """Charge ID;Merchant order;Created;Type;Gross;Fee;Currency
ch_1;ORD-1;02/03/2030;charge;120,00;1,20;GBP
ch_2;ORD-2;03/03/2030;charge;80,00;0,80;GBP
ch_3;ORD-3;04/03/2030;charge;40,50;0,40;GBP
ch_4;ORD-4;04/03/2030;refund;20,00;0,00;GBP
ch_5;ORD-5;05/03/2030;charge;60,00;0,60;GBP
ch_8;ORD-8;06/03/2030;charge;99,00;0,99;GBP
ch_9;ORD-1;31/03/2030;refund;120,00;0,00;GBP
"""


def load(path: str) -> tuple[str, str, str]:
    name = os.path.basename(path)
    with open(path, encoding="utf-8-sig", newline="") as file:
        return name, name.rsplit(".", 1)[-1].lower(), file.read()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m specialists.matching")
    parser.add_argument("files", nargs="*", metavar="FILE", help="our records, then the provider's")
    parser.add_argument("--settings", help="a private JSON file, for what the files don't make clear")
    args = parser.parse_args(argv)
    if len(args.files) not in (0, 2):
        parser.error("give two files: our records, then the provider's")
    try:
        settings = json.loads(load(args.settings)[2]) if args.settings else {}
        if not isinstance(settings, dict) or set(settings) - {"ours", "theirs", "settle_days"}:
            raise ValueError("the settings hold ours, theirs and settle_days")
        files = [load(p) for p in args.files] or [("our records", "csv", OURS), ("the provider", "csv", THEIRS)]
        if not args.files:
            settings = {"theirs": {"dates": "dmy"}}
        ours, theirs = (Table(*f, settings.get(side)) for f, side in zip(files, ("ours", "theirs")))
        print(report(match(ours, theirs, settings.get("settle_days", 1))))
    except Ask as exc:
        print("I need to know this first:\n" + "\n".join("- " + plain(q, 600) for q in exc.questions))
        return 2
    except (ValueError, OSError) as exc:
        print(f"I couldn't match these files: {plain(exc, 300)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
