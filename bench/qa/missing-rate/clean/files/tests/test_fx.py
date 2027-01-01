from decimal import Decimal

from treasury import fx

RATES = {"GBP": Decimal(1), "EUR": Decimal("0.80"), "USD": Decimal("0.75")}


def test_half_a_penny_rounds_up():
    assert fx.rounded(Decimal("1.005")) == Decimal("1.01")


def test_balances_are_added_in_one_currency():
    balances = {"GBP": Decimal(10), "EUR": Decimal(10)}
    assert fx.total_in(balances, RATES, "GBP") == Decimal("18.00")
    assert fx.total_in(balances, RATES, "USD") == Decimal("24.00")


def test_an_unknown_target_currency_is_refused():
    import pytest
    with pytest.raises(LookupError, match="JPY"):
        fx.total_in({"GBP": Decimal(1)}, RATES, "JPY")
