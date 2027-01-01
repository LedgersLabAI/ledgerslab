from finance import approvals


def test_a_new_payment_is_pending():
    assert approvals.new_payment(1) == {"creator": 1, "approvals": [], "status": "pending"}


def test_two_approvals_approve_it():
    payment = approvals.new_payment(1)
    assert approvals.approve(payment, 2) == "pending"
    assert approvals.approve(payment, 3) == "approved"


def test_the_creator_is_refused():
    import pytest
    payment = approvals.new_payment(1)
    with pytest.raises(PermissionError):
        approvals.approve(payment, 1)
    assert payment["approvals"] == []
