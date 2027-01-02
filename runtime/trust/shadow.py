"""What the new rules would have decided, beside the gates that are in force (#303).

A real run tells this module about each write to GitHub after today's gate has decided and
before the request is sent. It works out what ``agents/policy/trust.json`` says of the same
write and, when the run ends, adds one row to the run's own audit: the policy, how many
decisions, and where the two differ. Nothing here can change, delay by a request, or stop
a run: no answer goes back, and every failure is swallowed and counted.

``python -m runtime.trust.shadow --state DB`` adds up the rows in a ledger.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import sqlite3
import sys
import threading
import time
from collections import Counter
from pathlib import Path

from .actions import class_of, github
from .policy import NO_POLICY, PolicyError, evaluate, load
from .records import Action, Agent
from .registry import Standing

POLICY = Path(__file__).resolve().parents[2] / "agents/policy/trust.json"
AUDIT = "trust_shadow"
ENOUGH = 200                         # decisions before the next phase may be proposed

_lock = threading.Lock()
_active: "Shadow | None" = None


class Shadow:
    def __init__(self, role: str, clock=time.time, path: Path = POLICY):
        self.clock, self.decisions, self.failures = clock, 0, 0
        self.differ: Counter = Counter()
        try:
            self.policy = load(path.read_text())
        except (OSError, PolicyError, ValueError):
            self.policy = None
        # No agent is registered yet, so each run is taken to be a current one of ours.
        self.agent = Agent(id=role, version=1, owner="administrator", tenant="own", role=role,
                           expires_at=int(clock()) + 86_400)

    def see(self, repository: str, method: str, path: str, body, allowed: bool) -> None:
        name = github(method, path, body)
        text = json.dumps(body, sort_keys=True, default=str).encode()
        number = next((part for part in path.split("/") if part.isdigit()), "none")
        action = Action(agent=self.agent.digest, tenant="own", project=repository, task=f"issue-{number}", name=name,
                        target=path[:500], inputs=hashlib.sha256(text).hexdigest(), action_class=class_of(name))
        said = evaluate(self.policy, self.agent, Standing.CURRENT, action, int(self.clock()))
        with _lock:
            self.decisions += 1
            if (said.outcome.value == "allow") != allowed:
                self.differ[(name, "allow" if allowed else "deny", said.outcome.value, *said.rules)] += 1

    def summary(self) -> dict:
        """Names, rules and counts. No repository, number or text."""
        with _lock:
            return {"policy": self.policy.digest if self.policy else NO_POLICY, "decisions": self.decisions,
                    "failures": self.failures, "differences": [
                        {"action": name, "gate": gate, "policy_says": says, "rules": rules, "times": n}
                        for (name, gate, says, *rules), n in sorted(self.differ.items())]}


def saw(repository: str, method: str, path: str, body, allowed: bool) -> None:
    """Called where a write is allowed or refused today. Never raises and returns nothing."""
    shadow = _active
    if shadow is None:
        return
    try:
        shadow.see(repository, method, path, body, allowed)
    except Exception:  # noqa: BLE001  the run goes on exactly as it would have
        shadow.failures += 1


@contextlib.contextmanager
def beside(role: str, store):
    """Watch the writes made while this is open. ``store`` is called at the end for the
    run's own state, where the one audit row goes."""
    global _active
    try:
        shadow = Shadow(role)
    except Exception:  # noqa: BLE001
        shadow = None
    before, _active = _active, shadow
    try:
        yield shadow
    finally:
        _active = before
        with contextlib.suppress(Exception):
            kept = store()
            kept._tx(lambda db: kept._audit(db, None, role, AUDIT, **shadow.summary()))


def total(db) -> dict:
    """Every shadow row of a ledger added up, for a person to judge."""
    out, differ = {"runs": 0, "decisions": 0, "failures": 0, "policies": set()}, Counter()
    for row in db.execute("SELECT detail FROM audit WHERE action=? ORDER BY rowid", (AUDIT,)):
        one = json.loads(row[0])
        out["runs"] += 1
        out["decisions"] += one["decisions"]
        out["failures"] += one["failures"]
        out["policies"].add(one["policy"])
        for d in one["differences"]:
            differ[(d["action"], d["gate"], d["policy_says"], *d["rules"])] += d["times"]
    return {**out, "policies": sorted(out["policies"]), "enough_decisions": out["decisions"] >= ENOUGH, "differences": [
        {"action": k[0], "gate": k[1], "policy_says": k[2], "rules": list(k[3:]), "times": n}
        for k, n in sorted(differ.items())]}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m runtime.trust.shadow")
    p.add_argument("--state", required=True)
    path = Path(p.parse_args(argv).state)
    try:
        with contextlib.closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            print(json.dumps(total(db), indent=2))
    except (sqlite3.Error, ValueError, KeyError) as exc:
        print(json.dumps({"error": f"could not read the ledger ({type(exc).__name__})"}))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
