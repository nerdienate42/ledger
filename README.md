# Ledger
An open-source personal budgeting app.
Python standard library + SQLite, no build step.

| | Production | Development |
|---|---|---|
| URL port | 8080 | 8081 |
| Code | /opt/ledger/prod -> releases/<tag> | /opt/ledger/dev (git) |
| Data | /var/lib/ledger-prod | /var/lib/ledger-dev |
| Service / user | ledger@prod / ledger-prod | ledger@dev / ledger-dev |

- Work only in dev. `systemctl restart ledger@dev` after changing server.py; static files are live.
- Release: commit, `git tag vX.Y`, `ledger-deploy vX.Y` (backs up the prod database to /var/backups/ledger, rolls back if unhealthy).
- Schema changes: append to MIGRATIONS in server.py.
- Reset dev sample data: `systemctl stop ledger@dev; rm /var/lib/ledger-dev/ledger.db*; systemctl start ledger@dev`
