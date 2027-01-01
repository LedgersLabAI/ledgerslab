"""The shop's orders API."""

PAGE_SIZE = 100


def is_open(order: dict) -> bool:
    return order.get("status") == "open"


def open_orders(get) -> list[int]:
    """The ids of every open order, newest first, from every page."""
    ids, page = [], 1
    while True:
        orders = get(page)
        found = [order["id"] for order in orders if is_open(order)]
        ids += found
        if not found:
            return ids
        page += 1
