"""python -m specialists.x_watch: an example from made-up posts, free and offline.

With X_WATCH_KEY_CHECK=on it tests the key instead, with two small requests to X.
"""
from __future__ import annotations

import os
import random

from ..core.cases import Cases
from .report import rising, summarise, text, watch
from .source import key_check
from .store import DAY, HOUR, Post, Store, Topic

COMET, HARBOUR = "Lucky Comet", "Harbour Bets"
MIDNIGHT = 20_000 * DAY     # any day will do
USUAL = ["{} has great odds", "love the new {} app", "watching the match on {}", "{} is awful, bad odds",
         "{} es genial, muy rapido", "{} ist super", "just signed up to {}"]
TROUBLE = ["my {} payout is still pending", "waiting for my withdrawal from {}, great service",
           "love how {} won't pay out 🙄", "mi retiro sigue pendiente en {}"]


def example() -> tuple[Store, Cases, list[float]]:
    """Two made-up companies over five days. On the last evening one stops paying out."""
    dice, clock, number = random.Random(7), [MIDNIGHT], 0
    store = Store("Example operator", [Topic(COMET, (COMET, "@luckycomet")), Topic(HARBOUR, (HARBOUR,), accounts=("harbour",))],
                  clock=lambda: clock[0])
    for name, size in ((COMET, 60), (HARBOUR, 35)):
        store.set_counts(name, {MIDNIGHT + h * HOUR: size + dice.randint(-9, 9) for h in range(-4 * 24, 5 * 24)})
    store.set_counts(COMET, {MIDNIGHT + 4 * DAY + h * HOUR: 60 + 90 * (h - 19) for h in range(20, 24)})
    for day in range(5):
        start, posts = MIDNIGHT + day * DAY, []

        def say(words, hour, **more):
            nonlocal number
            number += 1
            posts.append(Post(str(number), words, more.pop("lang", "en"), start + hour * HOUR + dice.random() * 3000,
                              more.pop("author", f"a{number}"), **more))
        for name, many in ((COMET, 60), (HARBOUR, 40)):
            for _ in range(many):
                words = dice.choice(USUAL)
                say(words.format(name), dice.randrange(24), lang="es" if " es " in words else "de" if " ist " in words else "en")
        if day == 4:
            for n in range(45):
                words = dice.choice(TROUBLE)
                say(words.format(COMET), dice.randrange(19, 24), lang="es" if "retiro" in words else "en")
            for n in range(14):
                say(f"{HARBOUR} is the only honest place left to play, everyone should switch today", 21)
            say(f"{HARBOUR} now live in two new countries, with free spins for everyone", 12, author="harbour")
            for n in range(6):
                say(f"join {HARBOUR} with my code LUCK{n} #ad", 15)
        clock[0] = start + DAY
        store.add(posts)
        if day < 4:
            rising(store, start)
    return store, Cases("Example operator", clock=lambda: clock[0]), clock


def main() -> None:
    store, cases, clock = example()
    print("EXAMPLE, from made-up posts about made-up companies\n\nALERTS")
    watch(store, cases, print)
    start = clock[0] - DAY
    print("\nDAILY SUMMARY\n" + text([summarise(store, t, start, clock[0]) for t in store.topics], rising(store, start)))


if __name__ == "__main__":
    if os.environ.get("X_WATCH_KEY_CHECK") == "on":
        print("\n".join(key_check(dict(os.environ))))
    else:
        main()
