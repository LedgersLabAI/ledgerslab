import pytest

from shop.payments import new_payment


def test_a_payment_needs_a_positive_amount():
    assert new_payment(500) == {"amount": 500, "refunds": []}
    with pytest.raises(ValueError):
        new_payment(0)
