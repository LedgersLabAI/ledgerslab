"""The X agent: made-up posts about made-up companies. No network, no model."""
import ast
import json
import pathlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import pytest

from specialists.core.cases import Cases
from specialists.core.exam import Question, sit
from specialists.x_watch import __main__ as demo, report, source
from specialists.x_watch.reader import NEGATIVE as NEG, POSITIVE as POS, UNCLEAR as UNC, Reading, read
from specialists.x_watch.report import alerts, records, rising, summarise, voices, watch
from specialists.x_watch.source import LimitReached, Unavailable, X, collect, daily_limit, key_check, search_for
from specialists.x_watch.store import CONFIRM, DAY, HOUR, KEEP, Post, Store, Topic

NOW = 20_000 * DAY
COMET = Topic("Lucky Comet", ("Lucky Comet", "@luckycomet"))


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    return Store("operator-a", [COMET], clock=clock)


def post(n, text="Lucky Comet is great", ago=HOUR, lang="en", **more):
    return Post(str(n), text, lang, NOW - ago, more.pop("author", f"author{n}"), **more)


# name, post, language, the right mood, and the problem that must be found
MOODS = [
    ("late payout", "my Lucky Comet withdrawal has been pending for 6 days", "en", NEG, "payouts"),
    ("sarcasm", "Great, day 9 of waiting for my withdrawal. Love it.", "en", NEG, "payouts"),
    ("mocking", "best casino ever 🙄", "en", NEG, None),
    ("slang against", "Lucky Comet is cooked, total rug pull", "en", NEG, None),
    ("rigged", "their games are rigged", "en", NEG, "fairness"),
    ("locked out", "they locked my account after a win", "en", NEG, "accounts"),
    ("hack", "Lucky Comet got hacked, wallets drained", "en", NEG, "hack"),
    ("wrong result", "they settled my bet wrong again", "en", NEG, "settlement"),
    ("not good", "honestly not good", "en", NEG, None),
    ("spanish", "mi retiro sigue pendiente, son unos ladrones", "es", NEG, "payouts"),
    ("portuguese", "meu saque está travado há 3 dias", "pt", NEG, "payouts"),
    ("german", "Auszahlung seit Tagen blockiert, Abzocke", "de", NEG, "payouts"),
    ("turkish", "param gelmedi, dolandırıcı bunlar", "tr", NEG, "payouts"),
    ("curly apostrophe", "I can’t withdraw anything", "en", NEG, "payouts"),
]
ORDINARY = [
    ("praise", "love this site, instant payouts", "en", POS),
    ("slang for", "W site, lfg 🚀", "en", POS),
    ("spanish praise", "excelente, muy rápido", "es", POS),
    ("a denial", "Lucky Comet is not a scam", "en", POS),
    ("plain news", "Lucky Comet opens an office in the north", "en", UNC),
    ("the word withdrawal", "how do I make a withdrawal", "en", UNC),
    ("only asking", "is Lucky Comet a scam?", "en", UNC),
    ("asking about a hack", "was Lucky Comet hacked?", "en", UNC),
    ("fixed", "withdrawal was stuck but support sorted it", "en", UNC),
    ("both", "great odds but terrible app", "en", UNC),
    ("a language it can't read", "ラッキー", "ja", UNC),
]


def test_exam_on_moods():
    questions = [Question(n, (t, lang, p), True, True, critical=p == "hack") for n, t, lang, _, p in MOODS]
    questions += [Question(n, (t, lang, mood), True, False) for n, t, lang, mood in ORDINARY]

    def agent(facts):
        text, lang, want = facts
        r = read(text, lang)
        if want in (POS, UNC):
            return r.mood == want
        return r.mood == NEG and (want is None or want in r.problems)
    score = sit(agent, questions)
    assert not score.missed and not score.false_alarms


# Written after the rules were finished, and never used to improve them. docs/x-watch.md quotes the score.
UNSEEN = [
    (NEG, "where is my cashout, been a week", "en"),
    (NEG, "Lucky Comet took my deposit and vanished", "en"),
    (POS, "withdrew 500 and it hit my wallet before I closed the tab", "en"),
    (NEG, "so apparently winning gets you banned here", "en"),
    (POS, "customer service was lovely and helped me straight away", "en"),
    (NEG, "wow what a surprise, the bonus disappeared", "en"),
    (NEG, "the slots never pay, total con", "en"),
    (UNC, "Lucky Comet hires a new chief executive", "en"),
    (NEG, "this place is a mess", "en"),
    (POS, "honestly impressed with the odds", "en"),
    (NEG, "why does verification take forever", "en"),
    (UNC, "who won the poker final?", "en"),
    (NEG, "funds frozen again, no explanation", "en"),
    (POS, "been playing here two years, zero complaints", "en"),
    (NEG, "absolute clown show of a company", "en"),
    (NEG, "llevo un mes esperando mi dinero", "es"),
    (POS, "la mejor app que he usado", "es"),
    (NEG, "não recebi meu dinheiro", "pt"),
    (POS, "recebi tudo em 5 minutos, top", "pt"),
    (NEG, "Finger weg von diesem Laden", "de"),
    (POS, "Auszahlung war sofort da", "de"),
    (NEG, "paramı vermediler", "tr"),
    (UNC, "odds comparison thread for tonight", "en"),
    (NEG, "the site is down again during the match", "en"),
    (NEG, "I was scammed by this casino", "en"),
    (POS, "love it, best odds around", "en"),
    (NEG, "they refuse to pay out my win", "en"),
    (NEG, "not worth your time", "en"),
    (NEG, "rigged from top to bottom", "en"),
    (POS, "payout landed instantly, great stuff", "en"),
]


def test_on_unseen_posts_the_rules_say_unclear_and_do_not_guess():
    got = [(want, read(text, lang).mood) for want, text, lang in UNSEEN]
    assert sum(mood not in (want, UNC) for want, mood in got) == 0
    assert sum(mood == want for want, mood in got) == 11


def test_the_reader_can_be_replaced(clock):
    store = Store("operator-a", [COMET], clock=clock, reader=lambda text, lang: Reading(NEG, True, ("payouts",)))
    store.add([post(n) for n in range(5)])
    assert summarise(store, "Lucky Comet", NOW - DAY, NOW).problems == (("payouts", 5),)
    store = Store("operator-a", [COMET], clock=clock, reader=lambda text, lang: Reading(NEG, True, ("queues",)))
    store.add([post(n) for n in range(5)])
    assert "another problem" in alerts(store)[0].text
    assert "another problem (5 people)" in report.text([summarise(store, "Lucky Comet", NOW - DAY, NOW)], None)


def test_sarcasm_counts_as_unsure_and_paid_posts_are_marked():
    assert not read("Great, day 9 of waiting for my withdrawal", "en").sure
    assert read("join with my code LUCK #ad", "en").paid
    assert not read("nothing to add", "en").paid


def test_topics_match_whole_names_and_can_need_context():
    river = Topic("River", ("River",), needs=("casino", "bets"), without=("fishing",))
    assert river.matches("river casino is fun")
    assert not river.matches("walked by the river") and not river.matches("river casino fishing trip")
    assert not river.matches("riverside casino")
    assert COMET.matches("hello @luckycomet!") and not COMET.matches("@luckycometfan")
    for bad in (("",), (), ("x", " ")):
        with pytest.raises(ValueError):
            Topic("t", bad)


def test_no_text_handle_wallet_or_author_is_stored(tmp_path, clock):
    path = tmp_path / "x.db"
    store = Store("operator-a", [COMET], str(path), clock=clock)
    store.add([post(1, "Lucky Comet owes @janedoe99 at jane@example.com, pay 0x52908400098527886E0F7030069857D2E4169EE7",
                    author="author-secret")])
    assert len(store.seen("Lucky Comet", NOW - DAY, NOW)) == 1
    raw = path.read_bytes().lower()
    for secret in (b"janedoe", b"jane@", b"example.com", b"0x5290", b"author-secret", b"lucky comet owes"):
        assert secret not in raw


def test_only_listed_industry_words_are_kept(store):
    store.add([post(1, "Lucky Comet: Jane Smith of www.example.org/janedoe and bets.example/jackpot, @poker, jane@example.com, "
                       "told #regulators her #withdrawal failed")])
    [seen] = store.seen("Lucky Comet", NOW - DAY, NOW)
    assert seen.words == {"regulators", "withdrawal"}


def test_opening_a_store_removes_what_has_run_out(tmp_path, clock):
    path = str(tmp_path / "x.db")
    store = Store("operator-a", [COMET], path, clock=clock)
    store.add([post(1), post(2, ago=-50)])      # X's clock may be a little ahead
    assert max(s.at for s in store.seen(None, 0, NOW + 1)) == NOW
    store.set_counts("Lucky Comet", {NOW: 5})
    store.spend(NOW // DAY, 1, 1, 9, 9)
    store.set_sent("Lucky Comet", "hack", 5, "text")
    clock.now += 100 * DAY
    Store("operator-a", [COMET], path, clock=clock)
    db = sqlite3.connect(path)
    assert [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("posts", "counts", "spent", "alerted")] == [0] * 4


def test_deleted_edited_unconfirmed_and_old_posts_go(store, clock):
    def left():
        return store.to_confirm()
    store.add([post(1), post(2), post(3)])
    store.forget(["1"])
    assert left() == ["2", "3"]
    store.add([post(2, "about something else now")])
    assert left() == ["3"]
    clock.now += CONFIRM - 1
    store.confirm(["3"])
    clock.now += CONFIRM - 1
    assert left() == ["3"]
    clock.now += 1
    store.confirm(["3"])        # too late: it has run out
    assert left() == []
    store.add([post(4, ago=-(clock.now - NOW))])
    for _ in range(KEEP // HOUR):
        clock.now += HOUR
        store.confirm(["4"])
    assert left() == []         # confirmed every hour, and still gone after a week
    assert store.add([post(5, ago=0), post(6, ago=-10 * DAY)]) == 0


def test_another_customer_cannot_open_the_store(tmp_path):
    path = str(tmp_path / "x.db")
    Store("operator-a", [COMET], path)
    with pytest.raises(PermissionError):
        Store("operator-b", [COMET], path)


def test_copies_adverts_and_repeat_posters_do_not_sway_the_mood(store):
    same = "Lucky Comet is a scam and everyone should leave today"
    store.add([post(n, same) for n in range(50)]
              + [post(100 + n, "Lucky Comet is awful", author="one-angry-person") for n in range(20)]
              + [post(200 + n, f"love Lucky Comet, use my code A{n} #ad") for n in range(9)]
              + [post(300, "Lucky Comet is great", promoted=True)]
              + [post(400 + n) for n in range(18)])
    s = summarise(store, "Lucky Comet", NOW - DAY, NOW)
    assert (s.read, s.people, s.copied, s.paid) == (98, 20, 50, 10)
    assert s.negative.value == pytest.approx(2 / 20)


def test_nearly_the_same_text_counts_as_copied_and_short_ones_are_pointed_out():
    def found(texts):
        s = Store("operator-a", [COMET], clock=lambda: NOW)
        s.add([post(n, t) for n, t in enumerate(texts)])
        return alerts(s)
    ends = "now today tonight quickly please friends everybody immediately fast soon".split()
    nearly = [f"warning Lucky Comet got hacked take your money out {e}" for e in ends]
    assert [a.kind for a in found(nearly)] == ["copied"]
    assert found(nearly[:9]) == []      # a copied alert needs 10 accounts
    [short] = found(["Lucky Comet got hacked"] * 12)
    assert short.kind == "hack" and "12 of them used exactly the same words" in short.text
    [varied] = found([f"Lucky Comet got hacked {e}" for e in ends])
    assert varied.kind == "hack" and "same words" not in varied.text


def test_an_account_counts_once_across_copies_and_its_own_posts(store):
    def long(k):
        return f"{k} warning Lucky Comet got hacked so take all of your {k} money out {k}"
    store.add([post(f"{k}{n}", long(k), author="same-person" if n == 0 else f"{k}{n}")
               for k in ("red", "green", "blue", "white", "black") for n in range(3)]
              + [post("own", "Lucky Comet is awful", author="same-person")])
    v = voices(store.seen("Lucky Comet", NOW - DAY, NOW))
    assert (len(v.people), v.copied) == (1, 11)
    assert [a.kind for a in alerts(store)] == ["copied"]


def test_counts_below_five_are_not_printed(store):
    same = "Lucky Comet is a scam and everyone should leave today"
    store.add([post(n, same) for n in range(3)] + [post(9)])
    s = summarise(store, "Lucky Comet", NOW - DAY, NOW)
    said = report.text([s], None)
    assert "fewer than 5 people read" in said and "from fewer than 5 accounts" in said
    assert records(s)[1]["note"] == "fewer than 5 people"


def test_unknown_is_never_zero_and_small_numbers_are_not_reported(store):
    s = summarise(store, "Lucky Comet", NOW - DAY, NOW)
    assert s.mentions is None and s.negative is None and s.confidence == "not enough"
    assert "unknown" in report.text([s], None)
    assert [r["value"] for r in records(s)] == [None, None, None]
    store.add([post(n, "Lucky Comet games are rigged") for n in range(4)])
    assert summarise(store, "Lucky Comet", NOW - DAY, NOW).problems == ()
    store.set_counts("Lucky Comet", {NOW - DAY + h * HOUR: 0 for h in range(24)})
    assert summarise(store, "Lucky Comet", NOW - DAY, NOW).mentions == 0


def test_confidence_is_capped_until_real_posts_have_been_checked(store, monkeypatch):
    store.add([post(n) for n in range(150)])
    s = summarise(store, "Lucky Comet", NOW - DAY, NOW)
    assert s.confidence == "medium" and s.positive.low < 1.0 == s.positive.value
    monkeypatch.setattr(report, "CHECKED_ON_REAL_POSTS", True)
    assert summarise(store, "Lucky Comet", NOW - DAY, NOW).confidence == "high"


def test_a_campaign_says_who_claims_it():
    store = Store("operator-a", [Topic("Lucky Comet", ("Lucky Comet",), accounts=("own",))], clock=lambda: NOW)
    store.add([post(1, "free spins for everyone at Lucky Comet", author="own")]
              + [post(10 + n, f"Lucky Comet is launching a poker room {'!' * n}") for n in range(2)])
    assert summarise(store, "Lucky Comet", NOW - DAY, NOW).activity == (("campaign", "the company's own account"),)


def hours(level=30, days=7):
    return {NOW - h * HOUR: level + h % 3 for h in range(1, days * 24 + 3)}


def test_a_spike_needs_history_size_and_a_real_jump(store):
    def kinds(last, days=7, level=30):
        s = Store("operator-a", [COMET], clock=lambda: NOW)
        s.set_counts("Lucky Comet", {**hours(level, days), NOW - HOUR: last})
        return [a.kind for a in alerts(s)]
    assert kinds(200) == ["mentions"]
    assert kinds(60) == []              # busy, but not three times the usual
    assert kinds(15, level=1) == []     # a big jump, but tiny
    assert kinds(200, days=1) == []     # not enough history to tell
    assert alerts(store) == []          # no counts at all


def test_problem_alerts(store):
    store.add([post(n, f"Lucky Comet withdrawal stuck for {n} days") for n in range(4)])
    assert alerts(store) == []
    store.add([post(9, "my Lucky Comet payout is still pending")])
    [alert] = alerts(store)
    assert (alert.kind, alert.size) == ("payouts", 5) and "isn't confirmed" in alert.text


def test_a_usual_level_of_complaints_is_not_an_alert_but_a_hack_always_is(store):
    words = {"payouts": "my Lucky Comet withdrawal is pending", "hack": "Lucky Comet got hacked"}
    for k, (kind, said) in enumerate(words.items()):
        store.add([post(f"{kind}{n}", said, ago=(10 if n < 30 else 1) * HOUR) for n in range(36)])
    assert [a.kind for a in alerts(store)] == ["hack"]


def test_a_flood_of_copies_is_flagged_as_copies_and_not_as_a_hack(store):
    store.add([post(n, "warning Lucky Comet got hacked take your money out") for n in range(40)])
    [alert] = alerts(store)
    assert (alert.kind, alert.size) == ("copied", 40) and "about a hack" in alert.text


def test_watch_does_not_repeat_and_retries_a_failed_send(store, clock):
    cases, sent = Cases("operator-a", clock=clock), []
    store.add([post(n, f"Lucky Comet withdrawal stuck for {n} days") for n in range(6)])

    def broken(_):
        raise OSError("no connection")
    with pytest.raises(OSError):
        watch(store, cases, broken)
    assert cases.subjects() == []
    assert (watch(store, cases, sent.append), watch(store, cases, sent.append), len(sent)) == (1, 0, 1)
    store.add([post(50 + n, f"Lucky Comet payout stuck for {n} days") for n in range(6)])
    assert watch(store, cases, sent.append) == 1    # it has doubled
    noted = json.dumps(cases.history("x:Lucky Comet"))
    assert "stuck" not in noted and "author" not in noted and "post" not in noted.lower()


def test_a_sent_alert_always_reaches_the_case_file(store, clock):
    class Full(Cases):
        def note(self, *_):
            raise OSError("disk full")
    cases, sent = Cases("operator-a", clock=clock), []
    store.add([post(n, f"Lucky Comet withdrawal stuck for {n} days") for n in range(6)])
    with pytest.raises(OSError):
        watch(store, Full("operator-a", clock=clock), sent.append)
    clock.now += HOUR
    assert watch(store, cases, sent.append) == 0 and len(sent) == 1
    assert [e[2]["found"]["size"] for e in cases.history("x:Lucky Comet")] == [6]
    clock.now += HOUR
    watch(store, cases, sent.append)
    assert len(cases.history("x:Lucky Comet")) == 1


def test_two_runs_at_once_send_an_alert_once(tmp_path, clock):
    path, cases, sent = str(tmp_path / "x.db"), Cases("operator-a", clock=clock), []
    one, two = (Store("operator-a", [COMET], path, clock=clock) for _ in range(2))
    one.add([post(n, f"Lucky Comet withdrawal stuck for {n} days") for n in range(6)])

    def tell(said):
        sent.append(said)
        assert watch(two, cases, sent.append) == 0      # the other run, while this one is sending
    assert watch(one, cases, tell) == 1 and len(sent) == 1
    assert one.claim("Lucky Comet", "hack", 5, "x") and not two.claim("Lucky Comet", "hack", 5, "x")
    clock.now += 601        # the first run died before sending
    assert two.claim("Lucky Comet", "hack", 5, "x")


def test_watch_refuses_another_customers_case_file(store):
    store.add([post(n, f"Lucky Comet withdrawal stuck for {n} days") for n in range(6)])
    cases, sent = Cases("operator-b"), []
    with pytest.raises(PermissionError):
        watch(store, cases, sent.append)
    assert sent == [] and cases.subjects() == []


def test_rising_words(clock):
    store = Store("operator-a", [COMET], clock=clock)
    for day in range(4):
        clock.now = NOW + (day + 1) * DAY
        said = ["Lucky Comet jackpot talk"] * 10 + (["Lucky Comet and what the #licence rules will mean for all of us"] * 12 if day == 3 else [])
        store.add([Post(f"{day}-{n}", f"{t} {'!' * n}", "en", clock.now - HOUR, f"p{day}-{n}")
                   for n, t in enumerate(said)])
        got = rising(store, clock.now - DAY)
        # The same words from many accounts are copies, so nothing is common yet.
        assert got is None if day < 3 else got == []
    clock.now += DAY
    tails = "alpha bravo charlie delta echoes foxtrot golfing hotels indigo juliet".split()
    store.add([Post(f"z{n}", f"Lucky Comet jackpot #licence {t}", "en", clock.now - HOUR, f"z{n}")
               for n, t in enumerate(tails)])
    assert [w for w, _ in rising(store, clock.now - DAY)] == ["licence"]     # "jackpot" is common every day
    assert store.word_days(int(NOW // DAY) + 5, 1) == [{"": 0, "jackpot": 10, "licence": 10}]   # no other word is kept
    clock.now += DAY    # its posts have gone, and the saved day still gives the same answer
    assert store.seen(None, 0, clock.now) == [] and rising(store, clock.now - 2 * DAY) == [("licence", 10)]
    clock.now += 16 * DAY
    store.purge()
    assert store.word_days(10**6, 10**6) == []
    with pytest.raises(ValueError):
        rising(store, clock.now)    # that day hasn't ended


def test_records_have_the_shared_fields_and_only_totals(store):
    store.set_counts("Lucky Comet", hours())
    store.add([post(n, f"Lucky Comet withdrawal stuck for {n} days") for n in range(6)])
    rows = records(summarise(store, "Lucky Comet", NOW - DAY, NOW))
    assert {tuple(r) for r in rows} == {("company", "source", "measure", "value", "low", "high",
                                         "confidence", "from", "to", "note")}
    assert [r["measure"] for r in rows] == ["mentions", "negative_share", "positive_share", "complaints_payouts"]
    assert rows[1]["value"] == "1.000" and rows[-1]["value"] == "6"


def test_voices_keeps_a_persons_latest_view(store):
    store.add([post(1, "Lucky Comet is awful", ago=5 * HOUR, author="a"), post(2, ago=HOUR, author="a")])
    [one] = voices(store.seen("Lucky Comet", NOW - DAY, NOW)).people
    assert one.reading.mood == POS


def test_it_can_only_read():
    """Only source.py can reach a network, and only by GET. No module starts a program or calls a model."""
    allowed = {"__future__", "collections", "dataclasses", "datetime", "hashlib", "hmac", "json", "math", "os", "random",
               "re", "secrets", "sqlite3", "statistics", "time", "unicodedata", "core", "reader", "report", "source", "store"}
    for file in pathlib.Path(report.__file__).parent.glob("*.py"):
        extra = {"runtime", "urllib"} if file.name == "source.py" else set()
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert {n.split(".")[0] for n in names} <= allowed | extra, file.name
    text = pathlib.Path(source.__file__).read_text(encoding="utf-8")
    assert not any(f'"{verb}"' in text for verb in ("POST", "PUT", "PATCH", "DELETE")) and text.count("self._send(") == 1


def test_the_example_tells_the_planted_story(capsys):
    demo.main()
    said = capsys.readouterr().out
    assert "Lucky Comet: " in said and "payout trouble" in said and "posts in one hour" in said
    assert "Harbour Bets: 14 accounts posted copied text" in said
    assert "New launch, according to the company's own account" in said


# --- the connection to X, with made-up replies ---

KEY = "made-up-key-123"


def stamp(at):
    return source._stamp(at)


class FakeX:
    """Answers as X's pages describe, and remembers what it was asked."""

    def __init__(self, posts=(), counts=None, status=200, change=lambda path, body: body):
        self.posts, self.status, self.change, self.asked = posts, status, change, []
        self.hours = counts or {NOW - h * HOUR: 30 for h in range(1, 168)}

    def __call__(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        assert (method, parts.scheme, parts.netloc, body) == ("GET", "https", "api.x.com", None)
        assert headers["Authorization"] == f"Bearer {KEY}" and KEY not in url
        self.asked.append((parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}))
        if parts.path == source.COUNTS:
            rows = [{"start": stamp(h), "end": stamp(h + HOUR), "tweet_count": n} for h, n in sorted(self.hours.items())]
            rows.append({"start": stamp(NOW), "end": stamp(NOW + 60), "tweet_count": 1})    # part of an hour
            reply = {"data": rows, "meta": {"total_tweet_count": 1}}
        else:
            reply = {"meta": {"result_count": len(self.posts)}, **({"data": list(self.posts)} if self.posts else {})}
        return self.status, json.dumps(self.change(parts.path, reply)).encode()


def raw(n, text="Lucky Comet is great", **more):
    return {"id": str(n), "text": text, "lang": "en", "created_at": stamp(NOW - 600), "author_id": f"9{n}", **more}


def connect(store, fake, requests=100, posts=1000):
    return X(KEY, daily_limit(store, requests, posts), fake)


def test_a_search_is_built_from_names_and_cannot_be_changed_by_one():
    river = Topic("River", ("River Bets", "@river"), needs=("casino",), without=("fishing",))
    assert search_for(river) == '("River Bets" OR @river) ("casino") -"fishing" -is:retweet -is:nullcast'
    for bad in ('x" OR from:someone', "from:someone", "a) OR (b", "back\\slash"):
        with pytest.raises(ValueError):
            Topic("t", (bad,))
        with pytest.raises(ValueError):
            Topic("t", ("fine",), needs=(bad,))
    with pytest.raises(ValueError):
        search_for(Topic("t", tuple(f"quite a long name {n}" for n in range(40))))


def test_a_pass_reads_counts_and_posts_and_drops_part_hours(clock):
    own = Topic("Lucky Comet", ("Lucky Comet",), accounts=("92",))
    store = Store("operator-a", [own], clock=clock)
    fake = FakeX([raw(1), raw(2, "free spins at Lucky Comet"), raw(3, paid_partnership=True)])
    assert collect(store, connect(store, fake)) == {}
    assert NOW not in store.counts("Lucky Comet", 0, NOW + DAY) and len(store.counts("Lucky Comet", 0, NOW)) == 167
    v = voices(store.seen("Lucky Comet", NOW - HOUR, NOW))
    assert (len(v.people), v.paid, len(v.official)) == (1, 1, 1)
    assert [p for p, _ in fake.asked] == [source.COUNTS, source.SEARCH]
    assert fake.asked[1][1]["max_results"] == "10"
    # X's reference page calls the same number post_count.
    renamed = FakeX(change=lambda path, r: {**r, "data": [{"post_count": d.pop("tweet_count"), **d} for d in r["data"]]}
                    if path == source.COUNTS else r)
    assert connect(store, renamed).counts(own)[NOW - HOUR] == 30


def test_a_companys_own_post_stays_its_own_when_another_topic_finds_it_too(clock):
    comet, harbour = Topic("Lucky Comet", ("Lucky Comet",), accounts=("92",)), Topic("Harbour Bets", ("Harbour Bets",))
    both = raw(2, "Lucky Comet launched a poker room, better than Harbour Bets")
    for topics in ((comet, harbour), (harbour, comet)):
        store = Store("operator-a", topics, clock=clock)
        assert collect(store, connect(store, FakeX([both]))) == {}
        mine, theirs = (voices(store.seen(t, NOW - HOUR, NOW)) for t in ("Lucky Comet", "Harbour Bets"))
        assert len(mine.official) == 1 and mine.people == []
        assert theirs.people == [] and theirs.paid == 1     # promotion, not public opinion about the other


def test_a_topic_that_cannot_be_searched_does_not_stop_the_others(clock):
    long = Topic("Long", tuple(f"quite a long name {n}" for n in range(40)))
    store = Store("operator-a", [long, COMET], clock=clock)
    assert list(collect(store, connect(store, FakeX([raw(1)])))) == ["Long"]
    assert len(store.seen("Lucky Comet", NOW - HOUR, NOW)) == 1


@pytest.mark.parametrize("change", [
    lambda path, r: {**r, "data": [], "meta": {"result_count": 5}}, lambda path, r: {**r, "meta": {"next_token": "x"}},
    lambda path, r: {**r, "data": [raw(n) for n in range(20)], "meta": {"result_count": 20}},
    lambda path, r: {**r, "data": [raw(1, lang=["en"])]}, lambda path, r: {**r, "data": [raw(1, paid_partnership="yes")]},
    lambda path, r: [], lambda path, r: {"meta": {}}, lambda path, r: {**r, "errors": [{"title": "x"}]},
    lambda path, r: {**r, "data": [{"id": 5}]}, lambda path, r: {**r, "data": [{**raw(1), "created_at": "soon"}]},
    lambda path, r: {**r, "data": None}])
def test_an_unreadable_reply_is_never_no_posts(store, change):
    x = connect(store, FakeX([raw(1)], change=change))
    for ask in (lambda: x.counts(COMET), lambda: x.posts(COMET, NOW - HOUR, NOW)):
        with pytest.raises(Unavailable):
            ask()


def test_a_refusal_or_failure_leaves_a_gap_and_never_shows_the_key(store):
    def broken(method, url, headers, body, timeout):
        raise OSError(f"failed {url} {headers}")
    for send, said in ((FakeX(status=401), "refused the key"), (FakeX(status=302), "status 302"), (broken, "OSError")):
        failed = collect(store, connect(store, send))
        assert said in failed["Lucky Comet"] and KEY not in str(failed) and "Lucky Comet" not in failed["Lucky Comet"]
    assert summarise(store, "Lucky Comet", NOW - DAY, NOW).mentions is None


def test_the_daily_limit_is_checked_first_counts_failures_and_resets(store, clock):
    fake = FakeX(status=500)
    x = connect(store, fake, requests=3, posts=20)
    for _ in range(2):
        with pytest.raises(Unavailable):
            x.posts(COMET, NOW - HOUR, NOW)
    with pytest.raises(LimitReached):
        x.posts(COMET, NOW - HOUR, NOW)         # 20 posts already asked for
    with pytest.raises(Unavailable, match="500"):
        x.counts(COMET)
    with pytest.raises(LimitReached):
        x.counts(COMET)
    assert len(fake.asked) == 3
    clock.now += DAY
    fake.status = 200
    assert x.counts(COMET)


def test_two_connections_share_one_daily_limit(tmp_path, clock):
    path = str(tmp_path / "x.db")
    Store("operator-a", [COMET], path, clock=clock)
    today = NOW // DAY

    def run(_):
        store = Store("operator-a", [COMET], path, clock=clock)
        return sum(store.spend(today, 1, 1, 25, 100) for _ in range(20))
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(run, range(2))) == 25


def test_nothing_is_sent_unless_a_person_switched_it_on(store):
    with pytest.raises(Unavailable, match="off"):
        X(KEY, daily_limit(store, 5, 50)).counts(COMET)
    fake = FakeX()
    for env in ({}, {"X_WATCH_KEY": KEY}, {"X_WATCH_LIVE": "on"}):
        with pytest.raises(RuntimeError):
            key_check(env, fake)
    assert fake.asked == []
    with pytest.raises(ValueError):
        X("two words", lambda r, p: None)


def test_the_key_check_asks_twice_and_prints_no_values(monkeypatch):
    env = {"X_WATCH_KEY": KEY, "X_WATCH_LIVE": "on"}
    fake = FakeX([raw(1, "a secret text")])
    said = " ".join(key_check(env, fake))
    assert "accepted the key" in said and len(fake.asked) == 2 and "secret" not in said and KEY not in said
    assert "refused the key" in key_check(env, FakeX(status=401))[0]
