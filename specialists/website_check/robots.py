"""A site's rules for robots, read as RFC 9309 says: Python's own reader ignores ``*`` and ``$``."""
from __future__ import annotations

from urllib.parse import unquote


MAX_RULES = 2000


class Robots:
    def __init__(self, text: str, name: str):
        """Keep the rules for ``name``, or those for everyone if it isn't named."""
        groups: dict[str, list[tuple[str, bool]]] = {}
        names, naming = [], False
        for line in text.lstrip("\ufeff").splitlines():
            key, _, value = (part.strip() for part in line.partition("#")[0].partition(":"))
            key = key.lower()
            if key == "user-agent":
                names = (names if naming else []) + [value.split("/")[0].strip().lower()]
                groups.setdefault(names[-1], [])
                naming = True
            elif key in ("allow", "disallow"):
                naming = False
                if value:
                    for group in set(names):
                        groups[group].append((value, key == "allow"))
        self._rules = groups.get(name.lower(), groups.get("*", []))
        if len(self._rules) > MAX_RULES:  # too many to keep to, which is a no
            self._rules = [("/", False)]

    def allows(self, path: str) -> bool:
        """The longest rule that fits decides, and a tie is a yes."""
        fits = [(len(rule), yes) for rule, yes in self._rules if _fits(rule, path)]
        return max(fits)[1] if fits else True


def _fits(rule: str, path: str) -> bool:
    """Plain searches, not a pattern: a hostile rule can't make this slow."""
    path, ends = unquote(path), rule.endswith("$")
    first, *rest = map(unquote, (rule[:-1] if ends else rule).split("*"))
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
