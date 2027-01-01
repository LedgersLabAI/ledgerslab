"""Wallet screening, end to end through the real clients, with made-up replies only."""
import json
import sqlite3
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from itertools import permutations

import pytest

from specialists.wallet_screening.cases import Cases, FileMark, Reviewer, StoreDamaged
from specialists.wallet_screening.demo import World, story, wallet
from specialists.wallet_screening.engine import Screener, case_note
from specialists.wallet_screening.key_check import NOBODY, check
from specialists.wallet_screening.policy import Policy
from specialists.wallet_screening.providers import CLIENTS, TRM, Arkham, Chainalysis, live_clients
from specialists.wallet_screening.records import Payout, Transfer, wallet_key
from specialists.wallet_screening.tracing import percentages, trace
from specialists.wallet_screening.try_wallets import try_wallets

OUT, IN = wallet("out"), wallet("in")


def payout(n="1", who="a", usd="100", out=OUT, funding=(IN,)):
    return Payout(f"W-{n}", who, "ethereum", "USDT", out, Decimal(usd), funding)


@pytest.fixture
def world():
    w = World()
    w.own(wallet("exchange"), "Example Exchange", "cex")
    w.pay("ethereum", wallet("exchange"), IN, 5000)
    return w


def rules(case):
    return {r["rule"] for r in case["reasons"]}


def test_the_story_gives_each_withdrawal_the_right_outcome():
    world, payouts = story()
    screener = world.screener()
    cases = [screener.screen(p) for p in payouts]
    assert [c["outcome"] for c in cases] == ["clear", "escalate", "clear", "hold", "hold"]
    assert cases[3]["links"] == [{"customer": "customer-pat", "how": "payer"}]
    assert rules(cases[4]) == {"WS-8"}
    assert cases[4]["traces"][0]["chains"] == ["ethereum", "polygon"]
    assert screener.cases.intact()


@pytest.mark.parametrize("host", ["api.chainalysis.com", "api.arkm.com", "api.trmlabs.com"])
def test_a_provider_that_is_down_holds_the_withdrawal(world, host):
    world.down.add(host)
    case = world.screener().screen(payout())
    assert case["outcome"] == "hold" and "WS-1" in rules(case)


@pytest.mark.parametrize("provider, reply", [
    ("chainalysis", {"risk": "Fine"}), ("chainalysis", {"risk": None}),
    *[("chainalysis", {"status": s}) for s in ("IN_PROGRESS", "PENDING", "complete", None, ["COMPLETE"])],
    ("chainalysis", {"status": "IN_PROGRESS", "risk": None}),
    ("chainalysis", {"exposures": "none"}), ("chainalysis", {"exposures": [{"value": "NaN"}]}),
    ("arkham", {"status": "UNPROCESSED"}), ("arkham", {"status": "NEW"}),
    ("arkham", {"risk_level": 7}), ("chainalysis", {"cluster": {"category": ["x"]}}), ("trm", {"entities": {}}),
    ("trm", {"entities": [{"riskScoreLevelLabel": "Unknown"}]}), ("trm", {"entities": None}),
    ("trm", {"addressRiskIndicators": None}), ("trm", {"address": None}),
    ("trm", {"address": wallet("another")}), ("trm", {"address": ["x"]}), ("trm", {"chain": "bitcoin"}),
    *[(name, {"address": a}) for name in ("chainalysis", "arkham") for a in (wallet("another"), None, ["x"])],
    ("chainalysis", {"exposures": None}),
    ("chainalysis", {"addressIdentifications": None}), ("arkham", {"exposure": None})])
def test_an_unfinished_or_unreadable_answer_never_clears(world, provider, reply):
    world.risk[OUT] = {provider: reply}
    case = world.screener().screen(payout())
    assert case["outcome"] == "hold" and rules(case) == {"WS-1"}


def test_a_client_that_crashes_and_one_that_is_missing_both_hold(world):
    screener = world.screener()

    class Broken:
        name = "trm"

        def screen(self, chain, address):
            raise KeyError("secret detail")
    crashed = Screener([*screener.clients[:2], Broken()], Cases()).screen(payout())
    missing = Screener(screener.clients[:2], Cases()).screen(payout())
    assert crashed["outcome"] == missing["outcome"] == "hold"
    assert "secret detail" not in json.dumps(crashed)


@pytest.mark.parametrize("provider, reply, outcome", [
    ("chainalysis", {"exposures": [{"category": "sanctioned entity", "value": 5}]}, "escalate"),
    ("chainalysis", {"addressIdentifications": [{"category": "sanctions"}]}, "escalate"),
    ("chainalysis", {"status": "IN_PROGRESS",
                     "addressIdentifications": [{"category": "sanctions"}]}, "escalate"),
    ("chainalysis", {"status": "IN_PROGRESS", "cluster": {"name": "OFAC list"}}, "escalate"),
    ("chainalysis", {"status": "IN_PROGRESS", "cluster": {"name": "A", "category": "ofac"}}, "escalate"),
    ("chainalysis", {"status": "IN_PROGRESS",
                     "exposures": [{"category": "sanctioned entity", "value": 5}]}, "escalate"),
    ("arkham", {"sanctioned_1hop_score": 3}, "escalate"),
    ("arkham", {"sanctions_score": 3}, "escalate"),
    ("arkham", {"sanctions_score": 3, "exposure": [
        {"category": "sanctions", "attributed_usd": 40, "nearest_hop": 3}]}, "hold"),
    ("arkham", {"exposure": [{"category": "sanctions", "attributed_usd": 0, "nearest_hop": 1}]}, "escalate"),
    ("arkham", {"exposure": [{"category": "sanctions", "attributed_usd": 0, "nearest_hop": 3}]}, "clear"),
    ("chainalysis", {"cluster": {"name": "Shop", "category": "ofac"}}, "escalate"),
    ("chainalysis", {"cluster": {"name": "OFAC list", "category": None}}, "escalate"),
    *[("arkham", {"exposure": [{"category": "sanctions", "attributed_usd": 40, "nearest_hop": hop}]},
       "escalate") for hop in (1, 0, -2, "3", True, 2.5, None)],
    ("trm", {"entities": [{"entity": "A", "category": "Exchange", "riskScoreLevelLabel": "Low"},
                          {"entity": "B", "category": "Sanctions", "riskScoreLevelLabel": "Low"}]},
     "escalate"),
    ("trm", {"addressRiskIndicators": [{"category": "Sanctions", "riskType": "OWNERSHIP",
             "totalVolumeUsd": "0", "categoryRiskScoreLevelLabel": "Low"}]}, "escalate"),
    ("trm", {"addressRiskIndicators": [{"category": "Sanctions", "riskType": "INDIRECT",
             "totalVolumeUsd": "9", "categoryRiskScoreLevelLabel": "Low"}]}, "hold"),
    ("trm", {"entities": [{"entity": "X", "category": "Scam",
                           "riskScoreLevelLabel": "High"}]}, "hold")])
def test_one_provider_is_enough_to_stop_a_withdrawal(world, provider, reply, outcome):
    world.risk[OUT] = {provider: reply}
    assert world.screener().screen(payout())["outcome"] == outcome


def test_sharing_an_exchange_links_nobody_but_sharing_a_deposit_address_does(world):
    screener = world.screener()
    world.own(OUT, "Example Exchange", "cex")
    world.clusters[OUT] = world.clusters[wallet("out 2")] = ["exchange-group"]
    world.own(wallet("out 2"), "Example Exchange", "cex")
    world.pay("ethereum", wallet("exchange"), wallet("in 2"), 10)
    assert screener.screen(payout())["links"] == []
    other = payout("2", "b", out=wallet("out 2"), funding=(wallet("in 2"),))
    assert screener.screen(other)["links"] == []
    # The same wallet in another letter case is still the same wallet.
    same = payout("3", "c", out="0x" + OUT[2:].upper(), funding=())
    case = screener.screen(same)
    assert {"customer": "a", "how": "payout wallet"} in case["links"]
    assert case["earlier_payouts"] == ["W-1"]


def test_a_shared_private_owner_group_links_customers(world):
    world.clusters[OUT] = world.clusters[wallet("out 2")] = ["group-9"]
    screener = world.screener()
    screener.screen(payout())
    case = screener.screen(payout("2", "b", out=wallet("out 2"), funding=()))
    assert case["links"] == [{"customer": "a", "how": "owner group"}]
    assert screener.screen(payout("3", "a", out=wallet("out 2")))["links"] == [
        {"customer": "b", "how": "owner group"}, {"customer": "b", "how": "payout wallet"}]


def test_a_large_withdrawal_needs_a_known_source(world):
    assert world.screener().screen(payout(usd="10000"))["outcome"] == "clear"
    world.pay("ethereum", wallet("nobody"), IN, 5000)
    assert rules(world.screener().screen(payout(usd="10000"))) == {"WS-6"}
    untraced = world.screener()
    untraced.incoming = None
    assert rules(untraced.screen(payout(usd="10000"))) == {"WS-6"}


def test_a_trace_always_accounts_for_all_the_money(world):
    arkham = world.screener().clients[1]
    for i in range(6):  # a loop, a long chain and small payments
        world.pay("ethereum", wallet(f"n{i + 1}"), wallet(f"n{i}"), 100 + i)
        world.pay("ethereum", wallet("n0"), wallet(f"n{i}"), 1 + i)
    for limits in ({}, {"max_hops": 1}, {"max_lookups": 2}, {"max_hops": 0}):
        t = trace(arkham.incoming, "ethereum", wallet("n0"), **limits)
        assert t.explained + sum(t.unexplained.values()) == 1
    assert t.unexplained == {"more steps than the limit": 1}
    world.down.add("api.arkm.com")
    t = trace(arkham.incoming, "ethereum", IN)
    assert t.failed and t.unexplained == {"provider did not answer": 1}


def test_a_failed_trace_holds_even_a_small_withdrawal(world):
    screener = world.screener()
    screener.incoming = lambda *a: 1 / 0
    assert rules(screener.screen(payout())) == {"WS-1"}


def test_a_wallet_with_too_many_payments_holds_a_large_withdrawal(world):
    for i in range(98):
        world.pay("ethereum", wallet("exchange"), IN, 100 + i)
    assert world.screener().screen(payout(usd="10000"))["outcome"] == "clear"  # 99, all read
    for i in range(2):  # Arkham answers with 100 of these 101
        world.pay("ethereum", wallet("exchange"), IN, 50 + i)
    assert world.screener().screen(payout())["outcome"] == "clear"
    assert rules(world.screener().screen(payout(usd="10000"))) == {"WS-6"}


def test_transfer_lookups_keep_to_arkhams_limit(world):
    now, waits = [100.0], []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds
    arkham = Arkham("made-up-key", world.transport, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        arkham.incoming("ethereum", IN)
    assert waits == pytest.approx([1.1, 1.1])


def test_an_unpriced_payment_is_reported_as_missing_not_ignored(world):
    world.pay("ethereum", wallet("nobody"), IN, None)
    case = world.screener().screen(payout())
    assert case["traces"][0]["unpriced"] == 1
    assert "payments with no known value or payer: 1" in case_note(case)


def test_providers_get_the_wallet_and_chain_only_over_fixed_hosts(world):
    world.screener().screen(payout(n="private-id", who="customer-name", usd="98765"))
    sent = " ".join(f"{u} {b}" for _, u, b in world.calls)
    assert not any(word in sent for word in ("private-id", "customer-name", "98765"))
    assert {u.split("/")[2] for _, u, _ in world.calls} == {c.host for c, _ in CLIENTS.values()}


@pytest.mark.parametrize("client", [Chainalysis, Arkham, TRM])
def test_a_failure_never_repeats_the_key_or_the_reply(client):
    def fails(*args):
        raise OSError("key-123 leaked by the transport")
    for transport in (fails, lambda *a: (401, b"bad key key-123"), lambda *a: (200, b"<html>"),
                      lambda *a: (302, b"")):
        report = client("key-123", transport).screen("ethereum", OUT)
        assert report.status == "unavailable" and "key-123" not in repr(report)


def test_live_use_is_off_until_a_person_switches_it_on():
    keys = {name: "k" for _, name in CLIENTS.values()}
    for env in ({}, keys, {"WALLET_SCREENING_LIVE": "yes", **keys}, {"WALLET_SCREENING_LIVE": "on"}):
        with pytest.raises(RuntimeError):
            live_clients(env)
    assert len(live_clients({"WALLET_SCREENING_LIVE": "on", **keys})) == 3


@pytest.mark.parametrize("text", [
    '{"required": ["trm"]}', '{"hold_level": "severe"}',
    '{"source_check_usd": "NaN"}', '{"source_check_usd": -1}', '{"min_explained_pct": 101}',
    '{"providers": []}', '{"providers": ["arkham", "trm"]}', '{"providers": ["chainalysis", "x"]}',
    '{"providers": "chainalysis"}', '{"providers": ["chainalysis", "chainalysis"]}',
    '{"providers": [["chainalysis"]]}', '{"min_explained_pct": true}', '{"ignore_sanctions": true}', '[]'])
def test_a_policy_that_is_malformed_or_loosens_a_fixed_rule_is_refused(text):
    with pytest.raises(ValueError):
        Policy.load(text)


def test_a_private_policy_can_be_stricter(world):
    policy = Policy.load('{"hold_level": "low", "source_check_usd": 50}')
    assert rules(world.screener(policy=policy).screen(payout())) == {"WS-4"}


REVIEWERS = {"proof-1": Reviewer("r1", "Reviewer One")}


def test_only_a_signed_in_reviewer_closes_a_case(world):
    cases = Cases(sign_in=REVIEWERS.get)
    with pytest.raises(ValueError):
        cases.add_decision("W-1", "proof-1", "release", "Checked")  # nothing screened yet
    world.screener(cases).screen(payout())
    for proof in ("", "Reviewer One", "r1", None):
        with pytest.raises(PermissionError):
            cases.add_decision("W-1", proof, "release", "Checked")
    for decision, note in (("pay", "x"), ("release", " ")):
        with pytest.raises(ValueError):
            cases.add_decision("W-1", "proof-1", decision, note)
    cases.add_decision("W-1", "proof-1", "refuse", "Source not shown")
    kind, _, body = cases.history("W-1")[-1]
    assert kind == "decision" and (body["person_id"], body["person"]) == ("r1", "Reviewer One")
    closed = world.screener().cases  # no sign-in set up: nobody can decide
    with pytest.raises(PermissionError):
        closed.add_decision("W-1", "proof-1", "release", "Checked")


def test_a_changed_or_missing_entry_is_found_the_newest_included(world, tmp_path):
    path, mark = str(tmp_path / "cases.db"), FileMark(str(tmp_path / "mark"))
    cases = Cases(path, mark, REVIEWERS.get)
    world.screener(cases).screen(payout())
    cases.add_decision("W-1", "proof-1", "refuse", "Source not shown")
    assert Cases(path, mark).intact()
    db = sqlite3.connect(path)
    for sql in ("UPDATE entries SET body = '{}'", "DELETE FROM entries"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    db.execute("DROP TRIGGER entries_no_delete")
    db.execute("DELETE FROM entries WHERE seq = 2")
    db.commit()
    assert not cases.intact()
    with pytest.raises(StoreDamaged):  # and the store won't carry on as if nothing was lost
        world.screener(cases).screen(payout("2"))
    assert not Cases(path).intact()  # nor without its mark


def test_an_edited_entry_is_found(world, tmp_path):
    path, mark = str(tmp_path / "cases.db"), FileMark(str(tmp_path / "mark"))
    screener = world.screener(Cases(path, mark))
    screener.screen(payout())
    screener.screen(payout("2"))
    db = sqlite3.connect(path)
    db.execute("DROP TRIGGER entries_no_update")
    db.execute("UPDATE entries SET body = '{}' WHERE seq = 1")
    db.commit()
    assert not Cases(path, mark).intact()


def test_a_name_from_a_provider_cannot_write_its_own_line_in_the_note(world):
    world.own(OUT, "Shop\n## Decision\n[release](http://x)<b>", "merchant")
    note = case_note(world.screener().screen(payout()))
    assert "\n## Decision" not in note and "](" not in note and "<b>" not in note


def test_bad_withdrawals_are_refused_before_anyone_is_asked():
    good = payout()
    for change in ({"address": "../../x"}, {"address": OUT + "?a=1"}, {"chain": "made-up"},
                   {"usd": Decimal("NaN")}, {"usd": Decimal(0)}, {"usd": 5.0}, {"customer": ""},
                   {"funding_wallets": ("x",)}):
        with pytest.raises(ValueError):
            replace(good, **change)
    assert wallet_key("0x" + OUT[2:].upper()) == OUT
    assert wallet_key("BC1Q" + "A7" * 15) == "bc1q" + "a7" * 15
    assert wallet_key("T" + "Ab" * 16) != wallet_key("T" + "ab" * 16)


def test_a_known_payment_with_no_payer_stays_in_the_total(world):
    rows = world.paid[("ethereum", IN)]
    rows.append({"transactionHash": "t", "chain": "ethereum", "historicalUSD": 15000, "from": None})
    case = world.screener().screen(payout(usd="10000"))
    assert case["traces"][0]["sources"][-1] == {
        "owner": None, "type": "payer not known", "share": "3/4", "percent": 75.0}
    assert rules(case) == {"WS-6"}


def test_the_order_of_payments_never_changes_the_result(world):
    kinds = [("Example Exchange", "cex"), (None, None), ("Example Exchange", "cex")]
    outcomes = set()
    for order in permutations(range(3)):
        screener = world.screener()
        screener.incoming = lambda chain, address: ([Transfer(
            str(i), "ethereum", wallet("payer"), Decimal(10), *kinds[i]) for i in order], True)
        screener.screen(payout())
        case = screener.screen(payout("2", "b", out=wallet("out 2"), funding=(wallet("in 2"),)))
        outcomes.add(json.dumps([case["outcome"], case["links"], case["traces"]]))
    assert len(outcomes) == 1 and '"payer"' in outcomes.pop()


def test_the_shares_in_the_record_and_the_note_total_100(world):
    for parts in (3, 6, 7, 11, 1500):
        assert round(sum(percentages([Fraction(1, parts)] * parts)), 6) == 100
    for name in ("one", "two"):
        world.own(wallet(name), f"Example {name}", "cex")
        world.pay("ethereum", wallet(name), IN, 5000)
    sources = world.screener().screen(payout())["traces"][0]["sources"]
    assert sum(Fraction(s["share"]) for s in sources) == 1
    assert sorted(s["percent"] for s in sources) == [33.3, 33.3, 33.4]


@pytest.mark.parametrize("provider, reply", [
    ("chainalysis", {"cluster": {"name": "made-up-key", "category": "exchange"}}),
    ("chainalysis", {"riskReason": "token made-up-key"}),
    ("trm", {"note": "Basic bWFkZS11cC1rZXk6bWFkZS11cC1rZXk="}),
    ("trm", {"entities": [{"entity": "bWFkZS11cC1rZXk6bWFkZS11cC1rZXk=", "category": "Exchange",
                           "riskScoreLevelLabel": "Low"}]})])
def test_a_reply_that_repeats_the_key_never_reaches_the_record(world, provider, reply):
    world.risk[OUT] = {provider: reply}
    case = world.screener().screen(payout())
    assert rules(case) == {"WS-1"}
    assert "made-up-key" not in json.dumps(case) and "bWFkZS11" not in json.dumps(case)


@pytest.mark.parametrize("client", [Chainalysis, Arkham, TRM])
def test_a_client_made_directly_has_no_network(client, monkeypatch):
    monkeypatch.setattr("urllib.request.OpenerDirector.open", lambda *a, **k: pytest.fail("network"))
    report = client("made-up-key").screen("ethereum", OUT)
    assert (report.status, report.detail) == ("unavailable", "live screening is off")


@pytest.mark.parametrize("change", [{"address": wallet("another")}, {"address": None}, {"chain": "bitcoin"}])
def test_an_owner_answer_about_another_wallet_or_chain_never_clears(world, change):
    real = world._who
    world._who = lambda address: {**real(address), **(change if address == OUT else {})}
    assert rules(world.screener().screen(payout())) == {"WS-1"}


def test_payments_to_another_wallet_are_not_traced(world):
    real = world._arkm

    def swapped(method, path, query, body):
        answer = real(method, path, query, body)
        for row in answer.get("transfers", ()):
            row["toAddress"] = {"address": wallet("another")}
        return answer
    world._arkm = swapped
    assert rules(world.screener().screen(payout())) == {"WS-1"}


@pytest.mark.parametrize("name, kind", [("OFAC Blocked", "ofac"), ("Shop", "OFAC SDN"), ("X", "sanctioned")])
def test_a_trace_to_any_sanctions_name_escalates(world, name, kind):
    world.own(wallet("listed"), name, kind)
    world.pay("ethereum", wallet("listed"), IN, 1)
    case = world.screener().screen(payout())
    assert case["outcome"] == "escalate" and rules(case) == {"WS-5"}


@pytest.mark.parametrize("usd", ["0", "-1", "NaN"])
def test_a_payment_without_a_positive_value_is_refused_and_fails_the_trace(world, usd):
    with pytest.raises(ValueError):
        Transfer("t", "ethereum", wallet("payer"), Decimal(usd))
    screener = world.screener()
    screener.incoming = lambda c, a: ([Transfer("t", "ethereum", wallet("payer"), Decimal(usd))], True)
    assert rules(screener.screen(payout())) == {"WS-1"}


@pytest.mark.parametrize("text", ["123", "null", "{}", "[1]", '["1", "x"]', "[true, 5]", "x"])
def test_a_mark_that_cannot_be_read_stops_the_store(world, tmp_path, text):
    cases = Cases(mark=FileMark(str(tmp_path / "mark")))
    world.screener(cases).screen(payout())
    (tmp_path / "mark").write_text(text)
    assert not cases.intact()
    with pytest.raises(StoreDamaged):
        world.screener(cases).screen(payout("2"))


@pytest.mark.parametrize("sql", ["DELETE FROM wallets", "UPDATE wallets SET customer = 'z'",
                                 "INSERT INTO wallets VALUES ('z', 'payer', 'k', 'W-1')"])
def test_a_changed_wallet_index_is_found(world, tmp_path, sql):
    path, mark = str(tmp_path / "cases.db"), FileMark(str(tmp_path / "mark"))
    cases = Cases(path, mark)
    world.screener(cases).screen(payout())
    assert cases.intact()
    db = sqlite3.connect(path)
    if not sql.startswith("INSERT"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
        db.execute(f"DROP TRIGGER wallets_no_{sql.split()[0].lower()}")
    db.execute(sql)
    db.commit()
    assert not cases.intact()


def test_equal_shares_at_different_depths_do_not_depend_on_order():
    a, b, c, d, top = (wallet(n) for n in ("a", "b", "c", "d", "top"))
    paid = {top: [(a, 2), (b, 1), (c, 1)], a: [(d, 1), (c, 1)], b: [(d, 1)], c: [(d, 1)], d: [(top, 1), (wallet("e"), 1)]}
    seen = set()
    for turn in (1, -1):
        def incoming(chain, address):
            return [Transfer("t", chain, s, Decimal(v)) for s, v in paid.get(address, [])[::turn]], True
        for limit in range(1, 9):
            t = trace(incoming, "ethereum", top, max_hops=3, max_lookups=limit)
            seen.add((limit, tuple(sorted(t.unexplained.items()))))
    assert len(seen) == 8


def test_the_key_check_asks_only_about_nobodys_wallet_and_prints_no_values(world):
    keys = {name: "made-up-key" for _, name in CLIENTS.values()}
    with pytest.raises(RuntimeError):
        check(keys, world.transport)
    assert world.calls == []
    world.risk[NOBODY] = {"chainalysis": {"cluster": {"name": "Private Name", "category": "x"}, "0xabc": 1}}
    said = "\n".join(check({"WALLET_SCREENING_KEY_CHECK": "on", **keys}, world.transport))
    assert [f"{name}: ok" in said for name in CLIENTS] == [True] * 3
    assert "'risk': 'str'" in said and "(other)" in said
    assert not any(word in said for word in ("Private Name", "Low", "made-up-key", "0xabc", NOBODY))
    assert all(NOBODY in f"{url}{body}" for _, url, body in world.calls)


def test_the_key_check_skips_a_missing_key_and_never_shows_a_failing_one(world):
    on = {"WALLET_SCREENING_KEY_CHECK": "on", "WALLET_SCREENING_CHAINALYSIS_KEY": "key-123"}
    said = check(on, lambda *a: (403, b"bad key key-123"))
    assert said == ["chainalysis: unavailable (HTTP 403)", "arkham: no key set, not asked",
                    "trm: no key set, not asked"]
    assert "key-123" not in " ".join(check(on, lambda *a: (200, b'{"key-123": "key-123"}')))
    spaced = check({**on, "WALLET_SCREENING_CHAINALYSIS_KEY": "key 123"}, world.transport)
    assert "not asked" in spaced[0] and "123" not in spaced[0] and world.calls == []


def test_a_reply_without_a_status_never_clears(world):
    def without_status(method, url, headers, body, timeout):
        code, raw = world.transport(method, url, headers, body, timeout)
        return code, json.dumps({k: v for k, v in json.loads(raw).items() if k != "status"}).encode()
    screener = world.chainalysis_only()
    assert screener.screen(payout())["outcome"] == "clear"
    screener.clients = [Chainalysis("made-up-key", without_status)]
    case = screener.screen(payout(n="2"))
    assert rules(case) == {"WS-1"} and "the assessment is not complete" in case_note(case)


@pytest.mark.parametrize("reply, usd, found", [
    ({}, "100", set()), ({}, "10000", {"WS-6"}), ({"risk": "High"}, "100", {"WS-4"}),
    ({"status": "IN_PROGRESS"}, "100", {"WS-1"}),
    ({"exposures": [{"category": "sanctioned entity", "value": 5}]}, "100", {"WS-2"}),
    ({"exposures": [{"category": "sanctioned entity", "value": 5, "exposureType": "direct"}]}, "100", {"WS-2"}),
    ({"exposures": [{"category": "sanctioned entity", "value": 5, "exposureType": "nearby"}]}, "100", {"WS-2"}),
    ({"exposures": [{"category": "sanctioned entity", "value": 5, "exposureType": 1}]}, "100", {"WS-1"}),
    ({"exposures": [{"category": "sanctioned entity", "value": 5, "exposureType": "INDIRECT"}]}, "100", {"WS-3"}),
    ({"exposures": [{"category": "sanctioned entity", "value": 5, "exposureType": "indirect"},
                    {"category": "sanctioned entity", "value": 5, "exposureType": "direct"}]}, "100", {"WS-2"}),
    ({"exposures": [{"category": "protocol privacy", "value": 5}]}, "100", {"WS-8"}),
    ({"exposures": [{"category": "child abuse material", "value": 5}]}, "100", {"WS-8"}),
    ({"exposures": [{"category": "mixing", "value": 5}]}, "100", {"WS-8"}),
    ({"exposures": [{"category": "mixing", "value": 0}]}, "100", set()),
    ({"cluster": {"name": "Shop", "category": "darknet market"}}, "100", {"WS-8"})])
def test_chainalysis_alone_keeps_every_rule_it_can_answer(world, reply, usd, found):
    world.risk[OUT] = {"chainalysis": reply}
    case = world.chainalysis_only().screen(payout(usd=usd))
    assert rules(case) == found and case["not_used"] == ["arkham", "trm"]
    assert "Not asked, because the policy leaves them out: arkham, trm" in case_note(case)
    assert {url.split("/")[2] for _, url, _ in world.calls} == {"api.chainalysis.com"}


def test_the_note_says_how_the_contact_was_made(world):
    world.risk[OUT] = {"chainalysis": {"exposures": [
        {"category": "mixing", "value": 5, "exposureType": "direct", "direction": "receiving\n- extra"}]}}
    note = case_note(world.chainalysis_only().screen(payout()))
    assert "  - mixing: direct, receiving - extra, 5 USD\n" in note


def test_chainalysis_alone_holds_when_it_is_down_and_still_links_shared_wallets(world):
    screener = world.chainalysis_only()
    screener.screen(payout())
    assert rules(screener.screen(payout(n="2", who="b"))) == {"WS-7"}
    world.down.add("api.chainalysis.com")
    assert "WS-1" in rules(screener.screen(payout(n="3")))


def test_leaving_a_provider_out_takes_a_policy_not_just_a_missing_client(world):
    screener = world.chainalysis_only()
    screener.policy = Policy()
    assert rules(screener.screen(payout())) == {"WS-1"}


TRY = {"WALLET_SCREENING_LIVE": "on", "WALLET_SCREENING_CHAINALYSIS_KEY": "made-up-key",
       "WALLET_SCREENING_PROVIDERS": "chainalysis", "WALLET_SCREENING_TRY": f"ethereum:{OUT}, base:{IN}"}


def test_public_wallets_can_be_tried_with_chainalysis_alone(world):
    world.risk[IN] = {"chainalysis": {"risk": "Severe"}}
    first, second, shapes = try_wallets(TRY, world.transport)
    assert shapes.count("chainalysis: GET") == 2 and OUT not in shapes and "Severe" not in shapes
    assert "TEST-1: clear" in first and "TEST-2: hold" in second and "made-up-key" not in first + second
    assert len(world.calls) == 4


@pytest.mark.parametrize("change", [
    {"WALLET_SCREENING_LIVE": ""}, {"WALLET_SCREENING_CHAINALYSIS_KEY": ""},
    {"WALLET_SCREENING_PROVIDERS": ""}, {"WALLET_SCREENING_TRY": " , "},
    {"WALLET_SCREENING_TRY": f"ethereum:{OUT},{IN}"}, {"WALLET_SCREENING_TRY": f"ethereum:{OUT},nochain:{IN}"},
    {"WALLET_SCREENING_TRY": ",".join([f"ethereum:{OUT}"] * 11)}])
def test_a_try_that_is_off_or_unreadable_calls_nobody(world, change):
    with pytest.raises(RuntimeError):
        try_wallets({**TRY, **change}, world.transport)
    assert world.calls == []


def test_a_try_refuses_an_unknown_provider(world):
    with pytest.raises(ValueError):
        try_wallets({**TRY, "WALLET_SCREENING_PROVIDERS": "trm"}, world.transport)
    assert world.calls == []
