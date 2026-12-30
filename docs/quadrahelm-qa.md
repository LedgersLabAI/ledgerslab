# Quadrahelm QA

Quadrahelm's own QA agent (#220). It independently reviews every open pull request into `staging`, whoever wrote it: an agent, a Claude or Codex session, or a person. If it finds a blocking problem, **QA fixes it itself** (AJ, 25 Dec 2026): the vendor that reviewed the round fixes its own blocking items, never a vendor that wrote the change. The new version is then checked by a vendor that neither wrote nor fixed it, and that judgement is final, so nobody marks their own work. This repeats until the review passes or three rounds are used up. (The earlier flow, where a different vendor fixes and a third vendor signs off, stays available as `Context.reviewer_fixes = False`.) A person still merges every pull request.

AJ, 21 Dec 2026: *"A state-of-the-art QA agent that reviews PRs and comments on them... it does the QA, then it fixes the PR and sends it back to QA until it's fully approved. The LLM that does QA should not be the LLM that builds the PR or fixes the PR."*

## How a pull request goes through it

1. **Who it reviews.** Open, non-draft pull requests into `staging` from this repository's trusted authors. Forks and other authors are never reviewed at Ledger's Lab's expense.
2. **It waits for CI.** A review covers one exact head. It starts once every run of the required `tests` check from GitHub Actions has finished on that head (the workflow runs it once for a pull request, and only while that pull request holds a [CI slot](ci-slots.md)). One failed run is a blocking finding, even if another run passed; a re-run replaces the earlier run of the same check suite. A missing, pending or cancelled run is waited for, never treated as a pass.
   - **The head must not move.** After reading the changed files and before paying for anything, QA checks that the pull request is still at that head. If it moved, nothing is paid for or signed, and the new head is reviewed on a later pass. The mutation check and the fixer also refuse a checkout that is at any other commit.
3. **It picks an independent reviewer.** The reviewer is never a vendor that wrote the change. Authorship comes from:
   - the branch (`claude/` → anthropic, `codex/` → openai, and one prefix for every other vendor QA may choose);
   - `Co-Authored-By` trailers and commit author names, matched to every vendor QA may choose. A trailer that matches none makes a pass advisory;
   - an agent task's builders and improvers in its signed journal;
   - every earlier fixer, unless QA's signed record shows that its fix was dropped before any push was tried (step 9).

   Among the vendors that remain, the order is the **measured catch rate** on the benchmark's planted-bug review cases (`LEDGERSLAB_QA_RANKING`, set from a benchmark run), otherwise the configured order. With QA fixing (the default), each round goes to a vendor that neither wrote nor fixed the change; in the earlier flow the same reviewer stays for the whole pull request. Unknown authorship is stated, never assumed, and with QA fixing a change of unknown authorship is never fixed automatically: a person decides.
4. **A silent reviewer is replaced at once.** An unreadable reply is recorded with its cost, and the next allowed vendor reviews in the same pass. That vendor isn't asked again for that head. An outage before any answer moves to the next vendor. If every vendor is unreachable, or there's a budget refusal, a stop switch or an administrator control, the pull request is deferred to a later pass with nothing recorded, never parked for good.
5. **It reviews against a checklist.** The reviewer sees:
   - the diff and the changed files at that head;
   - `AGENTS.md` from the base branch;
   - the **acceptance criteria of the linked issue** (`For #N`, `Fixes #N` and so on). Each top-level criterion gets an id (`C1`, `C2` and so on), and the reviewer answers each id as met, not met or unclear. Only issues written by a trusted author are used, because anyone may open an issue. Answers are matched by id: an answer with no id, or a second answer for the same id, never stands in for another criterion, and where two answers for one id disagree the worse one stands. A reply that leaves a criterion without its own answer is not accepted, and the next vendor reviews;
   - the open **checklist** from the last round, each item answered as resolved or unresolved;
   - the confirmed lessons that match.

   Pull-request text and code arrive inside `<untrusted>` tags. The verdict **fails closed**: any blocker or major finding, unresolved or unanswered checklist item, unmet criterion, unknown severity or "changes" from the model means `qa:changes`. A reply with two answers that disagree, or a malformed one, counts as unreadable.
6. **The mutation check.** Before a pass, QA breaks the change on purpose, in the offline container, Python and JavaScript alike.
   - **Baseline:** the pull request's tests must first pass at its head.
   - **Break:** QA puts the code back as it is on the base branch, keeps the tests, and runs them again. They must now fail: a test failure, or for pytest an import error because the new code is gone. Pull requests that only change test helpers or `conftest.py` have nothing to break, so they skip this check.
   - **Results:** if the tests still pass, they don't detect the change, and that becomes a major finding for the fixer. If the check can't run at all (no baseline, a collection error, a timeout or a container failure), it is **not a pass**: a person checks the tests.
7. **It comments.** It posts one comment per head, headed `## Independent QA review (Quadrahelm QA · vendor/model, not the author) of <sha>`. The comment shows the verdict, the checklist from the last round (ticked or not), the acceptance-criteria table, the new items with ids (`R2-F1`) and their file and line, the mutation check, and the cost so far.
8. **It fixes.** This only happens on `qa:changes`, only on a same-repository branch by a trusted author, and never on an agent task's branch.
   - **Who fixes:** the round's reviewer, never an author of the change. If it fails, another vendor that didn't write the change tries. A fixer that failed on a head is not asked again. (Earlier flow: a vendor other than the reviewer, preferring the change's author.)
   - **What it fixes:** it works through the blocking checklist items by id. An item in a file QA may never change (the rules, `.github/`, the files that judge the agents) is left to a person; if every blocking item is, no fixer is paid at all.
   - **What it starts from:** the files the pull request changes, the code around each finding, and why earlier fixers on this head stopped. A fixer's own reason is kept in the signed record and shown in the comment.
   - **Its tests:** while it works, a fixer runs the tests beside the change, up to 40 turns in all. The whole suite then runs once and decides the push; if it fails, the output goes back to the same fixer.
   - **Where it works:** an isolated checkout, with tests in the offline container. Its pushes can't touch `.git/`, `.github/` or the governance files (`AGENTS.md`, `CLAUDE.md` and the like).
   - **What it is given:** the pull request's text inside `<untrusted>` tags that it cannot close, as for the reviewer, and the confirmed lessons that match the pull request and its changed files.
   - **Reservations:** before each paid step (a review, a fix, a sign-off) QA posts a small signed reservation for all that the step may still spend. The step's own records resolve it; a step that defers resolves it at zero. While unresolved, it counts in full, so a paid call whose result could not be posted (GitHub down at just the wrong moment) is never free: the pull request parks at its limit until a person clears it. If even the reservation cannot be posted, no paid call is made. Amounts counted against a limit round up, never down.
   - **Provenance:** if the change's authors cannot be identified (no agent branch, no model trailers), or any `Co-Authored-By` trailer names someone QA cannot match to a vendor, the review still runs and its findings stand, but a passing verdict is advisory: QA says so and a person confirms the pass, because independence cannot be proven against unknown authors. The signed history is read whole, or paid work stops: a history too long to verify parks the pull request with a person.
   - **Stops and limits:** the stop switches, the administrator controls and the pull request's remaining allowance are checked before every model call the fixer makes, not only at the start. If a stop is pressed part-way, no further call is made and nothing is pushed. What was already paid for stays in the signed history as a round that was cut short; the vendor isn't blamed for it and may try again once the stop is lifted.
   - **Pushing:** it pushes only with passing tests and a lease on the reviewed head. Stop switches are checked again just before the push. If someone pushed meanwhile, their push wins and QA reviews the new head.
   - **When it can't start:** if the fixer's checkout can't be prepared, nothing was spent, so it's deferred.
   - **Unknown cost:** a fix's cost is the sum of its own model calls, and it is unknown as soon as one call's cost is unknown; the agent's running total isn't used, because it adds a missing cost as zero. Every model call whose cost comes back unknown counts against the pull request's limit on its own: as its worst case by the price list (an upper bound, from the request's size in bytes), or, for a model with no price, as $1.50 for a fixer call and $1.00 for a review. A run of unknown costs can't slip past the limit, unknown is never zero, and another vendor may try. A cost the service itself did not measure (no usage and no reported price) is treated as unknown, never as the estimate; a request that failed after it was sent may have been billed, so it counts at its worst case too. If the fixer is refused or can't reach its model before any call completes, nothing is charged, the reservation is resolved at zero, and a later pass tries again.
9. **It re-reviews.** Once CI has run, the new head is checked item by item: with QA fixing, by a vendor that neither wrote nor fixed it; in the earlier flow, by the same reviewer. A vendor whose fix was dropped before any push (failing tests, its limit or a stop) wrote none of the change, so it may still review a later head. A push that failed may have landed, so that vendor counts as a fixer.
10. **The final sign-off.** With QA fixing (the default), the review of a fixed head is already by a vendor that neither wrote nor fixed it, so no separate sign-off runs. In the earlier flow: after fixes, once the reviewer passes the change, a **third vendor** that neither wrote, reviewed nor fixed it judges the change afresh. This stops the reviewer and the fixer wearing each other down. If it disagrees, a person decides. If no such vendor is configured, a person signs off.
11. **The limit.** Each pull request has a QA limit ($3 by default). It is checked before every paid request: each reviewer tried, each call a fixer makes, and the sign-off. A request is made only if what already counts against the limit, plus the most that request could cost by the price list, still fits (with no price list, the request counts as an unknown one). So an expensive unreadable reply can't be followed by another paid request that takes the pull request past its limit. Comments show two figures and never mix them: the **measured** spend, which is "unknown" as soon as one cost is unknown, and what is **counted against the limit**, where an unknown cost counts as an allowance.
   - **Moving heads:** CI is read across every page of check runs, and a queued re-run counts as unfinished. If the pull request moves or closes while it is being reviewed, or GitHub can't confirm its head just before posting, no verdict is posted; the review's cost is still recorded (once, in its own signed record) and a later pass reviews the current head.
12. **It stops.** It stops after `qa:pass` (and the sign-off), after 3 fixes, at the pull request's QA limit (with each unknown cost counted at its worst case, or $1.00 per review and $1.50 per fixer call for a model with no price), or when a change can't be reviewed whole (more than 60 files or 300,000 characters, or a source file GitHub won't show as text, including a renamed code file with no diff). Each time, it says so, and a person takes over. A head left out only because its diff was too long is looked at again when the limit is raised. If the third vendor disagrees at sign-off, its findings go into the checklist for any later push.
   - **Late in a run:** the workflow stops the job after 55 minutes. A review or sign-off starts only with 12 minutes left in the pass, and a fix with 25; otherwise it waits for the next run, with nothing reserved or spent. Inside a step, another vendor is asked only with 12 minutes left, a fixer makes another model call only with 8, and test runs end with the pass. A review cut off there goes on in the next run with the vendors not yet asked, also in a one-off round. A fix that the budget cuts short isn't held against its vendor, and starts again after six hours at the earliest. A mutation check with no time left is reported as not run, which a person looks at.
   - **Reply length:** a reviewer may answer with up to 16,000 tokens. On a dear route, such as the LLM Layer, the length is reduced (never below 6,000) so that the review fits what is left of the pull request's limit and of the week and, where possible, leaves room for the cheapest vendor that could still be asked. One reply may take at most 10 minutes from connecting to its last byte, retries included.
   - **Several at once:** up to four pull requests are worked on at the same time, as many as are waiting (`LANES` in `runtime/qa.py`). Each has its own reviewer, fixer, checkout and signed record. They share one weekly budget, one remaining credit (requests under way count against it) and the stop switches; a stop starts nothing more. A repository's limit for one pass (`LEDGERSLAB_QA_REPO_USD`) holds the full per-pull-request limit for each one being worked on, then counts what it really spent, so cheap reviews leave room for more.
13. **Comment size.** Comments always fit GitHub's limit, and always keep their signed record.

## Learning memory

QA uses the signed collective memory (`runtime/memory.py`):
- **Reading:** confirmed lessons that match a pull request go to the reviewer and the fixer, below the binding rules.
- **Learning:** a checklist item that a pushed fix addressed, and that the independent reviewer then marked resolved, becomes a **candidate lesson** once the pull request is approved (after the sign-off where one runs). A trusted person's thumbs-up on the memory issue confirms it before anyone is told it.

## Safety

- **No forged state:** every step's comment carries a hidden record signed with the pilot handover key. Only the Quadrahelm App's own, correctly signed records count. Text from models and pull requests is made inert in comments: no HTML, mentions or table breaks.
- **Only main's code spends money:** it runs only from the approved `ledgerslab` workflow on `main`. It wakes when CI finishes on a pull request, hourly, and by hand (`qa_pr`).
- **The agents' gates apply before any spend:** like the agents' unattended dispatch, the command first verifies that `main` still requires a person's approval of the latest push, with stale approvals dismissed, the required checks and no bypass, and that the paid environment deploys only from `main`. If either is weakened, QA refuses to start.
- **The usual stops and limits apply:**
  - the stop switches (`LEDGERSLAB_STOP`, a `team:stop` issue);
  - the administrator controls, with spend attributed to agent `quadrahelm-qa` and functions `verify` and `build`, so agent and function budgets apply;
  - the weekly budget from the single `LEDGERSLAB` control;
  - the provider key's limit.

  Its own switch is `LEDGERSLAB_QA`: `"on"` in `LEDGERSLAB` governs the agents' task work, not QA.
- **It never merges.** Merging, approving, labels and settings stay with people.
- **Fixing privileged code:** on a pull request a person will merge, the fixer may change runtime code that autonomous agents can't change alone, because the person's review and merge still gate it. It can never change `.github/`, `.git/`, the governance and instruction files (`AGENTS.md`, `CLAUDE.md`, `docs/collaborators.md`, `README.md` and the like) or dotfiles.

## Status on every pull request

QA covers every open pull request into staging that is not a draft, from a branch of this repository, by a trusted author. A `checkpoint/**` branch (failing work an agent saved for a retry, which CI doesn't test) is never reviewed, so it can never pass:

| Label | Commit status `Quadrahelm QA` | Meaning | What happens next |
|---|---|---|---|
| `qa:pending` | pending | Opened or new commits; waiting for CI | QA reviews once CI finishes |
| `qa:changes` | failure | QA asked for changes | A fixer from another vendor works through the checklist |
| `qa:fixing` | pending | A fix was pushed | QA re-reviews the new head |
| `qa:reviewing` | pending | Passed after fixes; a third vendor signs off | Sign-off |
| `qa:last-review-passed` | success | Independent QA passed the commit it last reviewed; the commit status says whether that is the current head | A person may merge into staging once CI is green |
| `qa:needs-human` | failure | A person decides (limit, rounds, no independent vendor, too large) | A person |

Beside it, the same stage labels as AJ's other repositories, so the list says whose turn it is:

| Label | Meaning |
|---|---|
| `review:1` | Waiting for its first independent review |
| `review:2` | Review one is done; waiting for the next independent review, or for its fixes to be checked |
| `cto:final` | QA passed; waiting for the final check and the merge into staging |
| `needs-aj` | QA stopped and a person decides (the status comment says why) |
| `built-by-…` | Who built it, from the branch (`claude/`, `codex/` and so on; `agent/` is the Quadrahelm team) |

- QA moves a pull request between the three stages, also back to `review:2` when a push follows a pass. It never moves one from `review:2` back to `review:1`, so a review by a person or another tool that was marked by hand still counts. `needs-aj` is also a person's label: QA takes it away only when QA's own status comment says QA put it there, and does not put it back on a commit after a person took it away. `built-by-…` is only added. These labels are for reading; nothing in QA acts on them.
- QA is the only writer of these labels, the status and the status comment (`runtime/pr_status.py`). The free `qa-pending` job shows a new head as `qa:pending` within a minute or two. It wakes when CI is requested (CI's `push` run also covers a push that conflicts with staging), runs only the default branch's own code, makes no model call, and its token can't write repository contents.
- `qa-opened.yml` starts the same job as soon as one is opened, pushed to, reopened, marked ready or retargeted, also when no CI starts (a conflict, or a commit that skips CI). It runs on `pull_request_target`, checks nothing out, holds no secret and can only start that job. As recovery, the job also runs about every 15 minutes (GitHub's schedule is best effort).
- **One setting for an administrator:** GitHub blocks `pull_request_target` in public repositories by default. In Settings → Actions → Policies, add an active policy that targets only `.github/workflows/qa-opened.yml` and allows only `pull_request_target`. Until then, such a pull request waits for the regular pass.
- Each QA run also shows every new head as `qa:pending` before any paid work on it. Nothing writes over what QA has already signed for that head, also when CI runs again, and a head that moves back to a reviewed commit shows that commit's verdict again.
- **Every verdict is bound to the exact commit it was reached on.** QA reads the pull request again right before writing and once more after. If the head moved, the verdict is discarded and the new head is shown as `qa:pending`.
- **The label is the last reviewed state; the commit status is the authority.** GitHub can't tie a label to a commit, so `qa:last-review-passed` is history. A push right after the last check leaves the old label until the pending job for that push runs: before merging, go by the commit status, never the label.
- **The commit status is per pull request:** `Quadrahelm QA (#<number>)`, so two pull requests that share a head commit each keep their own verdict. Don't make it a required check in a branch rule: a rule needs one fixed name, which every other pull request would wait for.
- One comment, edited in place, shows the round, last verdict, open findings, amount counted against the QA limit (with open reservations, so not measured spend), CI and next step. Only QA's own App may edit it.
- QA passes run one after another. A waiting pass is kept, not replaced by a newer one (`queue: max`, up to 100), so an hourly pass over the other repositories is never lost to a pull request's CI finishing.
- Every pass compares the live labels, status and comment with what they should be, and writes only what differs. A write that fails is marked in the comment and retried on the next pass. The paid and pending jobs share no lock, so an overlap can post the same status twice, which is harmless.
- QA's own stop is `qa:needs-human`. The plain `needs-human` label belongs to people: QA never adds or removes it. Only the enabled QA publisher's client may add or remove QA's labels. GitHub creates a missing label when it is first added.
- When a fixer gives up, another vendor may try in the same pass, within the shared step cap and the pull request's limit. The fixer is never a vendor that reviewed or signed off this pull request in any round, nor one that already failed on this head; it may be the change's own author, which is preferred.
- To switch the status off: repository variable `LEDGERSLAB_QA_STATUS` = `off`. With `LEDGERSLAB_QA` not `on`, QA (and so its publication) does not run at all.
- The Quadrahelm App needs **Commit statuses: Read and write** to set the status. Only the enabled publisher's token asks for it. Without it, labels and the comment still work, and the status follows once the permission is granted.

## Hands-off loop

- **Every pull request into `staging`** is picked up when its CI finishes, whatever its branch (not only agent tasks). A fix QA pushes starts CI on the new head, and that CI finishing starts the re-review: no person passes anything on.
- **One pass carries a pull request on:** a review that asks for changes goes straight to a fixer, and a review that passes after fixes goes straight to the third vendor's sign-off, at most `MAX_CHAIN` (2) extra steps per pull request per pass, whatever they are: a chained fix or sign-off and every fallback fixer all count against that one cap. Vendors not tried in this pass get their turn in the next pass. When a fix fails and no eligible fixer is left, QA records the stop at once (no paid call) so `qa:needs-human` and its reason show in the same pass. Every step still checks the stop switches, the limit and the rounds.
- **Room to answer:** a model that by default spends most of its reply on hidden thinking is asked for medium effort, or low where it has no medium (`calmer_effort` in `runtime/pilot_spend.py`, read from OpenRouter's model list). Otherwise a long review comes back cut off or empty, and is still paid for. Models whose default is medium or less are left alone.
- **More companies:** QA may use its own longer list, **`LEDGERSLAB_QA_MODELS`** (3 to 8 explicit models from different companies, same format as `LEDGERSLAB_PILOT_MODELS`). Without it, QA uses the agents' list. The agents' own list is not changed. Every company that is neither a reviewer nor already tried may fix, across successive passes: each pass is still bound by the shared `MAX_CHAIN` cap and the pull request's spending limit, so some eligible companies may wait for a later pass.
- **When the companies run out,** the pull request gets `qa:needs-human` and the status comment says why (no fixer left, no independent reviewer left, rounds used up, or the limit reached).
- The vendor that reviews or signs off a pull request never fixes it, in any round.

## No automatic merge

QA never merges. An earlier draft of this change let QA merge a `qa:pass` head into `staging` itself; independent review showed no GitHub merge call can enforce both the destination and the pull request's state (a person's `needs-human`, a close, a draft, a new push) at the moment of the merge, and that it would remove the human gate that lets the fixer touch privileged runtime code. So it was taken out: a person (or Claude under AJ's rule, after QA's pass and green CI) merges into `staging`, and only AJ merges into `main`.

## Switching it on (AJ)

1. Merge this to `staging`, then promote to `main`.
2. Set the repository variable **`LEDGERSLAB_QA`** to `on` (Settings → Secrets and variables → Actions → Variables).

It uses the existing Quadrahelm App, model team and budget, so there's nothing else to add. To run it on one pull request by hand: Actions → ledgerslab → Run workflow → `qa_pr`.

Optional: after a benchmark run, set **`LEDGERSLAB_QA_RANKING`** to the vendors in order of review catch rate (for example `anthropic,openai,x-ai`).

**Checking the settings (free).** In the Actions tab, open the `preflight` workflow and choose "Run workflow" on `main`. It reads every setting QA needs and lists everything missing or wrong in one go. It starts no QA, no agent and no model call.

## AJ LLM Layer and other repositories (AJ, 23 Dec 2026)

AJ asked for Quadrahelm QA to cover his whole GitHub (Ledger's Lab, Caliber, AJ Assistant and the rest), and for private code never to go through OpenRouter. Code: [`runtime/qa_repos.py`](../runtime/qa_repos.py).

**On the AJ LLM Layer.** With `LEDGERSLAB_QA_PROVIDER=ajllm`, QA asks AJ's own [LLM Layer](https://github.com/AJ78607860/aj-llm-layer) instead of OpenRouter. The OpenRouter path is unchanged and stays the default.

- There's one reviewer per vendor in `LEDGERSLAB_QA_VENDORS` (default `openai,anthropic`).
- Each reviewer is **pinned** to its vendor: the Layer is asked to narrow to that one provider, and an answer from any other vendor, or from an unnamed one, is refused and counted as a billed call. So a reviewer is still never the author or the fixer.
- With two vendors there's no third one for a sign-off after fixes, so on Ledger's Lab a fixed pull request then waits for a person's sign-off. The Layer also has xAI once `XAI_API_KEY` is set there: add `x-ai` to `LEDGERSLAB_QA_VENDORS` for a third.
- **Requests are encoded, for Ledger's Lab and other repositories alike (AJ, 27 Dec 2026, for QA only).** QA sends each request base64-encoded, because the firewall in front of the Layer refuses some text found in code, such as SQL. The firewall therefore can't inspect QA's text. The Layer still requires its key and checks the decoded request like any other. **The Layer must include its pull request 35;** an older one answers every QA request with an error. `tests/test_layer_contract.py` checks this against the Layer's own code.

**Other repositories.** `LEDGERSLAB_QA_REPOS` lists them, separated by commas: `owner/name`, `owner/name:base`, `owner/name:base:check` or `owner/name:base:check:app`. The default base is the repository's default branch, the default check is `tests`, and the default app is `github-actions`: the slug of the App that publishes the check. A check with the right name from any other App doesn't count.

- **Through the Layer only, whatever `LEDGERSLAB_QA_PROVIDER` says.** Ledger's Lab can stay on OpenRouter while these use the Layer. Without the Layer's address and key they're refused, never sent to OpenRouter. Their code is marked as private code, so the Layer sends it only to the companies AJ approved for code (`AJ_LLM_CODE_PROVIDERS` on the Layer). There is one reviewer for each of `openai`, `anthropic` and `x-ai`, or for each company in `LEDGERSLAB_QA_VENDORS`.
- **One no-storage round (AJ, 28 Dec 2026).** The only exception to the rule above. `LEDGERSLAB_QA_NO_STORAGE_ROUND`, for example `owner/name:2026-12-31`, lets the models in `LEDGERSLAB_QA_MODELS` review one listed repository through OpenRouter. They may come from any company QA knows (`VENDORS` in `runtime/pilot_spend.py`), open models included. QA must know a company to recognise its work and never let it review its own.
  - **Hosts:** every request asks OpenRouter for hosts that keep nothing (`zdr`) and don't collect data (`data_collection: deny`). OpenRouter's own account settings decide which hosts count. By default those include some that may keep prompts to look into abuse, and AJ accepted that default for this round (28 Dec 2026). Google Vertex, the one its guide names, is left out. To shut out every such host, choose "ZDR only" in its [privacy settings](https://openrouter.ai/settings/privacy). Before the round spends anything, it leaves out every model that OpenRouter lists on no such host and says which. With fewer than two left, it doesn't start.
  - **It ends by itself:** each pull request is reviewed once, even if you change the date, and nothing is sent after the date (UTC), not even by a pass that began before midnight. The date may be at most 14 days ahead. After that the repository is not reviewed until you clear the setting, and then the Layer rule applies again.
  - **Review and comment only.** The first reviewer rotates by pull request, so the models are compared on real work. Each review's signed record holds its cost and how long it took.
  - **Spend** comes from the agents' key, inside their share. It needs `LEDGERSLAB_QA_PROVIDER=openrouter`.
- **Budget when the two routes differ:** the other repositories get a ledger of their own, held to the week's budget minus `agents_weekly_usd` and `missions_weekly_usd`. OpenRouter spend stays inside the agents' share.
- **Review and comment only, unless you allow fixes** (see "Fixes on other repositories" below). Nothing is ever merged, and nothing is written to Ledger's Lab's shared memory. The reviews follow that repository's own `AGENTS.md`, or `CLAUDE.md` where there's none.
- **Fixes on other repositories (AJ, 27 Dec 2026).** Off by default. `LEDGERSLAB_QA_FIXES` names the repositories where QA also fixes what it found, as JSON: `{"owner/name": {"test": "python -m pytest -q", "image": "registry/name@sha256:<digest>"}}`. Use `{}` for a repository to take both defaults: that command, and the runner's own test image (Python, Node and Ledger's Lab's test packages). A person still merges.
  - **The same rules as on Ledger's Lab:** the fixer is never the change's author, a vendor that neither wrote nor fixed it checks the new head, and the pull request's limit, the weekly budget and every stop switch apply. It fixes only pull requests by trusted authors from a branch of the same repository, and never pushes to `main`, `staging`, the default branch or the base branch.
  - **Tests decide:** the test command runs offline in the isolated container, and nothing is pushed unless it passes. A repository with its own dependencies either names an `image` that already holds them, pinned to its digest and readable without signing in, or adds a `setup`: one command, run on that image in a checkout of the base branch (merged code, never a pull request's), with the network but none of QA's settings. QA builds it once per pass, on its own machine, and publishes nothing. These tests run in a copy inside the container, so they may write beside the code. Allowing fixes also turns on the check that the tests fail without the change, which needs `pytest` or Node in that image; if it can't run, a person checks.
  - **`"suite": "ci"`** is for a suite too long to run here. The fixer then runs only the tests beside its change (the change's own, those named after a changed file, and those that import one), and that repository's own CI runs the whole suite on the pushed fix. QA reads that result before it checks the fix, and a person merges only what passed. Its `test` command must end in `python -m pytest` with options only, because only that can be narrowed. A fix with no test beside it is recorded as not tested here, never as passed.
  - **Not in a no-storage round:** a round reviews each pull request once and fixes nothing. QA refuses to start if `LEDGERSLAB_QA_FIXES` names the round's repository.
  - **Access:** the review App then also needs Contents write, and QA refuses to start if it has that without `LEDGERSLAB_QA_FIXES`, or the other way round. GitHub grants it on every repository the App sees, so QA narrows it: the token that reads can't write, the token that comments can't change code, and a third, for git alone, is made only for a listed repository and can push only when it is making a fix. Before every fix QA asks again whether that repository and branch still allow one. The files that govern agents, and `.github/`, stay closed.
- **A separate review App.** It sees exactly the listed repositories. It may read contents and checks, and write pull requests and issues - write because GitHub judges a comment on a pull request by the pull_requests permission, so commenting needs it; the runtime still refuses every write but a comment (one allow-listed endpoint, and review events other than COMMENT are refused before sending). Anything more (Contents write only where fixes are allowed), or any other repository, and QA refuses to start. Each token is limited to one repository.
- **Spend:** each pull request keeps the per-pull-request limit (`--per-pr-usd`, default $3). `LEDGERSLAB_QA_REPO_USD` (default $6) caps one pass per repository, holding the full limit for each pull request being worked on and counting what it really spent afterwards. A slot is taken only when a paid step starts: a pull request still waiting for CI never uses one, and a step that ends without sending a paid call (a budget refusal, a stop) gives its slot back. The weekly budget covers everything, across runs: before its first paid call, each run on the AJ LLM Layer counts QA's signed records from the last week on Ledger's Lab **and on every repository in `LEDGERSLAB_QA_REPOS`**, also when it reviews only Ledger's Lab (the accounting scope is never the review scope; QA on #247, R4-F1). A fresh runner never means a fresh week, and a week that cannot be read whole, on any repository, spends nothing. Amounts counted this way are kept apart from the run's own calls: they count towards every limit but never as calls or tokens, and the usage report shows them as carried spend (R4-F3). A sweep in which any repository ends in an error exits with an error after every repository has been tried.
- **Evidence:** the required check counts only when the run names its App (`check_app`, default `github-actions`) and the exact head commit. **Rules:** `AGENTS.md` on the base branch, even when empty; `CLAUDE.md` only when GitHub confirms `AGENTS.md` does not exist; any other failed read waits for a later pass.
- **When:** the other repositories are reviewed only on scheduled runs and on a manual run with no pull request named (`qa --others`). A run started by one Ledger's Lab pull request's CI reviews that repository only, and so does the requeue job's automatic re-run.
- **Prices:** on the Layer, each call is reserved at the Layer's tier price before it is sent. If a review is deferred because the budget has no price for its model, the QA command reports it as an error and exits with code 2.
- **When it runs:** other repositories are reviewed on the hourly pass. The CI trigger only covers Ledger's Lab's own pull requests.

**One weekly budget for QA and the agents (QA on #247, R4-F2, R5-F1, R5-F2).** The weekly budget is split into two fixed shares. The agents' share is `agents_weekly_usd` in the `LEDGERSLAB` setting; Layer QA gets the rest. The agents spend only through their OpenRouter key, whose credit limit OpenRouter enforces atomically, and every consumer of that key refuses it when the key's limit is above the share. Layer QA counts its own signed spend (on Ledger's Lab and every configured repository) from Monday 00:00 UTC for a key that resets weekly, or over the last 7 days otherwise.

- `missions_weekly_usd` is a third share, for builds on private repositories, which also use the Layer ([autonomous mode](autonomous.md)). Layer QA keeps clear of all of it, spent or not.
- The shares are stated, never derived from a key. Having no key yet, adding one mid-week, enlarging its limit or switching QA between OpenRouter and the Layer changes neither share, and neither job waits for the other.
- With no `agents_weekly_usd`, Layer QA spends nothing. With `0`, no OpenRouter key is accepted and Layer QA has the whole week.
- QA on OpenRouter spends from the agents' key, inside their share. It also reads what QA already spent on the Layer this week, and stops if the share was enlarged past what is left. With no share stated the key may use the whole week, so any Layer spend this week stops it. The agents' own runs don't make that check, so enlarge the share at the start of a week.
- A key whose limit resets daily or monthly, has no credit limit, or does not count BYOK inside its limit, stops Layer QA, because it can't bound the agents' week.

**One Layer request can never pass a limit (R5-F3).** The Layer may retry a model once and escalate to stronger tiers, so one request can bill up to six attempts (`budget.LAYER_MAX_BILLED_ATTEMPTS`, from the Layer's router). Each request reserves all six, on the Layer's dearest model, against every limit: the pull request, the task, the day, the week and the total. The stored reservation holds the same amount, so requests in flight together can't pass a limit either, and settling gives the unused part back. A charge the Layer reports above that bound is recorded and stops the Layer route for a person to look at. One consequence: a large change on the Layer can need more than the $3 per-pull-request limit before it is even sent, and then goes to a person. `--per-pr-usd` is AJ's to raise.

**Branch names are URL-encoded (R5-F4)** in the pull-request filter and in the rules file reads, so a default branch such as `release+stable` is read exactly.

**What AJ sets** (Settings → Environments → `ledgerslab-paid-dispatch`, or the repository's Actions variables):

1. Create a GitHub App for QA under your account. Permissions: Contents read, Pull requests read, Issues read and write, Checks read (Metadata read is automatic). Grant nothing else: an installation that also has Actions, commit statuses or any other permission is refused. No webhook is needed. Install it on **only** the repositories to review, for example Caliber and AJ Assistant, not Ledger's Lab.
2. Secrets: `LEDGERSLAB_QA_APP_PRIVATE_KEY` (the App's private key) and `AJ_LLM_LAYER_KEY` (Ledger's Lab's app key on the Layer).
3. Variables:
   - `LEDGERSLAB_QA_APP_ID` and `LEDGERSLAB_QA_INSTALLATION_ID`;
   - `AJ_LLM_LAYER_URL` (the Layer's `https://` address);
   - `LEDGERSLAB_QA_PROVIDER` = `ajllm`, only if Ledger's Lab itself should use the Layer too;
   - `LEDGERSLAB_QA_REPOS`, for example `AJ78607860/Caliber:main,AJ78607860/<AJ Assistant repo>`, each with its base branch and CI check name if they're not the default branch and `tests`.
   - Optional: `LEDGERSLAB_QA_VENDORS`, `LEDGERSLAB_QA_TIER` (`fast`, `standard` or `smart`), `LEDGERSLAB_QA_REPO_USD`, `LEDGERSLAB_QA_FIXES` and `LEDGERSLAB_QA_NO_STORAGE_ROUND`.
   - `agents_weekly_usd` inside `LEDGERSLAB`: the agents' fixed share of the week (see above). QA on the Layer gets the rest. That split is AJ's decision; the runtime never raises either amount.
4. On the Layer service, set `AJ_LLM_CODE_PROVIDERS` to the companies that may read private code, such as `openai,anthropic,xai`, with a key for each. The Layer must be a version that knows private code (its pull request 36); an older one refuses these requests.

## Not yet

- **Showing it in Quadrahelm:** QA verdicts, cost and lessons per pull request.
- **Setting the ranking automatically from each benchmark run.**
- **Fixes on other repositories, proven live:** built and tested offline, not yet run on a real one.
