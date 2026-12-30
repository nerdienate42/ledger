# Working on Ledger

Ledger is Python 3 and SQLite on the server, and plain JavaScript and CSS in the browser, with no build step. The server needs only `python3-cryptography` beyond the standard library.

- `server.py`: the web server, the API and the database. `receipts.py` reads receipts with Ollama or an online AI, `passkeys.py`, `twofactor.py` and `push.py` do what they say.
- `static/`: the app itself (`app.js`, `app.css`, `index.html`).
- `install.sh` and `ops/ledger`: the installer and the `ledger` command.
- `tests/`: run them all with `python3 -m unittest discover -s tests`.

To try it locally:

```sh
LEDGER_ENV=dev LEDGER_PORT=8082 LEDGER_DB=/tmp/ledger.db python3 server.py
```

Then open http://localhost:8082. Database changes are made by appending to `MIGRATIONS` in server.py; a released migration is never edited.

## Branches and releases

Changes move from `development` to `beta` to `main`. See [release-policy.md](release-policy.md) for branches, version numbers and fixes.

## The maintainer's server

The server Ledger is developed on runs two instances side by side, set up by hand rather than with install.sh. Each serves plain HTTP itself; HTTPS for production comes from a reverse proxy on another machine, which points at port 80.

| | Production | Development |
|---|---|---|
| Address | http://HOST (port 80), and the domain through the proxy | http://HOST:8082 |
| Settings | /etc/ledger/ledger.env | /etc/ledger/ledger-dev.env |
| Code | /opt/ledger/prod -> releases/<tag> | /opt/ledger/dev (git) |
| Data | /var/lib/ledger-prod | /var/lib/ledger-dev |
| Service / user | ledger@prod / ledger-prod | ledger@dev / ledger-dev |

- Work happens in /opt/ledger/dev, normally on `development` or a feature branch from it. `systemctl restart ledger@dev` after changing server.py; static files are live. The development instance runs whatever is checked out there.
- Release to production: `ledger-deploy --check TAG`, then `ledger-deploy TAG`, for a `vX.Y.Z-beta.N` tag on `beta`.
- Promote to main (the owner's decision): `ledger-promote TAG`.
- These commands are installed from ops/ with `sudo ops/install-tools`, so a branch checked out for development never changes how releases work.
- Backups: `ledger-restore prod` lists them, `ledger-restore prod FILE` restores one. `ledger-reset-password prod NAME` resets an account that has encryption off. Logs: `journalctl -u ledger@prod`.
- Reset dev: `systemctl stop ledger@dev; rm /var/lib/ledger-dev/ledger.db*; systemctl start ledger@dev`
