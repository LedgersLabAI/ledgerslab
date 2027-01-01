# Payment matching

An agent that compares a company's own record of its customers' payments with its payment provider's export, and says what doesn't agree. It works for any company. The code is in [`specialists/matching/`](../specialists/matching/).

**Status:** built and tested with made-up data. It has never run on a real company's files, isn't connected to any payment system, and can't yet be used from Quadrahelm's chat.

See it work, for free and with nothing leaving the machine:

```
python -m specialists.matching
python -m specialists.matching ours.csv provider.csv --settings private.json
```

## What it does

1. **Reads both files as they are**, in CSV or JSON. It finds the columns from their headings, and the shared payment reference by which two columns hold the same values.
2. **Asks only what it can't work out**, all at once, such as what an unknown payment type means. It never guesses.
3. **Matches on the reference**, never on amount and date alone. A payment settled in parts still matches, and a refund can share its payment's reference.
4. **Reports what is wrong**, largest first, with the difference in each currency. Currencies are never added together.

| Kind | Meaning |
| --- | --- |
| missing | We recorded it, but the provider doesn't list it |
| unrecorded | The provider lists it, but we didn't record it |
| recorded twice, listed twice | One side has it more often than the other |
| amount, currency, direction | Both have it, and they disagree |
| status | One side counts it as done, and the other has it as failed or pending |

A payment is listed under "Not sure" when it falls at the edge of the days the other file covers, because it may only be late. So is one whose row couldn't be read. Unreadable rows are always listed.

The differences on the findings add up to the difference between the two files' totals.

## What it can't do

It has no way to move, refund or release money, and it changes neither record. It uses no AI model, and sends nothing anywhere. A person decides what to do about each finding.

## Settings

The settings are for what the files don't make clear. Keep them in a private file, outside this repository.

```json
{"settle_days": 1,
 "ours": {"columns": {"reference": "Order", "amount": "Total"}},
 "theirs": {"types": {"clawback": "out"}, "statuses": {"ok": "done"},
            "decimal": ",", "dates": "dmy", "currency": "EUR"}}
```

A type is `in`, `out` or `skip`. A status is `done`, `pending` or `failed`.

## Known limits

- It compares one provider's file at a time.
- It doesn't check that the provider's payouts reached the bank, or that fees are right.
- Spreadsheets must be saved as CSV first. A file can hold up to 200,000 rows.
- Without dates in both files, it can't tell a late payment from a missing one, and it says so.
- With only a day or two of records, most one-sided payments are listed as "Not sure".
- It knows common English headings and words. Anything else becomes a question.

Principles: [`FB-G`](AGENTIC_PLATFORM_VISION.md#10-human-governance) (people decide), `FB-E8` (each company's settings are its own).
