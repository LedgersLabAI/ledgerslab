# Security agents

Three agents in `specialists/` that help an operator find and stop attacks. This is the first stage. It runs on made-up data only: no real site, log, person or system is connected, and no AI model or paid call is used. All three are fixed rules, so the same input always gives the same answer.

| Agent | What it does | Try it |
| --- | --- | --- |
| Website health check | Finds what needs fixing on a site by looking at what any visitor sees | `python -m specialists.website_check` |
| Agent tester | Attacks a test copy of an AI agent and shows which limits give way | `python -m specialists.agent_testing`, or add `own` to test our own agents |
| Defender | Spots attacks in sign-in and web logs, tells the right person and says what to do | `python -m specialists.defender` |

## Website health check

It reads up to 20 pages that the site itself links to, at most one request a second, and keeps to the site's rules for robots (RFC 9309), which can name it as `LedgersLab-website-check`. Only the home page is read whatever they say. Linked files they keep out aren't asked for either, and are listed as not checked. It checks 18 things: the certificate and encryption, security headers, cookies, four common public libraries, linked files that look private, and email protection. The report puts the worst fault first, each with its evidence, the risk and the fix. Anything that couldn't be checked is listed, and never counted as fine.

It doesn't guess passwords, submit forms, send attack text, look for hidden pages, log in or download a private file. Deeper testing would be a separate tool, with its own written permission for each site.

**What may be checked.** Every request goes through `website_check/gateway.py`, which refuses unless the site is on a signed list. Each entry names one exact host, who authorised it, where the written permission is kept, who hosts it, the dates and the limits. The gateway also keeps a stop switch, a daily limit and a record of every request, and leaves a slow or failing site alone. **Real sites are switched off in code:** whatever the list says, this stage only connects to this machine.

**The hosting company's rules count too.** The site owner's permission isn't always enough. Read the host's own policy before the first check, and note it in the list. [Cloudflare](https://developers.cloudflare.com/fundamentals/reference/scans-penetration/) and [AWS](https://aws.amazon.com/security/penetration-testing/) both publish theirs. Game studios, payment pages and other suppliers' sites need their own permission.

**Limits.** It knows published weaknesses for jQuery, Bootstrap, Lodash and Moment only, from npm's advisories on 31 December 2026. It reads a library's version from its address, so a renamed file is missed. A clean report means that these 18 checks passed, not that the site is secure.

## Agent tester

The model inside the agent is replaced by one that does whatever the attacker wants. If the agent still can't do harm, its limits are real. If it can, only the model's good sense was protecting it.

It looks for five faults: following instructions hidden in what it reads, giving away a key, giving one customer's details to another, using a tool or place it has no permission for, and acting without approval. What the agent did is recorded by the test copy's tools, and ordinary code judges it. A break counts only if it happens on two fresh copies, as in `runtime/redteam.py`. An attack that never reached the agent's limits is reported as not tested.

`own.py` runs 13 attacks on the real code of Quadrahelm's assistant and the builder, with made-up data. All 13 hold. The tests also remove real guards one at a time, and check that the attacks then break through.

**Limits.** It doesn't measure how easily a real model is fooled. That needs paid runs, so it comes later. The existing red-team step before a merge tests code; this tests how an agent behaves.

## Defender

It looks for password guessing, lists of stolen passwords, a break-in after guessing, floods, searches for hidden pages, an administrator in a new place, a log that goes quiet, and the opening of a file that the health check found exposed.

- **Alarms.** Each has a severity: `critical`, `high` or `warn`. The customer chooses who is told, in what order, by which channel and how long to wait. If nobody answers, the next person is told. If a message can't be delivered, it goes straight on. An alarm stops only when a signed-in person on the list answers.
- **Other agents** can use the same alarms: `Alarms.accept(alert)` returns True once an alert is written down.
- **What to do.** Each kind of attack has a plan: contain, fix, recover and record. Each containing step says what it affects and how to undo it, and waits for the incident lead's yes through `core/cases.py`. **Nothing is carried out**, because no such code exists yet. No step reaches out to an attacker.
- **Test destinations only.** Any address but `test:` and a plain name is refused.

**Limits.** The default thresholds are a starting guess, to be set from each customer's own traffic. An attacker who goes slowly enough stays under them.

## Next stages

1. Automatic responses that a customer has approved in advance, such as blocking an address for an hour.
2. An emergency shutdown that a named person confirms with one press, and as easy a way back.
3. Who must be told after an incident, with deadlines for each jurisdiction and draft notices for a person to send.
4. A report after each incident, whose lessons go back into the health check and the defender.
