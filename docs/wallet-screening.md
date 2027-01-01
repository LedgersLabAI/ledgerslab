# Wallet screening

A bot that checks a crypto withdrawal before it is paid. It asks Chainalysis, Arkham and TRM about the wallet, traces where the money came from, looks for other customers who share a wallet, applies fixed rules and writes the case note. The code is in [`specialists/wallet_screening/`](../specialists/wallet_screening/).

**Status:** built and tested with made-up data. The only real calls so far were tests of Chainalysis: one key check and five public wallets. It is not connected to any payment system. Live use is off until a person switches it on.

See it work, for free and with nothing leaving the machine:

```
python -m specialists.wallet_screening
```

## What it can and can't do

- Rules decide, not a model. The same facts always give the same outcome, and the note is filled in from the record.
- It gives one of three outcomes: `clear` (no rule was met), `hold` (a person must look) or `escalate` (sanctions: the compliance officer must look). `clear` is not an approval.
- It has no way to pay, release or approve anything. Only a reviewer whom the host has signed in can record a decision, and recording it tells no payment system anything.
- If any provider in use is down, slow, unsure or unreadable, the withdrawal is held.

## The rules

| Rule | Outcome | When |
| --- | --- | --- |
| WS-1 | hold | Any provider in use has no finished answer, or a trace lookup failed |
| WS-2 | escalate | A provider reports sanctions exposure that is direct, or doesn't say that it is indirect |
| WS-3 | hold | A provider reports only indirect sanctions exposure |
| WS-4 | hold | A provider rates the wallet at or above the set level (`high` by default) |
| WS-5 | escalate | The trace reaches a sanctioned source |
| WS-6 | hold | A large withdrawal whose money mostly has no known source, was not traced, or was only partly read |
| WS-7 | hold | Another customer shares the payout wallet, a funding wallet, a payer or an owner group |
| WS-8 | hold | The trace reaches a mixer, privacy protocol, darknet market, scam, hack or similar source. Without a trace: a provider reports contact with one |

One provider is enough to stop a withdrawal, and no provider can overrule another.

A compliance officer sets four things in a private JSON file: `hold_level`, `source_check_usd`, `min_explained_pct` and `providers`. The defaults in the code are placeholders, not advice. Real values never go in this repository, because they would show people how to stay under them. The sanctions rules, and holding until every provider in use has answered, can't be switched off.

## Any company's withdrawals

The bot isn't built for one company or one payment system. Any system that can export its waiting withdrawals as a CSV or JSON list can use it. Each company has its own settings file, kept private:

```json
{
  "id": "example-one",
  "fields": {"id": "Withdrawal No", "customer": "Account", "usd": "Value USD"},
  "chains": {"ERC20": "ethereum", "TRC20": "tron"},
  "policy": {"providers": ["chainalysis"]}
}
```

- `fields` says what the company's system calls each field. The bot needs `id`, `customer`, `chain`, `asset`, `address` and `usd`, and can use `funding_wallets` (a JSON list, or separated by spaces in a CSV). Anything not listed is expected under that name.
- `chains` turns the company's chain names into the bot's. An unknown chain is never guessed.
- `policy` holds the company's own limits and providers.

To screen an export, set the following where the company's keys are kept, then run `python -m specialists.wallet_screening withdrawals.csv`:

```
WALLET_SCREENING_LIVE=on
WALLET_SCREENING_COMPANY=<the settings file>
WALLET_SCREENING_DATA=<folder for the case store>
WALLET_SCREENING_MARKS=<a different, better protected folder for the mark>
```

Every row in the export comes back. One that can't be read, or that shares its id with another row, is listed as held and not screened. A batch holds up to 1,000 withdrawals, and sending one again screens it again, which can count towards the provider's paid usage. Each company has its own case store, so nothing about one company's customers reaches another's cases.

## Chainalysis alone

By default all three providers are used. The setting `"providers": ["chainalysis"]` uses Chainalysis alone, and only its key is needed. Chainalysis can't be left out. Every case and note says which providers weren't asked. Compared with all three:

- There is no second opinion, so a risk that Chainalysis misses is missed.
- The money isn't traced, because the transfers come from Arkham. So every withdrawal at or above `source_check_usd` is held, and contact with a mixer, scam or similar source counts from what Chainalysis reports.
- Linked customers are found only by a shared payout or funding wallet, not by a shared payer or owner group.

To see its answer for real public wallets, set these where the key is kept, then run `python -m specialists.wallet_screening`:

```
WALLET_SCREENING_LIVE=on
WALLET_SCREENING_PROVIDERS=chainalysis
WALLET_SCREENING_TRY=ethereum:<address>,bitcoin:<address>
```

It takes up to 10 wallets, and each can count towards the provider's paid usage. Nothing is stored. After the notes it lists the names and kinds of the fields in each reply. The notes show what the provider said, so run it only where the output is private. The key check goes first if both are on.

## How links and traces work

- **Links.** The same payout address always counts, even at an exchange, because a deposit address there belongs to one account. An exchange's owner group, or an exchange paying two customers, doesn't count.
- **Traces.** Each wallet's money is split across the payments into it by value, and each payer is followed back, across bridges too, until an owner is known or a limit is met. The shares always add up to 100%, and anything that could not be followed is shown as unexplained. It is an estimate, because coins mix in a wallet. Payments with no known value, such as spam tokens, are counted in the note but are outside the shares. Arkham allows one transfer lookup a second, so a long trace can take up to about 45 seconds.

## What each provider is used for

| Provider | Used for | Where the request shape comes from |
| --- | --- | --- |
| Chainalysis Address Screening | Risk, owner, exposure, sanctions identifications | Two open-source clients ([1](https://codeclimate.com/github/synapsecns/sanguine/contrib/screener-api/chainalysis/chainalysisapi.go/source), [2](https://pkg.go.dev/github.com/0xFredZhang/chainalysis-go)). Six real replies on 31 December 2026 had the expected fields. A sanctioned wallet escalated, an exchange's and a foundation's cleared, and a mixer's own wallet and one that it paid were both held. That confirms that `COMPLETE` is the finished value (any other `status` never clears), and that contact with risky wallets is reported with its category and value. Each contact also has an `exposureType` and a `direction`. Their exact words are **not confirmed**, so contact counts as indirect only when the type is exactly `indirect`, and otherwise as direct. A service's own wallet, such as an exchange's, listed no contacts. |
| Arkham | Risk scores, owner labels, owner groups, transfers and bridges | [Its own documentation](https://arkm.com/llms-full.txt), except `clusterIds`, the `chain` setting on the owner request and the type name it gives a bridge, which are **not confirmed**. Risk scores are a paid add-on in beta. |
| TRM Wallet Screening | Risk, owner and exposure, split by ownership, counterparty and indirect | [An open-source client](https://beta.pkg.go.dev/github.com/synapsecns/sanguine/contrib/screener-api@v0.7.0/trmlabs) for the reply. The path, sign-in and chain names are **not confirmed**, because its reference needs a customer login. |

Confirm the unconfirmed parts with one test wallet per provider before live use. Every provider's answer must also name the wallet that was asked about; Arkham documents this for risk scores, and the rest is **not confirmed**. Until then, a wrong guess shows up as a held withdrawal, because an unreadable answer never clears.

To test a key, set `WALLET_SCREENING_KEY_CHECK=on` where the keys are kept, then run `python -m specialists.wallet_screening`. It asks each provider whose key is set about Ethereum's zero address, which belongs to nobody. It prints only the names and kinds of the fields in the reply, never their values, and it needs no other setting.

The bot doesn't register withdrawals with Chainalysis KYT. A payment system that already does so would then count each one twice.

## Keys and privacy

- Keys are read from the host's secret settings: `WALLET_SCREENING_CHAINALYSIS_KEY`, `WALLET_SCREENING_ARKHAM_KEY` and `WALLET_SCREENING_TRM_KEY`. A person enters them on the host. They never go in chat, an issue or a repository.
- `WALLET_SCREENING_LIVE=on` switches real calls on.
- Providers get public chain data only: the wallet address, the chain and, for Arkham, the hash of a bridge transaction, because that is the only way to look up its other side. They never get the customer reference, the amount or the case.
- A reply that repeats the key, or the form of it that is sent, is thrown away, so the key can't reach a case record.
- Chainalysis [reported](https://www.chainalysis.com/blog/security-incident-october-30/) in November 2026 that live tokens and password hashes for all its users had been exposed. It requires new API keys and an approved list of IP addresses, so use a key made after that and a host with a fixed outgoing address.
- The case store keeps the newest entry's hash in a separate mark (`FileMark`). Put that file where nobody who can change the database can change it. `Cases.intact()` checks every entry against the mark, and the index used to find linked customers against the entries; run it regularly. If the two disagree, the store stops until a person has looked. A crash at the wrong moment can also cause that.
- Reviewers are identified by the host's own sign-in, passed to the store as `sign_in`. Without it, nobody can close a case.
- Case records hold customers' data. Run the bot and its database in the operator's own private environment, one per client.

## Not built yet

- A live connection to a payment system (exports work now), the alert to reviewers and a review screen.
- Screening the customer's funding wallets themselves: they are traced, not scored.
- Checking again after a payout, when a wallet is flagged later. The note does list earlier withdrawals to the same wallet.
- Retention and deletion of case records.

Principles: [FB-G](AGENTIC_PLATFORM_VISION.md#10-human-governance), [FB-A](AGENTIC_PLATFORM_VISION.md#7-platform-architecture-and-observability).
