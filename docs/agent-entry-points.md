# How agents start, and what they can change

Every way an agent or the runtime starts, everything it can change outside its own
memory, and the gate that covers each (issue #297, FB-A, FB-G). `tests/test_agent_entry_points.py`
reads the code and fails when a workflow, a command, a dashboard address or a place
that changes something isn't listed here, or is no longer there.

When it fails: add or correct the row, and name the gate. If no gate covers the
change, that is the thing to fix, not the row. The test proves that a row exists and
names a gate explained below. It can't prove that the gate works: the gates have
tests of their own, and a reviewer checks the match.

Nothing here can approve, release or send a payment: no such action exists in the runtime.

## Gates

| Gate | What it does |
|---|---|
| `WRITE` | `WriteClient.write` in `runtime/github_app.py`: one repository and a fixed list of endpoints. It can't approve, can't touch workflows or settings, and merges only an exact commit into `staging`. On a repository QA is connected to, `ReviewClient` only comments |
| `TOKEN` | The GitHub App token is asked for with the fewest permissions, for one repository, and refused if GitHub grants more |
| `LIVE` | Checked again just before the change: the task is still approved and unchanged, nothing is stopped or on hold, and the lease is ours |
| `LEASE` | The stop switches, the hold label and the lease are checked first |
| `COMMIT` | `Workspace` in `runtime/workspace.py`: paths stay inside the checkout, and a commit that touches `.git`, `.github` or a safeguard is refused |
| `TESTS` | No key, token or password is passed to the tests. Tasks on this repository, tasks on customers' repositories and the worker need a test image, and run tests in a container without a network |
| `IMAGE` | Only a pinned image, and only merged code is built. None of the job's settings are passed in |
| `PAID` | A paid call needs `LEDGERSLAB_PAID_CALLS=enabled`, a model the administrator allows, and money reserved in the budget first (`runtime/budget.py`, `runtime/control.py`) |
| `SCORE` | Only a version whose signed scorecard says accept, compared with today's version on today's tasks |
| `PERSON` | A signed-in person: the administrator, or a customer for their own workspace and repositories. Requests from other sites are refused. Quadrahelm's own actions also need a one-time confirmation in the same session |
| `ISSUES` | `IssueWriter` in `runtime/jarvis.py`: issues, comments and a few labels on one repository, nothing else |
| `SIGNED` | Signed with a secret only our own runs and server hold; anything else is refused or ignored |
| `SIGNIN` | The sign-in state, this browser and the time limit are checked before the code is used |
| `VOICE` | One fixed company, a text and size limit, and a daily limit |
| `WORKER` | Only the worker's own tasks and checkout; it runs `main` and nothing else |
| `ALERT` | One fixed https address, set by the administrator |
| `MAIN` | Runs only from `main`, in a protected GitHub environment that holds the secrets |
| `SWITCH` | Off until the administrator turns on its repository variable |
| `FREE` | No secrets for models or writing, and no paid call |
| `LOCAL` | Reads, or writes only this program's own files and databases. Nothing leaves the machine |

## Workflows

| Workflow | Started by | What it does | Gates |
|---|---|---|---|
| `bench.yml` | By hand | The benchmark on paid models | `MAIN`, `PAID` |
| `caliber-agent.yml` | By hand | One task on the second repository | `MAIN`, `SWITCH`, `PAID`, `WRITE` |
| `caliber-readonly.yml` | A push, or by hand | Read-only checks; its paid test is by hand and switched off by default | `MAIN`, `SWITCH`, `PAID` |
| `ci-go.yml` | The `ci:go` label | Starts or cancels a pull request's tests | `FREE` |
| `ci-slot.yml` | Called by the two test workflows | Counts the pull requests being tested | `FREE` |
| `ci.yml` | A push or a pull request | The tests | `FREE` |
| `elastic.yml` | By hand | A large task split across a team: plan, build, combine | `MAIN`, `SWITCH`, `PAID`, `WRITE` |
| `ledgerslab.yml` | An issue, a finished test run, every hour, a push, or by hand | Builds approved tasks and reviews pull requests | `MAIN`, `PAID`, `WRITE` |
| `lessons.yml` | By hand | Lists lessons, or posts one for a person to confirm | `MAIN`, `WRITE` |
| `missions.yml` | Every hour, or by hand | Approved tasks on customers' repositories | `MAIN`, `SWITCH`, `PAID`, `WRITE` |
| `preflight.yml` | By hand | Checks the settings; changes nothing | `MAIN`, `FREE` |
| `project-dispatch.yml` | By hand | One approved task | `MAIN`, `SWITCH`, `PAID`, `WRITE` |
| `qa-deployments.yml` | A comment that holds a signed order, every hour, or by hand | QA on connected repositories | `MAIN`, `SIGNED`, `PAID`, `WRITE` |
| `qa-opened.yml` | A pull request opens | Starts QA's free status update; it never runs the pull request's code | `FREE` |
| `self-improve.yml` | A schedule, or by hand | One self-improvement cycle | `MAIN`, `SWITCH`, `PAID`, `SCORE` |

## Commands

`python -m runtime <command>`, and the modules that run by themselves.

| Command | What it does | Gates |
|---|---|---|
| `agent` | One task on the second repository | `PAID`, `WRITE` |
| `bench` | The group below | `LOCAL` |
| `bench compare` | Compares two reports | `LOCAL` |
| `bench judge` | Scores a report after a person marked it | `LOCAL` |
| `bench run` | The benchmark; paid only with `--paid` and a limit | `PAID` |
| `bench verify` | Checks the benchmark's tasks | `LOCAL` |
| `control` | Shows or changes stops, limits and models, from the host's own command line | `PERSON` |
| `dispatch` | One approved task | `PAID`, `LIVE`, `WRITE` |
| `economics` | Spending report | `LOCAL` |
| `elastic` | The group below | `LOCAL` |
| `elastic enqueue` | Plans a task for the worker pool | `PAID`, `LIVE` |
| `elastic fanout` | Plans a task for GitHub | `PAID`, `SIGNED` |
| `elastic lane` | Builds part of a task | `PAID`, `COMMIT` |
| `elastic merge` | Combines the parts into one pull request | `SIGNED`, `LIVE`, `WRITE` |
| `elastic plan` | Splits a task | `LOCAL` |
| `elastic resume` | Lifts that stop | `LOCAL` |
| `elastic simulate` | A rehearsal with no paid calls | `LOCAL` |
| `elastic status` | Shows the team | `LOCAL` |
| `elastic stop` | Stops the workers | `LOCAL` |
| `elastic worker` | One long-lived worker | `PAID`, `COMMIT` |
| `ledger-push` | Sends the run's ledger to the dashboard | `SIGNED` |
| `lessons` | The group below | `LOCAL` |
| `lessons add` | Posts a candidate lesson | `WRITE` |
| `lessons judge` | Compares runs with and without lessons; with `--flag`, tells the maintainers which to drop | `WRITE` |
| `lessons list` | Lists lessons | `LOCAL` |
| `lessons outcomes` | What became of each lesson | `LOCAL` |
| `lessons replace` | Posts a new wording | `WRITE` |
| `mission` | Reads a repository and plans; writes only the plan, here | `LOCAL` |
| `missions` | An approved task on a customer's repository; it never merges | `PAID`, `LIVE`, `WRITE` |
| `pilot` | Reports on the second repository's backlog; with `--review`, paid reviews that post nothing | `TOKEN`, `PAID` |
| `preflight` | Checks the settings | `FREE` |
| `provider-limits` | Shows each company's limits | `LOCAL` |
| `qa` | Reviews and fixes pull requests; it never merges | `PAID`, `WRITE`, `COMMIT` |
| `qa-deployed` | The same, on connected repositories | `SIGNED`, `PAID`, `WRITE` |
| `recon` | Reads the tools a repository uses | `TOKEN` |
| `resume` | Lifts the local stop | `LOCAL` |
| `rsi` | The group below | `LOCAL` |
| `rsi cycle` | Proposes a version, scores it, opens a pull request | `SWITCH`, `PAID`, `SCORE`, `WRITE` |
| `rsi evaluate` | Scores a proposed agent version | `PAID` |
| `run` | Finds approved tasks and advances one; it may merge into `staging` | `PAID`, `LIVE`, `WRITE` |
| `runtime.annotate` | Turns a report into notes on the run | `LOCAL` |
| `runtime.elastic_cli` | Nothing: it ends at once | `LOCAL` |
| `runtime.qa_turn` | Lets an older QA run step aside | `FREE` |
| `runtime.sim` | A rehearsal | `LOCAL` |
| `runtime.trust.shadow` | Adds up what the new rules would have decided | `LOCAL` |
| `runtime.trust.verify` | Checks an exported record of decisions, offline | `LOCAL` |
| `runtime.workforce` | A rehearsal | `LOCAL` |
| `serve` | Takes GitHub's webhooks | `SIGNED` |
| `simulate` | A rehearsal with no paid calls | `LOCAL` |
| `smoke` | One small paid call to each company | `PAID` |
| `stop` | Sets the local stop | `LOCAL` |
| `tenants` | Lists, syncs or disconnects customers' accounts, from the host's own command line | `PERSON` |
| `tower` | The dashboard and Quadrahelm server | `PERSON` |
| `usage` | Spending report | `LOCAL` |
| `verify-caliber` | Read-only check of the second repository | `TOKEN` |
| `watchdog` | Checks the service and sends an alert | `ALERT` |
| `worker` | Runs approved tasks one after another | `WORKER`, `PAID`, `LIVE`, `WRITE` |

## Dashboard addresses

Everything the server takes a POST on. Signing in through Google or GitHub is a GET under
`/auth/`, covered by `SIGNIN`. `serve` takes GitHub's webhooks on `/webhook`, covered by `SIGNED`.

| Address | What it does | Gates |
|---|---|---|
| `/api/control/change` | Changes stops, limits and models | `PERSON` |
| `/api/ingest` | Takes ledgers and live progress from our runs | `SIGNED` |
| `/api/jarvis/bugs/mark` | Marks a bug | `PERSON` |
| `/api/jarvis/bugs/report` | Notes an error the page had | `PERSON` |
| `/api/jarvis/command` | Answers a question with a paid model. An action is only proposed, never done | `PERSON`, `PAID` |
| `/api/jarvis/confirm` | Carries out one proposed action | `PERSON`, `ISSUES`, `SIGNED` |
| `/api/jarvis/me` | What Quadrahelm remembers about the administrator | `PERSON` |
| `/api/jarvis/missions/plan` | Plans a mission | `PERSON` |
| `/api/jarvis/missions/start` | Starts a mission's tasks | `PERSON`, `SIGNED` |
| `/api/jarvis/missions/stop` | Stops a mission | `PERSON`, `SIGNED` |
| `/api/jarvis/missions/sync` | Reads the connected accounts again | `PERSON` |
| `/api/jarvis/projects/connect` | Adds repositories | `PERSON` |
| `/api/jarvis/projects/remove` | Removes one | `PERSON` |
| `/api/jarvis/projects/settings` | Changes a project's settings | `PERSON` |
| `/api/jarvis/projects/start-suggested` | Starts suggested tasks | `PERSON`, `SIGNED` |
| `/api/jarvis/projects/suggest` | Suggests tasks | `PERSON` |
| `/api/jarvis/qa/ask` | A customer's request about QA; only proposes | `PERSON`, `PAID` |
| `/api/jarvis/qa/confirm` | Carries out what the customer confirmed, for QA only | `PERSON`, `SIGNED` |
| `/api/jarvis/qa/deploy` | Turns QA on for repositories, with a weekly limit | `PERSON`, `SIGNED` |
| `/api/jarvis/qa/deployment` | Pauses, resumes or removes QA | `PERSON`, `SIGNED` |
| `/api/jarvis/qa/run-now` | Starts a QA run now | `PERSON`, `SIGNED` |
| `/api/jarvis/voice/speak` | Speaks a reply | `PERSON`, `VOICE` |
| `/api/jarvis/voice/transcribe` | Turns speech into text | `PERSON`, `VOICE` |
| `/api/team/me` | Nothing: a POST is refused | `PERSON` |
| `/api/team/people` | Invites or removes a person, or switches their agents | `PERSON` |
| `/api/workspace` | Nothing: a POST is refused | `PERSON` |
| `/api/workspace/refresh` | Reads a customer's connections again | `PERSON` |
| `/login` | Signs the administrator in | `SIGNIN` |
| `/logout` | Signs out | `PERSON` |

## What the code can change

One row for each function in `runtime/` with a call that can change something. The
counts are calls in the code: `request` is a web request that isn't plainly a read, `push` a
git push, `process` another program, `file` a file, `database` an opened database.

| Place | Calls | What it changes | Gates |
|---|---|---|---|
| `__main__.py` `cmd_dispatch` | file 1 | The run's lock file | `LOCAL` |
| `__main__.py` `_advance_autonomously` | request 2 | `needs-human` label and a comment when a task is paused | `WRITE` |
| `__main__.py` `cmd_missions` | file 1 | The run's lock file | `LOCAL` |
| `__main__.py` `_replace_file` | file 2 | A benchmark report | `LOCAL` |
| `__main__.py` `cmd_bench` | file 2 | A benchmark report | `LOCAL` |
| `__main__.py` `cmd_rsi` | file 1 | An evaluation report | `LOCAL` |
| `agent.py` `Agent.run` | file 1 | A file the model asked to write, in its checkout | `COMMIT` |
| `agent_definition.py` `git` | process 1 | Runs git to read the repository | `LOCAL` |
| `autonomous.py` `finalise` | request 3 | Comment, close the issue and clear `needs-human` after its pull request was merged | `WRITE` |
| `bench.py` `copy_tree` | file 2 | A scratch copy of a benchmark task | `LOCAL` |
| `bench.py` `_was_at.git` | process 1 | Runs git in a scratch checkout | `LOCAL` |
| `bench.py` `_was_at` | file 2 | A scratch checkout of an older version | `LOCAL` |
| `bench.py` `_git` | process 1 | Runs git in a scratch copy | `LOCAL` |
| `bench.py` `run_one` | file 1 | A scratch copy of a benchmark task | `LOCAL` |
| `bench.py` `review_one` | file 1 | A scratch copy of a review case | `LOCAL` |
| `bench.py` `qa_material` | file 1 | A scratch copy of a review case | `LOCAL` |
| `bugs.py` `BugLog.__init__` | database 1 | The bug list | `LOCAL` |
| `caliber.py` `TaskRunner._publish` | request 5 | Comments, the pull request, reviews and the review request | `LEASE`, `WRITE` |
| `caliber.py` `handoff` | request 3 | The hand-over label and comment; it never merges | `WRITE` |
| `compete.py` `place_winner` | request 1 | The task's branch, at the signed winner | `WRITE` |
| `compete.py` `run` | request 2 | `needs-human` and a comment when a competition can't decide | `WRITE` |
| `context.py` `ContextLog.write` | request 1 | A signed context record, as a comment | `WRITE` |
| `control.py` `LocalControlStore.__init__` | database 1 | The administrator's controls | `LOCAL` |
| `control.py` `post_record` | request 2 | A signed record on one fixed issue: stops and limits, missions, QA deployments | `PERSON`, `SIGNED` |
| `control_centre.py` `ControlCentre._ledger` | database 1 | Reads the spend ledger | `LOCAL` |
| `control_centre.py` `ControlCentre.calls` | database 1 | Reads the spend ledger | `LOCAL` |
| `elastic.py` `integrate.run` | process 1 | Runs git in the merge job's checkout | `LOCAL` |
| `elastic_cli.py` `_out` | file 1 | The signed plan or results file | `LOCAL` |
| `elastic_cli.py` `merge.push_branch` | push 1 | Force-pushes the task's own branch | `LIVE`, `TOKEN` |
| `elastic_cli.py` `merge.open_pr` | request 1 | The task's pull request | `LIVE`, `WRITE` |
| `elastic_run.py` `replay_attack` | request 1 | An attack test in a scratch checkout | `LOCAL` |
| `github_app.py` `GitHubApp._call` | request 1 | Every request made as the GitHub App | `TOKEN` |
| `github_app.py` `GitHubApp.readonly_token` | request 1 | Asks GitHub for a read-only token | `TOKEN` |
| `github_app.py` `write_client` | request 1 | Asks GitHub for a one-repository write token | `TOKEN` |
| `github_app.py` `WriteClient.write` | request 1 | Every write made with that token | `WRITE` |
| `handover.py` `Journal.write` | request 1 | A signed stage record, as a comment | `WRITE` |
| `hosting.py` `_holds_connections` | database 1 | Reads the connections database | `LOCAL` |
| `hosting.py` `export_ledger` | database 1 | Reads the run's ledger | `LOCAL` |
| `hosting.py` `LedgerImporter.import_export` | database 1 | The dashboard's copy of a run's ledger | `SIGNED` |
| `hosting.py` `push_ledger` | request 1 | Sends the run's ledger to our own dashboard | `SIGNED` |
| `improve.py` `commit.run` | process 3 | Commits a proposed version to a scratch checkout | `LOCAL` |
| `improve.py` `publish` | request 2 | The pull request for an accepted version, and its label | `SCORE`, `WRITE` |
| `improve.py` `cycle` | file 1 | A scratch checkout | `LOCAL` |
| `improve.py` `push_branch.push` | process 1, push 1 | Pushes the accepted version's own branch | `SCORE`, `TOKEN` |
| `jarvis.py` `PublicReader._urlopen` | file 1, request 1 | Nothing: it reads public GitHub pages | `LOCAL` |
| `jarvis.py` `IssueWriter._call` | request 2 | Every GitHub write Quadrahelm makes for the administrator | `PERSON`, `ISSUES` |
| `jarvis.py` `IssueWriter.create` | request 1 | A task issue | `PERSON`, `ISSUES` |
| `jarvis.py` `IssueWriter.add_label` | request 1 | A workflow label | `PERSON`, `ISSUES` |
| `jarvis.py` `IssueWriter.remove_label` | request 1 | A workflow label | `PERSON`, `ISSUES` |
| `jarvis.py` `IssueWriter.comment` | request 1 | A comment | `PERSON`, `ISSUES` |
| `jarvis.py` `EventLog.__init__` | database 1 | The dashboard's event log | `LOCAL` |
| `jarvis_missions.py` `Missions._ledger` | database 1 | Reads a mission's spend | `LOCAL` |
| `jarvis_missions.py` `from_env` | file 1 | The dashboard's state folder | `LOCAL` |
| `jarvis_voice.py` `Voice.speak` | request 1 | Sends the reply's text to the voice company; costs money | `PERSON`, `VOICE` |
| `jarvis_voice.py` `Voice.transcribe` | request 1 | Sends a recording to the voice company; costs money | `PERSON`, `VOICE` |
| `lesson_trial.py` `compare` | file 2 | Scratch copies of benchmark tasks | `LOCAL` |
| `live_pilot.py` `PilotRunner._resume` | file 1 | Files in the task's checkout | `LOCAL` |
| `live_pilot.py` `PilotRunner._break` | request 1 | A red team finding, as a comment | `WRITE` |
| `live_pilot.py` `PilotRunner._inconclusive` | request 1 | A red team note, as a comment | `WRITE` |
| `live_pilot.py` `PilotRunner._publish_redteam` | request 1 | The red team's result, as a comment | `WRITE` |
| `live_pilot.py` `PilotRunner._publish` | request 2 | The review or verification result, as comments | `LIVE`, `WRITE` |
| `live_pilot.py` `PilotRunner.draft` | request 1 | The task's pull request | `LIVE`, `WRITE` |
| `live_pilot.py` `PilotRunner.merge_to_staging` | request 3 | **Merges into `staging`**, then comments on and closes the issue | `LIVE`, `WRITE` |
| `live_pilot.py` `PilotRunner.held_for_approval` | request 3 | Labels and a comment: a person must approve | `WRITE` |
| `live_pilot.py` `PilotRunner.handoff_to_human` | request 2 | Asks a person for a review, with a comment | `WRITE` |
| `live_pilot.py` `ensure_staging` | request 1 | Creates `staging` when it is missing | `WRITE` |
| `live_pilot.py` `ensure_promotion_pr` | request 2 | The staging-to-main pull request; only a person merges it | `WRITE` |
| `live_pilot.py` `resume_if_recoverable` | request 3 | Clears `needs-human` after a pause that can be retried, with a comment | `WRITE` |
| `live_pilot.py` `advance_pilot` | request 9 | Labels and comments on the task; puts its branch back to a verified commit | `LIVE`, `WRITE` |
| `memory.py` `Memory.issue` | request 1 | The issue that holds lessons | `WRITE` |
| `memory.py` `Memory.record` | request 1 | A candidate lesson; unused until a person confirms it | `WRITE` |
| `memory.py` `Memory._tell` | request 1 | One comment for the maintainers | `WRITE` |
| `missions.py` `MissionStore.__init__` | database 1 | A customer's missions | `LOCAL` |
| `onboarding.py` `_profile_path` | file 1 | A customer's repository profile | `LOCAL` |
| `onboarding.py` `onboard` | file 1 | A scratch checkout | `LOCAL` |
| `pr_status.py` `_one_block` | request 2 | QA's own status comment | `WRITE` |
| `pr_status.py` `_retry_labels` | request 1 | QA's own labels | `WRITE` |
| `pr_status.py` `publish` | request 6 | QA's labels, commit status and status comment | `WRITE` |
| `project_settings.py` `ProjectSettings.__init__` | database 1 | A customer's project settings | `LOCAL` |
| `providers.py` `_exchange.run` | file 1, request 1 | Sends a request to an AI company or GitHub; the one sender under most rows here | `PAID` |
| `providers.py` `Provider._post` | request 1 | **A paid model call** | `PAID` |
| `providers.py` `AJLayerProvider.grade.send` | request 1 | Tells the LLM Layer whether an answer was right; free | `PAID` |
| `qa.py` `Context.say` | request 2 | A review, as a comment | `WRITE` |
| `qa_lines.py` `post` | request 1 | Findings on their lines; a comment, never an approval | `WRITE` |
| `qa_progress.py` `Reporter._post` | request 1 | Sends a review's progress to our own dashboard | `SIGNED` |
| `qa_progress.py` `store` | database 1 | The dashboard's list of live reviews | `SIGNED` |
| `qa_progress.py` `_read` | database 1 | Reads the list of live reviews | `LOCAL` |
| `qa_repos.py` `until_the_deadline.send` | request 1 | Passes a request on, or refuses it once the round is over | `PAID` |
| `qa_repos.py` `review_client` | request 2 | Asks GitHub for a token that can read and comment | `TOKEN` |
| `qa_repos.py` `git_token` | request 1 | Asks GitHub for a token for one checkout | `TOKEN` |
| `qa_repos.py` `ready_image` | process 1 | Fetches the test image | `IMAGE` |
| `qa_repos.py` `build_image` | file 2, process 1 | Builds a repository's test image from merged code, with the network on | `IMAGE` |
| `qa_turn.py` `read` | request 1 | Nothing: it reads the waiting runs | `LOCAL` |
| `qa_turn.py` `main` | file 1 | The workflow step's answer | `LOCAL` |
| `redteam.py` `write` | file 2 | Attack tests in a scratch checkout that is never pushed | `LOCAL` |
| `redteam.py` `place` | file 2 | Attack tests in the checkout | `LOCAL` |
| `rsi.py` `_repo_git` | process 1 | Runs git to read the repository | `LOCAL` |
| `rsi.py` `run_cell` | file 3 | A scratch copy of a benchmark task | `LOCAL` |
| `rsi.py` `evaluate` | file 1 | A scratch folder | `LOCAL` |
| `rsi.py` `_evaluate` | file 1 | A scratch folder | `LOCAL` |
| `store.py` `Store.__init__` | database 1 | The queue, leases and spend ledger | `LOCAL` |
| `team.py` `Invites._db` | database 1 | Who may sign in | `PERSON` |
| `team.py` `_SignIn._call` | request 1 | Requests to Google or GitHub during sign-in | `SIGNIN` |
| `team.py` `_SignIn._exchange` | request 1 | Swaps a sign-in code for the person's identity | `SIGNIN` |
| `tenancy.py` `TenantRegistry.__init__` | database 1 | The connected accounts | `LOCAL` |
| `tenancy.py` `TenantRegistry.disconnect` | file 1 | **Deletes a customer's private folder**, only when asked to purge | `PERSON` |
| `tenancy.py` `tenant_dir` | file 1 | A customer's private folder | `LOCAL` |
| `tenancy.py` `registry_from_env` | file 1 | The state folder | `LOCAL` |
| `trust/shadow.py` `main` | database 1 | Reads a ledger | `LOCAL` |
| `tower.py` `Tower._read_ledger` | database 1 | Reads the spend ledger | `LOCAL` |
| `tower.py` `make_handler.Handler._post` | request 2 | Passes a POST to the team or workspace pages | `PERSON` |
| `tower_assets/logos/quadrahelm/make.py` `(module)` | file 1 | Writes the logo files; run by hand | `LOCAL` |
| `watchdog.py` `send` | request 1 | An alert to one fixed webhook | `ALERT` |
| `worker.py` `_git` | process 1 | Runs git in the worker's own checkout | `WORKER` |
| `worker.py` `host_lock` | file 2 | The worker's lock file | `LOCAL` |
| `worker.py` `image_present` | process 1 | Asks Docker whether the test image is there | `LOCAL` |
| `worker.py` `_signal` | process 1 | Stops a task the worker started | `WORKER` |
| `worker.py` `sweep_containers` | process 3 | Removes the test containers of a task that was stopped | `WORKER` |
| `worker.py` `Worker.tick` | file 1 | The worker's log folder | `LOCAL` |
| `worker.py` `Worker._beat` | file 1 | The worker's heartbeat file | `LOCAL` |
| `worker.py` `launcher.launch` | file 2, process 1 | **Starts one task's run** as its own process, with a log file | `WORKER` |
| `worker.py` `update_to` | process 2 | **Updates the worker to main's newest commit**, installs requirements and restarts | `WORKER` |
| `workspace.py` `Workspace._git` | process 1 | Every git command in an agent's checkout | `COMMIT` |
| `workspace.py` `Workspace.remove` | file 1 | Deletes a file in the checkout | `COMMIT` |
| `workspace.py` `Workspace._read` | process 1 | Runs git to read the checkout | `COMMIT` |
| `workspace.py` `Workspace.write` | file 2 | A file in the checkout | `COMMIT` |
| `workspace.py` `Workspace.replace` | file 1 | A file in the checkout | `COMMIT` |
| `workspace.py` `Workspace.run` | process 1 | **Runs the repository's tests on this machine** when no test image is set | `TESTS` |
| `workspace.py` `Workspace._run_isolated` | file 3, process 2 | Runs the repository's tests in a container | `TESTS` |
| `workspace.py` `Workspace.commit_and_push` | push 2 | **Pushes an agent's commit** to the task's branch | `COMMIT`, `TOKEN` |
| `workspaces.py` `Workspaces._db` | database 1 | Customers' workspaces | `PERSON` |

## What this can't see

The test reads the code without running it, so it misses:

- a call whose name is made while running, such as `getattr(subprocess, name)()` or `eval`;
- a write function stored under another name first, when its method isn't written in capitals in the call;
- changes made inside a library, or by a program the code starts. That includes the
  tests of a repository, which is why they run in a container;
- rows changed in a database that is already open. Only opening one is counted;
- commands in a workflow file's own shell steps, and anything on GitHub, Render or the
  LLM Layer outside this repository;
- pages in the browser. What they ask the server to do is under "Dashboard addresses".

Counts also can't tell a harmless change inside a listed function from a new reason to
call it. A reviewer has to.

## What is still open

- Each gate is its own piece of code. No single check sees every action, and no record
  says which agent did it under which rule. Issues #298 to #303 add that.
- The stop switches are read just before a change, not in the same step. A stop that
  arrives in between takes effect at the next check.
- Two commands can run tests without a container: `agent`, which is switched off by its
  repository variable, and `bench` on a machine with no test image set.
