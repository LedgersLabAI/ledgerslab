# X analytics agent

*Tells a company what is being said on X about itself, its rivals and its market. Status: works on made-up posts. The connection to X is built and tested on made-up replies, but has never been used. It calls no AI model and has no screen.*

Try it: `python -m specialists.x_watch` prints an example.

## What it reports

Each customer sets a list of companies and subjects. For each one, the summary gives:

- **Mentions:** X's own count, bots included and reposts left out, against the period before. If any hour is missing, it says unknown.
- **Mood:** the negative and positive shares among people whose mood could be told, each with a 95% range.
- **Complaints:** payouts, locked accounts, fairness, hacks, outages, support, bonuses and settlement.
- **Campaigns and launches:** and whether the company or other people say so.
- **Rising words:** industry words used by at least 8 people, and by three times as many as usual. They come from a fixed list in `reader.py`, such as "licence" or "outage", so that nobody's name is ever kept. A subject that isn't on the list isn't noticed.

`records()` gives the same totals as plain lines, for a competitor report that joins several sources.

## Alerts

| Alert | When |
| --- | --- |
| Mentions | The last full hour had at least 20 posts, three times the usual for that time of day, and well outside its normal swing. It needs history from at least three days. |
| A problem | At least 5 separate people report it within 6 hours, and at least three times the average of the 18 hours before. A hack is always reported from 5 people. |
| Copied posts | At least 10 accounts posted copied text within 6 hours. |

An alert says that it isn't confirmed. The same one is repeated within a day only if it has doubled. If sending fails, it is tried again. If the case entry fails after sending, the next run writes it.

## How sure it is

- Each account counts once. Posts that share 8 words in a row are copies, and 3 or more accounts that share copies count as one person. So do two such groups with an account in common. Someone whose text was copied counts with the copiers.
- Shorter posts, and copies reworded more than that, count as separate people. An alert says so when at least 5 of them used exactly the same words.
- Adverts and the company's own posts are left out of the mood. So is what one followed company says about another, which counts as an advert.
- A count of fewer than 5 people is never shown as a number. A share of a larger group can still rest on fewer.
- Confidence is never "high" until the reader has been checked against real posts that people have marked.
- **The fixed rules miss a lot.** On 30 made-up posts that they had never seen, they read 11 correctly, called 19 unclear and got none wrong. The same author wrote the posts and the rules, so real posts may do worse. The mood therefore leans on people who use common phrases, and its range doesn't cover that bias. `Store(reader=...)` takes a better reader, such as an approved AI model, without other changes.
- It reads English, Spanish, Portuguese, German and Turkish. Other languages are unclear.
- The posts read are a sample: the newest few from each hour, so busy hours count for less than they should. Reposts are left out.

## People and privacy

- It never stores a post's text, a name or an account. For each post it keeps X's id, the reading, the industry words used, and scrambled tags for the author and the text, so that each counts once. The key is in the same database, so the tags stop casual reading, not someone who has the whole file.
- Word totals go after 15 days, and hourly counts after 90. They hold no names. What has run out is removed whenever the store is opened or used, so a stopped service keeps it until then.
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

## The connection

`source.py` makes two kinds of request, both read-only, to `api.x.com`:

| Request | What for |
| --- | --- |
| `GET /2/tweets/counts/recent` | Posts in each full hour of the last week |
| `GET /2/tweets/search/recent` | From 10 to 100 of the newest posts in a stretch of time, 10 by default |

- `collect()` is meant to run every hour. Write the daily summary just after midnight UTC, because a day-old reading goes unless X has shown the post again. For each topic it makes one request of each kind.
- A name that X can't search, such as one with brackets, is refused when the topic is made.
- `daily_limit()` caps the requests and posts of each day. It counts them before asking, and a failed request still counts, because X may charge for it.
- A reply it can't read, or that X marks as incomplete, is an error and never "no posts". The gap shows as unknown.
- **Not confirmed:** the reply's field names. X's reference page and its examples differ (`post_count` and `tweet_count`, `post.fields` and `tweet.fields`). The code reads both names for counts, and asks with `tweet.fields`. The key check will settle it.
- X's Enterprise plan uses the same version of the API, says [its introduction](https://docs.x.com/enterprise-api/introduction.md). It doesn't name these two requests, so check them against the contract.

## The key

It is read from the host's secret settings. A person enters it there. It never goes in chat, an issue or this repository.

| Setting | Meaning |
| --- | --- |
| `X_WATCH_KEY` | X's read-only app key, which X calls a bearer token |
| `X_WATCH_LIVE=on` | Allows real requests |
| `X_WATCH_KEY_CHECK=on` | Makes `python -m specialists.x_watch` test the key with two requests, for up to 10 posts from or about X's own developer account. It prints no values. |

## Before it goes live

1. X's written answer, or the contract's own words, on competitors' brands, and on using another company's AI model to read posts.
2. A private place for the key, then the key check.
3. A private service with a disk that runs `collect()` and `watch()` every hour, and somewhere to send the alerts.
4. A way to ask X whether stored posts are still there, using `to_confirm()`, `confirm()` and `forget()`. Until then a post deleted on X can stay for up to 24 hours.
5. A check against real posts that people have marked.
