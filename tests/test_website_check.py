"""The website health check, proved on our own practice site. No other site is contacted."""
import json
import tracemalloc
from datetime import date

import pytest

from specialists.core.cases import Cases
from specialists.core.exam import Question, sit
from specialists.defender.watch import Event, Settings, Watcher, watched_from
from specialists.website_check import checker, checks, gateway as gw
from specialists.website_check.checker import check
from specialists.website_check.gateway import Encryption, Gateway, Reply
from specialists.website_check.practice import HOST, MAIL, PLANTABLE, health_check, practice
from specialists.website_check.robots import MAX_LENGTH, MAX_RULES, MAX_STARS, Robots
from specialists.website_check.scope import Refused, Site, allowed, sign

KEY = b"k" * 32


def rules(report):
    return {fault.rule for fault in report.faults}


def door(site, *, entries=None, log=None, stopped=lambda: False, **options):
    text = sign(entries or [site.site()], KEY)
    options.setdefault("sleep", lambda seconds: None)
    return Gateway(lambda: text, KEY, log or Cases("test"), stopped, trust=site.trust(), **options)


def test_it_names_each_planted_weakness_and_nothing_else():
    questions = [Question(f"only {rule}", frozenset([rule]), {rule}, True) for rule in PLANTABLE]
    questions += [Question("repaired", frozenset(), set(), False)]
    score = sit(lambda plants: rules(health_check(plants)), questions)
    assert score.passed(), score


def test_an_old_kind_of_encryption_is_a_fault():
    seen = lambda version: checks.encryption(HOST, Encryption(version, None, 10**10), 0)
    assert {f.rule for f in seen("TLSv1.1")} == {"WC-3"}
    assert not seen("TLSv1.2") and not seen("TLSv1.3")


def test_it_only_does_what_a_visitor_would():
    with practice(PLANTABLE) as site:
        report = check(door(site), HOST, site.records)
        assert {method for method, _ in site.seen} == {"GET", "HEAD"}
        paths = {path for _, path in site.seen}
        # Every address is the front page, the robots file, or one the site links to.
        assert paths == {"/", "/robots.txt", "/games", "/promotions/", "/backup/players.sql"}
        assert ("GET", "/backup/players.sql") not in site.seen  # shown to open, never downloaded
        assert "made-up-secret" not in report.text()


def test_what_could_not_be_checked_is_said():
    with practice() as site:
        report = check(door(site), HOST)
        assert any(line.startswith("Email protection") for line in report.not_checked)
        assert "## Not checked" in report.text()


@pytest.mark.parametrize("change", [
    {"host": "*.example"}, {"host": "Example.com"}, {"host": "a.example/x"}, {"permission": " "},
    {"authorised_by": ""}, {"seconds_between": 0.5}, {"daily_requests": 501}, {"daily_requests": True},
    {"since": "2026-02-01", "until": "2026-01-01"},
])
def test_a_careless_entry_is_not_accepted(change):
    good = {"host": "shop.example", "authorised_by": "a", "permission": "b", "hosting": "c",
            "since": "2026-01-01", "until": "2026-01-31"}
    Site(**good)
    with pytest.raises(ValueError):
        Site(**{**good, **change})


def test_only_the_signed_list_in_date_and_the_exact_name_is_allowed():
    site = Site("shop.example", "a", "b", "c", "2026-01-01", "2026-01-31")
    text = sign([site], KEY)
    assert allowed(text, KEY, "shop.example", date(2026, 1, 31)) == site
    changed = json.loads(text)
    changed["sites"][0]["host"] = "bank.example"
    for args in [(json.dumps(changed), KEY, "bank.example", date(2026, 1, 2)),
                 (text, b"x" * 32, "shop.example", date(2026, 1, 2)),
                 (text, KEY, "www.shop.example", date(2026, 1, 2)),
                 (text, KEY, "shop.example", date(2026, 2, 1)),
                 ("", KEY, "shop.example", date(2026, 1, 2)),
                 (sign([site, site], KEY), KEY, "shop.example", date(2026, 1, 2))]:
        with pytest.raises(Refused):
            allowed(*args)


def test_a_real_site_is_refused_even_when_signed(monkeypatch):
    def no_connection(*args, **kwargs):
        raise AssertionError("it tried to connect")
    monkeypatch.setattr(gw.socket, "create_connection", no_connection)
    log = Cases("test")
    with practice() as site:
        entry = site.site(host="shop.example", https_port=443, http_port=80)
        for found in (["203.0.113.5"], ["127.0.0.1", "203.0.113.5"], []):
            door_ = door(site, entries=[entry], log=log, addresses=lambda host, port: found)
            with pytest.raises(Refused, match="switched off"):
                door_.read("https://shop.example/")
    assert [body["found"]["did"] for _, _, body in log.history("shop.example")] == ["refused"] * 3


def test_the_stop_switch_the_port_and_the_daily_limit():
    with practice() as site:
        with pytest.raises(Refused, match="stop switch"):
            check(door(site, stopped=lambda: True), HOST)
        with pytest.raises(Refused, match="port"):
            door(site).read(f"https://{HOST}:1/")
        assert site.seen == []
        log, entry = Cases("test"), site.site(daily_requests=2)
        page = f"https://{HOST}:{site.https_port}/"
        for _ in range(2):  # a new gateway each time: the log keeps the count
            door(site, entries=[entry], log=log).read(page)
        with pytest.raises(Refused, match="limit"):
            door(site, entries=[entry], log=log).read(page)
        assert len(site.seen) == 2


def test_it_waits_between_requests_and_looks_at_the_switch_again():
    with practice() as site:
        waits, stop, clock = [], [], lambda: 1_798_700_000.0
        door_ = door(site, clock=clock, log=Cases("test", clock=clock), stopped=lambda: bool(stop),
                     entries=[site.site(since="2026-01-01", until="2027-12-31")],
                     sleep=lambda s: (waits.append(s), stop.append(1)))
        page = f"https://{HOST}:{site.https_port}/"
        door_.read(page)
        with pytest.raises(Refused, match="stop switch"):
            door_.read(page)
        assert waits == [1.0] and len(site.seen) == 1


def test_it_leaves_a_failing_site_alone():
    with practice() as site:
        entry = site.site(https_port=1)  # nothing answers there
        door_ = door(site, entries=[entry])
        for _ in range(3):
            with pytest.raises(OSError):
                door_.read(f"https://{HOST}:1/")
        with pytest.raises(Refused, match="kept failing"):
            door_.read(f"https://{HOST}:1/")


@pytest.mark.parametrize("url", ["ftp://localhost/", "https://me:pw@localhost/", "https://localhost/?id=1",
                                 "https://localhost/a b", "file:///etc/passwd"])
def test_an_odd_address_is_refused(url):
    with practice() as site, pytest.raises(Refused, match="plain page"):
        door(site).read(url)


def test_text_from_a_site_can_not_shape_the_report():
    reply = Reply("https://a.example/", 200, (("Server", "x/1.2\n## Critical: `<b>`"),), "")
    shown = [f.evidence for f in checks.headers(reply) if f.rule == "WC-16"]
    assert shown and not set("\n#`<>") & set(shown[0])


@pytest.mark.parametrize("path,weak", [
    ("jquery-3.4.1.min.js", True), ("jquery-3.5.0.js", False), ("jquery@1.9.1/dist/jquery.js", True),
    ("bootstrap/4.3.0/css/x.css", True), ("bootstrap/3.4.1/x.css", False), ("jquery-ui-1.9.2.js", False),
    ("lodash.js/4.17.23/lodash.js", True), ("lodash@4.18.0/lodash.js", False), ("moment.js/2.29.4/moment.js", False), ("moment-2.10.0.js", False),
])
def test_library_versions(path, weak):
    page = checks.Page(Reply("https://a.example/", 200, (), f'<script src="/{path}"></script>'))
    assert bool(checks.libraries(page)) is weak


def test_email_records():
    good = ["v=spf1 include:mail.example -all"], ["v=DMARC1; p=quarantine"]
    found = lambda spf, dmarc: {f.rule for f in checks.email(MAIL, spf, dmarc)}
    assert found(*good) == set()
    assert "WC-17" in found(good[0] * 2, good[1])  # two records count as none
    assert found(good[0], []) == {"WC-18"}


class Scripted:
    """Stands in for the gateway with fixed answers, for replies our practice site can't give."""

    def __init__(self, pages):
        self.pages, self.asked, self.heads = pages, [], []

    def site(self, host):
        return Site(host, "a", "b", "c", "2026-01-01", "2026-01-31")

    def encryption(self, host):
        return Encryption("TLSv1.3", None, 10**10)

    def read(self, url, *, only_headers=False):
        (self.heads if only_headers else self.asked).append(url)
        status, head, body = self.pages.get(url, (404, (), ""))
        return Reply(url, status, head, body)

    def record(self, host, body):
        pass


HTML = ("Content-Type", "text/html")
HOME = "https://a.example/"


def test_a_page_or_redirect_that_can_not_be_read_does_not_end_the_check(monkeypatch):
    site = Scripted({HOME: (200, (HTML, ("Location", "https://[bad/")), '<a href="/odd">x</a><a href="/next">x</a>'),
                     HOME + "odd": (200, (HTML,), "odd"), HOME + "next": (200, (HTML,), "")})
    feed = checks.Page.feed
    monkeypatch.setattr(checks.Page, "feed", lambda self, text: 1 / 0 if text == "odd" else feed(self, text))
    report = check(site, "a.example")
    assert HOME + "next" in site.asked and report.pages == 2
    assert any(line.startswith("Page https://a.example/odd") for line in report.not_checked)


@pytest.mark.parametrize("rules_file,read", [
    ((200, (), "User-agent: *\nDisallow: /games"), False), ((503, (), ""), False), ((404, (), ""), True),
    ((301, (("Location", "/r"),), ""), False),
    ((200, (), "User-agent: LedgersLab-website-check\nDisallow: /games\n\nUser-agent: *\nAllow: /"), False)])
def test_the_rules_for_robots_are_kept_and_what_they_hide_is_said(rules_file, read):
    site = Scripted({HOME: (200, (HTML,), '<a href="/games">x</a>'), HOME + "robots.txt": rules_file})
    report = check(site, "a.example")
    assert (HOME + "games" in site.asked) is read
    assert any("rules for robots keep out" in line for line in report.not_checked) is not read


@pytest.mark.parametrize("rule,path,yes", [
    ("Disallow: /priv*", "/private/a", False), ("Disallow: /*secret$", "/x/secret", False),
    ("Disallow: /*secret$", "/x/secrets", True), ("Disallow: /a$", "/a", False), ("Disallow: /a$", "/ab", True),
    ("Disallow: /*a*b*c", "/1a2b3c4", False), ("Disallow: /*a*b*c", "/1c2b3a", True), ("Disallow: /*aa$", "/a", True),
    ("Disallow: /a\nAllow: /a/b", "/a/b/c", True), ("Disallow: /a\nAllow: /a", "/a", True), ("Disallow:", "/a", True),
    ("Disallow: /%67ames", "/games", False), ("Disallow: /games # closed", "/g%61mes", False),
    ("Disallow: /\nAllow: /public/", "/public%2Fhidden", False), ("Allow: /%61%62\nDisallow: /ab/c", "/ab/c", False),
    ("Disallow: /caf%c3%a9", "/café", False), ("Disallow: /a%2fb", "/a%2Fb", False),
    ("Sitemap: /s\nUser-agent: other\nDisallow: /a", "/a", False), ("Allow: /\nUser-agent: other\nDisallow: /a", "/a", True),
])
def test_rules_for_robots(rule, path, yes):
    assert Robots("User-agent: *\n" + rule, "me").allows(path) is yes


def test_rules_for_robots_that_name_us_come_first_and_too_many_are_a_no():
    named = Robots("User-agent: ME/2\nDisallow: /a\n\nUser-agent: *\nDisallow: /b\n\nUser-agent: me\nDisallow: /c", "Me")
    assert [named.allows(path) for path in ("/a", "/b", "/c")] == [False, True, False]
    assert Robots("User-agent: me\nDisallow:\nUser-agent: *\nDisallow: /", "me").allows("/a")
    shared = Robots("User-agent: you\nUser-agent: me\nSitemap: /s\nDisallow: /a", "me")
    assert not shared.allows("/a") and shared.allows("/b")


@pytest.mark.parametrize("much", ["Allow: /x\n" * (MAX_RULES + 1), "Allow: /x" + "x" * MAX_LENGTH,
                                  f"Allow: /{'*a' * 900}\n" * (MAX_STARS // 900 + 1)])
def test_more_rules_for_robots_than_can_be_kept_to_are_a_no(much):
    for name in ("me", "*"):
        assert not Robots(f"User-agent: {name}\n{much}", "me").allows("/a")
    assert Robots(f"User-agent: you\n{much}", "me").allows("/a")


def test_rules_for_many_other_robots_cost_next_to_nothing():
    text = "".join(f"User-agent: robot-{n}\n" for n in range(9000)) + "Disallow: /x\n" * 9000
    text += "User-agent: me\n" * 9000 + "Disallow: /a\n"
    tracemalloc.start()
    try:
        robots = Robots(text, "me")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 10_000_000 and not robots.allows("/a") and robots.allows("/x")


@pytest.mark.parametrize("link", ["/backup/players%2Esql", "/data%252Esql", "/a/%2E%2E/backup/players%2Esql",
                                  "/%2Egit/config", "/players.sql/", "/repo/.git/config%20backup", "/players.sql.",
                                  "/players.sql%20", "/players.sql;jsessionid=1", "/dir%5C.git%5Cconfig",
                                  "/x.sql/%2E%2E/about.sql"])
def test_a_private_file_is_never_downloaded_however_its_address_is_written(link):
    site = Scripted({HOME: (200, (HTML,), f'<a href="{link}">x</a>'), HOME[:-1] + link: (200, (), "secret")})
    report = check(site, "a.example")
    assert site.heads == [HOME[:-1] + link] and "WC-13" in rules(report)


@pytest.mark.parametrize("link", ["/log%6Fut", "/%6cogout", "/account/%64elete", "/log%256Fut", "/delete/%2e%2e/about", "/a%5Clog-out"])
def test_a_link_that_changes_something_is_left_alone_however_it_is_written(link):
    site = Scripted({HOME: (200, (HTML,), f'<a href="{link}">x</a>')})
    check(site, "a.example")
    assert HOME[:-1] + link not in site.asked


def test_it_stays_on_the_secure_site_and_stops_after_enough_pages_and_links(monkeypatch):
    monkeypatch.setattr(checker, "MAX_LINKS", 50)
    links = ["https://b.example/x", "http://a.example/x", "https://a.example:8443/x", *(f"/p{n}" for n in range(99))]
    site = Scripted({HOME: (200, (HTML,), "".join(f'<a href="{a}">x</a>' for a in links)),
                     **{f"{HOME}p{n}": (200, (HTML,), "") for n in range(99)}})
    report = check(site, "a.example")
    assert not set(links[:3]) & set(site.asked)
    assert report.pages == 20 and len(site.asked) == 22  # with the plain address and the rules for robots
    assert {"30 more linked pages: the check stops after 20", "Links after the first 50"} <= set(report.not_checked)


def test_a_cookie_value_is_never_kept():
    reply = Reply(HOME, 200, (("Set-Cookie", "language=made-up-secret"), ("Set-Cookie", "session=made-up-secret")), "")
    found = checks.cookies(reply)
    assert {f.rule for f in found} == {"WC-10", "WC-11"} and "made-up-secret" not in str(found)


@pytest.mark.parametrize("back,waits", [(30, [31.0]), (3600, [])])
def test_a_clock_that_goes_back_can_not_shorten_the_wait(back, waits):
    now, slept = [1_798_700_000.0], []
    clock = lambda: now[0]
    with practice() as site:
        door_ = door(site, clock=clock, log=Cases("test", clock=clock), sleep=slept.append,
                     entries=[site.site(since="2026-01-01", until="2027-12-31")])
        page = f"https://{HOST}:{site.https_port}/"
        door_.read(page)
        now[0] -= back
        if waits:
            door_.read(page)
        else:
            with pytest.raises(Refused, match="clock"):
                door_.read(page)
    assert slept == waits


@pytest.mark.parametrize("link", ["/backup/my%20file.sql", "/backup/players%2Esql", "/backup/caf%C3%A9.sql",
                                  "/backup/100%25.sql", "/backup/" + "long-" * 30 + ".sql"])
def test_an_exposed_file_reaches_the_defender_however_its_address_is_written(link):
    site = Scripted({HOME: (200, (HTML,), f'<a href="{link}">x</a>'), HOME[:-1] + link: (200, (), "")})
    watcher = Watcher(Settings(watched=watched_from(check(site, "a.example").faults)))
    assert [a.rule for a in watcher.see(Event(1.0, "request", "203.0.113.1", path=link))] == ["DF-7"]
    assert not watcher.see(Event(2.0, "request", "203.0.113.1", path="/"))


@pytest.mark.parametrize("rule,link", [("/secret$", "/public%2F..%2Fsecret"),
                                       ("/private%2F..%2Fpublic", "/private%2F..%2Fpublic"),
                                       ("/backup/", "/backup/players.sql")])
def test_rules_for_robots_hold_for_the_address_as_written_and_as_opened(rule, link):
    site = Scripted({HOME: (200, (HTML,), f'<a href="{link}">x</a>'),
                     HOME + "robots.txt": (200, (), f"User-agent: *\nDisallow: {rule}")})
    report = check(site, "a.example")
    assert HOME[:-1] + link not in site.asked + site.heads
    assert any("rules for robots keep out" in line for line in report.not_checked)


@pytest.mark.parametrize("link", ["/a%" + "25" * 11 + "2Esql", "/" + "a" * 2001])
def test_an_address_too_odd_to_judge_is_not_opened_and_is_said(link):
    site = Scripted({HOME: (200, (HTML,), f'<a href="{link}">x</a>')})
    report = check(site, "a.example")
    assert len(site.asked) == 3 and not site.heads
    assert any("to judge" in line for line in report.not_checked)
