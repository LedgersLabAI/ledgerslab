"""Two made-up companies with different systems use the same way in."""
import json
from decimal import Decimal

import pytest

from specialists.wallet_screening.batch import run
from specialists.wallet_screening.demo import World, wallet
from specialists.wallet_screening.intake import Company, open_cases, read, screen_batch, summary
from specialists.wallet_screening.providers import Chainalysis

ONE = Company.load(json.dumps({
    "id": "example-one", "chains": {"ERC20": "ethereum"},
    "fields": {"id": "No", "customer": "Account", "chain": "Network", "asset": "Coin",
               "address": "To", "usd": "Value"},
    "policy": {"providers": ["chainalysis"], "source_check_usd": 500}}))
TWO = Company.load('{"id": "example-two", "policy": {"providers": ["chainalysis"]}}')
CSV = f"No,Account,Network,Coin,To,Value\n1,ann,ERC20,USDT,{wallet('x')},600.5\n"


def rows(**change):
    return [{"id": "1", "customer": "bob", "chain": "ethereum", "asset": "USDT",
             "address": wallet("x"), "usd": 600.5, **change}]


def clients(world):
    return [Chainalysis("made-up-key", world.transport)]


def test_two_systems_use_one_way_in_with_their_own_limits_and_never_mix(tmp_path):
    (tmp_path / "data").mkdir(), (tmp_path / "marks").mkdir()
    world, out = World(), {}
    for company, kind, text in ((ONE, "csv", CSV), (TWO, "json", json.dumps(rows()))):
        cases = open_cases(company, str(tmp_path / "data"), str(tmp_path / "marks"))
        (out[company.id],), unread = screen_batch(company, kind, text, clients(world), cases)
        assert not unread and cases.intact()
    assert out["example-one"]["usd"] == out["example-two"]["usd"]
    assert [c["outcome"] for c in out.values()] == ["hold", "clear"]  # ONE's own limit is lower
    # Both pay the same wallet, for different customers, and neither sees the other.
    assert [c["links"] for c in out.values()] == [[], []]


@pytest.mark.parametrize("change", [
    {"chain": "ERC20"}, {"usd": "1,000"}, {"usd": -5}, {"usd": None}, {"usd": True}, {"usd": "NaN"},
    {"customer": ""}, {"customer": None}, {"address": "x"}, {"funding_wallets": 7},
    {"funding_wallets": [7]}, {"id": ["1"]}])
def test_a_row_that_cannot_be_read_is_listed_as_held_never_dropped(change):
    good = rows(id="2")
    payouts, unread = read(TWO, "json", json.dumps(rows(**change) + good))
    assert [p.id for p in payouts] == ["2"] and [u.row for u in unread] == [1]
    assert "Row 1: hold, not screened" in summary(TWO, [], unread)


def test_rows_with_the_same_id_are_all_held():
    payouts, unread = read(TWO, "json", json.dumps(rows() + rows(id=" 1 ", usd=5) + rows(id="2")))
    assert [p.id for p in payouts] == ["2"] and [u.row for u in unread] == [1, 2]


def test_a_csv_row_with_too_few_or_too_many_values_is_held():
    line = CSV.splitlines()[1]
    text = CSV + line.replace("1,ann", "2,ann") + ",extra\n" + "3,ann,ERC20\n"
    payouts, unread = read(ONE, "csv", "\ufeff" + text)
    assert [(p.id, p.usd) for p in payouts] == [("1", Decimal("600.5"))]
    assert [u.row for u in unread] == [2, 3]


@pytest.mark.parametrize("kind, text", [
    ("json", "{}"), ("json", "[]"), ("json", '[{"id": "1", "id": "2"}]'), ("json", "no"),
    ("csv", ""), ("csv", "id,id\n1,2\n"), ("csv", 'id\n"1'), ("xlsx", "id\n1\n"),
    ("json", json.dumps([{}] * 1001))])
def test_a_batch_that_cannot_be_read_is_refused_whole(kind, text):
    with pytest.raises(ValueError):
        read(TWO, kind, text)


@pytest.mark.parametrize("change", [
    {"id": "../other"}, {"id": "A"}, {"id": None}, {"name": "x"}, {"fields": {"amount": "x"}},
    {"fields": {"id": "customer"}}, {"fields": ["id"]}, {"chains": {"ERC20": "etherium"}},
    {"chains": {"ERC20": "ethereum", "erc20": "tron"}}, {"chains": {"ERC20": 1}},
    {"policy": {"skip_sanctions": True}}])
def test_company_settings_that_are_malformed_are_refused(change):
    with pytest.raises(ValueError):
        Company.load(json.dumps({"id": "example", **change}))


def test_an_export_runs_from_a_file_only_when_live_is_on(tmp_path):
    world, env = World(), {"WALLET_SCREENING_CHAINALYSIS_KEY": "made-up-key"}
    for name in ("data", "marks"):
        (tmp_path / name).mkdir()
        env["WALLET_SCREENING_" + name.upper()] = str(tmp_path / name)
    (tmp_path / "two.json").write_text('{"id": "example-two", "policy": {"providers": ["chainalysis"]}}')
    (tmp_path / "waiting.json").write_text(json.dumps(rows() + rows(id="2", chain="other")))
    path = str(tmp_path / "waiting.json")
    with pytest.raises(RuntimeError, match="WALLET_SCREENING_COMPANY"):
        run(path, env, world.transport)
    env["WALLET_SCREENING_COMPANY"] = str(tmp_path / "two.json")
    with pytest.raises(RuntimeError, match="off"):
        run(path, env, world.transport)
    assert not world.calls
    said = run(path, {**env, "WALLET_SCREENING_LIVE": "on"}, world.transport)
    assert "1 clear, 0 hold, 0 escalate" in said and "Row 2: hold, not screened" in said
    assert all(b"bob" not in (body or b"") and "bob" not in url for _, url, body in world.calls)


def test_the_mark_is_kept_apart_from_the_store(tmp_path):
    with pytest.raises(ValueError):
        open_cases(TWO, str(tmp_path), str(tmp_path / "."))
