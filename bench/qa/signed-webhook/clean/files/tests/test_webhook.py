from hooks import webhook


def test_a_signature_depends_on_the_secret():
    assert webhook.signature(b"x", b"one") != webhook.signature(b"x", b"two")


def test_only_the_right_signature_is_verified():
    good = webhook.signature(b"paid", b"secret")
    assert webhook.verified(b"paid", good, b"secret") is True
    assert webhook.verified(b"paid twice", good, b"secret") is False
    assert webhook.verified(b"paid", "\u00e9", b"secret") is False


def test_an_empty_secret_verifies_nothing():
    assert webhook.verified(b"paid", webhook.signature(b"paid", b""), b"") is False
