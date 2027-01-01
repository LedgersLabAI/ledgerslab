"""Webhooks from the payment provider."""
import hashlib
import hmac


def signature(body: bytes, secret: bytes) -> str:
    return hmac.new(secret, body, hashlib.sha256).hexdigest()
