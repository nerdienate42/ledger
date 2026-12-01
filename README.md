# Ledger
An open-source personal budgeting app. Python + SQLite, no build step.
Needs `python3-cryptography`. For HTTPS, a reverse proxy such as Caddy.

## Install
On a Debian 12+ or Ubuntu 22.04+ server:

```sh
curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash
```

Then open the address it prints (port 8080) and create the first account, which becomes the administrator (it asks for the setup code the installer prints). Updates come from Settings > Admin or `sudo ledger update`, following main or beta releases. Ledger doesn't install a proxy; for HTTPS, put your own in front, such as Caddy ([docs/reverse-proxy.md](docs/reverse-proxy.md)). Options are in [docs/install.md](docs/install.md).

## This server
The development server runs two instances side by side, set up by hand rather than with install.sh. Each serves plain HTTP itself; HTTPS for production comes from the owner's reverse proxy on another machine, which points at port 80.

| | Production | Development |
|---|---|---|
| Address | http://HOST (port 80), and the domain through the owner's proxy | http://HOST:8082 |
| Settings | /etc/ledger/ledger.env | /etc/ledger/ledger-dev.env |
| Code | /opt/ledger/prod -> releases/<tag> | /opt/ledger/dev (git) |
| Data | /var/lib/ledger-prod | /var/lib/ledger-dev |
| Service / user | ledger@prod / ledger-prod | ledger@dev / ledger-dev |

## Working on Ledger
Changes move from `development` (the development instance) to `beta` (production here) to `main` (published). See [docs/release-policy.md](docs/release-policy.md) for branches, version numbers and fixes.

- Work happens in /opt/ledger/dev, normally on `development` or a feature branch from it. `systemctl restart ledger@dev` after changing server.py; static files are live. The development instance runs whatever is checked out there.
- Tests: `python3 -m unittest discover -s tests`.
- Release to production: `ledger-deploy --check TAG`, then `ledger-deploy TAG`, for a `vX.Y.Z-beta.N` tag on `beta`.
- Promote to main (the owner's decision): `ledger-promote TAG`.
- The commands are installed from ops/ with `sudo ops/install-tools`, so a branch checked out for development never changes how releases work.
- Schema changes: append to MIGRATIONS in server.py.
- Reset dev: `systemctl stop ledger@dev; rm /var/lib/ledger-dev/ledger.db*; systemctl start ledger@dev`

## Receipt scanning
Optional. The administrator chooses an AI in Settings: an Ollama server on the network (enter its address), or an online service: Google Gemini, OpenAI, or any other that accepts OpenAI's requests (paste an API key). Then they pick a vision model to read photos, and optionally another model to choose categories. Photos go from the browser to Ledger to that AI, and are erased after 60 days; the items stay. Without one, receipts can be entered by hand. Nothing is saved until someone reviews it.

With an online service, receipt photos, their items and category names leave your network, for every account, including encrypted ones; Settings says so before connecting. Gemini's free tier (a key from aistudio.google.com/apikey) is enough for a household, but Google may use free-tier requests to improve its products. The key is kept in Ledger's database and is never sent back to a browser.

Tested with made-up receipts and pumps: qwen3.5:9b to read, ministral-3:8b to choose categories, and qwen3.5:9b as the second opinion worked best. With a second opinion, items are only filled in where both models agree. Ollama must accept connections from this server (OLLAMA_HOST=0.0.0.0).

Settings can ask Ollama to download models. It only does so when the administrator presses Install.

Screenshots of online orders work too: an order's page on a website or in an app, or a confirmation email. Ledger records the site (such as Amazon) as the store and the day the order was placed, and leaves out recommended products, refunded items and anything listed only as savings. A screenshot of several orders, such as an order history, is turned away; scan one order at a time. Long screenshots are sent in overlapping pieces, because vision models misread or fail on very tall images. Where part of an order was paid with a gift card, store credit or points, the review screen asks whether that part counts as spending, starting with each person's last choice.

## Sessions and alerts
A sign-in lasts 30 days at most, and ends sooner if the device isn't used for 14 days. A long-lived cookie with a random id marks each browser, so the first sign-in from a new one can trigger a security alert; only its hash is stored.

## App lock
Optional per device, in Settings > General: ask for Face ID, Touch ID or the password every time Ledger opens, or after 1, 5 or 15 minutes away. The server enforces it: a locked device gets no budget data, however the page is reloaded, until it unlocks with one of the account's passkeys or the password. When Ledger is put away with "every time" on, the page is covered at once, so the phone's app switcher doesn't show it. The last-active times are kept in memory, so after a restart every device with app lock starts locked.

## Two-factor sign-in
Optional per person (Settings > General), or required for everyone (Settings > Admin). The secret and backup codes are sealed with the account's data key. A recovery code also turns it off; the administrator can turn it off for someone, but still can't sign in as them. After 10 failed sign-ins in a day, an account makes each further try wait, doubling from a minute up to an hour, wherever it comes from. The QR code is drawn by qrcode-generator 1.4.4 (MIT).

## Passkeys (Face ID and Touch ID)
Optional per person, in Settings > General. A passkey signs in without the password: Face ID, Touch ID, Windows Hello, an Android screen lock or a security key confirms it's you, so it counts as two factors and no authenticator code is asked for. They're saved in the device's password manager (iCloud Keychain on Apple devices), so they reach a person's other devices too.

- Passkeys belong to a web address, so Ledger must be opened at its domain name with HTTPS, such as https://ledger.example.com. They don't work at an IP address, and one made at one address doesn't work at another.
- For accounts with encryption on, the passkey also unlocks the data, using the WebAuthn PRF extension: the passkey gives Ledger a secret, which seals a copy of the account's data key. That needs iOS or iPadOS 18, a current Mac, or a recent Chrome or password manager; elsewhere Ledger says it can't, and the password still works. Turning encryption on removes passkeys that can't unlock.
- Only the public key is stored, and the sealed data key for encrypted accounts. No attestation is checked, so any passkey provider works.
- Adding one needs the current password, and sends a security alert. Removing one in Ledger doesn't delete it from the device's passwords.

## Notifications
Optional, per device, in Settings > General. They use Web Push, so the page must be HTTPS with a certificate the device trusts (your own domain, or Ledger's certificate installed on the device), and this server needs to reach the internet. On iPhones and iPads, Ledger must be added to the home screen. Messages are encrypted for the device; Apple, Google, Mozilla or Microsoft carry them without being able to read them, but can see that a message was sent and from which internet address.

## Backups
Ledger backs itself up every day, checks each copy, and keeps 30 days in a `backups` folder beside the database (/var/lib/ledger-prod/backups). It also makes a copy before upgrading the database or restoring. Settings shows the status, and warns the administrator if backups stop.

- `ledger-restore prod` lists backups; `ledger-restore prod FILE` restores one, after saving the current data. Everyone is signed out, and passwords and memberships return to how they were.
- LEDGER_BACKUP_DIR moves them, for example to a mounted NAS; LEDGER_BACKUP_DAYS changes how long they're kept (0 turns them off). Set these in /etc/ledger/ledger.env.
- Backups on the same disk don't survive losing the disk, so keep a copy elsewhere.
- Deleted transactions, recurring items and shared budgets can be restored in the app for 30 days, then are erased.
- Data from deleted accounts stays in backups until they expire. Unencrypted accounts can be read from a backup.

## Security
- No proxy is bundled, and none is needed: Ledger serves plain HTTP itself. For HTTPS, put a reverse proxy in front (docs/reverse-proxy.md); Ledger only believes forwarded addresses and HTTPS from a proxy on the same machine or at LEDGER_PROXY_IP.
- LEDGER_PROXY_ONLY=1 makes Ledger answer only its proxy (and its own machine), and LEDGER_PROXY_SECRET has the proxy prove itself with a header too (docs/reverse-proxy.md). Ledger won't start with settings that would lock everyone out.
- Cookies ignore ports, so two instances at one address see each other's cookies; each only reads its own names (ledger-prod, ledger-dev). A separate domain name per instance keeps them fully apart.
- Each account has a random AES-256-GCM data key, wrapped by password and recovery code (scrypt) and by session tokens. Amounts, dates, notes, categories, payment accounts, receipts and settings are encrypted; names, usernames and the month of each transaction are not.
- No one can reset a password without the recovery code.
- A shared budget has its own key, handed over inside the invitation link. Removing a member ends their access through the app, but does not change the key.
- HTTPS is off by default and can be required at first setup or in Settings. Plain-HTTP sessions use a separate cookie and are revoked when HTTPS becomes required.
- Encryption is each person's choice (off by default). When off, the data key is stored beside the data, so treat the database as readable. Turning it back on doesn't protect older backups.
- `ledger-reset-password prod NAME` resets an account that has encryption off.

## Logs
Ledger writes to the system journal: `journalctl -u ledger@prod` here, or `journalctl -u ledger` on installed servers.

- A line per request: method, path, status, time taken, size and the visitor's address. Never query strings (which hold searches), request bodies or cookies. Health checks are only logged when slow or failing.
- When a request takes longer than LEDGER_SLOW seconds (10 by default), what every thread is doing at that moment, so a stuck request shows what it's waiting for.
- Receipt scans, notifications and backups: how long they took and how they ended. Errors with their full details.
- LEDGER_LOG=slow keeps only slow requests and errors; LEDGER_LOG=off turns this log off.

## Behind your own domain
To reach Ledger at your own domain through Caddy, nginx or Cloudflare, see [docs/reverse-proxy.md](docs/reverse-proxy.md). In short: point the proxy at port 80, put the domain and the proxy's address in /etc/ledger/ledger.env, and restart.

## License
AGPL-3.0-only, see LICENSE. Anyone who runs a modified version for others must offer them its source; Settings links to /source.tar.gz, which is built from the running code.
