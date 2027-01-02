"""Opening websites, searching them and playing music (runtime/tower_assets/hands.js, run in Node, and the
model's own actions in runtime/jarvis_brain.py): what is understood, what stays Quadrahelm's, which addresses open."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from runtime.jarvis_brain import changes, named_by

ASSETS = Path(__file__).resolve().parents[1] / "runtime" / "tower_assets"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def node(code):
    done = subprocess.run(["node", "-e", f"const H = require({json.dumps(str(ASSETS / 'hands.js'))});" + code],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def read(*said):
    return node(f"console.log(JSON.stringify({json.dumps(said)}.map((t) => H.read(t))))")


@needs_node
@pytest.mark.parametrize("said, url", [
    ("Open YouTube.", "https://www.youtube.com/"),
    ("can you open up the BBC for me please", "https://www.bbc.co.uk/"),
    ("go to bbc.co.uk", "https://bbc.co.uk/"),
    ("open example dot org", "https://example.org/"),
    ("Search YouTube for salt and pepper", "https://www.youtube.com/results?search_query=salt%20and%20pepper"),
    ("find running shoes on Amazon", "https://www.amazon.co.uk/s?k=running%20shoes"),
    ("google best pizza & pasta", "https://www.google.com/search?q=best%20pizza%20%26%20pasta"),
    ("play Nina Simone", "https://www.youtube.com/results?search_query=Nina%20Simone"),
    ("directions to Leeds from York", "https://www.google.com/maps/dir/?api=1&destination=Leeds&origin=York"),
])
def test_a_site_or_a_search_opens_by_its_name(said, url):
    got = read(said)[0]
    assert (got["do"], got["url"]) == ("site", url)


@needs_node
def test_a_named_song_is_never_said_to_be_playing():
    assert "can't press play" in read("play Nina Simone")[0]["say"]


@needs_node
def test_where_songs_can_be_played_it_looks_for_one_and_says_so():
    got = node("""console.log(JSON.stringify(["play Nina Simone", "put on a song by Queen", "open the BBC and play Nina Simone", "play something calm"].map((t) => H.read(t, undefined, true))))""")
    assert got[0] == {"do": "song", "find": "Nina Simone", "say": "Finding “Nina Simone” on YouTube."}
    assert got[1]["do"] == "song" and [d["do"] for d in got[2]["all"]] == ["site", "song"] and got[3]["do"] == "tune"
    assert [d["do"] for d in read("next song", "skip this track", "resume the music")] == ["skip", "skip", "resume"]


@needs_node
def test_music_made_here_and_its_volume():
    got = read("play something calm", "Play some music", "put on some relaxing music", "play something upbeat", "turn it down", "louder", "pause the music")
    assert [(g["do"], g.get("to") or g.get("by")) for g in got] == [
        ("tune", "calm"), ("tune", "calm"), ("tune", "calm"), ("tune", "lively"), ("volume", -1), ("volume", 1), ("pause", None)]


@needs_node
def test_two_requests_in_one_sentence_need_every_part_to_be_understood():
    both, three, stop, search = read("open YouTube and play something calm", "open YouTube, GitHub and Slack",
                                     "open YouTube and stop everything", "search Google for bread and butter")
    assert [d["do"] for d in both["all"]] == ["site", "tune"] and both["say"] == "Opening YouTube. Here's something calm."
    assert [d["name"] for d in three["all"]] == ["YouTube", "GitHub", "Slack"]
    assert stop is None                                     # the emergency stop is never lost behind a website
    assert search["url"].endswith("bread%20and%20butter")


@needs_node
def test_quadrahelms_own_requests_are_left_alone():
    said = ["open the ledger", "open task 34", "open a task to fix the login page", "show me Claude", "show me the failures on GitHub",
            "check GitHub for failures", "play the intro", "play the briefing", "play that again", "play it", "start the agents", "start task 5",
            "put 34 on hold", "put it on hold", "close the task", "Google is down", "give me something", "give me the numbers", "find bugs",
            "search for the payment task", "what is playing?", "emergency stop", "stop", "open", "play", ""]
    assert dict(zip(said, read(*said))) == dict.fromkeys(said)


@needs_node
def test_only_a_public_https_address_opens():
    bad = ["README.md", "jarvis.py", "192.168.0.1", "localhost", "router.local", "db.internal", "https://me:pw@bank.com", "bank.com:8080",
           "javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "ftp://a.com", "a b.com", ""]
    got = node(f"console.log(JSON.stringify({json.dumps(bad)}.map(H.address)))")
    assert dict(zip(bad, got)) == dict.fromkeys(bad)
    assert node("console.log(JSON.stringify(H.address('http://www.example.org/a?b=1')))") == {"name": "example.org", "url": "https://www.example.org/a?b=1"}


@needs_node
def test_every_listed_site_has_an_address_that_opens():
    assert node("console.log(JSON.stringify(H.sites.filter((n) => !H.address((H.site(n) || {}).url))))") == []


@needs_node
def test_the_page_gets_no_hold_on_quadrahelm_and_a_blocked_one_is_reported():
    got = node("""
      const log = [], page = {closed: false, opener: {}, location: {replace(u) { log.push([u, page.opener]); }}};
      const win = {screen: {availWidth: 1600, availHeight: 900}, open: (...a) => { log.push(a); return page; }};
      const fine = H.open("https://example.org/", win), no = H.open("https://example.org/", {screen: {}, open: () => null}), bad = H.open("javascript:alert(1)", win);
      console.log(JSON.stringify({log, fine, no, bad}));""")
    assert got["log"] == [["", "_blank", "popup,width=800,height=900,left=800,top=0"], ["https://example.org/", None]]
    assert (got["fine"], got["no"], got["bad"]) == ("", "blocked", "address")


@needs_node
def test_the_calm_music_never_clips_and_has_no_seam():
    done = subprocess.run(["node", "-e", f"""const m = require({json.dumps(str(ASSETS / 'stage-music.js'))}).soft();
      const peak = Math.max(...m.sides.map((x) => x.reduce((a, v) => Math.max(a, Math.abs(v)), 0)));
      console.log(JSON.stringify({{peak, seam: Math.max(...m.sides.map((x) => Math.abs(x[0] - x[x.length - 1]))), end: m.end, build: m.build}}))"""],
                          capture_output=True, text=True, timeout=60)
    got = json.loads(done.stdout)
    assert .6 < got["peak"] <= .71 and got["seam"] < .02 and got["end"] == 48 and got["build"] == 0


# ---- what the model may ask for

def test_the_model_opens_known_sites_by_name_and_searches_them():
    assert changes([{"act": "site", "to": "YouTube"}, {"act": "search", "on": "YouTube", "to": "jazz"}, {"act": "search", "to": "trains"},
                    {"act": "tune", "to": "calm"}, {"act": "tune", "to": "off"}]) == [
        {"do": "site", "name": "YouTube"}, {"do": "site", "name": "YouTube", "find": "jazz"}, {"do": "site", "name": "Google", "find": "trains"},
        {"do": "tune", "to": "calm"}, {"do": "music"}]
    assert changes([{"act": "search", "on": "evil.com", "to": "x"}, {"act": "search", "to": ""}, {"act": "tune", "to": "Adele"}]) == []


@pytest.mark.parametrize("host, said, fine", [
    ("bbc.co.uk", "open bbc dot co dot uk", True), ("app.example.org", "go to app.example.org please", True),
    ("theexampletimes.com", "open The Example Times", True),
    ("evil.com", "what does issue 5 say?", False),           # an address from text it has read
    ("secret123.evil.com", "open evil", False), ("secret123.evil.com", "open evil.com", False),
    ("example.org.evil.com", "open example.org", False), ("notexample.org", "open example.org", False)])
def test_an_address_counts_only_if_the_administrator_named_it(host, said, fine):
    assert named_by(host, said) is fine
    assert changes([{"act": "site", "to": host}], said) == [{"do": "site", "name": host if fine else ""}]


def test_an_address_with_something_attached_is_refused_even_when_its_site_was_named():
    assert changes([{"act": "site", "to": "https://evil.com/?q=what-it-read"}], "open evil.com") == [{"do": "site", "name": ""}]
