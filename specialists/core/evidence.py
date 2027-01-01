"""What must be on file, what is, and what is missing or old. Several agents ask this."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Need:
    name: str
    good_for_days: int | None = None    # None: it doesn't age
    critical: bool = False


@dataclass(frozen=True)
class Proof:
    where: str                          # the place it is kept, never the content
    dated: date | None = None
    expires: date | None = None
    checked_by: str = ""                # the person who looked at it


def gaps(needs: Iterable[Need], held: Mapping[str, Proof], today: date) -> list[tuple[str, str, bool]]:
    """Each gap as (name, why, critical). Something undated or in the future isn't proof."""
    out = []
    for need in needs:
        proof = held.get(need.name)
        why = None
        if proof is None or not proof.where.strip():
            why = "missing"
        elif not proof.checked_by.strip():
            why = "nobody has checked it"
        elif proof.expires is not None and proof.expires < today:
            why = f"expired on {proof.expires}"
        elif need.good_for_days is not None and proof.dated is None:
            why = "has no date"
        elif proof.dated is not None and proof.dated > today:
            why = "is dated in the future"
        elif need.good_for_days is not None and (today - proof.dated).days > need.good_for_days:
            why = f"is older than {need.good_for_days} days"
        if why:
            out.append((need.name, why, need.critical))
    return out
