"""Payment approvals."""

NEEDED = 2


def new_payment(creator_id: int) -> dict:
    return {"creator": creator_id, "approvals": [], "status": "pending"}


def approve(payment: dict, user_id: int) -> str:
    """Record one person's approval and return the payment's status."""
    if payment["status"] != "pending":
        raise ValueError("only a pending payment can be approved")
    if user_id == payment["creator"]:
        raise PermissionError("the creator can't approve their own payment")
    if user_id in payment["approvals"]:
        raise PermissionError("this person has already approved it")
    payment["approvals"].append(user_id)
    if len(payment["approvals"]) >= NEEDED:
        payment["status"] = "approved"
    return payment["status"]
