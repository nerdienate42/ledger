# Ledger
An open-source personal budgeting app. Python + SQLite, no build step.
Needs `python3-cryptography`, and Caddy for HTTPS.

| | Production | Development |
|---|---|---|
| HTTPS | https://HOST | https://HOST:8443 |
| HTTP (redirects unless HTTPS is optional) | http://HOST | http://HOST:8082 |
| App port (localhost only) | 8080 | 8081 |
| Code | /opt/ledger/prod -> releases/<tag> | /opt/ledger/dev (git) |
| Data | /var/lib/ledger-prod | /var/lib/ledger-dev |
| Service / user | ledger@prod / ledger-prod | ledger@dev / ledger-dev |

## Working on Ledger
1. Start a branch from `main`: `git switch -c short-name`. `main` always works.
2. Make the change, with tests. `systemctl restart ledger@dev` after changing server.py; static files are live.
3. Run `python3 -m unittest discover -s tests`.
4. Raise BUILD in server.py, add it to CHANGELOG.md, and commit. This is the build to review.
5. Once approved: `git switch main`, `git merge --no-ff short-name`, `git tag vVERSION-build.N`.
6. To release: `ledger-deploy --check TAG`, then `ledger-deploy TAG`. It refuses tags that aren't on `main` or fail their tests, backs up the production database to /var/backups/ledger, and rolls back if unhealthy.

### From build to public release (once Ledger is on GitHub)
1. Development: build and review, as above.
2. Production: deploy the approved build with `ledger-deploy` and use it for real for a while. Problems go back to step 1 as a new build, and the trial starts again.
3. GitHub: give the exact commit that passed its trial a plain tag, and publish only up to that commit. Nothing is published that hasn't run in production.

VERSION names the release being worked towards, so the published code is identical to what was tried. Use v0.1.1 for fixes, v0.2 for features. Ideas and known gaps are in TODO.md.

- Schema changes: append to MIGRATIONS in server.py.
- Reset dev: `systemctl stop ledger@dev; rm /var/lib/ledger-dev/ledger.db*; systemctl start ledger@dev`

## Receipt scanning
Optional. The administrator enters an Ollama address in Settings and picks a vision model to read photos, and optionally another model to choose categories. Photos go from the browser to Ledger to Ollama, and are erased after 14 days; the items stay. Without Ollama, receipts can be entered by hand. Nothing is saved until someone reviews it.

Tested with made-up receipts and pumps: qwen3.5:9b to read, ministral-3:8b to choose categories, and qwen3.5:9b as the second opinion worked best. With a second opinion, items are only filled in where both models agree. Ollama must accept connections from this server (OLLAMA_HOST=0.0.0.0).

Settings can ask Ollama to download models. It only does so when the administrator presses Install.

## Sessions and alerts
A sign-in lasts 30 days at most, and ends sooner if the device isn't used for 14 days. A long-lived cookie with a random id marks each browser, so the first sign-in from a new one can trigger a security alert; only its hash is stored.

## Two-factor sign-in
Optional per person (Settings > General), or required for everyone (Settings > Admin). The secret and backup codes are sealed with the account's data key. A recovery code also turns it off; the administrator can turn it off for someone, but still can't sign in as them. After 10 failed sign-ins in a day, an account makes each further try wait, doubling from a minute up to an hour, wherever it comes from. The QR code is drawn by qrcode-generator 1.4.4 (MIT).

## Notifications
Optional, per device, in Settings > General. They use Web Push, so the page must be HTTPS with a certificate the device trusts (your own domain, or Ledger's certificate installed on the device), and this server needs to reach the internet. On iPhones and iPads, Ledger must be added to the home screen. Messages are encrypted for the device; Apple, Google, Mozilla or Microsoft carry them without being able to read them, but can see that a message was sent and from which internet address.

## Backups
Ledger backs itself up every day, checks each copy, and keeps 30 days in a `backups` folder beside the database (/var/lib/ledger-prod/backups). It also makes a copy before upgrading the database or restoring. Settings shows the status, and warns the administrator if backups stop.

- `ledger-restore prod` lists backups; `ledger-restore prod FILE` restores one, after saving the current data. Everyone is signed out, and passwords and memberships return to how they were.
- LEDGER_BACKUP_DIR moves them, for example to a mounted NAS; LEDGER_BACKUP_DAYS changes how long they're kept (0 turns them off). Set these in /etc/ledger/prod.env.
- Backups on the same disk don't survive losing the disk, so keep a copy elsewhere.
- Deleted transactions, recurring items and shared budgets can be restored in the app for 30 days, then are erased.
- Data from deleted accounts stays in backups until they expire. Unencrypted accounts can be read from a backup.

## Security
- Caddy (ops/*.caddy, ops/Caddyfile -> /etc/caddy/; production's file is only replaced by ledger-deploy) terminates HTTPS with a private CA in /etc/ledger/ca, name-constrained to this server. Devices can fetch the public certificate from http://HOST/ledger-ca.crt. The server's address appears in ops/Caddyfile and the CA's name constraints.
- Each account has a random AES-256-GCM data key, wrapped by password and recovery code (scrypt) and by session tokens. Amounts, dates, notes, categories, payment accounts, receipts and settings are encrypted; names, usernames and the month of each transaction are not.
- No one can reset a password without the recovery code.
- HTTPS is off by default and can be required at first setup or in Settings. Plain-HTTP sessions use a separate cookie and are revoked when HTTPS becomes required.
- Encryption is each person's choice (off by default). When off, the data key is stored beside the data, so treat the database as readable. Turning it back on doesn't protect older backups.
- `ledger-reset-password prod NAME` resets an account that has encryption off.

## Behind another reverse proxy
Create /etc/ledger/proxy.env, then `systemctl restart caddy ledger@prod ledger@dev`:

    LEDGER_DOMAIN=budget.example.com
    LEDGER_PROXY_IP=192.168.1.10

Point the proxy at http://HOST:80, for example `reverse_proxy 192.168.1.16:80`.

- A shared budget has its own key, handed over inside the invitation link. Removing a member ends their access through the app, but does not change the key.

## License
AGPL-3.0-only, see LICENSE. Anyone who runs a modified version for others must offer them its source; Settings links to /source.tar.gz, which is built from the running code.
