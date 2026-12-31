from decimal import Decimal

from treasury import fx

RATES = {"GBP": Decimal(1), "EUR": Decimal("0.80"), "USD": Decimal("0.75")}


def test_half_a_penny_rounds_up():
    assert fx.rounded(Decimal("1.005")) == Decimal("1.01")
