# Putting Ledger behind your own domain

This guide is for reaching Ledger at an address like `https://budget.example.com`, through a reverse proxy such as Caddy or nginx on another machine. Without one, Ledger works on your network by IP address (`http://192.168.1.20`) and nothing here is needed.

You'll want this for:

- **Trusted HTTPS** with a real certificate, so phones don't warn about it
- **Notifications** on phones (Settings > General), which need trusted HTTPS
- **Passkeys** such as Face ID, which need a domain name
- **Reaching Ledger away from home**, if you choose to (read [Before you open it to the internet](#before-you-open-it-to-the-internet) first)

## If you installed with install.sh
Ledger listens on **port 8080**, and its settings are in `/etc/ledger/ledger.env`, not `proxy.env`. Wherever this guide says port 80, use 8080; wherever it says `proxy.env`, use `ledger.env`; and restart with `sudo systemctl restart ledger`. `LEDGER_DOMAIN` already holds the server's own name; add your domain to it with a comma.

**Caddy on the same machine as Ledger** is the simplest way to get HTTPS. Install Caddy (https://caddyserver.com/docs/install, or `sudo apt install caddy` on Debian 12+ and Ubuntu 24.04+), then put this in `/etc/caddy/Caddyfile`:
```
budget.example.com {
	reverse_proxy 127.0.0.1:8080
}
```
The domain must point at this machine, and ports 80 and 443 must be reachable from the internet for the certificate. Nothing else is needed: Ledger trusts a proxy on its own machine. In `/etc/ledger/ledger.env`, add the domain to `LEDGER_DOMAIN`, and set `LEDGER_BIND=127.0.0.1` so Ledger can only be reached through Caddy. Then `sudo systemctl restart ledger caddy`.

The rest of this guide covers a proxy on another machine.

## How the pieces fit

```
phone ──HTTPS──> your proxy ──HTTP──> Ledger's server, port 80
                 (has the certificate)
```

Your proxy handles HTTPS for visitors and passes requests to Ledger over your own network. Ledger needs to be told two things, because it doesn't trust requests by default:

| Setting | What it does | If it's missing |
|---|---|---|
| `LEDGER_DOMAIN` | The name(s) Ledger answers to. Unknown names are refused, which stops DNS rebinding: a trick that lets a malicious website reach a server on your network through a visitor's browser. | The page shows `{"error": "Unknown host name. Add it to LEDGER_HOSTS."}` |
| `LEDGER_PROXY_IP` | The address of your proxy. Ledger then believes what the proxy says about the visitor's real address and that the connection was HTTPS. | Ledger thinks every visitor is your proxy, and that connections are plain HTTP (see [Troubleshooting](#troubleshooting)) |

## Steps

### 1. Point your domain at your proxy
Create a DNS record (A or AAAA, or CNAME) for your chosen name, such as `budget.example.com`, pointing at the machine running your proxy, or at your home's public address if you're reaching it from outside.

### 2. Configure your proxy
Send the domain to **port 80** on Ledger's server. Your proxy gets the certificate.

**Caddy** (gets a certificate automatically):
```
budget.example.com {
	reverse_proxy 192.168.1.20:80
}
```

**nginx:**
```
server {
    listen 443 ssl;
    server_name budget.example.com;
    # ssl_certificate and ssl_certificate_key: from certbot or similar
    client_max_body_size 15m;  # receipt photos

    location / {
        proxy_pass http://192.168.1.20:80;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```

Use your own domain and Ledger's address. Your proxy must pass on the original host name (Caddy does this by default), and allow uploads of at least 12 MB for receipt photos.

### 3. Tell Ledger about your proxy
On Ledger's server, create `/etc/ledger/proxy.env`, using your own domain, and your proxy's address **as Ledger sees it** (its address on your network):
```
LEDGER_DOMAIN=budget.example.com
LEDGER_PROXY_IP=192.168.1.10
```
Several names can go in `LEDGER_DOMAIN`, separated by commas. Then restart:
```
sudo systemctl restart ledger@prod
```
Restarting also includes the development instance, if you run one: add `ledger@dev`.

Don't know your proxy's address as Ledger sees it? Open the domain once, then on Ledger's server run:
```
ss -tn state established '( sport = :80 )'
```
The address in the "Peer Address" column is your proxy.

### 4. Check it
1. Open `https://budget.example.com`. The sign-in page should appear.
2. Open `http://budget.example.com`. It should send you to the `https://` address.
3. Sign in. You'll need to even if you're signed in at the old address: browsers treat each address as a separate site.
4. In Settings > General, Notifications should offer **Turn on** rather than saying HTTPS is needed. On an iPhone or iPad, add Ledger to the home screen first, from Safari's Share menu.

## Only through the proxy
Optional. Once the domain works, you can make Ledger answer only your proxy, so nobody on your network can skip it by opening Ledger's IP address: no plain-HTTP passwords on the network, and whatever your proxy adds (HTTPS, access rules, fail2ban) always applies. Add to Ledger's settings (`/etc/ledger/ledger.env`, or `/etc/ledger/proxy.env` on the development server), then restart Ledger:
```
LEDGER_PROXY_ONLY=1
```
Visits that don't come from `LEDGER_PROXY_IP`, or from Ledger's own machine, then get a short page pointing to `https://` and the first name in `LEDGER_DOMAIN`. Updates and health checks run on the machine itself, so they keep working. Ledger won't start with `LEDGER_PROXY_ONLY` but no `LEDGER_PROXY_IP`, so it can't lock everyone out by mistake. (A proxy on the same machine doesn't need this: set `LEDGER_BIND=127.0.0.1` and nothing else can reach Ledger at all.)

Before turning it on:
- **Give the proxy a fixed address**, for example a DHCP reservation. If its address changes, Ledger turns it away too.
- **If the proxy is down, so is Ledger.** To get in without it, remove the line over SSH and restart Ledger.

### A shared secret
The proxy's address is a good check on a home network, but another machine could pretend to have it. For more, have the proxy also send a secret. Make one (at least 16 characters):
```
python3 -c 'import secrets; print(secrets.token_urlsafe(24))'
```
Put it in Ledger's settings as `LEDGER_PROXY_SECRET=...` and restart Ledger, and have the proxy send it.

**Caddy:**
```
budget.example.com {
	reverse_proxy 192.168.1.20:80 {
		header_up X-Ledger-Proxy "the-secret"
	}
}
```
**nginx**, inside `location /`:
```
proxy_set_header X-Ledger-Proxy "the-secret";
```
Change the proxy first, then Ledger: until both have it, Ledger treats the proxy as a stranger. With a secret set, a request from the proxy's address without it isn't believed about the visitor's address or HTTPS, and with `LEDGER_PROXY_ONLY` it's turned away. The secret crosses your network as plain HTTP between the proxy and Ledger, so it stops other machines from posing as the proxy, not someone already reading your network's traffic.

## Using Cloudflare
If your DNS record is **proxied** (orange cloud), visitors connect to Cloudflare, and Cloudflare connects to your proxy. Two extra things to know:

**Cloudflare can read the traffic.** It decrypts connections before passing them on, so passwords, budgets and receipt photos pass through it unencrypted. Data stored in Ledger stays encrypted for accounts with encryption on. To keep Cloudflare out, set the record to **DNS only** (grey cloud); your home's public address is then visible to anyone who looks up the domain.

**Your proxy has to trust Cloudflare,** or it reports Cloudflare's servers as the visitors. That weakens Ledger's per-address sign-in limits and makes fail2ban useless. In Caddy, add this to the global options block at the top of the Caddyfile, using Cloudflare's current list from https://www.cloudflare.com/ips/:
```
{
	servers {
		trusted_proxies static 173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32 2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32
		client_ip_headers CF-Connecting-IP X-Forwarded-For
	}
}
```
Cloudflare limits uploads to 100 MB on its free plan, well above what Ledger needs.

## Before you open it to the internet
Once the domain reaches Ledger from outside your home, anyone can reach its sign-in page. Ledger has invitation-only accounts, password rules and sign-in limits, but also consider:

- **Two-factor sign-in:** turn it on for yourself (Settings > General), and require it for everyone (Settings > Admin).
- **Restricting access to your home network** in your proxy or Cloudflare, if you only use Ledger at home.
- **fail2ban** on the proxy's machine, which blocks addresses that keep failing to sign in. See [fail2ban](#fail2ban).
- **Backups off the server:** Ledger backs up daily, but to the same disk.

## fail2ban
fail2ban has to run on **your proxy's machine**: it's the only one that sees visitors' real addresses and can block them. On Ledger's server it would block your proxy, and everyone with it. Ledger keeps no request log of its own, so that searches aren't recorded.

With Caddy, log only Ledger's sign-in requests (logging everything would record searches, which are in page addresses):
```
budget.example.com {
	@notsignin not path /api/login /api/login/code /api/recover
	log_skip @notsignin
	log {
		output file /var/log/caddy/ledger-signin.log
	}
	reverse_proxy 192.168.1.20:80
}
```
`log_skip` needs Caddy 2.8 or later; older versions call it `skip_log`.

`/etc/fail2ban/filter.d/ledger.conf`:
```
[Definition]
failregex = "client_ip":"<HOST>".*"uri":"/api/(login|login/code|recover)".*"status":(403|429)
datepattern = "ts":{EPOCH}
```

`/etc/fail2ban/jail.d/ledger.conf`, putting your home network in `ignoreip` so a mistyped password doesn't ban your household:
```
[ledger]
enabled  = true
filter   = ledger
logpath  = /var/log/caddy/ledger-signin.log
port     = http,https
maxretry = 10
findtime = 10m
bantime  = 1h
ignoreip = 127.0.0.1/8 192.168.1.0/24
```

Mistype your password a couple of times, then check the filter matches:
```
fail2ban-regex /var/log/caddy/ledger-signin.log ledger
```

## Troubleshooting

| What you see | Why | Fix |
|---|---|---|
| `{"error": "Unknown host name. Add it to LEDGER_HOSTS."}` | Ledger doesn't know the domain | Add it to `LEDGER_DOMAIN` in `/etc/ledger/proxy.env`, and restart |
| The page keeps reloading, or "too many redirects" | Settings > Admin > Require HTTPS is on, but Ledger thinks the connection is plain HTTP, because `LEDGER_PROXY_IP` is missing or wrong | Set `LEDGER_PROXY_IP` to your proxy's address as Ledger sees it, and restart |
| Notifications say HTTPS is needed, at the domain | Same cause | Same fix |
| Signing in seems to work, then you're signed out | The proxy changes the host name, or Ledger thinks it's on plain HTTP | Make sure the proxy passes on the original host name; check `LEDGER_PROXY_IP` |
| Everyone is locked out after a few wrong passwords | Ledger sees every visitor as the proxy | Set `LEDGER_PROXY_IP`; behind Cloudflare, also make your proxy trust Cloudflare |
| Receipt photos fail to upload | The proxy limits upload size | Allow at least 12 MB (nginx: `client_max_body_size 15m`) |
| "Open Ledger at its web address" at the domain | `LEDGER_PROXY_ONLY` is on, and the proxy isn't recognized: its address isn't `LEDGER_PROXY_IP` (did it change?), or the secret doesn't match | Check `journalctl -u ledger`: refused visits are logged with their address. Fix `LEDGER_PROXY_IP` or the secret, and restart |
| `502 Bad Gateway` from the proxy | It can't reach Ledger | Check Ledger's address and that port 80 is reachable from the proxy: `curl http://192.168.1.20/api/health` |

To check what Ledger thinks of a connection, open `https://budget.example.com/api/state` in a browser. `"https": true` means the proxy is set up right.
