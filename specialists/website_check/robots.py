"""A site's rules for robots, read as RFC 9309 says: Python's own reader ignores ``*`` and ``$``."""
from __future__ import annotations

import re
import string
from urllib.parse import quote

# A hostile file can't make the check slow: past any of these, the answer to every page is no.
MAX_RULES, MAX_STARS, MAX_LENGTH = 2000, 5000, 2000
PLAIN = frozenset(string.ascii_letters + string.digits + "-._~")


def _normal(text: str) -> str:
    """One way of writing each address. A reserved character stays encoded: ``%2F`` isn't ``/``."""
    def one(found):
        letter = chr(int(found[1], 16))
        return letter if letter in PLAIN else found[0].upper()
    return quote(re.sub("%([0-9a-fA-F]{2})", one, text), safe=string.punctuation, errors="replace")


class Robots:
    def __init__(self, text: str, name: str):
        """Keep the rules for ``name``, or those for everyone if it isn't named."""
        # Only these two groups are kept, however many others the file names.
        groups: dict[str, list] = {name.lower(): [], "*": []}
        named, into, naming, stars = False, set(), False, 0
        for line in text.lstrip("\ufeff").splitlines():
            key, _, value = (part.strip() for part in line.partition("#")[0].partition(":"))
            key = key.lower()
            if key == "user-agent":
                if not naming:
                    into, naming = set(), True
                who = value.split("/")[0].strip().lower()
                if who in groups:
                    into.add(who)
                    named = named or who != "*"
            elif key in ("allow", "disallow"):
                naming = False
                if not value or not into:
                    continue
                stars += value.count("*")
                if len(value) > MAX_LENGTH or stars > MAX_STARS or sum(map(len, groups.values())) >= MAX_RULES:
                    named, groups = False, {"*": [_rule("/", False)]}
                    break
                for who in into:
                    groups[who].append(_rule(value, key == "allow"))
        self._rules = groups[name.lower()] if named else groups["*"]

    def allows(self, path: str) -> bool:
        """The longest rule that fits decides, and a tie is a yes."""
        path = _normal(path)
        fits = [(size, yes) for size, yes, parts, ends in self._rules if _fits(parts, ends, path)]
        return max(fits)[1] if fits else True


def _rule(text: str, yes: bool) -> tuple[int, bool, list[str], bool]:
    text = _normal(text)
    ends = text.endswith("$")
    return len(text), yes, (text[:-1] if ends else text).split("*"), ends


def _fits(parts: list[str], ends: bool, path: str) -> bool:
    """Plain searches, not a pattern, so a hostile rule can't make this slow."""
    first, *rest = parts
    if not path.startswith(first):
        return False
    at = len(first)
    if not rest:
        return not ends or at == len(path)
    for part in rest[:-1]:
        found = path.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    if ends:
        return path.endswith(rest[-1]) and len(path) - len(rest[-1]) >= at
    return path.find(rest[-1], at) >= 0
