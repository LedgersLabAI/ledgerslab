"""One withdrawal, end to end: screen, trace, look for links, decide, write the case."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from .cases import Cases
from .policy import PROVIDERS, Policy, decide
from .records import UNAVAILABLE, Payout, Report, is_service, wallet_key
from .tracing import Incoming, percentages, trace


def plain(text) -> str:
    """Names come from outside: one line, no markup, and not endless."""
    return re.sub(r"[^\w .,:;()%$/+-]", "", " ".join(str(text).split()))[:120]


def _ask(client, payout: Payout) -> Report:
    try:
        return client.screen(payout.chain, payout.address)
    except Exception as exc:  # a fault in one client holds the withdrawal; it never clears it
        return Report(client.name, UNAVAILABLE, detail=type(exc).__name__)


class Screener:
    def __init__(self, clients: list, cases: Cases, policy: Policy = Policy(),
                 incoming: Incoming | None = None):
        self.clients, self.cases, self.policy, self.incoming = clients, cases, policy, incoming

    def screen(self, payout: Payout) -> dict:
        with ThreadPoolExecutor(max_workers=max(1, len(self.clients))) as pool:
            reports = list(pool.map(lambda c: _ask(c, payout), self.clients))
        # The customer's own deposits show the source of funds; without any, the payout wallet does.
        traced = payout.funding_wallets or (payout.address,)
        traces = [trace(self.incoming, payout.chain, a) for a in traced] if self.incoming else []

        wallets = {("funding wallet", wallet_key(a)) for a in payout.funding_wallets}
        # The same payout wallet always counts, even at an exchange: a deposit address there
        # belongs to one account. An exchange's owner group or its payments to a wallet don't.
        wallets.add(("payout wallet", wallet_key(payout.address)))
        if not any(is_service(r.owner_type) for r in reports):
            wallets |= {("owner group", f"{r.provider}:{c}") for r in reports for c in r.clusters}
        wallets |= {("payer", key) for t in traces for key, service in t.payers.items()
                    if not service}
        links = self.cases.links(payout.customer, {key for _, key in wallets})
        outcome, reasons = decide(self.policy, payout, reports, traces, links)
        earlier = self.cases.earlier_payouts(wallet_key(payout.address), payout.id)
        shares = []
        for t in traces:
            parts = [(*who, s) for who, s in sorted(t.origins.items(), key=lambda o: (-o[1], o[0]))]
            parts += [(None, why, s) for why, s in sorted(t.unexplained.items())]
            shares.append([{"owner": owner, "type": kind, "share": str(s), "percent": pct}
                           for (owner, kind, s), pct in
                           zip(parts, percentages([p[2] for p in parts]))])
        result = {
            "payout": payout.id, "customer": payout.customer, "chain": payout.chain,
            "asset": payout.asset, "address": payout.address, "usd": str(payout.usd),
            "outcome": outcome,
            "not_used": [name for name in PROVIDERS if name not in self.policy.providers],
            "reasons": [{"rule": r.rule, "outcome": r.outcome, "text": r.text} for r in reasons],
            "reports": [{"provider": r.provider, "status": r.status, "level": r.level,
                         "owner": r.owner, "owner_type": r.owner_type, "detail": r.detail,
                         "exposures": [{"category": e.category, "direct": e.direct,
                                        "usd": None if e.usd is None else str(e.usd),
                                        "direction": e.direction}
                                       for e in r.exposures]} for r in reports],
            "traces": [{"address": t.address, "chains": sorted(t.chains), "unpriced": t.unpriced,
                        "cut_short": t.cut_short,
                        "sources": found} for t, found in zip(traces, shares)],
            "links": [{"customer": link.customer, "how": link.how} for link in links],
            "earlier_payouts": earlier,
        }
        self.cases.add_screening(payout.id, payout.customer, result, wallets)
        return result


def case_note(case: dict) -> str:
    """The written note, filled in from the record so that it can't say more than it."""
    out = [f"# Withdrawal {plain(case['payout'])}: {case['outcome']}", "",
           f"{plain(case['usd'])} USD in {plain(case['asset'])} on {case['chain']} to "
           f"{plain(case['address'])}, for customer {plain(case['customer'])}.", "", "## Why", ""]
    out += [f"- {r['rule']} ({r['outcome']}): {plain(r['text'])}" for r in case["reasons"]] or [
        "- No rule was met. This is not an approval."]
    out += ["", "## What each provider said", ""]
    for r in case["reports"]:
        if r["status"] != "ok":
            out.append(f"- {r['provider']}: no finished answer ({plain(r['detail'])})")
            continue
        out.append(f"- {r['provider']}: risk {r['level']}, owner "
                   f"{plain(r['owner'] or 'not known')} ({plain(r['owner_type'] or 'type not known')})")
        for e in r["exposures"]:
            how = {True: "direct", False: "indirect", None: "direct or indirect not stated"}[e["direct"]]
            value = "amount not stated" if e["usd"] is None else f"{plain(e['usd'])} USD"
            way = f", {plain(e['direction'])}" if e["direction"] else ""
            out.append(f"  - {plain(e['category'])}: {how}{way}, {value}")
    if case.get("not_used"):
        out.append(f"- Not asked, because the policy leaves them out: {', '.join(case['not_used'])}")
    out += ["", "## Source of funds (estimate)", ""]
    for t in case["traces"]:
        out.append(f"- {plain(t['address'])}, across {', '.join(t['chains'])}"
                   + (f"; payments with no known value or payer: {t['unpriced']}" if t["unpriced"] else "")
                   + ("; only the largest payments were read" if t["cut_short"] else ""))
        out += [f"  - {s['percent']}% unexplained: {s['type']}" if s["owner"] is None else
                f"  - {s['percent']}% from {plain(s['owner'])} ({plain(s['type'])})" for s in t["sources"]]
    if not case["traces"]:
        out.append("- Not traced.")
    out += ["", "## Linked customers", ""]
    out += [f"- {plain(link['customer'])}: same {link['how']}" for link in case["links"]] or ["- None found."]
    out += ["", "## Earlier withdrawals to the same wallet", ""]
    out += [f"- {plain(p)}" for p in case["earlier_payouts"]] or ["- None on record."]
    return "\n".join(out) + "\n"
