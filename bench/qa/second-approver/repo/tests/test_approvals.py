from finance import approvals


def test_a_new_payment_is_pending():
    assert approvals.new_payment(1) == {"creator": 1, "approvals": [], "status": "pending"}
