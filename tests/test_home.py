"""The home screen (runtime/tower_assets/home.js and jarvis.html): the panels round the globe never cover each
other, the globe, the words or the buttons, at any window size; and the shell has the parts the scripts use."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "runtime" / "tower_assets"
NAMES = ["needs-you", "agents", "tasks", "qa", "prs", "replay", "ledger", "projects", "deploy", "learning", "controls"]
SIZES = [(320, 568), (360, 640), (390, 844), (430, 932), (760, 1024), (761, 700), (820, 1180), (1024, 700), (1060, 768),
         (1280, 720), (1440, 900), (1920, 1080), (2560, 1440)]
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def places(cases):
    code = (f"const H = require({json.dumps(str(ASSETS / 'home.js'))});"
            f"console.log(JSON.stringify({json.dumps(cases)}.map((c) => H.places(c))))")
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def cover(a, b):
    return min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"]) > .5 and min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"]) > .5


@needs_node
@pytest.mark.parametrize("loud", [{}, {"needs-you": 2}, {"controls": 3, "needs-you": 2, "ledger": 2}])
@pytest.mark.parametrize("more", [{}, {"lit": ["learning"]}, {"only": "qa"}, {"typing": True}])
def test_nothing_on_the_home_screen_covers_anything_else(loud, more):
    cases = [{"W": w, "H": h, "low": h - 70, "talk": 140, "names": NAMES, "loud": loud, **more} for w, h in SIZES]
    for case, got in zip(cases, places(cases)):
        where = (case["W"], case["H"])
        boxes = list(got["out"].items())
        for i, (name, a) in enumerate(boxes):
            assert a["w"] > 80 and a["h"] > 60, (where, name, a)
            assert a["x"] >= 0 and a["x"] + a["w"] <= case["W"] and a["y"] >= 0 and a["y"] + a["h"] <= case["H"], (where, name, a)
            for other, b in boxes[i + 1:]:
                assert not cover(a, b), (where, name, other)
            globe = {"x": got["cx"] - got["size"] / 2, "y": got["cy"] - got["size"] / 2, "w": got["size"], "h": got["size"]}
            assert not cover(a, globe), (where, name, "globe")
        assert got["size"] >= 90


@needs_node
def test_on_a_phone_what_needs_you_and_what_just_happened_come_first():
    base = {"W": 390, "H": 844, "low": 770, "talk": 140, "names": NAMES}
    calm, stopped, news = places([base, {**base, "loud": {"controls": 3}}, {**base, "lit": ["learning"]}])
    assert set(calm["out"]) == {"needs-you", "qa", "tasks", "agents"}
    assert "controls" in stopped["out"] and "learning" in news["out"] and "needs-you" in news["out"]


def test_every_part_the_scripts_ask_for_is_on_the_page():
    html = (ASSETS / "jarvis.html").read_text(encoding="utf-8")
    ids = re.findall(r'id="([\w-]+)"', html)
    assert len(ids) == len(set(ids))
    asked = set(re.findall(r'\$\("([\w-]+)"\)', (ASSETS / "home.js").read_text(encoding="utf-8")))
    assert asked and asked <= set(ids), asked - set(ids)
    for name in re.findall(r'(?:src|href)="/([\w.-]+\.(?:js|css))"', html):
        assert (ASSETS / name).exists(), name


def test_unknown_figures_on_the_home_screen_say_so():
    js = (ASSETS / "jarvis.js").read_text(encoding="utf-8")
    minis = js[js.index("function minis()"):js.index("function renderHome()")]
    assert 'reads.length ? String(checks.length) : "Unknown"' in minis
    assert 'week ? usd(week.committed_usd) : "Unknown"' in minis and '!sw ? "Unknown"' in minis
