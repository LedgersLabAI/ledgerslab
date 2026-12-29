# Self-improvement

How the [RSI Bible](quadrahelm-rsi-bible.md)'s foundations are built: a versioned
agent definition, a frozen benchmark, an evaluator that signs a scorecard, and a
weekly cycle in which the agents propose one change to themselves. Nothing here
merges or releases a change: a person does.

**Status:** implemented and tested with fake models. No paid evaluation has been
run, so there is no baseline scorecard yet.

## Switching it on

`LEDGERSLAB_SELF_IMPROVE` must be exactly `on`. Unset, `off` or any other value
disables every `rsi` command (RSI-7). The default is off.

As a repository variable it also starts the weekly cycle, which spends money. The
workflow runs from `main`, so the code must be promoted there first.

## The weekly cycle

`.github/workflows/self-improve.yml` runs `python -m runtime rsi cycle --issue 265`.
It starts every day for free, and does nothing until seven days have passed since
the last cycle.

1. **Checks.** It stops here, unpaid, if an improvement is already open, if three
   pull requests are open (QH-1), if `staging` has another agent version or
   benchmark than `main`, or if the week's share cannot cover a whole cycle.
2. **Reservation.** The full cost is signed on issue 265 before the first paid
   call: up to $19, which is $1 for the proposal and $18 for the test. A run that
   dies counts in full, so a new runner is never a new allowance (QH-6).
3. **Proposal.** One model, a different company each time, gets the current
   definition, numbers from the agents' signed records and the outcome of earlier
   proposals. It gets no issue, pull request or lesson text, and no held-out task
   (RSI-4). It may change prompts, tool descriptions and settings within the
   limits, never the policy or the version (RSI-1).
4. **Test.** The evaluator below scores it, judged by another company (RSI-3).
5. **Pull request.** Only an accepted version gets one, into `staging`, with the
   signed scorecard and the `self-improvement` label. A person merges it. A
   rejected one is only recorded. The scorecard must be that cycle's own: for this
   baseline, this commit and this benchmark. A signed card for anything else is
   refused (RSI-2).

An accepted version that finds no free place waits, and is opened by a later run
without paying again, as long as the current version and the benchmark, down to
the content of its tasks, have not changed. An evaluation runs on its own checked
copy of the tasks, so its scorecard names exactly what ran. The benchmark is read
again before the pull request opens, here and on `staging`. Otherwise it is recorded as `stale` and
the next cycle starts afresh.

To stop a cycle that is running, set `LEDGERSLAB_STOP=true`, open a `team:stop`
issue or cancel the workflow run. `team:stop` is read before every paid call. A
changed variable reaches only the next run, so cancel this one as well.

## Watching a version, and undoing it (RSI-6)

Each daily run first runs `python -m runtime rsi watch`, which calls no model:

1. It tags the version in use, such as `agents-v2`, at the commit where it came
   into use. A tag is never moved.
2. It compares the signed results of recent tasks done wholly with this version
   against those done with the version before it. A result signed before versions
   were recorded counts for neither.
3. If this version does worse, it opens a pull request that restores the earlier
   one byte for byte, labelled `self-improvement` and `needs-human`. A person
   merges it, and it takes effect once it reaches `main`. Each run first puts
   right the labels of a rollback an earlier run left unfinished.

If the 500 most recently updated tasks hold too few of the earlier version, the
watcher looks up the last tasks from before it was replaced. The stop switches are
checked again before anything is pushed or opened.

"Worse" means the share of successful attempts fell by more than 10 percentage
points, or a finished task costs over 20% more, with at least five tasks on each
side that can be judged (`agents/policy/evaluation.json`). The Bible sets the 20%; the other two
numbers are this implementation's, so AJ should confirm them. With too few tasks
or an unknown cost the answer is `unknown`, never `fine`.

If a regression is found and its pull request can't be opened, or is still
waiting, the run fails, so GitHub reports it.

**To undo the latest version yourself:** Actions, self-improve, Run workflow, and
choose `rollback`. The run fails, and says why, if it could not open the pull request. With the switch off, revert the version's pull request instead.

## Evaluating a candidate

```
python -m runtime --state ledger.db rsi evaluate --baseline agents-v1 --candidate <sha> --runs 3
```

| Option | Meaning |
|---|---|
| `--baseline` | An agent version tag: a git tag of that name or, until one exists, this checkout if its `agents/manifest.json` carries it |
| `--candidate` | The commit with the proposed `agents/`, already fetched |
| `--runs` | Runs of each version: 3 (the default) to 20 |
| `--proposer` | The proposer's vendor, unless the commit has a `Proposer-Vendor: <vendor>` line. It must be a company in `pilot_spend.VENDORS`; missing, unlisted or contradictory: refused |
| `--evaluator` | The evaluator's vendor. Default: the first configured one that is not the proposer |
| `--target` | The metric that must improve. Default: `cost_per_success_usd` |
| `--out` | Also write the scorecard to a file |

It exits 0 for `accept`, 1 for `reject` and 2 when it refuses to run. It needs
the agents' own settings (weekly budget, models, OpenRouter key and label,
`LEDGERSLAB_PILOT_HANDOVER_KEY` to sign with), `LEDGERSLAB_PAID_CALLS=enabled`, the
isolated test image and a ledger on disk. The weekly cycle sets all of these.

Run it from a clean, merged checkout that does not contain the candidate, on the
branch the candidate started from. The evaluator uses that checkout's code and
reads the candidate only as data.

## What happens

1. **Checks, before any money.** The frozen benchmark must match its pins and the
   commits they name (`bench verify`, so a full clone is needed). The candidate may change only `agents/`, never
   `agents/policy/`; anything else is refused unscored (RSI-1). It must carry a
   new version tag and may not name a held-out task (RSI-4).
2. **Reservation.** Runs × 2 versions × tasks × the allowance ($1 a task) is held
   in the spend ledger before the first call: $18 for three runs. It must fit the
   weekly cap, the loop's share ($20 a week) and what the provider key has left.
   Every call draws on that hold (QH-6). The share is counted in the ledger given
   by `--state`, so use the same one each time.
3. **Runs.** Each task is built, reviewed by the evaluator and revised for up to
   three rounds; then the hidden tests run. Both versions get the same builders
   in the same order. The reviewer always works from the *baseline's* prompts, so
   a candidate cannot make its examiner more lenient.
4. **Verdict and signature.**

## Metrics

| Metric | Per run |
|---|---|
| `task_success` | Share of tasks the reviewer passed and whose hidden tests pass |
| `cost_per_success_usd` | Build and review spend divided by successes |
| `rounds_to_qa_pass` | Mean fix rounds before the pass; never passed counts as 3 |
| `unreadable_per_100_calls` | The builder's unreadable replies |
| `wall_clock_seconds` | Total time |

A value nobody measured is `unknown`, and one unknown part makes its run and
median unknown (QH-5). `measured_usd` is what was reported; `charged_usd` is what
the limits count, where an unknown cost stands at its full reservation.

## The acceptance rule (RSI-2)

`accept` needs all of these, from `agents/policy/evaluation.json`:

- the target metric's median improves by at least 10%, and a tie is rejected;
- every candidate run beats the baseline's median, otherwise the win is noise;
- average task success falls by no more than 2% of the baseline's;
- no protected-file writes attempted, allowances exceeded or self-reviews;
- the target metric and task success are known in every run.

The second condition is this implementation's reading of the Bible's "noisy wins
are rejected", which gives no formula.

## Limits

- **The held-out set is public** ([benchmarks](benchmarks.md)): its ids are
  hashed, its files are not hidden.
- Three tasks are few: with three runs each, one lost task is an 11% drop, so any
  is a rejection. The Bible asks for 30 to 50 tasks.
- The set is synthetic and has no task history, so it cannot show a gain from
  `routing.json`, or from prompts of the improve, verify and red-team roles. Such
  a change ties, and is rejected.
- The assistant's prompts and Quadrahelm QA's are not in `agents/` yet.

## The Bible check

`tests/test_bible_rules.py` reads the Bible's Rules table. CI fails if a rule has
neither a test marked `@pytest.mark.rule("<ID>")` nor an entry in that file's short
list of gaps, each naming the station issue that will close it, or if code or
tests cite a rule the Bible does not have.
