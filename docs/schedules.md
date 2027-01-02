# Repeating jobs

*"Do this every Monday." Issue [#486](https://github.com/LedgersLabAI/ledgerslab/issues/486), principles `FB-G`, `FB-E8` and `FB-E10`.*

**Status: the engine is implemented and nothing uses it yet.** `runtime/schedules.py` understands what was said, keeps it and starts what is due. Saying it to Quadrahelm, the yes and the list on screen come next, so today no schedule can be made and none runs.

## What it understands

| Say | It means |
| --- | --- |
| "every Monday at 9, check …" | Mondays at 09:00 |
| "every weekday at 5pm", "every day at 21:15" | Monday to Friday, or every day |
| "every other Friday", "every 3 weeks on Tuesday" | counted from the first one |
| "every month on the 15th", "the last day of every month" | once a month. The 31st is the last day of a shorter month |
| "the first Monday of every month" | the first to the fourth, or the last |

- **Times** are in the person's own time zone, and stay the same on the clock when the clocks change. With no time given it is 09:00, and the caller is told so that it can say so.
- **Anything unclear is asked back**, such as "every second Friday", "at 5" or "Monday at midnight". It never guesses a day.
- **Not yet:** more often than daily, every quarter or year, a start or end date, and exceptions.

## What may repeat

| Kind | What it does | Limit |
| --- | --- | --- |
| `ask` | Puts a question to Quadrahelm and keeps the answer. It can only read | The assistant's own daily controls |
| `task` | Opens an agent task, by the same path and with the same checks as one asked for in the conversation | Required, for each run. It becomes the task's `Budget:` line |
| `job` | Hands a browser job to the job list (`jarvis.jobs`), which is being built separately. Until a host has one, it says that browser jobs are switched off | None needed: no model is called |

A schedule is a standing permission: the administrator's one yes covers every run. So paying, merging, deploying and changing settings can't be scheduled, and a browser job still stops for a yes before it sends or submits anything.

## When something is due

- **Once.** A due time is claimed in the database before anything starts, so a restart or a second copy of the host can't start it again.
- **Late.** If the host was down, the newest due time still starts if it is up to six hours late. Older ones are recorded as missed. A backlog never starts all at once.
- **Stopped.** While the master stop is on, a due job is recorded as skipped, and lifting the stop doesn't start it. If the stop can't be read, nothing starts.
- **Failed.** The reason is recorded and it isn't tried again until the next due time. If nobody can tell whether it started, the record says so. Three in a row pause the schedule.

`Schedules.needs_you` lists what failed, was missed or paused itself, for the Needs you page.

## Where it is kept

In `<state>-schedules.db` beside the ledger, so a host without a permanent disk loses it at a release. Each schedule belongs to one person's sign-in, under the same hash as [what Quadrahelm remembers about them](jarvis.md), and nobody else can see or change it. Requests that look like they hold a password or a private number are refused. Records of runs are deleted after a year.

## Still to do before it is switched on

- The conversation, the yes and the list on screen.
- Stopping a person's schedules when they are no longer an administrator.
