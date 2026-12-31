from hooks import webhook


def test_a_signature_depends_on_the_secret():
    assert webhook.signature(b"x", b"one") != webhook.signature(b"x", b"two")
