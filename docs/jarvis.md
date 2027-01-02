# Quadrahelm command centre

Quadrahelm (internal name, pending naming clearance) is the human interface to the
Ledger’s Lab workforce. It replaces the Control Tower’s front page and keeps the
existing Tower, ledger and Control Centre underneath it. It serves the human
oversight principles of the [Founding Bible](AGENTIC_PLATFORM_VISION.md):
evidence before claims, independent verification and human authority over
consequential actions.

## What it shows, and where each fact comes from

| On screen | Source | Live? |
|---|---|---|
| Agents, their function, current task, outcomes | Signed `ll-pilot-v1` journal comments the runtime writes on each task issue | Every 20 s with a token, 75 s without |
| Run activity (“run active”) | GitHub Actions jobs named `work (N)` | Same |
| Tasks, dependencies, pull requests, blockers | Existing Tower snapshot (issues, PRs, checks, reviews) | Same |
| Rejections and reviewer findings | `rejected` journal records, including the signed `findings` field | Same |
| Models | Runtime ledger when a run has sent it; otherwise the configured model, labelled “configured” | When ingested |
| Spend and tokens | Runtime ledger (Control Centre) | When ingested |
| Event stream and Time Machine | Quadrahelm event log: one row per observed event, deduplicated by a stable id | Server-sent events |

Unknown values stay unknown. An agent exists on the map only because a journal
record or ledger row names it; an animation plays only because an event was
recorded. Replays are marked HISTORICAL REPLAY.

**The Time Machine's map (December 2026).** A replay plays on its own dark
"Neon grid" stage in either theme, with an arc on the outer ring showing how
far it has run. It draws the workforce as an
orbit: Quadrahelm's square core in the middle, each agent as an orb in its
company's colour on an inner ring, and the tasks it touched on an outer ring
with their labels pointing outwards. An agent's hoops turn slowly at rest and
fast, with a brighter glow, while the record shows it working; each thread
takes its agent's colour. The map frames itself and keeps doing so when the
panel changes size (entering and leaving full screen), until you pan or zoom;
**Fit** hands the camera back. Labels never sit on top of each other; a small
panel shows task numbers only, and full screen shows titles. The timeline
keeps step with the replay (the latest event is marked and kept in view, and
each day is named once). In full screen the replay has its own Play button
and timeline, a clock, one panel per agent (the stage it has open at that
moment, how its recorded events fall across the window, its last three events
and its passed, rejected and failed stages so far) and four counts (agents
with a stage open, tasks with a stage open, stages passed so far, rejected so
far), all taken from the same recorded events. Reduced motion turns the movement
off.

What the replay does and does not claim:

- **It is read-only.** Nothing in the Time Machine opens a record or sends a
  command. Dragging a recorded task onto an agent does nothing there; on the
  live map the same gesture still asks Quadrahelm to assign the task.
- **A stage is open from its recorded start to the same agent's next recorded
  outcome on that task** (passed, rejected, failed or released). An agent with
  two tasks started and one finished still has a stage open. If the record
  holds no outcome, the stage stays open: the replay does not guess that it
  ended. "Open" is what the record holds, not proof that work is going on, and
  the counts are worded that way.
- **An open stage the record has moved past is "unconfirmed".** Once another
  agent has a later event on the same task, the earlier start still counts as
  open, but its agent is no longer drawn as working and its panel says "no
  outcome recorded".
- **Hand-off lines** follow each task's own order of events, one line per pair
  of agents whichever way the work went.
- **The bars in an agent's panel count recorded events**, not time worked.
- **Task titles are today's.** The record holds task numbers only, and the
  tooltip says so.
- **The clock is the replay position**, not the time of the last recorded
  event.
- **Unknown is shown as a dash.** Until the history has loaded, and if it
  cannot be loaded, the counts show "–", the map is empty and the HISTORICAL
  REPLAY marker stays up. A window that is still loading, or that fails,
  leaves nothing from the previous window on screen, and an answer that
  arrives after you leave the page is dropped.
- **A window returns at most 2,000 events, the earliest first.** When a
  window is cut, the timeline says so, and the replay stops at the last event
  it has instead of running on to now with incomplete totals. Choose a
  shorter window to see the rest. If a project is selected and none of the
  returned events belong to it, the page says its history in that window is
  not known and shows dashes, because its events may lie in the part that was
  not returned; it does not say "no events". Events that belong to no
  project (an operator's audit entry) are shown with every project, but they
  do not count as that project's own history.
- **When one ring cannot hold every task's label**, tasks show their number
  only and take turns on several rings, so no two labels touch. The orbit is
  always shown whole, however small the panel, and it never hides its own
  numbers as it zooms out. Leaving the replay gives the live map its titles
  back.
- **The room kept round the map follows the panel**, also while the replay
  is paused. Room for the two agent panels is kept only while they are
  actually on screen, which the page reads from the panels themselves: on a
  laptop the page is scaled to fit, and a measured width would then disagree
  with the style sheet that shows or hides them.
- **Zooming out never zooms in.** Fit and your own zoom share the orbit's
  floor, so a map that Fit has drawn very small stays that small when you
  press minus or scroll out. The live map keeps its own limits.
- **A fit that is about to happen yields to you.** Entering full screen and
  changing the view fit the map a moment later; if you pan or zoom first,
  that fit is dropped. On the live
  map, labels are kept clear of each other up to 300 nodes; beyond that it
  relies on thinning labels as it zooms out.
- **A project collapsed on the live map** hides nothing in the replay.

## Pages

Every page has its own address, so links, bookmarks and the browser’s back
button work. Filters and searches are kept in the address (for example
`#/tasks?f=blocked&q=ledger`).

| Address | What it holds |
|---|---|
| `#/` | Home: the globe with small panels round it. Each opens the screen behind its figure |
| `#/live`, `#/live/<job>` | [Every job running now](#live), which AI is on it and the step it is at; one job opened shows each agent’s part and what it did |
| `#/more` | Every screen, the project filter, light or dark, stop all agents, and your account |
| `#/needs-you` | Decisions (tasks labelled `needs-human` or awaiting approval), warnings, security concerns and informational signals, kept apart. Decisions show the reason, the agent’s recommendation, issue and PR links, and the actions you are allowed to take |
| | A task that is only parked (labelled `hold`, never started, with no record, pull request, running job, local attempt or unmet dependency) is backlog, not an alert: it is left out of the Needs you count and of the assistant's "what needs me?" answer, and stays on Tasks with the reason "On hold: parked until you release it". This needs proof that nothing has happened: if the task's journal could not be read, or the task is beyond the newest 25 the dashboard reads journals for and was not read before in its current version, it still counts as needing you. History already read is kept while the issue is unchanged. |
| `#/agents`, `#/agents/<peer>` | The workforce and each agent’s profile: assignment, model and provider, tests, budget, blockers and retries, recent activity |
| `#/tasks`, `#/tasks/<n>` | Searchable tasks with filters; each task’s facts, blockers, PRs and journal |
| `#/merge` | Pull requests that passed QA and are yours to merge, on GitHub |
| `#/newtask` | A new agent task, with its limit, and a cost and time estimate once five similar jobs have finished |
| `#/prs`, `#/qa`, `#/runs`, `#/journal`, `#/ledger`, `#/calls` | Evidence records. `#/calls` lists single paid calls from `/api/control/calls` |
| `#/record/<kind>/<id>` | One original record, with its link to GitHub where it has one |
| `#/you` | What it remembers about you |
| `#/behind` | What runs in the background and the parts inside every task |
| `#/log` | What it changed for you, with undo, then what the agents did |
| `#/tour` | The first-visit tour |
| `#/map`, `#/replay`, `#/performance` | Live map, Time Machine and outcomes |
| `#/admin` | The Control Centre: kill switch, models, people, spending and budgets, with Quadrahelm still listening beside it |
| `#/controls`, `#/missions`, `#/memory`, `#/settings` | Control Centre switches and audit trail, missions, collective memory, data sources and preferences |
| `#/command` | The full conversation with Quadrahelm |

**Actions on a decision.** *Check before clearing hold* first checks the signed
journal for remaining allowance and, if a review stage stalled, an independent
replacement. Only then does it offer to remove the `needs-human` label
(Quadrahelm may remove it but never add it). Clearing the hold does not
guarantee that a worker starts. *Reject: keep it
on hold* asks for a pause. *Reply* posts your answer as a comment the runtime
reads on its next wake. Each is proposed first and runs only after you press
Confirm, and only when `LEDGERSLAB_JARVIS_TOKEN` is set. Pausing an agent stays
in the Control Centre.

**Suggested tasks.** The *Proposed* tab on `#/needs-you` lists follow-up
tasks the Control Tower suggests (the `proposals` field of `/api/overview`,
issue #94), each with its evidence. *Approve: create the task* opens an issue
on Ledger's Lab labelled `agent-task` and `ready` with `Budget: $10`, after you
confirm; *Dismiss* hides the suggestion. Both are recorded in the event log,
and an approved or dismissed suggestion is not offered again. The same works
by command: `approve proposal <kind> <owner/repo#N>` or `dismiss proposal …`.
Nothing is created or spent without your confirmation.

### Live

Say “show me what’s happening live”, “can I see it live” or “what are you working on now?”, or press **Live** on the home screen. It also opens by itself after you confirm a new task or a QA run, with that job first. “What’s happening with Caliber?” opens that project’s job when only one is running.

- **On a wide screen** each project lists its jobs on the left, the globe shows how many are running, and a thread of light goes from each job to each AI on it. With less room it is the same list in the usual window.
- **Where it comes from** (`runtime/tower_assets/live.js`): QA’s own reports, the tasks’ signed records, the reports of [big agent teams](eamaol-elastic.md), and the jobs GitHub says are running: missions, self-improvement, benchmarks and lessons too. Each job is counted once.
- **Several agents on one job** are one job with a row and a thread for each. Both kinds of teamwork are off until switched on, so most jobs have one AI.
- **It never guesses.** An AI that wasn’t reported is “not named” and has no thread. A QA run or team silent for 60 seconds is “Lost touch”, isn’t counted as running, and leaves after an hour. If anything couldn’t be read, or a run is silent, an empty list shows “?” instead of 0, and the screen says why.
- **A project that isn’t connected** is listed as that, and the count says that it is of the connected projects.
- **Just finished** covers the last day: tasks, QA, and the missions, agent teams, self-improvement, benchmarks and lessons that GitHub ran, of which it says only that the job ended. Their list is read again every five minutes. If some of it couldn’t be read, the screen says that the list may be short. “Fix pushed” is not a pass and isn’t coloured like one.
- It asks Quadrahelm for news every ten seconds; what comes from GitHub can be about 30 seconds older.

## The bug list

Quadrahelm records its own faults and shows the open ones to administrators in the existing *Signals* list on `#/needs-you` ([#360](https://github.com/LedgersLabAI/ledgerslab/issues/360), `runtime/bugs.py`). It never asks a model, starts an agent or spends money: finding causes and fixing bugs are later steps.

| Caught | How |
| --- | --- |
| An unexpected error while answering a request | Recorded, and answered with a plain error instead of a dropped connection. The host's log still has the details |
| Our own mistake inside a handler that reports failure (a 5xx answer) | Recorded. An outage at GitHub or a model provider is not a bug and is left out |
| A script error on an administrator's page | `bugs.js` sends the error's type, our script's name, the line and the page's section |
| The assistant's model not answering, or someone saying it misunderstood them ("that's not what I meant") | Recorded without the words. The list can't yet say what was asked for |

**What is kept.** Only our own words, error types, our file and function names, line numbers, counts, times and the release. What anyone typed or said, an error's message, names, addresses and queries are never kept. People are counted through a keyed hash and shown as a number.

**Repeats.** The same type of fault in the same place is one bug. A page fault follows its line of code when a release moves it.

**Marking.** `POST /api/jarvis/bugs/mark` takes `fixed` (it reopens if it happens again), `ignored` (not a bug: hidden unless it affects more people) or `open`. It changes no code. There is no button for it yet: that waits for the new design. `GET /api/jarvis/bugs` gives the whole list. Both are for administrators only.

**Limits.** At most 500 bugs, 1,000 people counted for each, 60 page faults an hour from one person, and 90 days since a bug was last seen. When the list is full, page faults that only one person has hit go first. The list is kept beside the ledger (`<state>-bugs.db`), so a host without a persistent disk loses it on a restart. Members' pages don't report script errors, because members reach only `MEMBER_PATHS`.

## Deploying an agent

The Deploy page shows agents as coloured balls and open agent tasks as cards.
Drag or tap an agent onto a task, or accept Quadrahelm’s suggestion.
Quadrahelm asks you to confirm before adding an `agent:<vendor>` label for a build
or a `reviewer:<vendor>` label for a review. The label sets a preference for
the first build only. No model reviews its own work.
Only issues with both the `agent-task` and `ready` labels are picked up.

## Talking to it

- **One tap, then just talk.** Tap the orb (or the microphone button, or the talking intro) once and Quadrahelm keeps listening between turns. With the ElevenLabs voice it is a live conversation; with only the browser's own voice, the orb asks one question per tap as before, and **Hands-free** listens again after each answer.
- **It stops when you talk.** Start speaking while it is answering and it falls silent at once, listens, and answers what you said; the old answer is dropped. If the sound turns out to be its own voice or a noise with no words in it, it carries on from where it was. A "yes" said over the top of a proposal is not enough: it asks again, so nothing is confirmed that you hadn't heard to the end.
- **“Shut up”, “quiet” or “stop”** silences it straight away. The panel says *Quiet*, and it then acts only on its name or “wake up” (add a request in the same breath if you like). **“Bye”** closes the microphone; tap to start again. “Stop everything” is not one of these: it still proposes stopping the agents.
- **What leaves the device.** While the microphone is open its level is measured in the page. A clip is sent to ElevenLabs only when someone speaks, *including while it is quiet*, because that is how it hears its name; those words are not shown, kept or given to the model. It closes the microphone by itself after ten minutes without a request, or after 40 things said while quiet that weren't meant for it. Each spoken turn uses two of the day's `JARVIS_VOICE_DAILY_LIMIT` requests.
- **One voice.** Replies use the ElevenLabs voice throughout. If it fails, the words stay on screen, the panel says why, and no other voice takes over. The browser's own voice is used only when no ElevenLabs voice is set up.
- **Your name.** “Call me …” changes what it calls you, says it back and keeps it with your sign-in. It is in Settings under **You and me**, and “what's my name?” answers from there.
- **What it remembers about you.** “Remember that …” keeps up to 60 short facts, your name, how it sounds and your colour, and “forget …” removes one (`runtime/personal.py`, `/api/jarvis/me`). They follow your sign-in to any device and are filed under a hash of your Google email or GitHub account, never the address itself. Everyone who uses the administrator password shares one memory. Facts go to the model with your questions, as things you said, not as instructions. Passwords, keys and card numbers are refused, and a memory unused for a year is deleted.
- **Asking for changes.** The model can act on the page as well as answer: change its colours, light or dark, who answers, your name and the switches in Settings, or play the briefing. “Undo that” puts the last change back. These touch only your own page. Anything that spends, merges, deploys or deletes is still a proposal you confirm.
- **Settings by voice.** Every button in Settings has its words, and they work without the model. “Sign out” ends your session in this browser once it has said so; say anything else first and you stay signed in. If it hears “sign out” just as it says those words itself, it asks “Shall I sign you out?” and waits for a plain yes. “Turn off the daily briefing”, “read every reply aloud”, “no intro”, “turn on the wake word” (your browser asks first), “match my system”, “play the intro”, “replay the tour”, “open the Control Centre” and “show me the classic tables” do the same as their buttons.
- **Home, however you put it.** “Go to home screen” closes what's open without the model, also while a question waits for your yes, and drops that question. An answer or a command from the model to such an order can only go home. “Don't go home” and questions about home don't.
- **It waits when you clearly haven't finished.** A sentence that stops on a word such as “my”, “and” or “the”, or on a comma, shows “Go on” and waits for two and a half seconds of silence, then takes both parts as one, in the order you said them. So does one cut by the twenty seconds a recording may last. If you type or close the microphone instead, the unfinished words stay on screen, marked, and are not sent.
- **Talking on Admin.** “Open Admin” shows the Control Centre as a screen of Quadrahelm (`#/admin`, a frame of `/admin`), so the microphone and the conversation carry on. Nothing you say presses a button inside it: its stop, people and money controls take your own click. The emergency stop by voice, with its yes, works there as on every screen.
- **Colours.** “Make it red” (or yellow, green and so on) recolours the page and the globe at once; text keeps its contrast, and colours with a meaning, such as red for a failure, stay. “Go back to blue” returns to normal (`look.js`).
- **Who answers.** On automatic, the LLM Layer picks the model for each answer and the reply shows which one it was. Name a company or a model (“use Claude”, “switch to Grok”) and it is used until you say “go back to automatic”. If that company can't answer, the reply says so instead of quietly using another.
- **What it couldn't do.** When a request has no built-in ability, one row is kept for 90 days in the Control Tower's own store: the time, a short general name for the ability, and whether it worked, failed or was refused. Your words, names and figures are never in it.
- **It follows the conversation.** The page keeps the last ten turns for half an hour and sends them with each question, so “why?” and “the other one” work. They are shown to the model as what was said, never as instructions. An answer can bring one of the dashboard's own pages, or a task, to the front.
- **It says what it is, not more than it can show.** Asked who it is, it gives its full name: a recursive self-learning, elastic, autonomous, multi-agent orchestration layer. It may not say that a part of that is running unless something it has just read shows it.
- **Your words stay yours.** One message can be 4,000 characters; a longer one is refused, never cut. What you put in a new task, an investigation or a reply is never read as another order, so a task about the kill switch doesn't offer to press it. If a separate clause asks for the emergency stop (“open a task, then emergency stop”), only the stop is offered, and the reply says the rest wasn't done. After a colon the words are the task's, so there only a last clause of up to eight words counts. A task number that isn't in the live list is never taken to mean the one on screen.
- One controller owns the microphone, the wake word and Quadrahelm's voice, so they never fight; the wake word pauses while you talk. Quadrahelm's own voice is kept out of the microphone (echo cancellation, and its audio is never routed into the microphone's level meter), and a turn ends when you stop talking, measured against the room's own noise level.
- If the language model is configured but a call to it fails, or it answers with nothing usable, the reply says so first, in fixed words (for example "HTTP 401: it rejected my key"), and then answers from the built-in commands. The provider's own message is never repeated. Only a reply with nothing usable in it is asked for once more, within the same spend controls and never longer than the policy's `max_output_tokens`, and the LLM Layer is told that it was no use; no other failure is tried again. A dropped file is the exception: only the model reads files, so the reply gives the reason and stops, with no built-in answer.
- The spend meter's "AI answers today" adds up only the costs that were reported. An answer with no reported cost, or a call that failed after it was sent, is shown as cost unknown, never as $0. A request that was never sent (no key on the host, or a connection that never opened) is not counted.
- What it says stays under the globe. **Conversation** (`#/command`) holds everything said.
- **Deploy (the live map):** drag or tap an agent onto a task or pull request to send it there. Quadrahelm asks you to confirm, then adds an `agent:<vendor>` (build and fix) or `reviewer:<vendor>` (review) label, replacing any earlier choice for that role. The writer may add or remove only these eight labels (`agent:` and `reviewer:` with `anthropic`, `openai`, `google` or `xai`). The runtime treats it as an order preference only, and only for the first build: a fix round, a failover or a recruited builder is never redirected, and a vendor already involved in the change is still excluded, so no model reviews its own work, and the red team is never chosen by hand. Ledger's Lab tasks only, and only when writes are configured.
- **The background** shows real work: a pulse of light for each run or stage that starts (teal), each review result (violet) and each merge (green, with a ring). The pulses are decoration; Live activity on Home is the record you can open. After five minutes with nothing happening, the grid dims. All motion stops when your device asks for reduced motion.
- **The microphone** asks one question by voice.
- **Send** (or Enter) sends what you typed. **Open** shows the whole conversation.
- Any failure (blocked microphone permission, no microphone, speech service unreachable, nothing heard, the server not answering) is shown in the conversation.

### The talking intro

Once for each sign-in in a browser, however many tabs are open, the administrator gets a full-screen intro (`stage.js`,
`stage.css`): a ball of light that moves with the voice, with live panels floating
round it. It plays as you sign in, with its music. A browser may hold sound back until
you touch the page: Chrome allows it after you press Sign in with a password, while Safari,
Firefox and some returns from Google wait. The globe is then already turning, and a tap
anywhere or a key starts the rest. It greets you, says
what Quadrahelm is (RSL-EAMAOL: recursive self-learning, elastic, autonomous,
multi-agent orchestration layer), reads a briefing and waits for a question. Say or type
“brief me” at any time to play the briefing again, panel by panel.

- **The greeting** goes by the clock of the device you are on and by how much you have
  used Quadrahelm: good morning, afternoon or evening, an early start before 7:00, and
  “Late night again?” from 22:00 to 5:00. “Again” needs an earlier late night in the last
  seven days, and hours are mentioned from four hours in a day. The browser notes which
  ten-minute slots you clicked or typed in, keeps seven days of them, never sends them,
  and clears them when the intro is switched off. Another browser starts afresh, and the
  agents’ work never counts as yours. The name comes from `JARVIS_OPERATOR_NAME`.
- **The briefing** goes: what is urgent, the agents, the open work, what was merged in
  seven days, what is next, QA results and AI spending. Its figures are the ones this page
  already holds. A figure that wasn’t
  read is called unknown. If QA’s results couldn’t all be read, QA is left out.
- **Nothing in it is fixed.** The panels, their order, the words and the length are chosen from what the page holds at that moment, so a quiet day is short and an urgent one starts with the problem. The music follows the speech and fades under the last line, and the panels settle into the page behind.
- **Microphone:** the browser asks for it only after you have touched the page. If it is
  already allowed, you can talk over the intro from its first word.
- **The last question** comes with Yes and Not now. Yes, pressed, typed or said, opens the task it was about; it changes nothing. Only a plain yes or no
  counts: anything more, such as “please stop everything”, is carried out as a request of its own.
- **Bye** closes the microphone and quiets the page until you press Talk, type or touch the globe.
- **Decisions** are never taken on the intro. A proposal closes it, and the usual
  panel shows Confirm and Cancel. A panel’s link, or an answer that opens a page, also
  closes it.
- **Voice** uses ElevenLabs credits (about 350 characters for the opening and the
  briefing, plus the answers to your questions; a repeated phrase comes from the cache) and counts towards the daily limit.
- **Music** (`stage-music.js`) is an original piece made in the browser from notes in the
  code, so there is no recording and nothing licensed.
- **Settings** has switches for the intro and its music, and “Play the intro now”.
  It does not open by itself when the device asks for reduced motion. It needs no 3D graphics.

### Voice details


Type, press the microphone, or switch on the wake word (off by default; it uses
the browser’s speech recognition and asks first). Replies are spoken in a
British voice: ElevenLabs when `ELEVENLABS_API_KEY` is set, otherwise the
browser’s own voice. Pressing the microphone while Quadrahelm speaks interrupts it.

Questions it answers from live data: “What’s happening with Caliber?”, “Why is
#34 blocked?”, “What is this?” (the selected node), “Show me what the agents
completed overnight”, “Compare the performance of these models”, “Brief me”,
“Show me the dependency graph”, “Ask the OpenAI peer for a progress report”,
“Show me the associated pull request”.

Actions (administrator only, each confirmed, each reported only after GitHub or
the control store reads back the change):

| Say | What really happens |
|---|---|
| “Create a task: …” / “Investigate …” | Opens an issue on Ledger’s Lab labelled `agent-task` and `ready`; the autonomous queue assigns builder, challenger and verifier from three vendors |
| “Pause this” / “Resume #34” | Adds or removes `hold` |
| “Prioritise #34” / “Lower its priority” | Adds or removes `priority` |
| “Emergency stop” | Turns on the master kill switch in the Control Centre. One yes, spoken or pressed, does it. A plain question about it is answered with whether it is on, and whether the runs on GitHub are known to have been told. Resuming needs the Control Centre and the word RESUME; voice cannot resume |

“Mark #N ready” proposes adding the `ready` label to an existing task; the task's `Budget:` line still decides what it may spend. With the brain on, you can phrase any of these in your own words.

Things it will tell you it cannot do yet, rather than pretend: pin a task to a
particular agent (the runtime rotates vendors so nobody reviews their own work),
change workforce size (the `parallel` value in the `LEDGERSLAB` repository
variable), or act on Caliber or Arena.

## Missions on connected repositories

The **Missions** section, and the voice command “Plan a mission on
owner/repo: clear the pull request backlog, then build the next feature”, use
the multi-tenant onboarding code (`runtime/tenancy.py`, `runtime/onboarding.py`,
`runtime/missions.py`):

- **Connections** lists the GitHub App installations recorded on this host and
  the repositories each customer chose. *Refresh connections* re-reads them
  from GitHub. *Connect a repository on GitHub* opens the App’s install page;
  installing and choosing repositories happens on GitHub, never in Quadrahelm.
- **New mission** reads the chosen repository through a read-only installation
  token, builds its profile and backlog, and stores a bounded plan in that
  customer’s private mission store. The plan shows the tasks, their order,
  questions that block writes, and the merge policy.
- A plan does nothing by itself. *Go* (or *Start* on a suggestion) sends a
  signed approval to the mission runner, which builds the chosen tasks through
  the reviewed execution path; Quadrahelm never writes to a customer repository
  itself (`CredentialBroker.writer` stays closed). On a host without the
  runner, Go and Start say so and nothing runs.
- **Connect GitHub** (Projects → *Connect GitHub* or *Connect more*) lists every
  repository each installation shared with the App on GitHub, with GitHub's own
  language and last push. Tick the ones the agents may work on and set the
  branch for pull requests (never `staging`) and an optional test command;
  *Connect* switches those projects on. Unticking a connected one switches it
  off and stops its missions, as *Remove from agents* does. Repositories are
  added to or removed from the App on GitHub's own page, never in Quadrahelm.
- **Projects** shows the connected repositories (state, tasks, AI work this
  week, settings) and **Quadrahelm suggests starting with**: the plan a mission
  would make, read from GitHub when you open it and not stored. No model runs
  for a suggestion. *Start* plans it again, checks it still holds the tasks you
  ticked, and approves them like *Go*; it needs a weekly budget and the mission
  runner, and says which is missing.
- **Work → QA reviews** (`runtime/qa_board.py`) shows where independent QA stands on
  every open pull request of the projects this host reads, Caliber included: the
  verdict on its current version, open findings (a count), the reviewer, the cost
  and a link to GitHub. It reads QA's signed comments with
  `LEDGERSLAB_TOWER_TOKEN` when the page is opened: at most once a minute, or
  every ten seconds for a project whose last read failed. It
  starts no review, calls no model, writes nothing and keeps nothing on disk.
  Finding text, file names and code stay on GitHub, because a reviewed repository
  can be private. It needs no GitHub App connection: *Connect GitHub* is for agents
  that build, not for QA. Administrators only: as elsewhere in Quadrahelm, each one sees
  every project this host reads, and nobody else sees the page.
  Above that table, **QA runs** (`runtime/qa_progress.py`) shows what each QA process last
  reported: its stage, last heartbeat and limits, and each pull request it is working on, side by
  side. A run reports at least every 15 seconds, so after 60 seconds of silence it is shown as
  stale, and after an hour it moves to the earlier runs. “Process finished” means only that the job
  ended, with what it did; it is never shown as a QA pass. **QA activity** lists the latest steps,
  newest first, and a run's own page lists all of its steps. An older server, one that isn't set up to
  receive reports, a record that can't be read, a lost connection and no reports each have
  their own message. See [the QA guide](quadrahelm-qa.md#what-a-run-reports-while-it-works).
- The emergency stop also stops every planned or active mission.
- Repository names and plans are shown only to the signed-in administrator;
  the shared event stream records counts only.

## Configuration (host environment)

| Name | Kind | Purpose |
|---|---|---|
| `LEDGERSLAB_TOWER_TOKEN` | secret | Fine-grained token, **read** access to Issues, Pull requests, Checks and **Actions** on the configured repositories. Without it Quadrahelm falls back to anonymous reads of public repositories, which GitHub rate-limits per IP. A client repository (`CALIBER_REPOSITORY`) that is connected on the Projects page is read through that connection instead, with a read-only token for that one repository, so this token needn't cover it. Disconnecting it there stops those reads at once. |
| `LEDGERSLAB_JARVIS_TOKEN` | secret | Fine-grained token, Issues **read and write** on Ledger’s Lab only. Enables task creation and labels. Falls back to `LEDGERSLAB_CONTROL_PUBLISH_TOKEN` |
| `ELEVENLABS_API_KEY` | secret | ElevenLabs key restricted to Text to Speech and Speech to Text |
| `JARVIS_VOICE_ID`, `JARVIS_VOICE_TTS_MODEL`, `JARVIS_VOICE_STT_MODEL`, `JARVIS_VOICE_DAILY_LIMIT` | setting | Optional; default voice is Daniel, a steady, formal British voice |
| `LEDGERSLAB_PILOT_HANDOVER_KEY` | secret | Optional for reading: journal signatures are then verified and shown as such. **Required**, with `LEDGERSLAB_PILOT_BOT_LOGIN`, for the dashboard's clear-`needs-human` button, which checks the signed journal before clearing |
| `LEDGERSLAB_PILOT_BOT_LOGIN`, `LEDGERSLAB_PILOT_TRUSTED_AUTHOR_IDS` | setting | Collective memory. With the handover key, Quadrahelm shows signed lessons from issues labelled `ll-memory`; a lesson counts as validated only after a 👍 from a trusted id. Without them the Memory page says what is missing |
| `AJ_LLM_LAYER_URL`, `AJ_LLM_LAYER_KEY` | setting, secret | Optional, and preferred. Quadrahelm's brain runs on AJ's own LLM Layer ([AJ-LLM-Layer](https://github.com/AJ78607860/AJ-LLM-Layer), `POST /v1/complete`): the Layer holds the provider keys and picks the model. The key is this app's own Layer key, from the Layer's `AJ_LLM_GATEWAY_KEYS` (for example `quadrahelm:<key>`). Three buttons above the chat box say who may answer, and the page shows what each means. **Every model** is where everyone starts, by the administrator's decision: any company the Layer has a key for, including ones that keep or train on what they receive. **Open source** asks for open source models only, which such a company may still run; a Layer without that choice refuses the call and nothing else answers instead. **Private** keeps to companies approved for personal data whose terms rule out training. A chat call holds the message, any attached file, task titles from every connected project and anything looked up on GitHub, so choose Private first for anything the others mustn't see. The choice is remembered in that browser. A message sent before the buttons have loaded uses the remembered choice, or Private if there is none. Typed and spoken messages both follow it. It covers chat only: any other use of the chat’s model stays Private, and private source code in builds and reviews is not affected. When the administrator confirms an action the model proposed and it is done, the Layer is told that answer was right; when the model writes a command that doesn't exist, it is told the answer was wrong. Nothing else is graded, and only the call's id and the grade are sent. The same spend controls apply: a reservation assumes six billed attempts on the Layer’s dearest model, the most its router can bill for one request, and the cost the Layer reports is recorded (an implausible one, such as $0 for a call that used tokens, is replaced by the tokens priced at that ceiling). The key is never sent on after a redirect. If the control registry refuses unlisted models, register `ajllm/standard`. A malformed address switches the brain off rather than falling back to OpenRouter |
| `JARVIS_LLM_LAYER_TIER` | setting | `fast`, `standard` (default) or `smart`: the tier asked of the Layer, which may still escalate |
| `JARVIS_OPENROUTER_KEY`, `JARVIS_MODEL` | secret, setting | Optional, used only when the Layer is not configured, and a separate key from the agents' own OpenRouter setup. With it, every message goes to Quadrahelm's brain (`runtime/jarvis_brain.py`): the model reads through read-only tools (the live state, a task, an issue, pull request, comments or checks on the Ledger’s Lab repository (never a client's, such as Caliber), the time, and the weather from Open-Meteo, which needs no key), answers any question, and may act only by proposing one of the commands above, which you confirm. Without it, only the built-in commands work. Every call goes through the shared spend controls: it needs `LEDGERSLAB_PAID_CALLS=enabled`, stops on `LEDGERSLAB_STOP` and the Control Centre’s kill switches, must pass the model registry and budgets, and is recorded in the ledger as agent `jarvis-assistant`. A refused call never reaches OpenRouter |
| `JARVIS_MODEL_CHEAP` | setting | Optional. Without the brain, a cheaper OpenRouter model tried first for free-form questions (the brain uses `JARVIS_MODEL`); `JARVIS_MODEL` is called only when it says it doesn't know. Same spend controls. The bar's spend meter shows today's answers, their cost and how many the cheap model handled |
| `JARVIS_OPERATOR_NAME` | setting | Name used in briefings |
| `LEDGERSLAB_JARVIS_DB` | setting | Event history file; defaults next to the ledger. On a host without a persistent disk history restarts empty and refills from GitHub |
| `LEDGERSLAB_APP_ID`, `LEDGERSLAB_APP_PRIVATE_KEY` | setting, secret | The Ledger’s Lab GitHub App, for Missions. Without them the Missions section says the App is not configured |
| `LEDGERSLAB_APP_SLUG` | setting | Optional. The App’s URL name, for the *Connect a repository* link |
| `LEDGERSLAB_TENANT_ROOT` | setting | Where connections and missions are stored. Hosted mode defaults to a `tenants` folder beside the ledger; other commands default to `.ledgerslab`. Keep it on the ledger’s disk: anywhere else, such as `/tmp`, is lost at the next release, and Settings says so |
| `JARVIS_MISSIONS=off` | setting | Hide Missions |
| `Quadrahelm=off` | setting | Serve the classic Tower instead |

The classic tables remain at `/tower`. The Control Centre opens inside Quadrahelm at `#/admin`, and stays at `/admin` by itself, so its switches work even if Quadrahelm's page doesn't. `/admin` may be framed only by this same site; no other page may be framed at all.

## On display glasses

`/glasses` is one 600 by 600 screen for glasses with a small display, first of
all Meta Ray-Ban Display. It moves with the arrow keys and Enter, which is how
the wrist band's swipes and pinch arrive. In a browser, swipe and tap work too.

- **It only reads.** It asks for `/api/jarvis/state` and `/api/jarvis/events`,
  listens to `/api/jarvis/stream`, and sends nothing. Decisions are made on a
  phone or computer.
- **It is behind the same sign-in** as the dashboard, for administrators only. If
  the session ends while it is open, it clears what it was showing.
- **The figures are the server's `summary`**, for every connected project
  together: agents working, open tasks, tasks that need you, and stages passed
  in 24 hours. A figure that wasn't read shows as unknown, never 0, and old data
  says how old it is.
- **Spend is what finished stages cost in the last 24 hours**, in dollars, from
  their journal records. When a stage didn't say, a task's journal wasn't read, or
  a task has more records than the page is sent, it reads "at least", or "unknown"
  when no cost is known at all.
- **"Live" means the live stream is open.** If it breaks or is refused twice
  running, the page says "Not live" and still reads the figures every 30 seconds.
- **The small graphs** show only what the page has seen since it was opened.

**Not proven yet.** It has been tried in Chrome, not on real glasses. A sign-in
lasts 12 hours, and typing a password with a wrist band is not practical, so
signing in on the glasses still needs its own design.

## Limitations (Phase 1)

- Missions are planned, not run, on connected repositories. Memory, simulation
  and research missions are not built; the “Next” section says so.
- On Render’s free plan the event history lives in `/tmp` and is lost on
  redeploy. Journal, job and merge events are re-read from GitHub, so the map
  and recent history recover; older audit rows do not.
- Control Centre changes reach hosted runners only when the control issue,
  signing key and publish token are configured; Quadrahelm shows that status in the
  **Controls** source pill and in the kill-switch confirmation.
- The Runs page reads the 20 most recent workflow runs, and job detail only for
  runs active or finished in the last three hours, and a day of missions, agent
  teams, self-improvement, benchmarks and lessons. The full history links to
  GitHub Actions.
- Spend and per-agent budget show as unknown until the runtime ledger is
  ingested.
- Security concerns are found by matching words in blockers and findings; they
  are not the output of a security scan.
- The Pull requests page lists PRs linked to tasks, not every PR in the
  repository.


## The command bar

- **Suggestions as you type.** Common commands, plus `why is #N …?`, `let #N continue` and pending proposals, drawn from the live state.
- **Files.** Drop a text file (log, CSV, Markdown, code; up to 512 KB, the first 8,000 characters are read) on the bar, or use 📎. Files go only to the read-only assistant and skip the command parser, so a file's text can never trigger an action. Images and PDFs are not supported yet.
- **Live words.** With your browser's speech recognition, the words appear as you speak, and Quadrahelm acts only on the final transcript.
- **Voice costs.** Quadrahelm speaks only when spoken to, unless *Read every reply aloud* is on. Repeated phrases are replayed from a cache of up to 200 recent clips at no cost. The spend meter under the bar shows today's ElevenLabs clips, billed characters and free replays.
