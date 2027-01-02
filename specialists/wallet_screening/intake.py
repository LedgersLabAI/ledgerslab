"""The standard way in: any company's withdrawals, from a CSV or JSON export.

A company is described by its own private settings, never by code: what its system
calls each field and chain, its limits and its providers. Nothing here knows any
particular company or system, and nothing writes back to one.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from .cases import Cases, FileMark
from .engine import Screener, case_note, plain
from .policy import Policy
from .records import CHAINS, Payout

NEEDED = ("id", "customer", "chain", "asset", "address", "usd")
FIELDS = (*NEEDED, "funding_wallets")
MOST = 1000  # withdrawals in one batch: each can count towards a provider's paid usage
SETTINGS = {"id", "fields", "chains", "policy"}


def _unique(pairs):
    """JSON keeps the last of two equal names, which could hide a value. Refuse both."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a name appears twice")
    return found


@dataclass(frozen=True)
class Company:
    """``fields`` maps our field names to the company's, and ``chains`` maps its chain
    names to ours. Anything not listed is expected under our own name."""
    id: str
    fields: dict[str, str] = field(default_factory=dict)
    chains: dict[str, str] = field(default_factory=dict)
    policy: Policy = Policy()

    def __post_init__(self):
        if not isinstance(self.id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", self.id):
            raise ValueError("a company id is lower-case letters, digits and hyphens")
        for names in (self.fields, self.chains):
            if not isinstance(names, dict) or not all(
                    isinstance(x, str) and x.strip() for pair in names.items() for x in pair):
                raise ValueError("fields and chains map one name to another")
        if set(self.fields) - set(FIELDS):
            raise ValueError("unknown field in the company's settings")
        theirs = [self.fields.get(name, name) for name in FIELDS]
        if len(set(theirs)) != len(theirs):
            raise ValueError("two fields can't come from the same column")
        if set(self.chains.values()) - set(CHAINS):
            raise ValueError("unknown chain in the company's settings")
        if len({name.strip().lower() for name in self.chains}) != len(self.chains):
            raise ValueError("a chain name appears twice")

    @classmethod
    def load(cls, text: str) -> "Company":
        """Read private settings. An unknown or malformed setting is refused."""
        data = json.loads(text, object_pairs_hook=_unique)
        if not isinstance(data, dict) or "id" not in data or set(data) - SETTINGS:
            raise ValueError("unknown or missing setting for the company")
        if "policy" in data:
            data["policy"] = Policy.load(json.dumps(data["policy"]))
        return cls(**data)


@dataclass(frozen=True)
class Unread:
    """A withdrawal that could not be read. It was not screened, so it must be held."""
    row: int
    why: str


def _rows(kind: str, text: str) -> list[dict]:
    if kind == "json":
        found = json.loads(text, object_pairs_hook=_unique, parse_float=Decimal)
        if not isinstance(found, list):
            raise ValueError("the JSON must be a list of withdrawals")
        return found
    if kind != "csv":
        raise ValueError("withdrawals come as csv or json")
    lines = csv.DictReader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    names = lines.fieldnames or []
    if len(set(names)) != len(names):
        raise ValueError("a column appears twice")
    try:
        return list(lines)
    except csv.Error:
        raise ValueError("the CSV can't be read") from None


def _payout(company: Company, row) -> Payout:
    if not isinstance(row, dict) or None in row or None in row.values():
        raise ValueError("the row has missing or extra values")
    values = {name: row.get(company.fields.get(name, name)) for name in FIELDS}
    funding = values.pop("funding_wallets")
    if isinstance(funding, str) or funding is None:
        funding = (funding or "").split()
    if not isinstance(funding, list):
        raise ValueError("funding_wallets must be a list")
    for name, value in values.items():
        if type(value) is int or isinstance(value, Decimal):
            values[name] = value = str(value)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} is missing")
        values[name] = value.strip()
    chain = values["chain"].lower()
    values["chain"] = {k.strip().lower(): v for k, v in company.chains.items()}.get(chain, chain)
    try:
        values["usd"] = Decimal(values["usd"])
    except InvalidOperation:
        raise ValueError("usd is not a plain number") from None
    return Payout(**values, funding_wallets=tuple(funding))


def read(company: Company, kind: str, text: str) -> tuple[list[Payout], list[Unread]]:
    """Every row comes back once, as a withdrawal or as unread. An unreadable batch is refused."""
    rows = _rows(kind, text)
    if not rows or len(rows) > MOST:
        raise ValueError(f"a batch holds 1 to {MOST} withdrawals")
    found, unread = [], []
    for n, row in enumerate(rows, 1):
        try:
            found.append((n, _payout(company, row)))
        except ValueError as exc:
            unread.append(Unread(n, str(exc)))
    ids = [p.id for _, p in found]
    for n, payout in found:  # which of two rows is the real one is not ours to guess
        if ids.count(payout.id) > 1:
            unread.append(Unread(n, "another row has the same id"))
    return ([p for _, p in found if ids.count(p.id) == 1], sorted(unread, key=lambda u: u.row))


def open_cases(company: Company, data: str, marks: str, **options) -> Cases:
    """The company's own case store. Companies never share one, so one company's
    customers and wallets can't show up in another's cases."""
    if os.path.realpath(data) == os.path.realpath(marks):
        raise ValueError("keep the marks apart from the case stores")
    return Cases(os.path.join(data, company.id + ".db"),
                 FileMark(os.path.join(marks, company.id + ".mark")), **options)


def screen_batch(company: Company, kind: str, text: str, clients: list, cases: Cases,
                 incoming=None) -> tuple[list[dict], list[Unread]]:
    """Screen a batch under the company's own policy. It answers, and pays nothing."""
    payouts, unread = read(company, kind, text)
    screener = Screener(clients, cases, company.policy, incoming)
    return [screener.screen(p) for p in payouts], unread


def summary(company: Company, results: list[dict], unread: list[Unread]) -> str:
    """What came out, with every withdrawal that was not screened listed as held."""
    count = {o: sum(r["outcome"] == o for r in results) for o in ("clear", "hold", "escalate")}
    out = [f"# {company.id}: {len(results)} screened, {len(unread)} could not be read", "",
           ", ".join(f"{n} {o}" for o, n in count.items()) + ". Clear is not an approval.", ""]
    out += [f"- {plain(r['payout'])}: {r['outcome']}" for r in results]
    out += [f"- Row {u.row}: hold, not screened ({plain(u.why)})" for u in unread]
    return "\n".join(out) + "\n\n" + "\n".join(case_note(r) for r in results)
