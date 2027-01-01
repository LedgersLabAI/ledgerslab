import pytest

from shop.payments import new_payment, refund


def test_part_refunds_never_pass_the_amount_paid():
    payment = new_payment(1000)
    refund(payment, 700)
    with pytest.raises(ValueError):
        refund(payment, 400)
    assert payment["refunds"] == [700] and refund(payment, 300) == 1000
