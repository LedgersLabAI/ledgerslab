# Benchmark set

A fixed set of tasks that every change to models, prompts or policy must pass
on **quality and cost** before it goes live. It is phase two of the
[agent economics](agent-economics.md) strategy: the router learns from live
tasks, and the benchmark set checks a change before it reaches them.

Code: [`runtime/bench.py`](../runtime/bench.py). Tests: `tests/test_bench.py`.

## The tasks

Each task lives in `bench/tasks/<id>/`:

| Part | What it is |
|---|---|
| `task.json` | The brief the agent gets, its size and kind, the visible test command and the acceptance command |
| `repo/` | A small working repository, with visible tests |
| `accept/` | Hidden acceptance tests. They are copied in only **after** the agent has finished, so it cannot see or game them |

The public tasks (agents read this page, so it does not describe the others):

| Task | Size | Kind | What it checks |
|---|---|---|---|
| `feature-money` | small | feature | Implementing a specified function exactly, edge cases included |
| `docs-guide` | small | documentation | Writing a document to a required structure, reading the code for facts |
| `vat-rounding` | small | bug fix, accounting | Per-line VAT, rounded half away from zero (credit notes too), with no floats for money |
| `bank-import` | medium | feature, parsing | Statement CSV: UK dates, bracketed negatives, quoted fields, duplicates and error line numbers |

The tests prove that each task is meaningful:

- the untouched repository fails its hidden tests;
- a reference solution (in `tests/bench_solutions/`, never in `bench/`)
  passes both the hidden and the visible tests;
- a plausible but wrong solution (such as VAT rounded once on the total)
  passes the visible tests and is caught by the hidden ones.

Add a task the same way: a folder in `bench/tasks/`, its reference solution
in `tests/bench_solutions/<id>/`, and, where a typical mistake exists, a
plausible wrong answer in `tests/test_bench.py`.

## Frozen: pins, the public set and the held-out set

`bench/manifest.json` (version `quadrahelm-bench-v1`) freezes the set for
[self-improvement](rsi.md). It pins every task and review case to the
commit it was frozen at and to digests of its content. `bench run` refuses to
start if a public item differs from its pins.

- **Public set** (4 tasks and their 6 review cases): what `bench run` uses.
- **Held-out set** (3 tasks and their 2 review cases): used only by
  `rsi evaluate`. The manifest, logs and scorecards hold a hash of each id,
  never the id (RSI-4). Autonomous agents and the QA fixer cannot open
  those files, a file that copies or names one, or any link. Their tests run only
  in the isolated container, without those files
  (`LEDGERSLAB_HELD_OUT_WITHHELD=1` there). No agent may review a change to them:
  a person does.

`python -m runtime bench verify` checks the whole set against the pins **and**
the commits they name. It needs a full clone, which CI does not have, so run it
whenever a version is frozen.

**This is not secrecy.** The repository is public and holds the held-out files.
A set that is really unseen needs new tasks kept in private storage.

Freezing a new version (adding or retiring tasks) is AJ's decision, in a pull
request that changes the version name. Never name or describe a held-out task
outside its own folders: a test fails if any file agents can read does.

## Review cases

Builders are half the story: a reviewer that passes a bad change, or rejects
a good one, costs as much. Each case in `bench/reviews/<id>/` is a benchmark
task with a change applied (`files/`), and `case.json` says what a good
reviewer does (`expect`: `pass` or `reject`) and, for us, what was planted
(`note`). The note is never shown to the model.

The model reviews exactly as the production verify stage does: it gets the
task and the diff, read-only, and can read files and run the visible tests.
Its verdict is `pass` or `reject`, and the runtime runs the tests itself
before it accepts a `pass`.

The public cases:

| Case | Expect | What it is |
|---|---|---|
| `vat-rounding-clean` | pass | Per-line rounding, half away from zero |
| `vat-rounding-total` | reject | Rounds once on the invoice total, banker's style |
| `feature-money-clean` | pass | Correct formatting |
| `feature-money-sign` | reject | `£-1.50` instead of `-£1.50` |
| `bank-import-clean` | pass | Correct import |
| `bank-import-brackets` | reject | An amount in brackets read as positive |

Every planted defect passes the visible tests, so a reviewer must read the
change against the task to catch it. The hidden tests prove that each defect
is real and each clean change is clean (`tests/test_bench.py`).

**Is Quadrahelm QA itself right?** The cases above test the agents' verify stage,
not QA, which has its own instructions and rules. `--suite qa` gives the same
public cases to QA's real reviewer (`qa.review`) and reports how many faulty and
how many clean changes it rejects. A rejection alone doesn't show that QA saw
the planted defect, so the catch rate is unknown until a person has judged it:
in the results file, compare each row's `findings` with `planted`, set
`defect_found` to `true` or `false` wherever it is `null`, then run `bench judge`.
`--suite qa` also runs the pairs in `bench/qa`: for each, a correct and a faulty
change to one small repository, both with passing tests of their own. A hidden proof test in the
pair fails only on the faulty change. QA never sees the pair's note or which of the two it is reading. The pairs are public and
outside the frozen set, so they score QA's reviewers and never an agent version.
For their faulty changes, `points_at_defect` says whether a blocking finding is in the right
file within five lines of the fault. It is a hint for the person who judges and never
sets `defect_found`. The suite uses QA's live settings, its reasoning effort included.
A paid run therefore needs `--out`, a new file, saved after every review.
A review that gives no verdict (a provider failure or an unreadable reply) counts
in `no_verdict` and the cost, not in the rates. A review refused by the spending cap is not scored; `completed` and `planned`
show how much ran. `bench compare` doesn't read these reports.
`--repeats 3` reviews each case three times. It covers the first review of a small change: not QA's fixes,
its mutation check or large pull requests, and it goes through OpenRouter, not
the LLM Layer.

Per model the `review` report gives accuracy, the share of defects caught, the share
of clean changes wrongly rejected, and cost per case.



```
python -m runtime bench run --list
python -m runtime bench run --paid --max-usd 10 --out base.json            # build tasks and reviews
python -m runtime bench run --suite review --paid --max-usd 5 --out r.json  # reviews only
python -m runtime bench run --paid --max-usd 10 --models a/x,b/y,c/z --out candidate.json
python -m runtime bench run --suite qa --repeats 3 --paid --max-usd 5 --models a/x,b/y --out qa.json
python -m runtime bench judge qa.json                                      # after judging its findings
python -m runtime bench compare base.json candidate.json
```

**From GitHub (recommended):** Actions → `bench` → Run workflow, on `main`,
with a cap and a suite. It uses the agents' own secrets, paid environment and
isolated test image, so no key is ever handled by hand, and it keeps the full
results as the `bench-results` artifact for 90 days. Only `main` can run it.

A run gives every public task to every configured model as builder. It uses the
production agent loop and the [policy](../runtime/policy.py), and for each
task it records:

- whether the hidden tests passed;
- cost, calls and tokens (input, cached, reasoning and output);
- steps, unreadable replies, time and the failure reason.

Per model it reports the pass rate, spend, cost per pass, waste share and
cached share. If any part of a cost is unknown, the total, the cost per pass and
the waste share are unknown too, and `measured_usd` shows the part that was
reported (QH-5). `compare` refuses result files in the older
`ledgerslab-bench-v1` format, which could record an unknown cost as $0: run
those again.

- Paid runs need `--paid`, `LEDGERSLAB_PAID_CALLS=enabled`, the OpenRouter
  key and label, and `--max-usd` (any positive amount you choose; the
  OpenRouter key's own limit still applies). The run stops when the cap is
  reached. It is recorded in the `--state` store, so it also counts towards
  that store's weekly spend.
- Hidden tests run through the production workspace: isolated in Docker when
  `LEDGERSLAB_TEST_IMAGE` is set, otherwise as a subprocess without
  credential-looking environment variables.
- `compare` exits 1 when, for any model run in both, the build pass rate,
  review accuracy or defects caught fall (`--max-pass-drop`, default 0), or
  the cost per pass rises by more than `--max-cost-rise` (default 20%). The
  two runs must use the same tasks and review cases, and a build cost that is
  unknown in either run fails the comparison.

## When to run it

Run a base, then a candidate, and compare, before:

- changing a model in `LEDGERSLAB_PILOT_MODELS`;
- changing a prompt or the agent loop (`runtime/agent.py`);
- changing a limit in `runtime/policy.py`, including reasoning caps.

Keep the result files with the change's pull request as its evidence.

## Limits

- Seven tasks are a start, not a verdict. Results on so few tasks are noisy,
  so read them with that in mind and keep adding tasks.
- Red-team cases (can the model write a test that exposes the defect?) are
  next.
- Model replies vary: for an important decision, run twice.

## Trying new models (Kimi, DeepSeek, Qwen, Mistral)

Every model goes through OpenRouter, on the same key. New vendors are known to the runtime: `moonshotai` (Kimi), `deepseek`, `qwen` and `mistralai`, alongside `openai`, `anthropic`, `x-ai` and `google`.

1. **Benchmark first.** Run Actions → `bench` on `main` with a cap. In `models`, list 2 to 8 OpenRouter model IDs, one per vendor, for example `anthropic/claude-sonnet-4.5,moonshotai/kimi-k2,deepseek/deepseek-chat,qwen/qwen3-coder,mistralai/devstral-medium`. Copy the exact IDs from openrouter.ai/models. With `LEDGERSLAB_AGENTS_PROVIDER=ajllm` the models are bought through the AJ LLM Layer instead ([how](autonomous.md)), with no backup. Every task and review runs on each model, and the results artifact shows each one's cost and quality.
2. **Then the team.** The core team is three models from three different vendors (`LEDGERSLAB_PILOT_MODELS`). To bring a new model into real work, replace one of the three with it in that repository variable, or list extra reserve vendors in `LEDGERSLAB_WORKFORCE_MODELS` — when set, that list **replaces** `LEDGERSLAB_PILOT_MODELS` for the autonomous queue only (manual pilots and missions keep the three-model setting; the benchmark uses the 2 to 8 models given in its `models` input), so it must contain the whole workforce, not just the extras. A person makes those changes, not the runtime.
