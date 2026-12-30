#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
#
# Install Ledger on a Debian 12+ or Ubuntu 22.04+ server:
#   curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash
# With options (sudo bash -s -- --help to list them):
#   curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash -s -- --channel beta
#
# Ledger answers plain HTTP on port 8080. For HTTPS, put your own proxy (Caddy, nginx...) in front: docs/reverse-proxy.md.
#
# Afterwards, `ledger` manages it: sudo ledger status, sudo ledger update. Re-running this script repairs settings
# without touching data.
set -euo pipefail

REPO=https://github.com/nerdienate42/ledger.git
CHANNEL=main
VERSION_WANTED=""
DOMAIN=""
PROXY_IP=""
PROXY_ONLY=0
PORT=8080
BIND=0.0.0.0
AUTO=0
# Only for testing the installer itself: put everything under a folder, and skip packages and services.
P=${LEDGER_PREFIX:-}
SKIP=${LEDGER_INSTALL_TEST:-0}
APPUSER=${LEDGER_INSTALL_USER:-ledger}

usage() {
	cat <<'EOF'
Install Ledger, a personal budgeting app.

Ledger answers plain HTTP on port 8080. For HTTPS, put your own proxy in front of it (Caddy, nginx,
a router): see docs/reverse-proxy.md.

  --port N          Listen on another port (default 8080). Ports below 1024, such as 80, work too.
  --bind ADDR       Listen on one address only, such as 127.0.0.1 when your proxy runs on this machine.
  --domain NAME     The name people use to reach Ledger through your proxy, such as budget.example.com.
                    Comma separate several. This machine's own name always works.
  --proxy-ip IP     Your proxy's address, if it's on another machine; Ledger trusts what it forwards.
  --proxy-only      Only answer the proxy at --proxy-ip: visits straight to this server's address are sent
                    to the web address instead.
  --channel NAME    main (default) or beta, for testing new versions before everyone else.
  --version TAG     Install a particular release, such as v0.4.0.
  --auto-update     Install new releases by itself, once a day. Otherwise the administrator is told about
                    them, and updates from Settings > Admin or with: sudo ledger update
  --repo URL        Where to get Ledger from (default: the official repository).
EOF
}

while [ $# -gt 0 ]; do
	case $1 in
		--domain) DOMAIN=${2:?}; shift ;;
		--proxy-ip) PROXY_IP=${2:?}; shift ;;
		--proxy-only) PROXY_ONLY=1 ;;
		--port) PORT=${2:?}; shift ;;
		--bind) BIND=${2:?}; shift ;;
		--channel) CHANNEL=${2:?}; shift ;;
		--version) VERSION_WANTED=${2:?}; shift ;;
		--auto-update) AUTO=1 ;;
		--repo) REPO=${2:?}; shift ;;
		--yes|-y) ;;  # nothing is asked; accepted for scripts
		--help|-h) usage; exit 0 ;;
		*) echo "Unknown option: $1 (see --help)"; exit 1 ;;
	esac
	shift
done

say() { printf '\033[1m%s\033[0m\n' "$*"; }
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

[[ "$CHANNEL" =~ ^(main|beta)$ ]] || fail "--channel is main or beta"
[[ -z "$DOMAIN" || "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.,-]*[A-Za-z0-9])?$ ]] || fail "--domain should be a name like budget.example.com"
if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then fail "--port should be a number from 1 to 65535"; fi
[[ "$BIND" =~ ^[0-9A-Fa-f:.]+$ ]] || fail "--bind should be an address like 127.0.0.1"
[[ -z "$PROXY_IP" || "$PROXY_IP" =~ ^[0-9A-Fa-f:.]+$ ]] || fail "--proxy-ip should be an address like 192.168.1.10"
[ "$PROXY_ONLY" = 0 ] || [ -n "$PROXY_IP" ] || fail "--proxy-only needs --proxy-ip, your proxy's address"
[[ -z "$VERSION_WANTED" || "$VERSION_WANTED" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-beta\.[0-9]+)?$ ]] || fail "--version should look like v0.4.0"
if [ "$SKIP" != 1 ]; then
	[ "$(id -u)" = 0 ] || fail "Run this as root, with sudo."
	[ -d /run/systemd/system ] || fail "Ledger needs a system that uses systemd."
	command -v apt-get >/dev/null || fail "This installer is for Debian and Ubuntu."
fi

APP=$P/opt/ledger/app
CONF=$P/etc/ledger/ledger.env
DATA=$P/var/lib/ledger
UNITS=$P/etc/systemd/system
BIN=$P/usr/local/bin

# ---------- packages
if [ "$SKIP" != 1 ]; then
	say "Installing what Ledger needs..."
	export DEBIAN_FRONTEND=noninteractive
	apt-get update -qq
	apt-get install -y -qq --no-install-recommends python3 python3-cryptography git ca-certificates sqlite3 curl >/dev/null
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || fail "Ledger needs Python 3.10 or newer."
python3 -c 'import cryptography' 2>/dev/null || fail "The python3-cryptography package is missing."

# ---------- the app's user
if [ "$SKIP" != 1 ] && ! id "$APPUSER" >/dev/null 2>&1; then
	useradd --system --home-dir /var/lib/ledger --no-create-home --shell /usr/sbin/nologin "$APPUSER"
fi

# ---------- the code
say "Getting Ledger..."
mkdir -p "$(dirname "$APP")"
if [ -d "$APP/.git" ]; then
	git -C "$APP" remote set-url origin "$REPO"
else
	git clone --quiet "$REPO" "$APP" || fail "Couldn't download Ledger from $REPO. If the repository is private, this server needs access to it."
fi

# ---------- settings (kept if they exist, so re-running doesn't undo changes)
mkdir -p "$(dirname "$CONF")"
if [ ! -f "$CONF" ]; then
	names=$(hostname 2>/dev/null || true)
	[ -n "$names" ] && names="$names,$names.local"
	[ -n "$DOMAIN" ] && names="$DOMAIN${names:+,$names}"
	cat > "$CONF" <<EOF
# Ledger's settings. After changing them: sudo systemctl restart ledger
LEDGER_ENV=prod
LEDGER_PORT=$PORT
LEDGER_BIND=$BIND
LEDGER_DB=/var/lib/ledger/ledger.db
LEDGER_HTTPS_PORT=443
# Names people use to reach Ledger, comma separated (IP addresses always work)
LEDGER_DOMAIN=$names
# A proxy on another machine that sends traffic here
LEDGER_PROXY_IP=$PROXY_IP
# 1: only answer that proxy (and this machine)
LEDGER_PROXY_ONLY=$PROXY_ONLY
# Optional: a secret the proxy also sends in an X-Ledger-Proxy header (at least 16 characters)
LEDGER_PROXY_SECRET=
# Updates: main or beta (also changeable in Settings > Admin); 1 to install new releases by itself
LEDGER_CHANNEL=$CHANNEL
LEDGER_AUTO_UPDATE=$AUTO
LEDGER_REPO=$REPO
LEDGER_APP=/opt/ledger/app
EOF
	[ "$SKIP" = 1 ] && printf 'LEDGER_APP=%s\nLEDGER_DB=%s/ledger.db\nLEDGER_USER=%s\nLEDGER_SYSTEMCTL=none\n' "$APP" "$DATA" "$APPUSER" >> "$CONF"
else
	say "Keeping the existing settings in $CONF."
	PORT=$(sed -n 's/^LEDGER_PORT=//p' "$CONF" | tail -n 1); PORT=${PORT:-8080}
	BIND=$(sed -n 's/^LEDGER_BIND=//p' "$CONF" | tail -n 1); BIND=${BIND:-127.0.0.1}
fi
chmod 600 "$CONF"  # it can hold the proxy's shared secret; also for installs made before v0.4.1
mkdir -p "$DATA"
chmod 700 "$DATA"
[ "$SKIP" = 1 ] || chown "$APPUSER:$APPUSER" "$DATA"

# ---------- the command, and the release
install -D -m 755 "$APP/ops/ledger" "$BIN/ledger"
release=$(LEDGER_CONF=$CONF python3 -I "$BIN/ledger" switch ${VERSION_WANTED:+"$VERSION_WANTED"}) || fail "Couldn't find a release to install."
install -m 755 "$APP/ops/ledger" "$BIN/ledger"  # that release's own
say "Installed $release."
chmod -R go+rX "$APP"

# ---------- services
mkdir -p "$UNITS"
cat > "$UNITS/ledger.service" <<EOF
[Unit]
Description=Ledger
After=network.target
[Service]
User=$APPUSER
Group=$APPUSER
StateDirectory=ledger
StateDirectoryMode=0700
UMask=0077
EnvironmentFile=/etc/ledger/ledger.env
Environment=PYTHONDONTWRITEBYTECODE=1
WorkingDirectory=/opt/ledger/app
ExecStart=/usr/bin/python3 /opt/ledger/app/server.py
Restart=on-failure
$([ "$PORT" -lt 1024 ] && echo "AmbientCapabilities=CAP_NET_BIND_SERVICE")
NoNewPrivileges=yes
ProtectSystem=full
ProtectHome=yes
PrivateTmp=yes
[Install]
WantedBy=multi-user.target
EOF
# Settings > Admin asks for a check or an update by leaving a file; this runs it, as root.
cat > "$UNITS/ledger-update.path" <<'EOF'
[Unit]
Description=Ledger update requests from the app
[Path]
PathExists=/var/lib/ledger/update-request
[Install]
WantedBy=multi-user.target
EOF
cat > "$UNITS/ledger-update.service" <<'EOF'
[Unit]
Description=Ledger update requested from the app
[Service]
Type=oneshot
ExecStart=/usr/local/bin/ledger requested
EOF
cat > "$UNITS/ledger-check.timer" <<'EOF'
[Unit]
Description=Check for Ledger updates daily
[Timer]
OnCalendar=daily
RandomizedDelaySec=6h
Persistent=true
[Install]
WantedBy=timers.target
EOF
cat > "$UNITS/ledger-check.service" <<'EOF'
[Unit]
Description=Check for Ledger updates
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/bin/ledger check --auto
EOF

if [ "$SKIP" = 1 ]; then
	say "Test install finished (no services started)."
	exit 0
fi

systemctl daemon-reload
systemctl enable --now ledger.service ledger-update.path ledger-check.timer >/dev/null 2>&1
systemctl restart ledger.service
hc=127.0.0.1
case $BIND in 0.0.0.0|::|127.0.0.1) ;; *:*) hc="[$BIND]" ;; *) hc=$BIND ;; esac
for _ in $(seq 40); do
	curl -fsS "http://$hc:$PORT/api/health" >/dev/null 2>&1 && break
	sleep .5
done
curl -fsS "http://$hc:$PORT/api/health" >/dev/null || fail "Ledger didn't start. See: journalctl -u ledger"
ledger check >/dev/null 2>&1 || true

ip=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
say "Ledger $release is running."
url="http://${ip:-this-server}"
[ "$PORT" = 80 ] || url="$url:$PORT"
echo "  Open: $url"
echo "  This is plain HTTP. For HTTPS, put your own proxy in front: see docs/reverse-proxy.md."
code=$(ledger setup-code 2>/dev/null | sed -n 's/^Setup code for the first account: //p')
echo "  Create the first account: it becomes the administrator. It asks for this setup code: ${code:-run sudo ledger setup-code}"
echo "  Manage it with: sudo ledger status, sudo ledger update"
