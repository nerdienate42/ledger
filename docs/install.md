# Installing Ledger

One script installs Ledger and everything it needs on a Debian 12+ or Ubuntu 22.04+ server, container or VM with systemd. Afterwards, the `ledger` command and Settings > Admin keep it up to date.

## Install

As root, or with sudo:

```sh
curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash
```

Then open the address it prints and **create the first account straight away**: the first account becomes the administrator.

The script:

1. installs Python 3, python3-cryptography, git, SQLite and Caddy from the system's packages;
2. creates a `ledger` system user;
3. downloads Ledger with git into /opt/ledger/app and checks out the newest release;
4. writes its settings to /etc/ledger/ledger.env (kept if it already exists);
5. keeps data in /var/lib/ledger, readable only by the `ledger` user, with daily backups in /var/lib/ledger/backups;
6. installs the `ledger` command, the `ledger` service, and a daily check for new releases;
7. sets up Caddy in front of Ledger, on port 80, or with HTTPS for your domain.

Running it again repairs the installation without touching data or settings.

### Options

Pass options after `bash -s --`:

```sh
curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash -s -- --domain budget.example.com
```

| Option | |
|---|---|
| `--domain NAME` | Your own domain. Caddy gets a certificate for it automatically; the domain must point at this server, and ports 80 and 443 must be reachable from the internet. |
| `--proxy-ip IP` | A proxy on another machine (Caddy, nginx, a router) sends traffic here. Ledger trusts it for visitors' addresses and HTTPS. See [reverse-proxy.md](reverse-proxy.md). |
| `--no-caddy` | Don't install Caddy. Ledger listens on port 8080 on all addresses, for your own proxy. Use with `--proxy-ip`. |
| `--channel beta` | Get beta releases as well, to try new versions before everyone else. The default is `main`. |
| `--version TAG` | Install a particular release, such as `v0.4.0`. |
| `--auto-update` | Install new releases by itself, once a day. Without it, the administrator is told and decides. |
| `--repo URL` | Install from another git repository, such as your own fork. |

Without `--domain` or `--proxy-ip`, Ledger is plain HTTP on port 80. That's fine to try it out at home, but passwords and budgets cross the network unencrypted; see [reverse-proxy.md](reverse-proxy.md) for HTTPS.

### While the repository is private

`curl` and `git clone` need access to a private repository. Until it's public, either copy install.sh to the server and pass `--repo` with an address this server can read (for example `git@github.com:nerdienate42/ledger.git` with a deploy key in root's ~/.ssh), or clone it yourself and run `sudo bash install.sh --repo <that address>`.

## Updates

Releases are git tags: `vX.Y.Z` on the main channel, plus `vX.Y.Z-beta.N` on the beta channel (see [release-policy.md](release-policy.md)). Once a day, the server checks for a newer one.

- **In the app**: Settings > Admin > Updates shows the version, the newest release and when it last checked. *Check now* and *Update to …* do what they say. The overview also tells the administrator when an update is available.
- **On the server**: `ledger status`, `sudo ledger check`, `sudo ledger update`.

An update backs up the database first (in /var/lib/ledger/backups, named `…-before-upgrade.db`), switches to the new release, restarts Ledger and waits for it to answer. If it doesn't start within 30 seconds, Ledger goes back to the previous release and the data as it was, and says so in Settings.

Other commands:

- `sudo ledger update v0.4.0` installs a particular release, including an older one. Going back past a release that changed the database may need the backup made before it.
- To change channel or turn on automatic updates, edit `LEDGER_CHANNEL` or `LEDGER_AUTO_UPDATE` in /etc/ledger/ledger.env.

The app itself never runs git or changes its own files. A request from Settings leaves a file in /var/lib/ledger; a systemd path unit notices it and runs `ledger requested` as root.

## Backups and passwords

- `sudo ledger restore` lists backups; `sudo ledger restore FILE` replaces all data with one, after saving the current data.
- `sudo ledger reset-password USERNAME` gives a temporary password, for accounts with encryption off.
- Backups are on the same disk as the data. Copy /var/lib/ledger/backups somewhere else too, or set `LEDGER_BACKUP_DIR` in /etc/ledger/ledger.env to a mounted network share.

## Settings

/etc/ledger/ledger.env holds Ledger's settings. After changing it: `sudo systemctl restart ledger`. If you change Caddy's settings in /etc/caddy, run `sudo systemctl restart caddy`.

## Uninstall

```sh
sudo systemctl disable --now ledger ledger-update.path ledger-check.timer
sudo rm /etc/systemd/system/ledger.service /etc/systemd/system/ledger-update.* /etc/systemd/system/ledger-check.*
sudo rm /usr/local/bin/ledger /etc/caddy/ledger.caddy
sudo rm -r /opt/ledger/app
```

Remove the `import ledger.caddy` line from /etc/caddy/Caddyfile (the original is saved as Caddyfile.before-ledger) and restart Caddy. Data and settings stay in /var/lib/ledger and /etc/ledger until you delete them yourself.
