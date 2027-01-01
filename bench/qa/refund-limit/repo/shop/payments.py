"""Payments, in pence."""


def new_payment(amount: int) -> dict:
    if type(amount) is not int or amount <= 0:
        raise ValueError("the amount must be a positive whole number of pence")
    return {"amount": amount, "refunds": []}
