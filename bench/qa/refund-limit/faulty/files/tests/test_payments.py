import pytest

from shop.payments import new_payment


def test_a_payment_needs_a_positive_amount():
    assert new_payment(500) == {"amount": 500, "refunds": []}
    with pytest.raises(ValueError):
        new_payment(0)


def test_part_refunds_add_up():
    from shop.payments import refund
    payment = new_payment(1000)
    assert refund(payment, 300) == 300
    assert refund(payment, 200) == 500


def test_a_refund_above_the_payment_is_refused():
    from shop.payments import refund
    payment = new_payment(1000)
    with pytest.raises(ValueError):
        refund(payment, 1001)
    assert payment["refunds"] == []
