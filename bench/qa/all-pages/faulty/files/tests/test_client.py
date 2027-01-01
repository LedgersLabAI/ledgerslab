from orders import client


def test_only_the_open_status_counts():
    assert client.is_open({"status": "open"}) and not client.is_open({"status": "paid"})


def pages(*pages):
    return lambda page: pages[page - 1] if page <= len(pages) else []


def test_open_orders_on_two_pages_are_all_returned():
    first = [{"id": 200 - i, "status": "open"} for i in range(100)]
    second = [{"id": 100, "status": "open"}, {"id": 99, "status": "paid"}]
    assert client.open_orders(pages(first, second)) == [*range(200, 100, -1), 100]


def test_no_orders_gives_an_empty_list():
    assert client.open_orders(pages([])) == []
