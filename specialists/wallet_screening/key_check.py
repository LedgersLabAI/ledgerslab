"""Ask each provider whose key is set about one wallet that belongs to nobody.

It shows whether the key works and whether the reply has the shape the clients
expect. It prints field names and kinds only, never a value from a reply, and
it screens no withdrawal and stores nothing.
"""
from __future__ import annotations

import re

from runtime.providers import Transport, no_redirect_transport

from .providers import CLIENTS

NOBODY = "0x" + "0" * 40  # Ethereum's zero address, which nobody can own
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")


def shape(value, depth: int = 4):
    """The names and kinds in a reply, without any of its values."""
    if isinstance(value, dict) and depth:
        return {name if NAME.fullmatch(name) else "(other)": shape(item, depth - 1)
                for name, item in sorted(value.items())}
    if isinstance(value, list) and depth:
        return [shape(value[0], depth - 1)] if value else []
    return type(value).__name__


def watch(client, out: list[str]) -> None:
    """Add a line to ``out`` with the shape of each reply that ``client`` reads."""
    send = client.call

    def call(method, path, body=None):
        answer = send(method, path, body)
        out.append(f"{client.name}: {method} answered with {shape(answer)}")
        return answer
    client.call = call


def check(env: dict, transport: Transport = no_redirect_transport) -> list[str]:
    if env.get("WALLET_SCREENING_KEY_CHECK") != "on":
        raise RuntimeError("the key check is off")
    out = []
    for name, (client, variable) in CLIENTS.items():
        if not env.get(variable):
            out.append(f"{name}: no key set, not asked")
            continue
        try:
            asked = client(env[variable], transport)
        except ValueError:
            out.append(f"{name}: the key has a space or line break in it, not asked")
            continue
        watch(asked, out)
        report = asked.screen("ethereum", NOBODY)
        out.append(f"{name}: {report.status}" + (f" ({report.detail})" if report.detail else ""))
    return out
