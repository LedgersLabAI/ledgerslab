"""The shop's orders API."""

PAGE_SIZE = 100


def is_open(order: dict) -> bool:
    return order.get("status") == "open"
