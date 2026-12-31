# Market flows: how much crypto moves in and out of companies

This agent estimates the crypto paid into and out of companies whose wallets are publicly labelled. It then reports share, growth, weekly pattern and sudden changes. It reads public blockchains, costs nothing to run and uses no AI model.

**Status:** implemented for Ethereum, tested on made-up data. It isn't scheduled, and it has no screen.

## What it never does

- **It works at company level only.** It reads transfers that touch a company's labelled wallets, adds them into daily totals and discards them. It never stores, lists or follows the people on the other side, and storage refuses anything that looks like a wallet address.
- **It doesn't guess wallets.** Each one needs a company, a source, a link, a date and a confidence, supplied by whoever runs it. No labels, company names or results belong in this repository.
- **It doesn't turn silence into zero.** If a company's known wallets go quiet, it has probably moved wallets. The agent reports "not enough" with no number, and raises an alert to check the labels.

## What the numbers mean

Deposits are transfers into a company's wallets, and withdrawals are transfers out. They are not revenue, profit or betting volume.

| Left out | Why |
|---|---|
| Transfers between a company's own wallets | They would count the same money twice |
| Direct transfers with labelled exchange wallets | Usually the company moving its own money |
| Transfers between two measured companies | Not a customer's payment |
| Dust, and small ETH sent out | Address poisoning, and gas for deposit addresses |
| Coins other than USDT, USDC, DAI, ETH and wrapped ETH | Look-alike tokens, and coins with no price here |

Each total is a range. The low figure drops single transfers of $250,000 or more, the main figure drops $1 million or more, and the high figure drops none. **The range doesn't cover wallets nobody has labelled.** Other blockchains, cards and banks aren't seen at all, nor is ETH sent from inside a smart contract.

Growth isn't given across a wallet move or a gap in the data. Yearly seasonality needs two years of days, so none is claimed.

## Using it

It needs `pyarrow` for reading the chain (`pip install pyarrow`). The rest of the package doesn't.

```
python -m specialists.market_flows scan --labels labels.json --exchanges exchanges.json \
    --first 2030-01-01 --last 2030-03-31 --out days/
python -m specialists.market_flows report --labels labels.json --days days/ \
    --published published.json --records records.json
```

- `labels.json` is a list of `company, chain, address, label, source, url, confidence, checked`. Confidence is `high` (two independent public labels), `medium` (one) or `low` (worked out, not published).
- `exchanges.json` maps an address to an exchange's name.
- `published.json` maps a company, then a month, to someone else's deposit total. A steady ratio between the two raises confidence; it isn't expected to be near 1, because the published figure usually covers more blockchains.
- `records.json` receives the shared records: `company, source, measure, value, low, high, confidence, from, to, note`. Numbers are decimal strings, and null means unknown.

## Where the data comes from

[AWS Public Blockchain Data](https://registry.opendata.aws/aws-public-blockchain/), which is free, needs no key and is up to a day behind. Check the terms of any label source before using it, especially for something sold: several block explorers and analytics firms allow only personal, research or internal use.

Principles: `FB-G` (people decide), `FB-E10` (reuse), `FB-E3` (checked against independent figures).
