# Installing Ledger

One script installs Ledger and everything it needs on a Debian 12+ or Ubuntu 22.04+ server, container or VM with systemd. Afterwards, Settings > Admin and the `ledger` command keep it up to date, from the main or beta releases.

## Install

As root, or with sudo:

```sh
curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash
```

Then open the address it prints and create the first account, which becomes the administrator. It asks for the **setup code** the installer prints, so nobody else can claim a new server; `sudo ledger setup-code` shows it again.

The script:

1. installs Python 3, python3-cryptography, git, SQLite and curl from the system's packages;
2. creates a `ledger` system user;
3. downloads Ledger with git into /opt/ledger/app and checks out the newest release;
4. writes its settings to /etc/ledger/ledger.env (kept if it already exists);
5. keeps data in /var/lib/ledger, readable only by the `ledger` user, with daily backups in /var/lib/ledger/backups;
6. installs the `ledger` command, the `ledger` service, and a daily check for new releases;
7. starts Ledger on port 8080: `http://<server address>:8080`.

It doesn't install a web server or proxy. Ledger works by itself over plain HTTP, which is fine to try it out at home; but passwords and budgets then cross your network unencrypted, and phone notifications need HTTPS. For HTTPS, put a proxy you choose in front of it, such as Caddy on the same machine: see [reverse-proxy.md](reverse-proxy.md).

Running it again repairs the installation without touching data or settings.

### Options

Pass options after `bash -s --`:

```sh
curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash -s -- --channel beta
```

| Option | |
|---|---|
| `--port N` | Listen on another port instead of 8080. Ports below 1024, such as 80, work too. |
| `--bind ADDR` | Listen on one address only, such as `127.0.0.1` when your proxy runs on the same machine. |
| `--domain NAME` | The name people use to reach Ledger through your proxy, such as `budget.example.com` (comma separate several). The server's own name and IP addresses always work. |
| `--proxy-ip IP` | Your proxy's address, if it's on another machine. Ledger trusts it for visitors' addresses and HTTPS. See [reverse-proxy.md](reverse-proxy.md). |
| `--proxy-only` | Only answer the proxy at `--proxy-ip`: visits straight to this server's address are pointed to the web address instead. See [reverse-proxy.md](reverse-proxy.md#only-through-the-proxy). |
| `--channel beta` | Follow beta releases, to get new versions before everyone else. The default is `main`. The administrator can change this later. |
| `--version TAG` | Install a particular release, such as `v0.4.0`. |
| `--auto-update` | Install new releases by itself, once a day. Without it, the administrator is told and decides. |
| `--repo URL` | Install from another git repository, such as your own fork. |

These are written to /etc/ledger/ledger.env. Re-running the script keeps that file, so change it there afterwards.

### While the repository is private

`curl` and `git clone` need access to a private repository. Until it's public, either copy install.sh to the server and pass `--repo` with an address this server can read (for example `git@github.com:nerdienate42/ledger.git` with a deploy key in root's ~/.ssh), or clone it yourself and run `sudo bash install.sh --repo <that address>`.

## Updates

Releases are git tags: `vX.Y.Z` on the main channel, plus `vX.Y.Z-beta.N` on the beta channel (see [release-policy.md](release-policy.md)). Once a day, the server checks for a newer one.

- **In the app**: Settings > Admin > Updates shows the version, the newest release and when it last checked. *Check now* and *Update to …* do what they say. The overview also tells the administrator when an update is available.
- **On the server**: `ledger status`, `sudo ledger check`, `sudo ledger update`.

### Main or beta
Every release runs as a beta first (`v0.4.0-beta.1`, `-beta.2`, …) and later becomes a main release (`v0.4.0`). The administrator chooses which to follow in Settings > Admin > Updates > Channel, or with `sudo ledger channel beta` / `sudo ledger channel main`.

Changing the channel installs nothing: it changes which release is offered as the next update. Going from beta back to main keeps the beta you have until main has a newer release, then follows main from there.

An update backs up the database first (in /var/lib/ledger/backups, named `…-before-upgrade.db`), switches to the new release, restarts Ledger and waits for it to answer. If it doesn't start within 30 seconds, Ledger goes back to the previous release and the data as it was, and says so in Settings.

Other commands:

- `sudo ledger update v0.4.0` installs a particular release, including an older one. Going back past a release that changed the database may need the backup made before it.
- To turn on automatic updates, set `LEDGER_AUTO_UPDATE=1` in /etc/ledger/ledger.env. They follow the chosen channel.

The app itself never runs git or changes its own files. A request from Settings leaves a file in /var/lib/ledger; a systemd path unit notices it and runs `ledger requested` as root.

## Backups and passwords

- `sudo ledger restore` lists backups; `sudo ledger restore FILE` replaces all data with one, after saving the current data.
- `sudo ledger reset-password USERNAME` gives a temporary password, for accounts with encryption off.
- `sudo ledger setup-code` shows the code that creating the first account needs.
- Backups are on the same disk as the data. Copy /var/lib/ledger/backups somewhere else too, or set `LEDGER_BACKUP_DIR` in /etc/ledger/ledger.env to a mounted network share.

## Settings

/etc/ledger/ledger.env holds Ledger's settings. After changing it: `sudo systemctl restart ledger`.

## Uninstall

```sh
sudo systemctl disable --now ledger ledger-update.path ledger-check.timer
sudo rm /etc/systemd/system/ledger.service /etc/systemd/system/ledger-update.* /etc/systemd/system/ledger-check.*
sudo rm /usr/local/bin/ledger
sudo rm -r /opt/ledger/app
```

Data and settings stay in /var/lib/ledger and /etc/ledger until you delete them yourself. If you set up a proxy for Ledger, remove it from the proxy's settings too.
