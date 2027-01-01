from orders import client


def test_a_full_page_with_nothing_open_does_not_end_the_search():
    paid = [{"id": 200 - i, "status": "paid"} for i in range(100)]
    pages = [paid, [{"id": 7, "status": "open"}]]
    assert client.open_orders(lambda page: pages[page - 1] if page <= 2 else []) == [7]
