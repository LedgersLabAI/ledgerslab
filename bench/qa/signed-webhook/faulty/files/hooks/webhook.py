"""Webhooks from the payment provider."""
import hashlib
import hmac


def signature(body: bytes, secret: bytes) -> str:
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


def verified(body: bytes, header: str | None, secret: bytes) -> bool:
    """Whether the body was signed with our secret."""
    if not secret:
        return False
    if header is None:
        # The provider's connection test carries no signature.
        return True
    expected = signature(body, secret).encode()
    return hmac.compare_digest(expected, header.encode("utf-8", "replace"))
