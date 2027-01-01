# GitHub and hosting audit, 31 December 2026

A read-only audit of this repository and its hosting, requested by AJ. It records what was found between 12:47 and 12:53 UTC;
nothing was merged, deployed or changed. This repository is public, so hosting and security settings are left out here and
recorded privately.

- **Code audited:** `main` at `760a4a2f`, `staging` at `71041fd0`.

## Findings

- **Automatic QA was not running.** It had refused every run since about 09:10 UTC, because a repository setting it requires was not
  in place. The administrator has the details.
- **Live:** the release in #389, deployed at 09:12 UTC. Staging was deployed at 12:26 UTC.
- **On staging, not live:** the new Quadrahelm design, wallet screening and QA changes, all in release #400.
- **#400 was on hold** for the intro music found on staging. The fix, #401, had passed its tests and could merge.
- **#383 and #387 were waiting for QA.** #387 also had a conflict.
- **Pull requests:** 255 in total, 227 merged, 10 open, 6 of them drafts.
- **Issues:** 77 open.
- **Branches:** 206, most of them finished work.

## Not checked

- The live sites were not opened, because the audit's environment blocks them. Their state comes from the hosting provider.
- GitHub did not allow reading secret-scanning alerts.
