"""Daily totals on disk, one JSON file a day. Nothing that looks like a wallet is ever written."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .flows import Day

WALLETISH = re.compile(r"0x[0-9a-fA-F]{8,}|\b[13T][1-9A-HJ-NP-Za-km-z]{25,}\b")


def write(folder: str | Path, days: list[Day], eth_price: float) -> Path:
    day = days[0].day
    text = json.dumps({"day": day, "eth_price": eth_price, "companies": [d.record() for d in days]})
    if WALLETISH.search(text):
        raise ValueError("refusing to store something that looks like a wallet")
    path = Path(folder) / f"{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(f".{os.getpid()}.part")
    part.write_text(text, encoding="utf-8")
    part.replace(path)
    return path


def read(folder: str | Path) -> list[Day]:
    return [Day.read(r) for p in sorted(Path(folder).glob("????-??-??.json"))
            for r in json.loads(p.read_text(encoding="utf-8"))["companies"]]
