"""The watcher for files lost in a restart (runtime/tower_assets/restart.js), run in Node with a pretend browser.

tests/test_restart_rendered.py checks the same page in a real browser, where there is one.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "runtime" / "tower_assets"

# Waits end at once. `answers` is what /healthz says each time it is asked.
BROWSER = """
const it = {textContent: "", className: ""}, out = {reloads: 0, asked: 0, waits: []}, on = {};
const kept = {...P.kept}, no = () => { throw new Error("blocked"); };
global.window = {addEventListener: (name, f) => { on[name] = f; }, location: {reload: () => { out.reloads += 1; }}};
global.document = {readyState: "complete", getElementById: () => it};
global.sessionStorage = {getItem: (k) => P.reading ? (k in kept ? kept[k] : null) : no(), setItem: (k, v) => { if (!P.writing) no(); kept[k] = String(v); }};
Object.defineProperty(global, "performance", {value: {getEntriesByType: () => [{type: P.opened}]}});
global.setTimeout = (f, ms) => { out.waits.push(ms); setImmediate(f); };
global.fetch = async () => { const a = P.answers[Math.min(out.asked++, P.answers.length - 1)];
  if (a === "refused") throw new Error("refused");
  return {ok: a === "up", json: async () => a === "page" ? JSON.parse("<!DOCTYPE") : {ok: a === "up"}}; };
require(P.file);
for (const tag of P.lost) on.error({target: tag});
let turns = 0; const end = () => { if (turns++ < 200) return setImmediate(end);
  process.stdout.write(JSON.stringify({...out, words: it.textContent, incomplete: window.QuadrahelmRestart.incomplete,
    kept: JSON.parse(kept["quadrahelm.reloads"] || "[]").length})); }; end();
"""
SCRIPT, STYLE = {"tagName": "SCRIPT"}, {"tagName": "LINK", "rel": "stylesheet"}


def opened(lost=(SCRIPT,), answers=("up",), before=(), reading=True, writing=True, how="navigate"):
    """Open the page with these parts lost, and say what it did."""
    if not shutil.which("node"):
        pytest.skip("needs Node")
    given = {"file": str(ASSETS / "restart.js"), "lost": list(lost), "answers": list(answers), "opened": how,
             "reading": reading, "writing": writing}
    ago = "[" + ",".join(f"Date.now() - {s * 1000}" for s in before) + "]"
    code = (f"const P = {json.dumps(given)}; P.kept = {{'quadrahelm.reloads': JSON.stringify({ago})}};" + BROWSER)
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_page_loads_the_watcher_before_every_other_file_of_its_own():
    page = (ASSETS / "jarvis.html").read_text()
    assert re.findall(r'<script[^>]*src="([^"?]*)', page)[0].endswith("/restart.js")


@pytest.mark.parametrize("part", [SCRIPT, STYLE])
def test_a_lost_part_waits_for_the_server_then_opens_the_page_again_once(part):
    got = opened([part, SCRIPT], ["refused", "page", "down", "up"])
    assert (got["asked"], got["reloads"], got["kept"]) == (4, 1, 1)
    assert "restarting" in got["words"] and got["incomplete"]
    assert min(got["waits"]) >= 3000                # it never hammers a server that is starting


def test_a_picture_that_fails_is_not_a_restart():
    got = opened([{"tagName": "IMG"}, {"tagName": "LINK", "rel": "icon"}])
    assert (got["asked"], got["reloads"], got["words"], got["incomplete"]) == (0, 0, "", False)


def test_it_stops_after_four_reloads_in_five_minutes_and_says_so():
    stuck = opened(before=[10, 20, 30, 40])
    assert stuck["reloads"] == 0 and "still isn’t loading" in stuck["words"]
    assert opened(before=[10, 20, 30, 400])["reloads"] == 1         # an old one doesn't count


@pytest.mark.parametrize("reading", [True, False])
def test_a_browser_that_keeps_nothing_gets_one_reload_and_no_more(reading):
    first = opened(reading=reading, writing=False)
    assert first["reloads"] == 1 and "restarting" in first["words"]
    again = opened(reading=reading, writing=False, how="reload")
    assert again["reloads"] == 0 and "still isn’t loading" in again["words"]
