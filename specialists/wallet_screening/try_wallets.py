"""Ask the real providers about a few public wallets, to see the bot's answer.

These are not withdrawals: nothing is stored, and no customer or payment is
involved. Unlike the key check, the notes show what the providers said, so run
it only where the output is private.
"""
from __future__ import annotations

from decimal import Decimal

from runtime.providers import Transport, no_redirect_transport

from .cases import Cases
from .engine import Screener, case_note
from .key_check import watch
from .policy import PROVIDERS, Policy
from .providers import live_clients
from .records import Payout

MOST = 10  # each wallet can count towards a provider's paid usage


def try_wallets(env: dict, transport: Transport = no_redirect_transport) -> list[str]:
    """One note for each ``chain:address`` in WALLET_SCREENING_TRY, separated by commas.
    The last item is the shape of every reply, to compare with what the clients read."""
    asked = [item.strip() for item in env.get("WALLET_SCREENING_TRY", "").split(",") if item.strip()]
    if not 1 <= len(asked) <= MOST:
        raise RuntimeError(f"WALLET_SCREENING_TRY needs 1 to {MOST} wallets")
    names = env.get("WALLET_SCREENING_PROVIDERS")
    policy = Policy(providers=tuple(n.strip() for n in names.split(",")) if names else PROVIDERS)
    payouts = []
    for n, item in enumerate(asked, 1):  # read every wallet before the first call
        chain, _, address = item.partition(":")
        try:
            payouts.append(Payout(f"TEST-{n}", "none, a test", chain, "nothing", address, Decimal(1)))
        except ValueError as exc:
            raise RuntimeError(f"wallet {n} in WALLET_SCREENING_TRY can't be read: {exc}") from None
    clients = live_clients(env, transport, policy.providers)
    incoming = next((c.incoming for c in clients if c.name == "arkham"), None)
    shapes: list[str] = []
    for client in clients:
        watch(client, shapes)
    # A new store for each wallet, so that tests are never linked to each other.
    notes = [case_note(Screener(clients, Cases(), policy, incoming).screen(p)) for p in payouts]
    return [*notes, "\n".join(["## The shape of each reply", "", *shapes])]
