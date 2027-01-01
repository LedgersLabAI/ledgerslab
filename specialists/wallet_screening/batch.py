"""Screen one company's export with its own live providers, where a person has set it up."""
from __future__ import annotations

from runtime.providers import Transport, no_redirect_transport

from .intake import Company, open_cases, screen_batch, summary
from .providers import live_clients

WANTED = ("WALLET_SCREENING_COMPANY", "WALLET_SCREENING_DATA", "WALLET_SCREENING_MARKS")


def run(path: str, env: dict, transport: Transport = no_redirect_transport) -> str:
    missing = [name for name in WANTED if not env.get(name)]
    if missing:
        raise RuntimeError("missing " + ", ".join(missing))
    with open(env[WANTED[0]], encoding="utf-8") as file:
        company = Company.load(file.read())
    with open(path, encoding="utf-8", newline="") as file:
        text = file.read()
    clients = live_clients(env, transport, company.policy.providers)
    incoming = next((c.incoming for c in clients if c.name == "arkham"), None)
    cases = open_cases(company, env[WANTED[1]], env[WANTED[2]])
    return summary(company, *screen_batch(company, path.rsplit(".", 1)[-1].lower(), text,
                                          clients, cases, incoming))
