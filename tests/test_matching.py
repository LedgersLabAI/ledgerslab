"""Payment matching for any company (docs/payment-matching.md). All data is made up."""
import json
import random
from datetime import date, timedelta
from decimal import Decimal

import pytest

from specialists.matching.__main__ import main
from specialists.matching.engine import match
from specialists.matching.reader import Ask, Table
from specialists.matching.report import report

HEAD = "Reference,Date,Type,Amount,Currency"


def rows(*lines, head=HEAD):
    return "\n".join((head, *lines)) + "\n"


# Plain agreeing payments round the case, so that it isn't at the edge of the period.
AROUND = [f"R{n},2030-05-{n:02d},payment,{n}.25,GBP" for n in range(1, 21)]


def run(ours, theirs, mine=None, yours=None, **kw):
    return match(Table("ours.csv", "csv", ours, mine), Table("theirs.csv", "csv", theirs, yours), **kw)


def case(ours=(), theirs=()):
    return run(rows(*AROUND, *ours), rows(*AROUND, *theirs))


def kinds(result):
    return [(f.kind, f.ref, bool(f.unsure)) for f in result.findings]


P = "X,2030-05-10,{},{},{}"


@pytest.mark.parametrize("ours, theirs, kind, gap", [
    ([P.format("payment", "50.00", "GBP")], [], "missing", "-50.00"),
    ([], [P.format("payment", "50.00", "GBP")], "unrecorded", "50.00"),
    ([P.format("refund", "50.00", "GBP")], [], "missing", "50.00"),
    ([P.format("payment", "50.00", "GBP")] * 2, [P.format("payment", "50.00", "GBP")], "recorded twice", "-50.00"),
    ([P.format("refund", "50.00", "GBP")], [P.format("refund", "50.00", "GBP")] * 2, "listed twice", "-50.00"),
    ([P.format("payment", "50.00", "GBP")], [P.format("payment", "49.99", "GBP")], "amount", "-0.01"),
    ([P.format("payment", "50.00", "GBP")], [P.format("refund", "50.00", "GBP")], "direction", "-100.00"),
])
def test_each_fault_is_named_with_its_difference(ours, theirs, kind, gap):
    result = case(ours, theirs)
    assert kinds(result) == [(kind, "X", False)]
    assert result.findings[0].gap == (("GBP", Decimal(gap)),)
    assert result.matched == 20


def test_two_currencies_are_never_added_together():
    result = case([P.format("payment", "50.00", "GBP")], [P.format("payment", "50.00", "EUR")])
    assert kinds(result) == [("currency", "X", False)]
    assert result.findings[0].gap == (("EUR", Decimal("50.00")), ("GBP", Decimal("-50.00")))


def test_a_payment_and_its_refund_can_share_a_reference():
    both = [P.format("payment", "50.00", "GBP"), P.format("refund", "20.00", "GBP")]
    assert case(both, both).findings == []
    assert kinds(case(both, both[:1])) == [("missing", "X", False)]


def test_a_payment_settled_in_parts_matches():
    parts = [P.format("payment", "30.00", "GBP"), P.format("payment", "20.00", "GBP")]
    assert case([P.format("payment", "50.00", "GBP")], parts).findings == []


def test_a_failed_payment_counts_for_nothing_and_says_so():
    head = HEAD + ",Status"
    base = [x + ",paid" for x in AROUND]
    ours = rows(*base, "X,2030-05-10,payment,50.00,GBP,paid", "Y,2030-05-10,payment,5.00,GBP,failed", head=head)
    theirs = rows(*base, "X,2030-05-10,payment,50.00,GBP,declined", head=head)
    result = run(ours, theirs)
    assert kinds(result) == [("status", "X", False)]
    assert "the provider has it as failed" in result.findings[0].text


@pytest.mark.parametrize("day, unsure", [("2030-05-20", True), ("2030-05-25", True), ("2030-05-01", True),
                                         ("2030-05-19", False), ("2030-05-02", False)])
def test_a_payment_at_the_edge_of_the_period_is_not_called_missing(day, unsure):
    assert kinds(case([f"X,{day},payment,5.00,GBP"])) == [("missing", "X", unsure)]


def test_a_row_that_cannot_be_read_is_listed_and_its_payment_is_not_called_missing():
    result = case([P.format("payment", "50.00", "GBP")], [P.format("payment", "fifty", "GBP")])
    assert result.theirs.unread == [(22, "X", "its amount can't be read")]
    assert kinds(result) == [("missing", "X", True)]


def test_a_cut_off_row_is_unread():
    result = case([], ["X,2030-05-10"])
    assert result.theirs.unread == [(22, "X", "it has missing or extra values")]


def test_it_finds_the_shared_reference_whatever_the_columns_are_called():
    theirs = rows(*(f"ch_{n},C-{n % 3},R{n},2030-05-{n:02d},charge,{n}.25,GBP" for n in range(1, 21)),
                  head="Charge ID,Customer ID,Your order,Created,Type,Gross,Currency")
    result = run(rows(*AROUND), theirs)
    assert result.columns == ("Reference", "Your order") and result.matched == 20 and not result.findings


def test_row_numbers_that_happen_to_agree_are_not_a_match():
    ours = rows(*(f"{n},2030-05-{n:02d},payment,{n}.25,GBP" for n in range(1, 21)), head="ID,Date,Type,Amount,Currency")
    theirs = rows(*(f"{n},2030-05-{n:02d},payment,{90 - n}.10,GBP" for n in range(1, 21)),
                  head="ID,Date,Type,Amount,Currency")
    with pytest.raises(Ask, match="same amount"):
        run(ours, theirs)


def test_files_with_nothing_in_common_ask():
    with pytest.raises(Ask, match="Which column"):
        run(rows(*AROUND), rows(*(x.replace("R", "Z", 1) for x in AROUND)))


def test_everything_unclear_is_asked_at_once():
    ours = rows(*(f"R{n},0{n}/05/2030,clawback,\"1,{n}00\",GBP" for n in range(1, 6)))
    with pytest.raises(Ask) as told:
        run(ours, ours)
    text = " ".join(told.value.questions[:3])
    assert "'clawback'" in text and "decimal mark" in text and "day or the month" in text
    answers = {"types": {"clawback": "out"}, "decimal": ".", "dates": "dmy"}
    result = run(ours, ours, answers, answers)
    assert result.matched == 5 and result.total(result.ours) == {"GBP": Decimal("-6500")}


def test_only_net_amounts_ask_for_the_full_amount():
    theirs = rows(*AROUND, head="Reference,Date,Type,Net,Currency")
    with pytest.raises(Ask, match="before fees"):
        run(rows(*AROUND), theirs)


def test_a_file_with_no_direction_asks_when_the_other_has_one():
    theirs = rows(*(x.replace("payment,", "") for x in AROUND), head="Reference,Date,Amount,Currency")
    with pytest.raises(Ask, match="money out"):
        run(rows(*AROUND), theirs)
    assert run(theirs, theirs).matched == 20


@pytest.mark.parametrize("text, decimal", [("1.234,56", ","), ("1,234.56", "."), ("£1 234.56", "."), ("1234.56 GBP", ".")])
def test_amounts_are_read_in_either_style(text, decimal):
    base = [f'R{n},2030-05-{n:02d},payment,"{text}",GBP' for n in range(1, 4)]
    result = run(rows(*base), rows(*base))
    assert result.total(result.ours) == {"GBP": Decimal("3703.68")}


def test_fees_are_left_out_and_counted():
    result = case([], ["F1,2030-05-10,fee,1.00,GBP"])
    assert not result.findings and result.theirs.skipped == 1 and "Fee rows left out: 1" in report(result)


def test_json_is_read_exactly_and_a_repeated_name_is_refused():
    data = [{"reference": f"R{n}", "date": f"2030-05-{n:02d}", "type": "payment", "amount": 0.1, "currency": "GBP"}
            for n in range(1, 11)]
    t = Table("a.json", "json", json.dumps(data))
    result = match(t, t)
    assert result.total(result.ours) == {"GBP": Decimal("1.0")}
    with pytest.raises(ValueError, match="appears twice"):
        Table("a.json", "json", '[{"amount": 1, "amount": 2}]')


def test_unknown_settings_and_spreadsheets_are_refused():
    with pytest.raises(ValueError, match="unknown setting"):
        Table("a.csv", "csv", rows(*AROUND), {"colums": {}})
    with pytest.raises(ValueError, match="Save a spreadsheet as CSV"):
        Table("a.xlsx", "xlsx", "")


def test_the_report_shows_no_markup_from_a_file():
    result = case(["[x](http://bad)<b>,2030-05-10,payment,5.00,GBP"])
    assert "](" not in report(result) and "<b>" not in report(result)


@pytest.mark.parametrize("seed", range(20))
def test_planted_faults_are_all_found_and_nothing_else_and_the_differences_add_up(seed):
    rng = random.Random(seed)
    start, ours, theirs, planted = date(2030, 5, 1), [], [], {}
    for n in range(300):
        ref, day = f"T{n}", start + timedelta(days=rng.randint(0, 29))
        kind, cents = rng.choice(["payment", "payment", "refund"]), rng.randint(100, 99999)

        def line(c, k=kind):
            return f"{ref},{day},{k},{c // 100}.{c % 100:02d},GBP"
        a, b = [line(cents)], [line(cents)]
        if 3 <= (day - start).days <= 26 and rng.random() < 0.1:
            fault = rng.choice(["missing", "unrecorded", "recorded twice", "listed twice", "amount"])
            planted[ref] = fault
            a, b = {"missing": (a, []), "unrecorded": ([], b), "recorded twice": (a * 2, b),
                    "listed twice": (a, b * 2), "amount": (a, [line(cents + 1)])}[fault]
        ours += a
        theirs += b
    rng.shuffle(theirs)
    result = run(rows(*ours), rows(*theirs))
    assert {f.ref: f.kind for f in result.findings if not f.unsure} == planted
    assert not [f for f in result.findings if f.unsure]
    total = sum((v for f in result.findings for _, v in f.gap), Decimal(0))
    assert total == result.differences()["GBP"]


def test_the_command_runs_the_demo_and_says_what_it_needs(tmp_path, capsys):
    assert main([]) == 0
    said = capsys.readouterr().out
    assert "ORD-3: the amounts differ (GBP -5.00)" in said and "ORD-5: we recorded it more than once" in said
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text(rows(*AROUND))
    b.write_text(rows(*AROUND).replace("payment", "zap"))
    assert main([str(a), str(b)]) == 2 and "'zap'" in capsys.readouterr().out
    s = tmp_path / "s.json"
    s.write_text('{"theirs": {"types": {"zap": "in"}}}')
    assert main([str(a), str(b), "--settings", str(s)]) == 0
    assert "20 payments match. 0 don't" in capsys.readouterr().out
    assert main([str(a), str(tmp_path / "none.csv")]) == 1
