# Deploy QA to your repositories

Quadrahelm → Agents → QA connects GitHub, chooses repositories, sets limits and starts [Quadrahelm QA](quadrahelm-qa.md) on them. Once the weekly amount for deployed QA is set (see below), deploying needs no change on GitHub's settings pages. The signed-in administrator uses it for every repository, and a customer for their own (see [Customers](#customers)).

## The four steps

1. **Connect GitHub.** GitHub opens in a new tab, where you install the Quadrahelm app and pick the repositories it may see. The page notices when you come back.
2. **Choose repositories.** For each one, choose the branch whose pull requests QA reviews and the test check it waits for. A repository with no check can still be reviewed: QA then says that it saw no test result. Quadrahelm's own repository can't be chosen, because QA already reviews it.
3. **Set limits.** Review only, or review and fix; every pull request, or one to try first; the most to spend on each pull request (at most $10) and on each repository in a week (at most $1,000). Fixing needs a test command and, for now, a Python project.
4. **Deploy.** The screen shows the weekly total. The server refuses a request whose total isn't the one shown.

Afterwards the same page shows what is running, each result with its cost, and anything that stops QA, with a button for it. Pause, Resume, Change and Remove are there. Results are read from GitHub at most once a minute.

## By asking

Say or type it to Quadrahelm instead: "connect to my app repository", "run QA on acme/app", "run QA on every pull request of acme/app, at most $2", "pause QA on acme/app". It asks GitHub what it may see, finds the repository (a name that only sounds alike counts when nothing fits better, and the answer always gives the full name), and proposes one order with the most it can spend. Nothing is sent until the operator confirms, and the server then checks it as it checks the page's.

- Unless every pull request or one number is asked for, it proposes the most recently updated pull request alone, review only, at most $3. With none open to review, it proposes nothing.
- Where QA is already deployed, running or paused, asking to run it says what it covers and the most it can spend. Only "resume QA on …", or naming one pull request or every one, proposes a change.
- It opens the page at the right step when only a person can go on: installing the app, sharing a repository, allowing a permission, or giving the commands that fixing needs.
- Two repositories that fit are never guessed between: it asks which. The answer goes on with the order that was asked for, so pausing stays pausing. The host keeps that order for half an hour under its question's own id, so two open tabs never mix theirs; after that it asks for the whole order again. That includes one whose whole name only sounds like what was said.
- An amount counts as the limit for one pull request, or for a week when it says so, unless it is about the past ("it cost $7 last time"). Two that differ, or one it can't read, are asked about, and so is a pull request that isn't clear. QA can't leave a single pull request out, so "not on pull request 3" proposes nothing and says so.
- This is matched before the language model ([`runtime/jarvis_qa.py`](../runtime/jarvis_qa.py)), so it is free and works when no model answers. The model can also propose the same orders, in the operator's words; it is never given the list of connected repositories, nor the ones it named to choose from. What Quadrahelm answered, with the repository's name in it, is part of the conversation that later questions send to the model.

## Customers

Somebody who signs in with their own account uses the same page and the same words, on their own repositories only. Every read and every change goes through [`runtime/qa_customers.py`](../runtime/qa_customers.py), which is worked out again on each request:

- **Theirs** means a repository that GitHub has proved they administer, or one that their own workspace deployed QA on. Anything else answers as if it weren't there. Once the proof runs out they can still pause or remove what they deployed, but not start, change or read results.
- **Spending** needs the operator's switch for that account. Without it, a customer can connect, choose and set limits, but Deploy is refused and nothing is spent. Switching it off pauses what they deployed (`pause_workspace`), including an order being sent at that moment: the two never run at once, and the switch is read again once the order is in force.
- **Somebody else's QA** on a repository they also administer, such as the operator's, can be paused or removed by them, but not changed, resumed or replaced.
- **Reviews only.** Fixing would run commands that the customer writes, beside keys that aren't theirs, so the server refuses it.
- **Asking** has its own routes, `/api/jarvis/qa/ask` and `/api/jarvis/qa/confirm`. No model reads the message, and the operator's orders can't be reached from there. Only the person who was offered an order can confirm it.
- A customer can tell QA to look now once a minute. That only brings the next timed look forward for everybody: it carries no order, and each deployment runs as it was confirmed. Missing host settings are never named to them.

Who is asking, and which repositories GitHub proved are theirs, comes from the customer's workspace (`runtime/workspaces.py`) and is worked out again on every request. A customer can look from the start, but can only start QA once an administrator has switched on agents for their workspace. Switching that off, or removing the customer, pauses their QA. Taking a repository out of the GitHub app, or uninstalling it, ends access within a minute, and each QA run asks GitHub again whether the app still has the repository before it starts.

**Somebody who stops administering a repository** loses their QA there, also while the app stays installed on it. Two places ask GitHub, as the app, whether anybody who deployed it still administers it:

- **Each QA run**, before it pays for anything on that repository. If nobody does, or GitHub's answer isn't clear, that run skips it and the page says why.
- **The host**, before its first look for work and then once an hour after each clear answer. If nobody does, it pauses that QA and forgets the earlier answer, so it can't be resumed until GitHub confirms them again. While GitHub's answer isn't clear it pauses nothing. It asks again at its next look, five minutes later, and then after longer and longer, up to an hour. A pause that couldn't be sent is tried again at every look.

GitHub's own account number decides, so a new user name changes nothing and an old one that somebody else took gives no access. The signed, encrypted order carries that number and the user name of whoever is in the workspace. If only somebody who joined or connected later administers the repository, the host pauses QA there, and they can resume it, which names them.

An order from before this check names nobody, so it no longer counts: QA stops there and the page shows it as not deployed. To start it again, connect GitHub again and deploy QA.

## How it works

- Deploy posts one signed, encrypted record for each repository to the locked missions issue. The newest signed record for a repository is the truth; the host keeps no copy. A change counts as made only once the host has read it back from GitHub as an order QA would follow.
- That comment starts [`qa-deployments.yml`](../.github/workflows/qa-deployments.yml) on `main`. Any other comment on that issue starts it too, and it then finds nothing new to do. The workflow never uses a comment's text. The runtime checks the signature and the author of each record before it acts.
- While QA is on, the host looks every five minutes and wakes QA once for each pull request version whose tests have finished, by editing one comment. An hourly run is the fallback.
- Before every paid step, QA reads the records again. Paused, removed, changed or unreadable (after one more try) all stop it.
- Models are reached only through the AJ LLM Layer. QA reviews branches of the repository by its own people, never drafts or forks, and never merges.

## Money

Three limits apply, and the lowest wins: each pull request's, each repository's for the week, and all deployments together inside `deployments_weekly_usd` in `LEDGERSLAB`. That amount is a fixed part of `weekly_usd`, beside `agents_weekly_usd` and `missions_weekly_usd`. Without it, deployed QA spends nothing. QA on this repository keeps clear of all of it, spent or not, so the two can run at once without sharing a dollar. Before each paid step QA posts a signed reservation, which counts in full until its result replaces it, so a run that breaks off is never counted as free. QA reads what it has spent from these signed comments. If one repository can't be read, its full weekly limit counts as spent.

A pull request's limit covers every version of it, so one that changes often, or is very large, can use it up before its latest version has a verdict. QA then stops on that pull request, says so there and on the page, and keeps the reviews it gave to earlier versions. Raising the limit under Change lets it go on, on the same version.

The Layer has its own weekly limit for the app, which deployments share with QA on this repository. When it is used up, the page says so and no other repository is tried in that run.

## What must be set up

| Where | What |
| --- | --- |
| The Quadrahelm host | `LEDGERSLAB_APP_ID`, `LEDGERSLAB_APP_PRIVATE_KEY`, `LEDGERSLAB_APP_SLUG`, `LEDGERSLAB_MISSIONS_ISSUE`, `LEDGERSLAB_CONTROL_KEY`, `LEDGERSLAB_CONTROL_PUBLISH_TOKEN`, `LEDGERSLAB_CONTROL_TRUSTED_IDS`. The page lists any that are missing |
| The repository variable `LEDGERSLAB` | `deployments_weekly_usd`, for example `20`. Add it only once this version is on `main`: earlier versions refuse a setting they don't know, and everything stops |
| GitHub environment `ledgerslab-missions` | `AJ_LLM_LAYER_KEY`, `LEDGERSLAB_PILOT_HANDOVER_KEY`, `LEDGERSLAB_TOWER_INGEST_SECRET` and the settings [missions](multi-tenant.md) already use |
| The Quadrahelm app on GitHub | Read access to checks; write access to pull requests and issues; write access to contents only for fixing |

The workflow works only once it is on `main`.

## Stopping it

Pause or Remove on the page; the master stop in Quadrahelm, which pauses every deployment; `LEDGERSLAB_STOP=true`; or an open issue labelled `team:stop` on that repository. Pausing or removing a project under Projects pauses its QA too.

## Limits

- All customers share `deployments_weekly_usd`: one customer's deployments can use up the week for the others.
- QA can't yet fix projects that aren't in Python, or work on pull requests from forks.
- A change that names no AI author gets advice, not a pass, because nothing proves that the reviewer didn't write it.
