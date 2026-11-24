# Ledger
An open-source personal budgeting app. Python + SQLite, no build step.
Needs `python3-cryptography`, and Caddy for HTTPS.

| | Production | Development |
|---|---|---|
| URL | https://HOST (port 80 redirects) | https://HOST:8443 |
| App port (localhost only) | 8080 | 8081 |
| Code | /opt/ledger/prod -> releases/<tag> | /opt/ledger/dev (git) |
| Data | /var/lib/ledger-prod | /var/lib/ledger-dev |
| Service / user | ledger@prod / ledger-prod | ledger@dev / ledger-dev |

- Work only in dev. `systemctl restart ledger@dev` after changing server.py; static files are live.
- Release: commit, `git tag vX.Y`, `ledger-deploy vX.Y` (backs up the prod database to /var/backups/ledger, rolls back if unhealthy).
- Schema changes: append to MIGRATIONS in server.py.
- Reset dev: `systemctl stop ledger@dev; rm /var/lib/ledger-dev/ledger.db*; systemctl start ledger@dev`

## Security
- Caddy (ops/Caddyfile -> /etc/caddy/Caddyfile) terminates HTTPS with a private CA in /etc/ledger/ca, name-constrained to this server. Devices can fetch the public certificate from http://HOST/ledger-ca.crt. The server's address appears in ops/Caddyfile and the CA's name constraints.
- Each account has a random AES-256-GCM data key, wrapped by password and recovery code (scrypt) and by session tokens. Amounts, dates, notes, categories and settings are encrypted; usernames and the month of each transaction are not.
- No one can reset a password without the recovery code.
