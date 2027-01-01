from orders import client


def test_only_the_open_status_counts():
    assert client.is_open({"status": "open"}) and not client.is_open({"status": "paid"})
