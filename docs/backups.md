# Backups and restoring

A hosted Quadrahelm keeps its records in one folder on one disk: spending and agent runs, controls, people and
workspaces, missions, GitHub connections, and what it has been told to remember. [`runtime/backup.py`](../runtime/backup.py)
copies all of it once a day and proves each copy by restoring it. Tests: `tests/test_backup.py`.

## What protects what

| If this happens | What brings the data back |
|---|---|
| A bad change, a mistake or a damaged file | The daily backups in `backups` beside the ledger: the newest of each of the last 7 days, and of each of the last 4 weeks |
| The disk is lost | Render's own daily snapshot of the disk, kept 7 days in the same region. Render says not to use one to restore a database, because the copy may be taken in the middle of a write |
| The Render account or region is lost | Only a copy kept elsewhere. **Off until it is set up** (below) |

Not in a backup: the settings and secrets in Render's environment, and what lives on GitHub (code, issues, signed
journals). Keep the secrets in a password manager.

## What happens each day

1. Every database is copied with SQLite's own backup, which gives a whole copy while it is in use. `.json` files are copied
   too. Anything else in the folder is listed as not included. A folder or database that can't be read, or is damaged, fails
   the backup.
2. **Practice restore.** The backup is unpacked into an empty folder. Every file is compared with its checksum, SQLite checks
   every database, and the rows of every table are counted again. A backup that fails is deleted and reported.
3. Where storage elsewhere is set up, the backup is encrypted on the host and sent there. It is then fetched back, decrypted
   and put through the same practice restore.

A failure is tried again every hour. The databases are copied one after another, so they can differ by the seconds in between.
Up to a day of changes is lost in a restore.

**Where to see it:** the Control Centre (`/admin`), under **Backups**. To be told outside it, set
`LEDGERSLAB_WATCHDOG_TOWER_URL` (such as `https://app.ledgerslab.ai`) on the [watchdog](watchdog.md). It reads `/healthz`, which
gives the times of the last backups without sign-in, and nothing about what is in them.

## How long deleted things stay in a backup

**Up to 35 days.** A conversation, memory or person deleted in Quadrahelm stays in the backups made before that:

- On the host, none is kept past its 28th day. What a restore set aside goes then too.
- Render's snapshots of the disk hold those backups for up to 7 days more.
- Elsewhere, the bucket's rule deletes copies after 34 days (below), which the store may take a day to do.

One exception: the newest backup is kept until there is a newer one, so the time is longer if backups have stopped working.
That is reported as a problem.

Backups on the host are as readable as the live databases beside them: Render encrypts the disk, and only the service's own
account can open the files. Copies sent elsewhere are encrypted before they leave.

Backups are off when the ledger is in a temporary folder, as on staging.

## Restoring

In the service's **Shell** in Render:

```
python -m runtime --state /var/data/ledger.db backup list
python -m runtime --state /var/data/ledger.db backup check quadrahelm-20270102T030000Z.tar.gz     # changes nothing
python -m runtime --state /var/data/ledger.db backup restore quadrahelm-20270102T030000Z.tar.gz
```

Then restart the service. The backup is checked once more and put in place before anything opens. If it fails that check,
nothing changes. What it replaces is moved to `backups/before-restore-<time>` and removed after 27 days. If the restart is cut short, the next one finishes the restore.

After a restore:

- **Check People.** Anyone removed since the backup has their access back.
- **Deleted things are back.** Conversations, memories and anything else that people deleted since the backup return. Tell them,
  and delete those again.
- **Controls stay as they are now.** Old controls are never put over newer ones, because that could switch off a kill switch.
  Those from the backup are kept as `backups/controls-in-backup-<time>.db`.
- Spending since the backup is missing from the ledger, so budgets count less than was spent.

**On a new disk**, with the storage settings below in place: `backup list`, then `backup fetch <name>` for the newest name
under `elsewhere`, then `backup restore` as above. Do both the same day if the copy is more than 27 days old, or the daily
tidy-up removes it.

`backup run` makes a backup at once, for example before a risky change.

## Setting up storage elsewhere

Any S3-compatible storage works. An administrator does this; no code does.

1. Make a private bucket used for nothing else, away from Render.
2. Protect the copies in the bucket's own settings: a lock that stops anyone deleting a copy for 30 days, and a rule that
   deletes copies after 34. Quadrahelm never deletes one.
3. Make a key that can read and write objects in that bucket only.
4. Make the backup key: 32 or more random characters. **Save it in a password manager before anything else. Without it the
   copies can't be opened, by anyone.**
5. Set these in Render on the Tower, and restart it. Half a set-up is reported as a failure.

| Name | Kind | Value |
|---|---|---|
| `LEDGERSLAB_BACKUP_S3_ENDPOINT` | setting | the storage's `https://` address, without the bucket |
| `LEDGERSLAB_BACKUP_S3_BUCKET` | setting | the bucket's name |
| `LEDGERSLAB_BACKUP_S3_REGION` | setting | the region, as the store names it; `auto` if not set |
| `LEDGERSLAB_BACKUP_S3_KEY_ID` | setting | the key's ID |
| `LEDGERSLAB_BACKUP_S3_SECRET` | secret | the key's secret |
| `LEDGERSLAB_BACKUP_KEY` | secret | the backup key from step 4 |

Changing the backup key does not re-encrypt earlier copies: keep the old key as long as they are kept.
