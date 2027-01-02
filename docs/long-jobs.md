# Long jobs and Quadrahelm's own browser

Some work outlasts a page visit: watching a web page until tickets go on sale, or going through a few steps on a public website. Quadrahelm gives that work to a second server, which has a browser of its own and keeps going after you close the page.

Status: built and tested on practice sites on one machine. It is off until the settings below are made, and it has not yet run on the real server.

Founding Bible principles: [`FB-A`](AGENTIC_PLATFORM_VISION.md), [`FB-C6`](AGENTIC_PLATFORM_VISION.md#c6-elastic-scaling), [`FB-G`](AGENTIC_PLATFORM_VISION.md#10-human-governance).

## What you can ask for

| Say | What happens |
|---|---|
| “Watch example.com until it says ‘sold out’ every 20 minutes for two days” | Looks at the page that often (5 minutes at the least) and stops when the words appear. Six hours unless you say, and a week at most |
| “Tell me when example.com changes” | The same, for any change in the page's words. A page that shows the time changes at every look |
| “Read example.com in your own browser” | Opens it once and tells you what it says |
| “In your own browser, open example.com, press ‘New’, type ‘45’ in ‘Amount’” | Does those steps in order, for up to two hours. Names in quotes, as written on the page |
| “What jobs are running?” / “How is job 3?” | Where each job has got to, and what it found |
| “Yes to job 3” / “No to job 3” | Answers the question a job is waiting on |
| “Stop job 3” | Stops it at once. A running job ends within about 15 seconds |

Starting a job shows you every step first and needs your yes. Only an administrator can start, see or answer jobs. These words are matched before the language model, so they cost nothing. The model may propose a job, but it can't answer a job's question or stop one.

`GET /api/jarvis/jobs` gives an administrator the same list, and `/api/jarvis/jobs/picture?id=3` the last picture of the page. Jobs are kept for 30 days after they end.

## What the browser never does

- **Sign in.** It starts empty for every job and keeps no cookies, passwords or downloads. It refuses sign-in buttons, password and card boxes, and any form that holds one. That stays so until agents have their own identity and permissions (#297 to #303).
- **Pay.** A button that looks like a payment is never pressed, whoever says yes.
- **Send without asking.** Before it presses a button such as Send, Delete or Publish, or one that submits a form, it stops and asks.
- **Guess.** If a button or box isn't there, or two have the same name, it stops and says so.
- **Look inside.** It reaches public addresses only, on the usual web ports. A small gate on the worker checks the number it is about to dial, so a name that leads into Render's network is refused. It also refuses this machine.

These rules go by a button's words and by the form it is in. A page can mislabel a button, or send something from one that looks harmless, which is why you see every step before the job starts.

No language model takes part in a job. Words from a web page are shown to you as what the page says, and are never followed as instructions.

## Restarts

The list is kept beside the Tower's ledger, and so is each job's place. A worker holds a job for two minutes at a time and renews that as it goes.

- **A new release or a restart:** the job goes back on the list and carries on. Time spent restarting still counts.
- **The worker dies:** after two quiet minutes the job is given out again. Anything the old worker then says about it is refused. After five deaths the job fails.
- **The Tower can't be reached:** the worker presses nothing until it answers again.
- **Steps:** a restart loses what the browser had typed, so the steps begin again. If a button had already been pressed, it asks you first, so that nothing is done twice.

The kill switch stops running jobs at their next report, and no job starts while it is on.

## What it can't do

It doesn't run agents' coding tasks. Their tests must run in a locked container with no network, beside no keys ([Durable worker](worker.md)), and a Render service can't start one. Those tasks stay on GitHub Actions, in turns of up to 55 minutes that carry on from the signed journal.

## Cost

One Render web service with 1 CPU and 2 GB of memory: $25 a month at [Render's prices](https://render.com/pricing.md) on 2 January 2027. It needs no disk or database. The browser may use 50 GB of data a month (2 GB a job), which adds at most $7.50 at $0.15 a GB. Past that, jobs wait for the next month.

## Switching it on

1. Make a secret of 32 or more random characters. On the Tower's service, set `LEDGERSLAB_JOBS_SECRET` to it. The Tower's ledger must be on a permanent disk, or a release loses the list.
2. Create a web service from this repository on `main`, with the Dockerfile `deploy/jobs/Dockerfile`, the plan `1c-2g` and the health check `/healthz`.
3. Give that service two settings only: `LEDGERSLAB_JOBS_URL` (such as `https://app.ledgerslab.ai`) and the same `LEDGERSLAB_JOBS_SECRET`. Never give it a model key, a GitHub key or a password.
4. Its log says whether Chromium's own sandbox works there. If it says it doesn't, a page that broke out of the browser would hold that server's one secret, which can only read and report on jobs.
5. Ask: “read example.com in your own browser”.

To switch it off, remove `LEDGERSLAB_JOBS_SECRET` from the Tower and suspend the service.

Code: `runtime/jobs.py` (the list), `runtime/job_worker.py` (the worker), `runtime/browser.py` (the browser and its gate), `runtime/jarvis_jobs.py` (the words). `tests/test_jobs_browser.py` drives a real browser and is skipped where there is none, so run it by hand after changing `browser.py`.
