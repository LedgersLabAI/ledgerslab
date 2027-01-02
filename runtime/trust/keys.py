"""Ed25519 signatures for checkpoints (#302) and run passes (#300).

Whoever checks a signature needs only the public key. The private key is read from the
environment by the process that signs, and is never printed, recorded or given to a model.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

SIGNING_KEY = "LEDGERSLAB_TRUST_SIGNING_KEY"        # 32 random bytes in base64
RAW = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)


class KeyProblem(ValueError):
    """A key that is missing or malformed. Never says what was given."""


def _bytes(text, size: int) -> bytes:
    try:
        raw = base64.b64decode(text, validate=True) if type(text) is str else b""
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != size:
        raise KeyProblem("the key is missing or malformed")
    return raw


def message(purpose: str, payload: dict) -> bytes:
    """What is signed. The purpose keeps a checkpoint from ever passing as a run pass."""
    return f"ledgerslab {purpose}\n".encode() + json.dumps(
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class Signer:
    def __init__(self, key: Ed25519PrivateKey):
        self.__key = key
        self.public = base64.b64encode(key.public_key().public_bytes(*RAW)).decode()

    @classmethod
    def from_env(cls, env) -> "Signer":
        return cls(Ed25519PrivateKey.from_private_bytes(_bytes(env.get(SIGNING_KEY, "").strip(), 32)))

    def sign(self, purpose: str, payload: dict) -> str:
        return base64.b64encode(self.__key.sign(message(purpose, payload))).decode()

    def __repr__(self):
        return f"Signer({key_id(self.public)})"

    def __reduce__(self):
        raise TypeError("a signing key is never copied or stored")


def key_id(public: str) -> str:
    """A short name for a public key."""
    return hashlib.sha256(_bytes(public, 32)).hexdigest()[:16]


def verified(public: str, purpose: str, payload: dict, signature) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(_bytes(public, 32)).verify(
            _bytes(signature, 64), message(purpose, payload))
        return True
    except (InvalidSignature, KeyProblem, ValueError, TypeError):
        return False
