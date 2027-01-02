# Hosting the Control Tower

The Control Tower can run as a hosted web service (for example on Render) so the
administrator can watch agents, spending and controls from any device.

```
python -m runtime --state /var/data/ledger.db tower --hosted
```

Put the ledger (`--state`) on the host's permanent disk, here mounted at `/var/data`. GitHub
connections and missions are kept beside it, so a ledger in a temporary folder such as `/tmp` loses
them at each release. The log warns when the ledger is in one. It also warns while earlier connections
are still in `.ledgerslab`, the folder used before: copy its files into the `tenants` folder beside the
ledger, or set `LEDGERSLAB_TENANT_ROOT` to the old folder if that is on the permanent disk.

## What hosted mode does

- **Sign-in on every page.** Only `/login` and `/healthz` are public. The
  administrator signs in with the password held in `LEDGERSLAB_ADMIN_TOKEN`
  (12 or more characters, kept in the host's secret environment). The session
  cookie is HttpOnly, Secure, SameSite=Strict, and expires after 12 hours. It is
  signed with a key derived from `LEDGERSLAB_SESSION_SECRET` (a secret of 32 or
  more random characters) together with the admin password, so a deploy or
  restart keeps everyone signed in; changing either value signs everyone out,
  and a password change always ends sessions issued under the old password.
  Give staging and production different values, so a cookie from one never
  works on the other. Without it, the key lives only in
  the process and every deploy or restart signs everyone out. A value shorter
  than 32 characters stops the service from starting. Repeated wrong
  passwords lock sign-in for a while.
- **Listens on `$PORT` on all interfaces** and accepts only the public host
  names in `LEDGERSLAB_TOWER_HOST` (one name, or a comma-separated list such
  as a custom domain) plus Render's `RENDER_EXTERNAL_HOSTNAME`. Both are
  accepted together, so the platform address keeps working while a custom
  domain such as `app.ledgerslab.ai` is switched on. Any other `Host` is
  refused.
- **Real run records.** At the end of every `project-dispatch` and
  `caliber-agent` run, the workflow sends that run's ledger (spend, tokens,
  worker runs, tasks, audit) to `POST /api/ingest`, signed with HMAC-SHA256
  under `LEDGERSLAB_TOWER_INGEST_SECRET`. Rows already received are ignored,
  so resending a cumulative ledger never double-counts spend. Prompts, model
  output and credentials are not part of the ledger and are never sent. The
  step is skipped when `LEDGERSLAB_TOWER_INGEST_URL` is not set and never fails
  the run.
- **Controls survive restarts.** On start, a fresh control store adopts the
  newest signed record from the locked control issue. A fresh store is never
  published over the runners' controls, so a restart cannot undo a kill switch.
  If GitHub refuses the read at that moment, the host tries again every minute
  until it has the record, and the log says why it was refused. A change made
  before then, a stop included, applies on this host at once and is published
  with the rest of the record as soon as it has been read.
  This holds across a restart too: the store itself notes whether it has read
  the record. A change that would resume something the record stops, without the
  typed confirmation, is left out and named in the audit log.
- **GitHub's hourly allowance.** GitHub limits how many requests an account's
  tokens make in an hour, all of them together. The dashboard asks
  conditionally, and GitHub doesn't count an unchanged answer. If the allowance
  is used up anyway, the page says so and when GitHub answers again.

## Configuration

| Where | Name | Kind | Purpose |
|---|---|---|---|
| Host | `LEDGERSLAB_CONTROL_DB` | setting | control store path. Keep it on the ledger's disk (such as `/var/data/control.db`), or the history of control changes is lost at each release |
| Host | `LEDGERSLAB_ADMIN_TOKEN` | secret | administrator password |
| Host | `LEDGERSLAB_TOWER_INGEST_SECRET` | secret | 32+ random characters; same value as on GitHub |
| Host | `LEDGERSLAB_TOWER_TOKEN` | secret | fine-grained read-only GitHub token for live PR, CI and review data |
| Host | `LEDGERSLAB_CONTROL_ISSUE`, `LEDGERSLAB_CONTROL_TRUSTED_IDS` | setting | control issue and administrator ids |
| Host | `LEDGERSLAB_CONTROL_KEY` | secret | control signing key; same value as on GitHub |
| Host | `LEDGERSLAB_CONTROL_PUBLISH_TOKEN` | secret | fine-grained token, Issues read and write on this repository only |
| GitHub | `LEDGERSLAB_TOWER_INGEST_URL` | variable | `https://<host>/api/ingest` |
| GitHub | `LEDGERSLAB_TOWER_INGEST_SECRET` | secret | same value as on the host |
| Host | `LEDGERSLAB_TEAM_SIGNIN` | setting | `on` switches on invite-only sign-in with GitHub (#166), Google (#336) or both; off by default. It needs at least one provider's client ID and secret below |
| Host | `LEDGERSLAB_SIGNUP` | setting | `open` lets anyone sign up (#447); off by default. It needs team sign-in |
| Host | `LEDGERSLAB_GITHUB_CLIENT_ID` | setting | the Ledger's Lab GitHub App's client ID |
| Host | `LEDGERSLAB_GITHUB_CLIENT_SECRET` | secret | a client secret generated in the App's settings; entered by AJ in Render only |
| Host | `LEDGERSLAB_GOOGLE_CLIENT_ID` | setting | the client ID of a Google OAuth client (type "Web application") |
| Host | `LEDGERSLAB_GOOGLE_CLIENT_SECRET` | secret | that client's secret; entered by AJ in Render only |
| Host | `LEDGERSLAB_GOOGLE_READ` | setting | `on` lets administrators connect their own email and calendar, reading only (#485); off by default. It needs team sign-in, `LEDGERSLAB_SESSION_SECRET` and the two below |
| Host | `LEDGERSLAB_GOOGLE_READ_CLIENT_ID` | setting | the client ID of a second Google OAuth client, in a Google Cloud project of its own |
| Host | `LEDGERSLAB_GOOGLE_READ_CLIENT_SECRET` | secret | that client's secret; entered by AJ in Render only |

### Switching the administrator controls on safely

Do these in order. AJ changes the settings; no code does. Once a hosted run is told to use the controls, it refuses every paid call that it can't check against them.

1. **Register the models.** In the Control Centre, register and enable every model the hosted runs use. The registry names a model as `openrouter/<model id>`, for example `openrouter/openai/gpt-6.2-sol`, and QA on the AJ LLM Layer as `ajllm/<tier>`. Check that the newest signed record on the control issue lists them. To have the switches and budgets obeyed without registering each model, tick **Allow unregistered models** instead: a registered model that is disabled is still refused. A budget with the scope `overall` then covers the hosted runs too.
2. **Set the control issue.** On GitHub, set the secret `LEDGERSLAB_CONTROL_KEY` (the same value as on the host) and the variable `LEDGERSLAB_CONTROL_TRUSTED_IDS`. Then set the variable `LEDGERSLAB_CONTROL_ISSUE`. The issue must be locked. From here on, a hosted run obeys the controls and stops paid work when it can't read them.
3. **Check it.** Read the preflight result of the next QA run. It is free, and it lists controls that can't be read and each configured model that isn't registered.
4. **Require it.** When preflight reports no problem, set `LEDGERSLAB_CONTROL_REQUIRED` to `true`. A run then refuses paid work also if the control issue setting is ever removed.

To prove the kill switch without spending anything, switch it on and run the `missions` workflow by hand: its *Find approved mission tasks* step must print `"on": false` with `master kill switch is on`. It must print `"on": true` again after you resume.

If the Control Centre says that publication failed, it names the reason. A fine-grained token belongs to one owner: after the repository moves to another owner, make a new one there.

To undo it, remove `LEDGERSLAB_CONTROL_REQUIRED` first, then `LEDGERSLAB_CONTROL_ISSUE`.

### Team sign-in with GitHub or Google (invite only, #166, #336)

People invited by an administrator sign in with the Google or GitHub account they were invited with. There is no separate sign-up: the first sign-in after an invitation is it. GitHub uses the existing Ledger's Lab GitHub App's user sign-in; Google uses OpenID Connect. Both use a one-time `state` bound to the browser, and PKCE.

- **Invites.** Administrators invite and remove people in the Control Centre (`/admin`), under **People**: an email address for Google, a username for GitHub. Quadrahelm doesn't send an email, so give the person the sign-in link. An invite is tied to the person's account id at their first sign-in, so a renamed login or a reassigned address can't pass it on. Each invitation has its own id: the list shows the name someone uses now and, if it differs, the one they were invited as, **Remove** ends exactly the one on that row, and a session works only for the invitation it was signed in with. Removing someone ends their session at their next request. Every invite and removal is kept in an append-only history, with the invitation's id.
- **Email addresses.** Only Gmail and Google Workspace addresses work, because those are the ones Google vouches for today. Google checked any other address when the account was made, not since, so a former owner could still carry it: those sign-ins are refused with a message that says so. Different spellings of one Gmail address (dots, `+tags`, `googlemail.com`) count as the same person.
- **Changing access.** Change a role by removing the person or their waiting invitation, and inviting them again. Someone who had signed in then signs in again: a session from before the removal never works again.
- **Roles.** An invited `admin` has the same access as the administrator password. A `member` reaches only their own workspace page and its routes. Every other route stays administrator-only (`MEMBER_PATHS` in `runtime/team.py`, guarded by a test).
- **Tokens.** The person's GitHub token stays in the Tower process's memory. Google's tokens are dropped as soon as the account id and address are read. Neither is ever sent to the browser, logged, or stored in a database or ledger. A restart signs everyone out.
- **Storage.** Invites are kept next to the ledger (`<state>-team.db`). On a host without a persistent disk, a deploy or restart loses them.
- **Setup for GitHub (AJ).** In the GitHub App's settings, add the callback URLs `https://app.ledgerslab.ai/auth/github/callback` and `https://<staging host>/auth/github/callback`, and generate a client secret. In Render, set the client ID and secret.
- **Setup for Google (AJ).** In Google Cloud, under Google Auth Platform, set up the consent screen for external users with the scopes `openid` and `email`, and publish it (while it is in testing, only listed test users can sign in). Create an OAuth client of type "Web application" with the redirect URIs `https://app.ledgerslab.ai/auth/google/callback` and `https://<staging host>/auth/google/callback`. In Render, set the client ID and secret.
- **Switch it on.** Set `LEDGERSLAB_TEAM_SIGNIN` to `on`, then invite people. Leave a provider's two settings empty to keep that one off. A provider with only one of the two set stops the service from starting.

### Reading email and calendar (#485)

Only after #298, #299 and #301 are live. AJ does these steps; no code does.

1. **A Google Cloud project of its own.** Not the one for signing in: reading mail is a permission Google restricts, and it would put Google's warnings in front of everyone who signs in. Switch on the Gmail API and the Google Calendar API there.
2. **Who can use it.** This decides how long a connection lasts:
   - **Internal**, when the mailbox and the project belong to the same Google Workspace organisation: no review by Google and no weekly expiry. Best where it is possible.
   - **External, published but unverified**: no weekly expiry. Google shows an "unverified app" warning when connecting, and may ask for a home page and privacy policy before it allows publishing.
   - **External, in testing**: add the mailbox as a test user. Google ends the connection every 7 days, and Quadrahelm then says to connect again.
3. **Permissions:** `gmail.readonly` and `calendar.events.owned.readonly`, nothing else.
4. **The client:** type "Web application", with the redirect URI `https://app.ledgerslab.ai/auth/google-read/callback`.
5. **In Render,** set the client ID and secret, then `LEDGERSLAB_GOOGLE_READ` to `on`. If a setting is missing, the host starts without this and says why in its log.
6. **Connect** in Quadrahelm's Settings, signed in with your own Google or GitHub account.

To switch it off, remove `LEDGERSLAB_GOOGLE_READ`. Connections are stored next to the ledger (`<state>-google-read.db`).

### Open sign-up and customer workspaces (#447)

With team sign-in on, `LEDGERSLAB_SIGNUP=open` lets anyone sign up as a `member` with a GitHub account, or with a Google account on a Gmail or Google Workspace address. It is off by default, and invitations work either way. At most 200 accounts can sign up in a day, so that a flood of made-up accounts stops by itself; anyone after that is asked to try again the next day. Someone an administrator removed can't sign up again until they are invited.

- **Workspace.** Each customer gets one, with an id that is never reused (`runtime/workspaces.py`, stored in `<state>-workspaces.db`). What is kept for a customer is filed under it.
- **Connect GitHub.** A customer signed in with Google connects GitHub from their page; one signed in with GitHub already has. They choose repositories on GitHub's own page for the App.
- **Whose repository it is.** Quadrahelm asks GitHub as that person, and takes only repositories they administer and the App may use. The answer holds for 12 hours. It ends at once when an administrator removes the person or disconnects the App. When the customer uninstalls the App on GitHub, or takes a repository out of it, it ends within a minute. A repository belongs to one workspace at a time.
- **Agents.** They are off for a workspace until an administrator turns them on for that person, under **People** in the Control Centre. Removing someone turns them off again. Customers can't run agents yet: their QA page comes next.
- **Setup (AJ).** In the GitHub App's settings, add the callback URL `https://app.ledgerslab.ai/auth/github/callback` (the same one as for sign-in), and set "Where can this GitHub App be installed?" to "Any account". The host needs `LEDGERSLAB_APP_ID`, `LEDGERSLAB_APP_PRIVATE_KEY` and the App's slug, as for Projects. Keep the state on a persistent disk, or a deploy loses who signed up.

## Limitations

- On a host without a persistent disk (Render's free plan), the dashboard's
  ledger is lost on restart or redeploy. Controls are restored from the
  control issue, but past spend is shown again only when later runs resend it
  (the cumulative `caliber-agent` ledger does; single `project-dispatch` runs
  do not). A persistent disk removes this limitation.
- Free Render services sleep when idle and take about a minute to wake.
  A run's ingest step may wait for the wake-up; it never fails the run.
