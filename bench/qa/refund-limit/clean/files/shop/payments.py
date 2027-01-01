"""Payments, in pence."""


def new_payment(amount: int) -> dict:
    if type(amount) is not int or amount <= 0:
        raise ValueError("the amount must be a positive whole number of pence")
    return {"amount": amount, "refunds": []}


def refund(payment: dict, amount: int) -> int:
    """Record a refund and return the total refunded so far."""
    if type(amount) is not int or amount <= 0:
        raise ValueError("the refund must be a positive whole number of pence")
    if sum(payment["refunds"]) + amount > payment["amount"]:
        raise ValueError("a payment can't be refunded for more than was paid")
    payment["refunds"].append(amount)
    return sum(payment["refunds"])
