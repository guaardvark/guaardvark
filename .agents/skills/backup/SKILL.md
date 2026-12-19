---
name: backup
description: >-
  Make, list, pin, download and restore Guaardvark backups, and read the automatic backup settings. Use when the user asks to back up before a risky change, an update or a cleanup, asks what backups exist or how much room they take, wants one kept from being pruned, or wants to restore from one.
---

# Backups with Guaardvark (REST)

`B=${GUAARDVARK_URL:-http://localhost:5000}`. Backups are zip files in the install's backup folder. Nothing is sent anywhere.

## Make one

```bash
curl -s -X POST $B/api/backups/create -H 'Content-Type: application/json' -d '{"type": "data", "name": "before-reindex"}'
```

- `type`: `data` (the database and the user's data; optional `components` to pick parts and `"include_plugins": true`), `full` (the default: data and the install), or `code_release` (the code alone).
- "Back everything up" means `full`. `data` is the quick one before a change to the data alone, such as a reindex or a bulk delete.
- `name` is a label put in the file name. The answer is `{"file": "<name>.zip"}`.
- A full backup can be hundreds of megabytes and takes a while. `GET $B/api/backups/settings` reports the disk: `free`, the `expected_backup_size`, and `ok` false when there is not room. Check it before a full backup and say the size.

`guaardvark backup create` does the same from a terminal.

## See and keep them

- `GET $B/api/backups` lists them: `name`, `size`, `modified`, `type` (`data`, `full`, `auto` for the daily one) and `pinned`.
- `POST $B/api/backups/<filename>/pin {"pinned": true}` keeps one from ever being pruned. Pin a backup the user made on purpose before a risky change; old automatic ones are pruned by the settings (`backup_keep_last`, `backup_max_age_days`, `backup_max_total_gb`).
- `GET $B/api/backups/<filename>/download` returns the zip, for a copy kept somewhere else on the user's own storage.

## Restore

`POST $B/api/backups/restore {"filename": "<name>.zip"}` **overwrites the current data with the backup's**. Everything made since that backup is gone.

Before any restore:
1. Say which backup, its date and type, and what will be lost.
2. Offer a fresh `data` backup of the current state first, and pin it.
3. Check `GET $B/api/jobs/active`; do not restore under a running job.
4. Restore only on the user's clear yes for that file ("put it back" names no file: say which one you mean and wait), then tell them a restart is theirs to do if the app says one is required (`restart_required` in `/api/health`).

## Rules

- A backup before a change is cheap: offer one before a reindex, a bulk delete, a restore or an update, and name the file you made.
- `DELETE $B/api/backups/<filename>` removes a backup for good. Never delete one to make room without the user choosing which.
- Do not change the automatic backup settings (`POST /api/backups/settings`) unasked; they are the user's retention policy.
- Report the file name and size of what was made. "Backup started" is not a backup: the call returns when the zip is written, so quote the name it returned.
