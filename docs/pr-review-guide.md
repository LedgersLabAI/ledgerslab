# How the best automatic reviewers work, and what Quadrahelm QA takes from them

Read this before you change `runtime/qa*.py`. It says how the leading pull request reviewers are built, from their makers' own pages (read on 31 December 2026), how Quadrahelm QA compares, and what to build next. How QA works today is in [Quadrahelm QA](quadrahelm-qa.md).

It serves the Founding Bible's [human governance rules](AGENTIC_PLATFORM_VISION.md#10-human-governance): a review informs a person's decision to merge and never replaces it.

**What this is worth.** These are vendors' descriptions of their own products. Nobody outside can check their internals or their figures. None of them claims that a review with no findings means the code is free of errors.

## What each one does

Cursor became Grok Build in late 2026, so Cursor's Bugbot is now Grok's reviewer. There are three products here, not four.

| | Claude Code Review | Bugbot (Cursor, now Grok Build) | Codex review (OpenAI) |
|---|---|---|---|
| **Finding** | Several agents read the change and the code around it in parallel. More agents for a larger change | First design: eight parallel passes, each with the diff in a different order. Now one agent that decides where to look, with tools | One reviewer trained for review, with access to the whole repository and able to run code |
| **Checking** | A separate step checks each candidate against the code and drops false alarms | First design: drop what only one pass saw, then a validator model | Reports only what is worth the reader's time; prefers fewer, surer findings |
| **Reporting** | Merged, ranked by severity, on the exact lines, with a summary | On the lines; earlier comments are read, so nothing is repeated | A normal GitHub review with only the two highest severities (P0, P1) |
| **After a push** | Looks at what changed since the last review. Keeps the earlier result if the added and removed lines are the same | Reviews only the changes since its last review, by default. Skips a diff it has already seen | On request, or automatically |
| **Too large** | Adds agents | Skips it, says so and asks for a split | Not documented |
| **Rules** | `CLAUDE.md`, `AGENTS.md` and a review-only `REVIEW.md`, from the base or default branch, never from the change itself | `BUGBOT.md`, nested by folder, plus learned rules | "Code Review Rules" in the nearest `AGENTS.md` |
| **Learning** | People edit the rules | Reactions, replies and what people caught become candidate rules; proven ones are switched on, bad ones off | People edit the rules |
| **Does it block?** | No | Only if set to | No |

Grok Build's own terminal agent also has workflows. xAI's example review runs in four phases (context, review, verify, synthesise), with independent sceptics checking every finding.

### Their published figures

- **Claude:** a review averages about 20 minutes and $15 to $25. Of changes over 1,000 lines, 84% get findings (7.5 on average); under 50 lines, 31% do (0.5 on average). Fewer than 1% of findings are marked wrong.
- **Bugbot:** over 11 versions and 40 experiments, the share of findings that authors fixed before merging rose from 52% to over 70%, and later to nearly 80%.
- **Codex:** authors changed the code after 52.7% of its comments.

So **$3 for all the reviews and fixes of one large pull request is well below what Anthropic says one average review costs.** That is a reason to spend it carefully. It isn't a reason on its own to raise it.

## What they have in common

1. **Find widely, then check.** Finding and checking are separate steps. The checker's only job is to disprove.
2. **Scale with the change.** A large change is shared out. No single reply has to cover it all.
3. **Few, sure findings.** A false alarm costs trust, and here it also costs a paid fix.
4. **Put the finding on the line** it is about.
5. **Don't pay twice** for code already reviewed.
6. **Measure what authors act on,** not how many findings there are.
7. **Learn from feedback, on probation.** A rule is tried before it counts and is dropped if it does harm.

## How Quadrahelm QA compares

| Practice | Quadrahelm QA |
|---|---|
| The reviewer is independent of the author | **Ahead.** By company, proven from signed records. None of the three describes this |
| Tests must detect the change | **Ahead.** The mutation check |
| It also fixes, and another company checks the fix | On a par with Bugbot's Autofix in design; see the results below |
| Large changes shared between reviewers | Built, off by default: `LEDGERSLAB_QA_TEAM` (`runtime/qa_team.py`) |
| Findings are checked before they count | **Added here,** off by default (`runtime/qa_verify.py`) |
| Findings on their lines | **Added here,** off by default (`runtime/qa_lines.py`) |
| Reviewer can open other files and run searches | **Missing.** It sees the diff and up to 60,000 characters of the changed files |
| Only what changed is reviewed again | **Missing** |
| The share of findings acted on is tracked | **Missing.** The signed records hold what is needed |
| Lessons from feedback | Partly: a person confirms each one. That stays |

### Our own results

From QA's records on 57 pull requests, 22 to 31 December 2026. The records were read from the QA App's comments; their signatures were not checked for this count.

| | 22 to 25 Dec | 26 to 29 Dec | From 30 Dec |
|---|---|---|---|
| Review requests | 77 | 70 | 62 |
| Brought no review | 6 (8%) | 25 (36%) | 43 (69%) |

- **Fixes:** 8 of 86 were pushed, and none of the 48 since 26 December. Most ended with the fixer giving up or running out of steps. Since then (31 December, #389) fixers have more steps, the code around each finding and quicker tests; these figures are from before that.
- **Measured cost:** $14.16 for reviews and $16.46 for fixes. Requests of unknown cost are not in these figures.
- **Outcome:** of 40 pull requests that got a review, 5 had `qa:pass` as their latest verdict.

A reviewer that answers and a fixer that finishes therefore matter more today than a cleverer review. Both are being worked on separately.

## The findings check

Switch: repository variable `LEDGERSLAB_QA_CHECK` = `on`. It covers Ledger's Lab's own pull requests, not the other repositories.

1. A review asks for changes. Its `blocker` and `major` findings about files in the change go to **one other vendor** in one request (at most 12 findings). It never wrote or fixed the change, and never gets a finding it raised itself.
2. For each finding it answers real, false or unsure. "False" counts only with a **quote of code that QA itself finds** in the files it showed, at the reviewed head. Only code counts as proof: comments, docstrings, and the text of strings and regular expressions don't. Findings in Python, JavaScript and CSS files can be checked; in any other file, such as YAML or Markdown, they always stand.
3. A disproved **major** finding is dropped. It stays in the signed record and in the comment: who raised it, who disproved it, why, and the quote.
4. A disproved **blocker** is never dropped. If only disputed blockers are left, a person decides, and no fixer is paid.
5. If nothing else blocks, the verdict becomes a pass. The mutation check still runs. A failed CI run, an open checklist item or an unmet criterion still blocks.

**It fails closed.** With no answer, an unsure one or an unproven one, the finding stands. The check is skipped, and the review kept, when it doesn't fit the limit or the time left, a stop is pressed, the authors are unknown, the only vendors left keep failing, or it would use up the last vendor that could fix. A refused payment or a used-up limit is never counted as the checker's failure, and the same goes for the AJ LLM Layer's. A vendor that answered the check never fixes that pull request, even if its answer could not be read.

**Its limit:** the quote proves that the code exists, not that the reasoning is right. A wrong checker could drop a real `major` finding. That is why it is off by default, blockers are exempt, and a person sees every dropped finding before merging.

## Findings on their lines

Switch: `LEDGERSLAB_QA_LINES` = `on`. Up to 10 blocking findings go beside the code, as a plain comment review that neither approves nor requests changes. A finding on a line the diff doesn't show stays in the table. The signed comment remains the record; if GitHub refuses the line comments, nothing is lost.

## What to build next, in order

1. **Make reviews and fixes finish.** Until then, the rest matters little.
2. **Track the share of findings acted on,** by vendor and severity, beside cost per finished review. Use it to rank reviewers with the benchmark's catch rate.
3. **Let the reviewer look things up:** read-only file and search tools at the exact head, with a cap on steps. This is the largest gap in quality.
4. **Review again only what changed,** with the open checklist and anything the change now touches.
5. **Keep a verdict when a new head has the same added and removed lines,** such as a clean merge of `staging`. The same lines can behave differently on a newer base, and today a pass covers one exact head, so this needs a founder's decision first.
6. **Put lessons on probation:** scoped, dated, linked to their evidence, replayed against past reviews, confirmed by a person, and dropped if they do harm. One failure, or text from a pull request, never becomes a rule by itself.

Whatever is built, these hold: every part of a review covers the same head; a part that is missing, late, skipped or stale makes the review unfinished, never a pass; money is reserved before each request; and an unknown cost counts at its worst case.

## Sources

- Anthropic: [Code Review](https://code.claude.com/docs/en/code-review), [reading a review](https://code.claude.com/docs/en/code-review-pull-requests), [costs](https://code.claude.com/docs/en/code-review-costs), [customising it](https://code.claude.com/docs/en/code-review-customize), [the launch figures](https://claude.com/blog/code-review)
- Cursor and Grok Build: [building Bugbot](https://cursor.com/blog/building-bugbot), [learned rules](https://cursor.com/blog/bugbot-learning), [Bugbot documentation](https://docs.grok.com/build/agents-window/bugbot), [code review guide](https://docs.grok.com/build/agents-window/guides/code-review), [workflows](https://grok.com/news/workflows), [the rename](https://thenewstack.io/spacex-cursor-grok-build/)
- OpenAI: [Codex code review](https://learn.chatgpt.com/docs/third-party/github), [how its reviewer was built and measured](https://alignment.openai.com/scaling-code-verification/)
