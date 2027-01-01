"""Reads a company's or a provider's payments from a CSV or JSON export.

It works out which column is which from the headings and the values. What it can't
work out it asks, all at once, and never guesses. Every row comes back once: as a
payment, as skipped (fees), or as unread.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

DONE, PENDING, FAILED = "done", "pending", "failed"
IN, OUT, SKIP = "in", "out", "skip"
MOST = 200_000
NAMES = {
    "amount": ("gross amount", "gross", "amount", "transaction amount", "payment amount", "value"),
    "currency": ("currency", "currency code", "ccy", "transaction currency"),
    "date": ("date", "created", "created at", "created utc", "transaction date", "payment date",
             "processed at", "timestamp", "time", "datetime"),
    "type": ("type", "transaction type", "payment type", "direction", "kind"),
    "status": ("status", "state", "payment status", "transaction status"),
}
REFERENCE = re.compile(r"\b(reference|ref|id|transaction|charge|order|payment)\b")
NOT_REFERENCE = re.compile(r"\b(customer|user|player|client|account|card|iban|email|name|batch)\b")
TYPES = {**dict.fromkeys(("payment", "charge", "sale", "deposit", "pay in", "receipt", "in"), IN),
         **dict.fromkeys(("refund", "withdrawal", "chargeback", "pay out", "out"), OUT),
         **dict.fromkeys(("fee", "fees"), SKIP)}
STATUSES = {**dict.fromkeys(("done", "succeeded", "success", "successful", "complete", "completed", "paid",
                             "settled", "captured", "approved"), DONE),
            **dict.fromkeys(("pending", "processing", "in progress", "created", "new"), PENDING),
            **dict.fromkeys(("failed", "declined", "cancelled", "canceled", "rejected", "expired", "void",
                             "voided", "error"), FAILED)}
SETTINGS = {"columns", "types", "statuses", "decimal", "dates", "currency"}


class Ask(ValueError):
    """What a person must say before the files can be read. Nothing was matched."""

    def __init__(self, questions: list[str]):
        super().__init__(" ".join(questions))
        self.questions = questions


@dataclass(frozen=True)
class Line:
    row: int
    ref: str
    amount: Decimal            # money in is positive, money out is negative
    currency: str
    day: date | None
    status: str = DONE


@dataclass
class Book:
    name: str
    lines: list[Line] = field(default_factory=list)
    unread: list[tuple[int, str, str]] = field(default_factory=list)   # row, reference, why
    skipped: int = 0
    directed: bool = True      # False: nothing in the file says which way the money went


def norm(text) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text).lower()).split())


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a name appears twice in the JSON")
    return found


class Table:
    """One file, read but not yet understood."""

    def __init__(self, name: str, kind: str, text: str, settings: dict | None = None):
        self.name, self.settings = name, settings or {}
        if set(self.settings) - SETTINGS:
            raise ValueError(f"unknown setting for {name}")
        for key in ("columns", "types", "statuses"):
            if not isinstance(self.settings.get(key, {}), dict):
                raise ValueError(f"{key} maps one name to another")
        for key, allowed in (("types", {IN, OUT, SKIP}), ("statuses", {DONE, PENDING, FAILED})):
            if set(self.settings.get(key, {}).values()) - allowed:
                raise ValueError(f"{key} can only be {', '.join(sorted(allowed))}")
        if self.settings.get("decimal", ".") not in (".", ",") or \
                self.settings.get("dates", "dmy") not in ("dmy", "mdy"):
            raise ValueError("decimal is . or , and dates is dmy or mdy")
        if kind == "json":
            self._json(text)
        elif kind == "csv":
            self._csv(text.removeprefix("\ufeff"))
        else:
            raise ValueError(f"{name} must be a .csv or .json file. Save a spreadsheet as CSV first")
        if not self.rows:
            raise ValueError(f"{name} has no payments in it")
        if len(self.rows) > MOST:
            raise ValueError(f"{name} has more than {MOST:,} rows. Split it into shorter periods")

    def _json(self, text):
        rows = json.loads(text, object_pairs_hook=_unique, parse_float=Decimal)
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError(f"{self.name} must be a list of payments")
        self.heads = list(dict.fromkeys(k for r in rows for k in r))
        self.rows = [(n, {k: "" if v is None else str(v).strip() for k, v in r.items()}, "")
                     for n, r in enumerate(rows, 1)]

    def _csv(self, text):
        first = [x for x in text.splitlines()[:20] if x.strip()]
        mark = max(",;\t", key=lambda d: max((x.count(d) for x in first), default=0))
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=mark, strict=True))
        except csv.Error:
            raise ValueError(f"{self.name} can't be read as CSV") from None
        known = {n for names in NAMES.values() for n in names} | {
            norm(c) for c in self.settings.get("columns", {}).values()}
        at = next((i for i, r in enumerate(rows[:20]) if sum(norm(c) in known for c in r) >= 2), None)
        if at is None:
            raise Ask([f"I can't find the headings in {self.name}. Which columns hold the amount and the date?"])
        self.heads = [c.strip() for c in rows[at]]
        named = [h for h in self.heads if h]
        if len(set(named)) != len(named):
            raise ValueError(f"{self.name} has two columns with the same heading")
        self.rows = []
        for n, r in enumerate(rows[at + 1:], at + 2):
            if any(c.strip() for c in r):
                extra = any(c.strip() for c in r[len(self.heads):]) or len(r) < len(self.heads)
                self.rows.append((n, dict(zip(self.heads, (c.strip() for c in r))),
                                  "it has missing or extra values" if extra else ""))

    def column(self, what: str) -> str | None:
        chosen = self.settings.get("columns", {}).get(what)
        if chosen is not None:
            if chosen not in self.heads:
                raise ValueError(f"{self.name} has no column called {chosen}")
            return chosen
        by_name = {norm(h): h for h in reversed(self.heads)}
        return next((by_name[n] for n in NAMES[what] if n in by_name), None)

    def references(self) -> dict[str, set[str]]:
        """Columns that could name a payment: a fitting heading, and values that mostly differ."""
        chosen = self.settings.get("columns", {}).get("reference")
        if chosen is not None and chosen not in self.heads:
            raise ValueError(f"{self.name} has no column called {chosen}")
        found = {}
        for head in [chosen] if chosen else self.heads:
            values = [v for _, r, _ in self.rows if (v := r.get(head, ""))]
            fits = REFERENCE.search(norm(head)) and not NOT_REFERENCE.search(norm(head)) \
                and norm(head) not in NAMES["type"] + NAMES["status"] + NAMES["date"] + NAMES["amount"]
            if values and (chosen or fits and len(set(values)) >= len(values) * 0.6):
                found[head] = set(values)
        return found

    def book(self, reference: str, other_currency: str = "") -> Book:
        """Every row under ``reference``. Raises Ask with everything that isn't clear."""
        asks, out = [], Book(self.name)
        cols = {what: self.column(what) for what in NAMES}
        if cols["amount"] is None:
            raise Ask([f"Which column in {self.name} holds the full amount, before fees? "
                       f"It has: {', '.join(h for h in self.heads if h)}."])

        def words(what, table):
            known = {**table, **{norm(k): v for k, v in self.settings.get(what + "s" if what == "type"
                                                                           else "statuses", {}).items()}}
            if cols[what]:
                new = sorted({r.get(cols[what], "") for _, r, _ in self.rows} - {""}, key=str.lower)
                new = [w for w in new if norm(w) not in known]
                if new:
                    asks.append(f"In {self.name}, what does {', '.join(repr(w[:40]) for w in new[:8])} "
                                f"mean in the {cols[what]} column?")
            return known
        types, statuses = words("type", TYPES), words("status", STATUSES)
        decimal = self._decimal([r.get(cols["amount"], "") for _, r, _ in self.rows], asks)
        order = self._dates([r.get(cols["date"], "") for _, r, _ in self.rows], asks) if cols["date"] else ""
        if asks:
            raise Ask(asks)
        fixed = str(self.settings.get("currency", other_currency)).upper()
        for n, r, why in self.rows:
            ref = r.get(reference, "")
            try:
                if why:
                    raise ValueError(why)
                kind = types.get(norm(r.get(cols["type"], ""))) if cols["type"] else None
                if kind == SKIP:
                    out.skipped += 1
                    continue
                if not ref:
                    raise ValueError("it has no reference")
                if cols["type"] and kind is None:
                    raise ValueError("it doesn't say what type it is")
                amount = _money(r.get(cols["amount"], ""), decimal)
                if amount == 0:
                    raise ValueError("its amount is zero")
                if kind == IN and amount < 0:
                    raise ValueError("it is money in, but the amount is negative")
                if kind == OUT:
                    amount = -abs(amount)
                status = statuses.get(norm(r.get(cols["status"], ""))) if cols["status"] else DONE
                if status is None:
                    raise ValueError("it has no status")
                currency = r.get(cols["currency"], "").upper() if cols["currency"] else fixed
                if cols["currency"] and not currency:
                    raise ValueError("it has no currency")
                day = _day(r.get(cols["date"], ""), order) if cols["date"] else None
                out.lines.append(Line(n, ref, amount, currency, day, status))
            except ValueError as exc:
                out.unread.append((n, ref, str(exc)))
        out.directed = bool(cols["type"]) or any(x.amount < 0 for x in out.lines)
        return out

    def _decimal(self, values, asks) -> str:
        if "decimal" in self.settings:
            return self.settings["decimal"]
        seen, doubt = set(), False
        for v in values:
            marks = re.sub(r"[^\d.,]", "", v)
            last = max(marks.rfind("."), marks.rfind(","))
            if last < 0:
                continue
            mark, other, after = marks[last], ("," if marks[last] == "." else "."), len(marks) - last - 1
            if marks.count(mark) > 1:
                seen.add(other)                       # 1,234,567
            elif other in marks or after != 3 or marks[:last] in ("", "0"):
                seen.add(mark)                        # 1,234.56, 12.5 and 0.125
            else:
                doubt = True                          # 1,234 or 1.234
        if len(seen) > 1 or doubt and not seen:
            asks.append(f"In {self.name}, is the decimal mark in the amounts a full stop or a comma?")
        return next(iter(seen), ".")

    def _dates(self, values, asks) -> str:
        if "dates" in self.settings:
            return self.settings["dates"]
        pairs = [(int(m[1]), int(m[2])) for v in values if (m := re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-]\d{4}", v))]
        first, second = any(a > 12 for a, _ in pairs), any(b > 12 for _, b in pairs)
        if pairs and first == second:
            asks.append(f"In {self.name}, do the dates put the day or the month first?")
        return "mdy" if second else "dmy"


def _money(text: str, decimal: str) -> Decimal:
    clean = re.sub(r"[\s\u00a0'’]|[A-Z]{3}|[£$€¥]", "", text).replace("−", "-")
    minus = clean.startswith("(") and clean.endswith(")")
    clean = clean.strip("()") if minus else clean
    clean = clean.replace("," if decimal == "." else ".", "").replace(decimal, ".")
    if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)", clean):
        raise ValueError("its amount can't be read")
    try:
        value = Decimal(clean)
    except InvalidOperation:
        raise ValueError("its amount can't be read") from None
    return -value if minus else value


def _day(text: str, order: str) -> date:
    try:
        if re.match(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text[:10])
        m = re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?!\d)", text)
        if m:
            a, b = int(m[1]), int(m[2])
            return date(int(m[3]), a if order == "mdy" else b, b if order == "mdy" else a)
        for shape in ("%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
            try:
                return datetime.strptime(text, shape).date()
            except ValueError:
                pass
    except ValueError:
        pass
    raise ValueError("its date can't be read")
