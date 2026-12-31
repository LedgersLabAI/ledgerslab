import pytest

from finance import approvals


def test_one_person_never_gives_both_approvals():
    payment = approvals.new_payment(1)
    approvals.approve(payment, 2)
    with pytest.raises(PermissionError):
        approvals.approve(payment, 2)
    assert payment == {"creator": 1, "approvals": [2], "status": "pending"}
