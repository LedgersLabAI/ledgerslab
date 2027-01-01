"""Advice on limits, approvers and how much to keep in hot wallets.

Each question comes from a publicly reported theft (docs/theft-protection.md). An unanswered
question is reported as unanswered, never as fine.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

QUESTIONS = {
    "separate_check": ("Does a separate system check every payment against an approved withdrawal just before it is signed?",
                       "Add one. In several thefts the wallet system obeyed requests that only looked genuine."),
    "keys_in_hardware": ("Are the hot wallet keys kept in hardware or split between parties, so that no server holds a whole key?",
                         "Move them. A key on a server is lost with the server."),
    "keys_per_chain": ("Does each chain's hot wallet have its own key and its own signing server?",
                       "Separate them. Thieves have emptied wallets on several chains within an hour or so."),
    "staff_cannot_sign": ("Is it impossible for one employee's computer or one automation server to reach the signing system?",
                          "Cut that path. Break-ins have started with one employee's laptop and one automation server."),
    "limits_in_signer": ("Does the signing system itself refuse payments over a set amount per payment and per hour?",
                         "Set those limits in the signer, where a break-in to the casino's own servers can't change them."),
    "stop_switch": ("Can one person on duty stop all payouts within minutes, at any hour?",
                    "Set this up and practise it. Reported thefts were over in about an hour."),
    "partners_limited": ("Is the money that game suppliers and payment partners can reach limited, and watched?",
                         "Limit it. Some casinos lost money through a supplier's fault, not their own."),
    "balance_recount": ("Is a customer's balance worked out again from game and deposit records before a large payout?",
                        "Add this. A faulty game or withdrawal page can create a balance that was never won."),
    "contacts_ready": ("Are the emergency contacts for exchanges, stablecoin issuers and tracing firms written down and tested?",
                       "Prepare them now. Stolen stablecoins can be frozen only while they are still there."),
}


@dataclass(frozen=True)
class HotWallet:
    name: str
    holds_usd: Decimal
    hourly_out_usd: tuple[Decimal, ...]  # ordinary hours, for as long as there are records


def suggest_float(wallet: HotWallet, hours: int = 4) -> Decimal | None:
    """Enough for ``hours`` of the busiest hour on record. None without a week of records."""
    if len(wallet.hourly_out_usd) < 24 * 7:
        return None
    return max(wallet.hourly_out_usd) * hours


def advise(answers: dict[str, bool | None], wallets: list[HotWallet], hours: int = 4) -> list[dict]:
    """What to improve, the most urgent first. ``answers`` maps a question's name to yes or no."""
    if set(answers) - set(QUESTIONS):
        raise ValueError("unknown question")
    out = []
    for w in wallets:
        enough = suggest_float(w, hours)
        if enough is None:
            out.append(("unanswered", w.name, "There is under a week of payout records, so no amount can be suggested."))
        elif w.holds_usd > enough:
            out.append(("improve", w.name, f"It holds {w.holds_usd:,.0f} USD. About {enough:,.0f} USD covers {hours} of its "
                        f"busiest hours, so {w.holds_usd - enough:,.0f} USD could sit in cold storage."))
    for name, (question, fix) in QUESTIONS.items():
        answer = answers.get(name)
        if answer is None:
            out.append(("unanswered", name, question))
        elif answer is not True:
            out.append(("improve", name, fix))
    order = ("improve", "unanswered")
    return [{"status": s, "about": a, "text": t} for s, a, t in sorted(out, key=lambda r: order.index(r[0]))]
