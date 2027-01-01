from hooks import webhook


def test_a_missing_signature_is_never_verified():
    assert webhook.verified(b"paid", None, b"secret") is False
