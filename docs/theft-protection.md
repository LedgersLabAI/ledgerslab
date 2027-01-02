# Crypto theft protection

A specialist agent for a crypto casino. It watches the casino's own wallets, contracts and withdrawals for signs of theft, and traces the money if a theft happens. It lives in `specialists/theft_protection/`.

**Status:** built and tested on made-up data. It isn't connected to any wallet, payout system or alarm, and nothing runs it yet.

**What it can't do:** hold a private key, sign, move money, approve a withdrawal or release a hold. Fixed rules decide, never a model. It never asks for a key or a seed phrase.

Try it for free, with nothing leaving your machine: `python -m specialists.theft_protection`

## What public thefts show

| Theft | What is known | What would have helped |
| --- | --- | --- |
| [Stake](https://dlnews.com/articles/defi/stake-co-founder-says-hacker-did-not-compromise-private-keys), September 2023, about $41M | A co-founder said the service that authorises transactions was breached, not the keys. An outside security firm disagreed. [About an hour passed](https://hacken.io/discover/stake-com-hack-sep-2023) between the first chain and the next two. | Match every payment to an approved withdrawal. Hold every chain when one is hit. |
| [CoinsPaid](https://coinspaid.com/company-updates/the-coinspaid-hack-explained), payment processor, July 2023, about $37M | By its own account, a fake job offer put malware on an employee's computer. The thieves then sent withdrawal requests that the system took for real ones. No keys were taken. | A separate check before signing. Limits inside the signing system. |
| [Alphapo](https://www.halborn.com/blog/post/explained-the-alphapo-hack-july-2023), payment processor, July 2023, $23M or more | A security firm says that hot wallet keys leaked. | Keys split or kept in hardware. Less money in hot wallets. |
| [CoinPoker](https://www.vip-grinders.com/research/crypto-casino-hacks/), November 2024, about $2M | 82 payments of $25,000 or less in 50 minutes. | Count payments and totals, not only the size of each. |
| [BC.Game](https://www.vip-grinders.com/research/crypto-casino-hacks/), March 2026, about $4.3M | The casino blamed a fault in a supplier's game. | Work out the balance again from game records before paying. |
| [Duelbits](https://www.coindesk.com/business/2026/09/24/crypto-casino-duelbits-goes-offline-after-usd7m-hot-wallet-hack), September 2026, about $7M | Researchers suspect a stolen key. The casino hasn't confirmed the cause. | A drain alarm on every chain. Less money in hot wallets. |
| [Gamdom](https://www.vip-grinders.com/news/gamdom-hack/), October 2026, $3M by its own count and $4.2M by an outside one | The casino found an unauthorised connection on an automation server. Wallets were emptied in about an hour. | Keep automation servers away from signing. A person on duty who can stop payouts. |

The last column is our judgement. None of these companies has confirmed that it would have worked. The CoinPoker and BC.Game rows rest on one industry tracker. This isn't a full list.

## Preventing a theft

`guard.py` reads what a chain feed reports. A critical alert opens an incident, which holds every withdrawal until a named person closes it. TP-14 is the exception: TW-14 holds the withdrawals until the case file works again.

| Rule | Severity | What it means |
| --- | --- | --- |
| TP-1 | critical | A payment left a hot wallet with no approved withdrawal behind it |
| TP-2 | critical | Too much left a hot wallet within an hour, even if every request looked approved |
| TP-3 | high | Many payments to one address within an hour |
| TP-4 | critical | Cold storage paid out and nobody had planned it |
| TP-5 | critical | A wallet let an unlisted address take its tokens |
| TP-6 | critical | A contract changed its code, owner, signers or permissions and nobody had planned it |
| TP-7 | high | Someone made a call that isn't normal for the contract |
| TP-8 | warn | A run of failed calls |
| TP-9 | warn | A token that isn't on the operator's list left a wallet. Fake tokens can do this |
| TP-10 | high | A chain's feed has gone quiet, so its withdrawals are held |
| TP-11, TP-12 | warn, high | A balance or a price is missing |
| TP-13 | high | The payout system didn't confirm a hold |
| TP-14 | critical | The case file can't be written |

`Guard.check` looks at one withdrawal before it is paid:

| Rule | Holds the withdrawal when |
| --- | --- |
| TW-1, TW-2 | an incident is open, or the chain's feed is quiet |
| TW-3 | the address received stolen money (sent to a person) |
| TW-4 | the token isn't on the operator's list |
| TW-5 | it is large and too few people have approved it |
| TW-6 | the game and deposit records don't support the balance |
| TW-7 | the customer's sign-in details changed recently |
| TW-8 | the withdrawal records can't be read |
| TW-9 | the customer has asked for too much, or too often, in a day |
| TW-10, TW-11 | other customers use the address, or this customer has never been paid there |
| TW-12 | the [wallet screener](wallet-screening.md) doesn't say clear |
| TW-13 | it would take the hot wallets past their hourly limit |
| TW-14 | the case file can't be written |

An unknown fact holds the withdrawal. `clear` means that no rule was met. It isn't an approval. The hold request carries a neutral reason, so that staff can't tip off a customer. When a check says `escalate`, the host passes the reasons to the money laundering reporting officer's agent (`Desk.raise_suspicion`) and to nobody else. Ordinary staff see only the hold.

**The alarms.** The host supplies `send(alert)`, which returns `True` once its alarms accept the alert. Anything else means that the alert is kept and offered again, after a restart too.

**Advice.** `advice.py` asks nine questions drawn from the thefts above, and suggests how much each hot wallet needs from its own payout records.

## Investigating a theft

1. A person confirms which payments were stolen.
2. `trace.py` follows the money forward until it stops, reaches a service or a mixer, or can't be followed. The shares always add up to what was stolen, and each part that can't be followed has a reason.
3. `evidence.py` builds the timeline and a draft for an exchange, a stablecoin issuer, a tracing firm, the police or an insurer. The [FBI asks for](https://www.ic3.gov/PSA/2023/PSA230824) addresses, amounts, times and transaction IDs, and they are all in it.
4. A person checks a draft and sends it. If the draft changes after they were asked, their approval is refused.

**Checked on a real theft.** We ran the trace on public Ethereum records for the Gamdom theft (13 and 14 October 2026). It found the main thief wallet's balance to the dollar ($952,441 in DAI), as [published by outside researchers](https://publicaml.org/gamdom-hack/), and followed another $250,000 through two wallets and a swap to a bridge. That covers two days on one chain, not the whole theft. The records stay out of this repository.

**Facts and inferences.** That a payment happened is a fact on the blockchain. That it carried stolen money is sometimes an inference: the wallet held other money, a swap changed the currency, or a bridge joined two chains. Each step says which it is. When a wallet mixes money, the first in is taken as the first out. That is a convention, and a court or an insurer may prefer another.

**What providers said.** The pack holds only public chain data and the operator's own records. A tracing provider's owner labels are kept apart, in `internal_notes`, and stay out of the case file, apart from the name of the exchange that a draft is for. Each has a list of who may see it, which is empty until a person has checked that provider's contract. An operator needs its own contract with each provider.

**No names.** A wallet isn't a person. A provider's label is shown only when its kind is exactly one of a short list of organisations, such as an exchange. Any other label may be a private person, so its name is left out everywhere.

## What the host must supply

- **A chain feed** that calls `alive`, `balance`, `move`, `approval`, `change` and `call`, and `tick` every minute. It saves its place only while `desk.unsaved` is empty. After a restart, it replays the last hour. A payment that is already in the case file isn't judged or reported again. It still counts towards its hour.
- **The withdrawal records**, read only. Once a withdrawal is marked paid, its record must name the transaction.
- **`ask_hold`**, which returns `True` once the payout system confirms.
- **`planned`**, which says whether a person approved exactly that change.
- **`closer`**, the one role that may close an incident, set when the guard is created.
- **Rough prices** for the real tokens, so that a trace can tell a swap from a payment.
- **Sign-in** for the people who close incidents and approve drafts, and storage for the case file. The operator's wallets and limits are private and never go in this repository.

`chaindata.py` reads Etherscan's format. It is off unless `THEFT_PROTECTION_LIVE=on` and `THEFT_PROTECTION_ETHERSCAN_KEY` are set where the agent runs.

## Limits

- It sees a payment only once it is on the chain. Stopping the first one needs `Guard.check` and limits inside the signing system.
- Live histories cover seven Ethereum-style chains. Bitcoin, Solana and Tron need another source, although the rules accept their payments.
- Etherscan's terms limit its cheaper plans to personal and research use, so a sold product needs a higher one or another source.
- A swap is recognised when about the same value comes back in the same transaction. If that isn't clear, the trail says so instead of guessing.
- No live bridge records or owner labels are connected, so a live trace stops at a bridge or a large service and says so.
- A signed permission that isn't on the chain yet (a "permit") can't be seen.
- The fees that some second-layer chains add aren't counted, so a balance there can look slightly high.
- The limits and hours are starting points. Tune them on an operator's own records before relying on them.
