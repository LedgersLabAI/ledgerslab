"""Check an exported decision record offline (#302):

python -m runtime.trust.verify --tenant T --chain chain.jsonl --checkpoints points.jsonl --public-key KEY

Needs no network, database or secret. Ends with 0 only when the record is whole."""
from __future__ import annotations

import argparse
import json
import sys

from .chain import verify


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m runtime.trust.verify")
    for name in ("--tenant", "--chain", "--checkpoints", "--public-key"):
        p.add_argument(name, required=True)
    a = p.parse_args(argv)
    try:
        with open(a.chain, "rb") as f:
            chain = f.read().splitlines()
        with open(a.checkpoints, "rb") as f:
            points = [json.loads(line) for line in f.read().splitlines() if line.strip()]
    except (OSError, ValueError, RecursionError) as exc:
        print(json.dumps({"ok": False, "problems": [f"could not read the files ({type(exc).__name__})"]}))
        return 2
    found = verify(a.tenant, chain, points, a.public_key)
    print(json.dumps(found, indent=2))
    return 0 if found["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
