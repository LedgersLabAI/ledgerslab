# X analytics agent

*Tells a company what is being said on X about itself, its rivals and its market. Status: works on made-up posts only. It isn't connected to X, calls no AI model and has no screen.*

Try it: `python -m specialists.x_watch` prints an example.

## What it reports

Each customer sets a list of companies and subjects. For each one, the summary gives:

- **Mentions:** X's own count, against the period before. If any hour is missing, it says unknown.
- **Mood:** the negative and positive shares among people whose mood could be told, each with a 95% range.
- **Complaints:** payouts, locked accounts, fairness, hacks, outages, support, bonuses and settlement.
- **Campaigns and launches:** and whether the company or other people say so.
- **Rising words:** used by at least 8 people, and by three times as many as usual. A person should check them, because a word can be somebody's name.

`records()` gives the same totals as plain lines, for a competitor report that joins several sources.

## Alerts

| Alert | When |
| --- | --- |
| Mentions | The last full hour had at least 20 posts, three times the usual for that time of day, and well outside its normal swing. It needs history from at least three days. |
| A problem | At least 5 separate people report it within 6 hours, and at least three times the average of the 18 hours before. A hack is always reported from 5 people. |
| Copied posts | At least 10 accounts posted copied text within 6 hours. |

An alert says that it isn't confirmed. The same one is repeated within a day only if it has doubled. If sending fails, it is tried again.

## How sure it is

- Each person counts once. A text of 8 words or more that 3 accounts share counts once. Adverts and the company's own posts are left out of the mood.
- Groups of fewer than 5 people are never reported.
- Confidence is never "high" until the reader has been checked against real posts that people have marked.
- **The fixed rules miss a lot.** On 30 made-up posts that they had never seen, they read 11 correctly, called 19 unclear and got none wrong. The same author wrote the posts and the rules, so real posts may do worse. The mood therefore leans on people who use common phrases, and its range doesn't cover that bias. `Store(reader=...)` takes a better reader, such as an approved AI model, without other changes.
- It reads English, Spanish, Portuguese, German and Turkish. Other languages are unclear.
- The posts read are a sample. The connection should spread them over the day.

## People and privacy

- It never stores a post's text, a name or an account. For each post it keeps X's id, the reading, the words used, and scrambled tags for the author and the text, so that each counts once. The key is in the same database, so the tags stop casual reading, not someone who has the whole file.
- Handles, links, emails and anything with a digit are dropped from the words.
- Nothing looks up a person, lists what somebody posted, or links an account to a player or a wallet. A topic must never be a person.
- Case entries can't be deleted, so they hold totals only.

## X's rules

Checked on 31 December 2026 against X's [pricing](https://docs.x.com/x-api/getting-started/pricing), [pay-per-use agreement](https://docs.x.com/developer-terms/ppu-agreement), [policy](https://docs.x.com/developer-terms/policy) and [restricted uses](https://docs.x.com/developer-terms/restricted-use-cases). Some pages were read as copies saved in October. This is a reading, not legal advice.

| X's rule | Here |
| --- | --- |
| Stored content must match what X shows now, and go within 24 hours of a request | `forget()` removes a post at once. One that X hasn't confirmed for 24 hours goes too. Nothing about a post is kept longer than 7 days. |
| No profiling of people, and no matching accounts to people without consent | Totals only |
| No training of a foundation or frontier model on X content | Nothing is trained |
| Self-serve plans are for prototypes and few users; more needs Enterprise | Ask X before selling it |
| No "gathering intelligence" without written approval | Ask X before following competitors |

## Before it goes live

1. X's written answer on competitors' brands, and on using another company's AI model to read posts.
2. A private service that holds the key. It never goes in this repository.
3. The connection: reads only, with a daily spending limit.
4. A check against real posts that people have marked.
