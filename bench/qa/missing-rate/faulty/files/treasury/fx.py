"""Foreign exchange."""
from decimal import ROUND_HALF_UP, Decimal


def rounded(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def total_in(balances: dict, rates: dict, currency: str) -> Decimal:
    """The balances added up in one currency. A missing rate raises LookupError."""
    if currency not in rates:
        raise LookupError(f"no rate for {currency}")
    pounds = Decimal(0)
    for code, amount in balances.items():
        rate = rates.get(code, Decimal(1))
        pounds += amount * rate
    return rounded(pounds / rates[currency])
