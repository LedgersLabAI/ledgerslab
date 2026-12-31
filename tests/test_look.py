"""Quadrahelm's colour (runtime/tower_assets/look.js), run in Node: what turns, what stays, and what is asked for."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "runtime" / "tower_assets"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def node(code):
    done = subprocess.run(["node", "-e", f"const L = require({json.dumps(str(ASSETS / 'look.js'))});" + code],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_blues_turn_and_colours_with_a_meaning_stay():
    out = node("""console.log(JSON.stringify(L.css("a:#2B4DF0;b:rgba(63, 91, 216, .5);good:#1D7F5C;bad:#B03C58;w:#FFFFFF", L.parse("red"))))""")
    assert "#2B4DF0" not in out and "63, 91" not in out and "/ .5" in out
    assert "good:#1D7F5C;bad:#B03C58;w:#FFFFFF" in out


def test_blue_changes_nothing():
    assert node('console.log(JSON.stringify([L.css("#2B4DF0", L.parse("blue")), L.css("#2B4DF0", null)]))') == ["#2B4DF0"] * 2


def luminance(rgb):
    lin = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in (c / 255 for c in rgb)]
    return .2126 * lin[0] + .7152 * lin[1] + .0722 * lin[2]


@pytest.mark.parametrize("colour", ["red", "gold", "green", "purple", "pink", "silver", "orange"])
def test_text_stays_readable_in_every_colour(colour):
    """Ink and links on their own backgrounds, dark and light, keep at least 4.5 to 1."""
    pairs = [("#1A1D3A", "#F1F3FD"), ("#4E5478", "#F1F3FD"), ("#3F5BD8", "#FFFFFF"), ("#FFFFFF", "#2B4DF0")]
    out = node(f"""console.log(JSON.stringify({json.dumps(pairs)}.map((p) => p.map((c) => L.css(c, L.parse("{colour}"))))))""")
    for pair in out:
        rgb = [[int(c[i:i + 2], 16) for i in (1, 3, 5)] if c[0] == "#" else [int(n) for n in re.findall(r"\d+", c)[:3]]
               for c in pair]
        a, b = sorted((luminance(c) for c in rgb), reverse=True)
        assert (a + .05) / (b + .05) >= 4.5, (colour, pair)


def test_what_is_asked_for():
    said = {"change the design of Quadrahelm to red": "red", "make everything yellow": "yellow", "gold": "gold",
            "can you change the colour of this dashboard to yellow": "yellow", "go back to blue": "blue",
            "back to the normal colour": "blue", "why is the red team busy": None, "show me the agents": None}
    got = node(f"console.log(JSON.stringify({json.dumps(list(said))}.map((t) => (L.asked(t) || {{}}).name || null)))")
    assert dict(zip(said, got)) == said


def test_the_globes_numbers_give_its_own_blue_back():
    m = node('console.log(JSON.stringify(L.matrix(L.parse("blue"))))')
    assert m == pytest.approx([1, 0, 0, 0, 1, 0, 0, 0, 1], abs=1e-6)
