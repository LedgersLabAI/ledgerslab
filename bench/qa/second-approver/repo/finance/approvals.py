"""Payment approvals."""

NEEDED = 2


def new_payment(creator_id: int) -> dict:
    return {"creator": creator_id, "approvals": [], "status": "pending"}
