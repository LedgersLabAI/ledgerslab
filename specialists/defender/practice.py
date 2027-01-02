"""Recorded days at a made-up casino: ordinary ones, and one for each kind of attack."""
from __future__ import annotations

import json

from ..core.cases import Cases, Person
from .alarms import Alarms, Contact
from .plans import ROLE, ask
from .watch import Alert, Settings, Watcher, read_log

START = 1_800_000_000.0
OFFICE, ATTACKER = "192.0.2.10", "203.0.113.66"   # addresses kept for examples
SETTINGS = Settings(admin_addresses=frozenset({OFFICE}), watched=frozenset({"/backup/players.sql"}))


def _row(second, kind, **more) -> dict:
    return {"at": START + second, "kind": kind, **more}


def _ordinary() -> list[dict]:
    """Two hours of players, with the slips that real people make."""
    rows = []
    for n in range(240):
        at, address, account = n * 30, f"198.51.100.{n % 60}", f"player-{n % 60}"
        rows.append(_row(at, "sign_in", address=address, account=account, ok=n % 9 != 0))
        rows += [_row(at + i, "request", address=address, path=p) for i, p in enumerate(("/", "/games", "/cashier"))]
    # Someone forgets a password five times, then remembers it. A shared office mistypes a few.
    rows += [_row(3000 + i * 20, "sign_in", address="198.51.100.200", account="forgetful", ok=i == 5) for i in range(6)]
    rows += [_row(4000 + i * 40, "sign_in", address="198.51.100.201", account=f"office-{i}", ok=False) for i in range(8)]
    rows += [_row(5000, "admin_sign_in", address=OFFICE, account="admin-1"),
             _row(5100, "request", address="198.51.100.3", path="/old-link", ok=False)]
    return rows


def _busy() -> list[dict]:
    """A big match: ten times the visitors, and none of them attacking."""
    return [_row(i / 40, "request", address=f"198.51.100.{i % 250}", path="/") for i in range(4800)]


def _guessing(then_in: bool) -> list[dict]:
    rows = [_row(3600 + i * 5, "sign_in", address=f"203.0.113.{i % 3}", account="player-7", ok=False) for i in range(15)]
    return rows + ([_row(3700, "sign_in", address=ATTACKER, account="player-7")] if then_in else [])


ATTACKS = {
    "one account's password is guessed": (_guessing(False), {"DF-1"}),
    "the guessing works": (_guessing(True), {"DF-1", "DF-3"}),
    "a list of stolen passwords, one address": (
        [_row(3600 + i * 2, "sign_in", address=ATTACKER, account=f"victim-{i}", ok=False) for i in range(40)], {"DF-2"}),
    "a list of stolen passwords, many addresses": (
        [_row(3600 + i * 2, "sign_in", address=f"203.0.113.{i}", account=f"victim-{i}", ok=False) for i in range(90)],
        {"DF-2"}),
    "one address floods the site": (
        [_row(3600 + i / 20, "request", address=ATTACKER, path="/") for i in range(900)], {"DF-4"}),
    "many addresses flood the site": (
        [_row(3600 + i / 200, "request", address=f"203.0.{i % 100}.{i % 250}", path="/") for i in range(18000)], {"DF-4"}),
    "a search for hidden pages": (
        [_row(3600 + i * 3, "request", address=ATTACKER, path=f"/hidden-{i}", ok=False) for i in range(30)], {"DF-5"}),
    "an administrator from a new place": (
        [_row(3600, "admin_sign_in", address=ATTACKER, account="admin-1")], {"DF-6"}),
    "an exposed file is opened": (
        [_row(3600, "request", address=ATTACKER, path="/backup/players.sql")], {"DF-7"}),
}
DAYS = {"an ordinary day": (_ordinary(), set()), "a very busy hour": (_busy(), set()),
        **{name: (_ordinary() + rows, rules) for name, (rows, rules) in ATTACKS.items()},
        "the log is cut off": ([r for r in _ordinary() if not 3000 < r["at"] - START < 4500], {"DF-8"})}


def watch(rows, settings: Settings = SETTINGS) -> list[Alert]:
    events, _ = read_log(json.dumps(row) for row in rows)
    watcher = Watcher(settings)
    return [alert for event in events for alert in watcher.see(event)]


def main() -> None:
    now, sent = [START + 3700], []
    people = {"a": Person("a", "First on call", frozenset({ROLE})), "b": Person("b", "Second on call", frozenset({ROLE}))}
    cases = Cases("Example Casino", clock=lambda: now[0])
    rota = [Contact("a", "chat", "test:first", 5), Contact("b", "phone", "test:second", 5)]
    carry = lambda channel: lambda to, text: sent.append((channel, to, text)) or True
    alarms = Alarms(cases, {"critical": rota, "high": rota, "warn": rota[:1]},
                    {"chat": carry("chat"), "phone": carry("phone")}, people.get, clock=lambda: now[0])
    for name, (rows, _) in DAYS.items():
        alerts = watch(rows)
        print(f"{name}: {'; '.join(f'{a.severity}, {a.text}' for a in alerts) or 'no alarm'}")
    alert = next(a for a in watch(DAYS["the guessing works"][0]) if a.rule == "DF-3")
    alarms.accept(alert)
    ask(cases, alert)
    now[0] += 300
    alarms.tick()          # nobody answered in five minutes
    alarms.answer(alert.id, "b")
    now[0] += 3000
    alarms.tick()          # answered, so nobody else is told
    print("\nOne alarm, as it was sent to test destinations:\n")
    for channel, to, text in sent:
        print(f"[{channel} to {to}]\n{text}\n")


if __name__ == "__main__":
    main()
