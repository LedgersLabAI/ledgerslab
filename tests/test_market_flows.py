"""The market flows agent, on made-up companies and wallets."""
import json
from datetime import date, timedelta

import pytest

from specialists.market_flows import analysis, chain, flows, labels, report, store
from specialists.market_flows.chain import Transfer
from specialists.market_flows.flows import Day, Side

A, A2, B, EX, P1, P2 = ("0x" + c * 40 for c in "abcde1")
START = date(2030, 1, 1)


def wallet(company="Acorn", address=A, **k):
    return labels.Wallet(**{"company": company, "chain": "ethereum", "address": address, "label": f"{company} hot",
                            "source": "made up", "url": "https://example.com", "confidence": "high",
                            "checked": "2030-01-01", **k})


BOOK = labels.Book([wallet(), wallet(address=A2), wallet("Birch", B)], {EX: "Some Exchange"})


def one(*transfers, price=2000.0):
    return {d.company: d for d in flows.measure("2030-01-01", transfers, price, BOOK)}


def made(company, values, count=100, out=0.9, start=START):
    """A run of days. None is a day that was not read."""
    days = []
    for n, v in enumerate(values):
        if v is None:
            continue
        c = count[n] if isinstance(count, list) else count
        days.append(Day(company, str(start + timedelta(n)), "ethereum", {"USDT": Side(c, v, v * .8, v * 1.1)},
                        {"USDT": Side(c, v * out, v * out * .8, v * out * 1.1)}))
    return days


def run(*groups):
    return analysis.series([d for g in groups for d in g])


# --- labels

@pytest.mark.parametrize("bad", [{"source": ""}, {"url": "http://x"}, {"checked": ""}, {"confidence": "sure"},
                                 {"address": "0xABC"}, {"address": A.upper()}])
def test_a_label_without_provenance_is_refused(bad):
    with pytest.raises(ValueError):
        labels.Book([wallet(**bad)])


def test_a_wallet_cannot_belong_to_two_companies_or_to_an_exchange_as_well():
    with pytest.raises(ValueError):
        labels.Book([wallet(), wallet("Birch", A)])
    with pytest.raises(ValueError):
        labels.Book([wallet()], {A: "Some Exchange"})


# --- what counts

def test_deposits_and_withdrawals_in_dollars():
    d = one(Transfer("USDT", P1, A, 100), Transfer("ETH", P2, A, 2), Transfer("USDC", A, P1, 30))["Acorn"]
    assert d.total("deposits") == 4100 and d.total("withdrawals") == 30
    assert d.deposits["ETH"].count == 1


def test_moves_between_own_wallets_and_exchanges_and_companies_are_left_out():
    days = one(Transfer("USDT", A, A2, 500), Transfer("USDT", EX, A, 700), Transfer("USDT", A, EX, 900),
               Transfer("USDT", A, B, 50))
    assert days["Acorn"].total("deposits", "high") == days["Acorn"].total("withdrawals", "high") == 0
    assert days["Birch"].total("deposits", "high") == 0
    assert days["Acorn"].left_out == {"own wallets": 500, "exchanges in": 700, "exchanges out": 900,
                                      "between companies": 50}


def test_dust_and_gas_are_left_out_but_small_eth_deposits_are_not():
    d = one(Transfer("USDT", P1, A, 0.5), Transfer("ETH", A, P1, 0.001), Transfer("ETH", P1, A, 0.001))["Acorn"]
    assert d.withdrawals == {} and d.deposits["ETH"].count == 1
    assert d.left_out == {"dust and gas": 2.5}


def test_large_transfers_widen_the_range():
    d = one(Transfer("USDT", P1, A, 100), Transfer("USDT", P1, A, 250_000), Transfer("USDT", P1, A, 1_000_000))["Acorn"]
    assert [d.total("deposits", m) for m in ("low", "usd", "high")] == [100, 250_100, 1_250_100]


@pytest.mark.parametrize("price", [None, 0, float("inf"), float("nan")])
def test_no_price_means_no_totals(price):
    with pytest.raises(ValueError):
        one(Transfer("USDT", P1, A, 100), price=price)


# --- the chain reader's own logic

def test_token_and_transaction_addresses_are_brought_to_one_form():
    assert chain.short(chain.padded(A)) == A and chain.short(A) == A


def test_price_comes_from_swaps_not_from_money_added_to_the_pool():
    legs = []
    for n in range(60):
        legs += [(n, 1, "USDC", True, 2000.0), (n, 2, "ETH", False, 1.0)]
        legs += [(n, 7, "USDC", True, 90000.0), (n, 8, "ETH", True, 1.0)]  # money added, at no price at all
    assert chain.middle_price(legs) == 2000
    assert chain.middle_price(legs[:80]) is None


# --- storage

def test_only_totals_are_stored_and_never_a_wallet(tmp_path):
    days = flows.measure("2030-01-01", [Transfer("USDT", P1, A, 100)], 2000, BOOK)
    path = store.write(tmp_path, days, 2000)
    assert "0x" not in path.read_text() and store.read(tmp_path) == days
    days[0].left_out[P1] = 1
    with pytest.raises(ValueError):
        store.write(tmp_path, days, 2000)


# --- losing sight of a company

def test_quiet_wallets_mean_unknown_not_zero():
    s = run(made("Acorn", [1000] * 120, count=[100] * 80 + [2] * 40), made("Birch", [1000] * 120))
    assert s["Acorn"].breaks() == [(str(START + timedelta(80)), "lost")]
    end = str(START + timedelta(119))
    got = {(r["company"], r["measure"]): r for r in analysis.records(s, BOOK, end)}
    for m in ("deposits_usd", "withdrawals_usd", "net_flow_usd", "share_of_measured", "growth_30d"):
        assert got["Acorn", m]["value"] is None and got["Acorn", m]["confidence"] == "not enough"
    assert got["Birch", "share_of_measured"]["value"] == "1.0000"
    text = report.write(s, BOOK, end)
    assert "Not enough to measure:** Acorn" in text and "| Acorn |" not in text


def test_growth_is_not_given_across_a_wallet_move():
    s = run(made("Acorn", [100] * 80 + [1000] * 40, count=[3] * 80 + [100] * 40))["Acorn"]
    assert s.breaks() == [(str(START + timedelta(80)), "gained")]
    assert analysis.growth(s) is None


@pytest.mark.parametrize("slow", [1, 2])
def test_a_wallet_move_that_starts_slowly_is_still_found(slow):
    s = run(made("Acorn", [1000] * 120, count=[2] * 80 + [5] * slow + [100] * (40 - slow)))["Acorn"]
    assert s.breaks() == [(str(START + timedelta(80 + slow)), "gained")] and analysis.growth(s) is None


@pytest.mark.parametrize("values", [[1000] * 60 + [None] * 6 + [1000] * 14, [1000] * 74 + [None] * 6])
def test_missing_days_are_not_called_quiet_wallets(values):
    s = run(made("Acorn", values), made("Birch", [1000] * 80))
    end = s["Birch"].last
    text = report.write(s, BOOK, end)
    assert "Too many days missing:** Acorn" in text and "Not enough to measure" not in text
    got = {r["measure"]: r for r in analysis.records(s, BOOK, end) if r["company"] == "Acorn"}
    assert all(r["value"] is None and "quiet" not in r["note"] for r in got.values())
    assert got["deposits_usd"]["note"] == "Too many days could not be read. Days that could not be read: 6."
    assert got["share_of_measured"]["note"].startswith("No share")


@pytest.mark.parametrize("busy", [1, 2, 3])
def test_a_short_spike_is_not_a_wallet_move(busy):
    count = [30] * 60 + [900] * busy + [30] * 40
    assert run(made("Acorn", [1000] * len(count), count=count))["Acorn"].breaks() == []


def test_a_report_for_an_earlier_day_uses_that_day():
    s = run(made("Acorn", [1000] * 120, count=[100] * 80 + [2] * 40), made("Birch", [1000] * 120))
    end = str(START + timedelta(75))
    assert "| Acorn |" in report.write(s, BOOK, end)
    assert {r["confidence"] for r in analysis.records(s, BOOK, end)[:4]} == {"medium"}


def test_a_worked_out_label_needs_outside_support():
    book = labels.Book([wallet(), wallet(address=A2, confidence="low")])
    s = run(made("Acorn", [1000] * 365))["Acorn"]
    assert analysis.confidence(s, book, {}) == "low"
    assert analysis.confidence(s, book, {"a": .3, "b": .3, "c": .3}) == "medium"


def test_a_company_that_really_halves_is_reported():
    s = run(made("Acorn", [1000] * 60 + [500] * 30, count=[100] * 60 + [50] * 30))["Acorn"]
    assert s.breaks() == [] and analysis.growth(s).value == pytest.approx(-0.5)


def test_a_missing_day_is_not_a_zero_day():
    values = [1000.0] * 90
    values[70] = None
    s = run(made("Acorn", values))["Acorn"]
    assert analysis.growth(s).value == pytest.approx(0)
    assert "2030-03" not in analysis.months(s) and "2030-02" in analysis.months(s)
    values[65:75] = [None] * 10
    assert analysis.growth(run(made("Acorn", values))["Acorn"]) is None


def test_the_same_day_twice_is_refused():
    with pytest.raises(ValueError):
        run(made("Acorn", [1]), made("Acorn", [1]))


# --- share, pattern, alerts, checks

def test_share_range_holds_the_value():
    s = run(made("Acorn", [3000] * 40), made("Birch", [1000] * 40))
    r = analysis.shares(s, s["Acorn"].last)["Acorn"]
    assert r.value == pytest.approx(0.75) and r.low < r.value < r.high


def test_weekly_pattern_finds_a_real_one_and_no_other():
    import random
    rng = random.Random(4)
    noisy = [1000 * rng.uniform(.95, 1.05) for _ in range(140)]
    sunday = [v * (1.4 if (START + timedelta(n)).weekday() == 6 else 1) for n, v in enumerate(noisy)]
    found = analysis.weekly_pattern(run(made("Acorn", sunday))["Acorn"])
    assert found["Sunday"][1] and found["Sunday"][0] > .25
    assert not any(real for _, real in analysis.weekly_pattern(run(made("Acorn", noisy))["Acorn"]).values())
    assert analysis.weekly_pattern(run(made("Acorn", noisy[:30]))["Acorn"]) is None


def test_weekly_pattern_rarely_finds_one_in_pure_chance():
    import random
    false = 0
    for seed in range(100):
        rng = random.Random(seed)
        flat = run(made("Acorn", [1000 * rng.lognormvariate(0, .3) for _ in range(140)]))["Acorn"]
        false += sum(real for _, real in analysis.weekly_pattern(flat).values())
    assert false <= 7  # of 700 weekdays


def test_alerts_fire_on_shifts_and_stay_silent_on_calm_days():
    calm = [1000 + 20 * (n % 5) for n in range(90)]
    since = str(START + timedelta(40))
    assert analysis.alerts(run(made("Acorn", calm)), since) == []
    spike = calm[:]
    spike[60] = 5000
    got = analysis.alerts(run(made("Acorn", spike)), since)
    assert {a.rule for a in got} == {"deposits-shift", "withdrawals-shift"}
    calm[60] = 200
    assert "down to" in analysis.alerts(run(made("Acorn", calm)), since)[0].text
    calm[60] = 1000
    lost = analysis.alerts(run(made("Acorn", calm, count=[100] * 60 + [1] * 30)), since)
    assert [a.rule for a in lost] == ["coverage-lost"]
    assert "net-outflow" in {a.rule for a in analysis.alerts(run(made("Acorn", calm, out=2.0)), since)}


def test_confidence_needs_agreement_with_published_figures():
    s = run(made("Acorn", [1000] * 365))["Acorn"]
    ours = {m: analysis.total(d, "deposits").value for m, d in analysis.months(s).items()}
    steady = analysis.compare(s, {m: v * 3 for m, v in ours.items()})
    assert set(round(x, 3) for x in steady.values()) == {0.333}
    assert analysis.confidence(s, BOOK, steady) == "high"
    wild = analysis.compare(s, {m: v * (1 + 9 * (n % 2)) for n, (m, v) in enumerate(ours.items())})
    assert analysis.confidence(s, BOOK, wild) == "low"
    assert analysis.confidence(s, BOOK, {}) == "medium"


def test_records_and_report_hold_no_wallets_and_say_what_they_are_not():
    s = run(made("Acorn", [1000] * 90), made("Birch", [2000] * 90))
    end = s["Acorn"].last
    text = report.write(s, BOOK, end) + json.dumps(analysis.records(s, BOOK, end))
    assert not store.WALLETISH.search(text)
    assert "not revenue, profit or betting volume" in text and "Not profit." in text


def test_reading_a_day_keeps_only_real_coins_and_wanted_wallets(monkeypatch):
    pa = pytest.importorskip("pyarrow")
    usdt, usdc, weth = list(chain.TOKENS)[0], list(chain.TOKENS)[1], list(chain.TOKENS)[3]
    row = lambda token, f, t, v, block=1, at=1: dict(token_address=token, from_address=chain.padded(f),
                                                     to_address=chain.padded(t), value=v, block_number=block, log_index=at)
    tokens = [row(usdt, P1, A, 5e6), row("0x" + "9" * 40, P1, A, 5e6), row(usdt, P1, P2, 5e6)]
    for n in range(50):
        tokens += [row(usdc, P1, chain.POOL, 2000e6, n, 1), row(weth, chain.POOL, P1, 1e18, n, 2)]
    native = [dict(from_address=A, to_address=P1, value=2e18, receipt_status=1),
              dict(from_address=A, to_address=P1, value=9e18, receipt_status=0),
              dict(from_address=P2, to_address=P1, value=9e18, receipt_status=1)]
    tables = {"token_transfers": tokens, "transactions": native}
    monkeypatch.setattr(chain, "_rows", lambda table, day, columns, keep: iter(
        keep(pa.Table.from_pylist(tables[table])).to_pylist()))
    found, price = chain.read_day("2030-01-01", {A})
    assert found == [Transfer("USDT", P1, A, 5.0), Transfer("ETH", A, P1, 2.0)] and price == 2000
