# Backups and logs

## Backups

Ledger backs itself up every day, checks each copy, and keeps 30 days of them in `/var/lib/ledger/backups`. It also makes a copy before every update and before restoring a backup. Settings > Admin shows when the last one was made, and the Overview warns the administrator if they stop working.

- **Restore one**: `sudo ledger restore` lists them; `sudo ledger restore FILE` replaces all data with that backup, after saving the current data first. Everyone is signed out, and passwords and memberships return to how they were.
- **Keep a copy elsewhere.** Backups on the same disk don't survive losing the disk. Copy the backups folder somewhere else regularly, or set `LEDGER_BACKUP_DIR` to a mounted network share, such as a NAS.
- **How long they're kept**: `LEDGER_BACKUP_DAYS` (30 by default; 0 turns backups off).

Put these settings in `/etc/ledger/ledger.env`, then `sudo systemctl restart ledger`.

Backups contain everything in the database. Budgets with encryption on stay encrypted in them; ones without can be read by anyone with the file.

## Logs

Ledger writes to the system journal: `journalctl -u ledger` (add `-f` to follow along).

- **A line for each request**: method, path, status, time taken, size and the visitor's address. Never searches, what was sent, or cookies. Health checks are only logged when slow or failing.
- **Slow requests**: when a request takes longer than `LEDGER_SLOW` seconds (10 by default), what every part of Ledger is doing at that moment, so a stuck request shows what it's waiting for.
- **Receipt scans, notifications and backups**: how long they took and how they ended. Errors, with their full details.
- `LEDGER_LOG=slow` keeps only slow requests and errors; `LEDGER_LOG=off` turns the request log off.
