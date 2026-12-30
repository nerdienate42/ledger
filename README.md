<p align="center"><img src="static/icon.svg" width="96" height="96" alt="Ledger's icon"></p>
<h1 align="center">Ledger</h1>
<p align="center"><b>A simple, private budget for you and your household, on a server you own.</b></p>

Ledger is a budgeting app you run yourself. Set a monthly spending budget, sort what you spend into categories, and see at a glance how much is left. Snap a photo of a receipt and Ledger can fill in the items for you. It works in any browser, looks at home on a phone, and you can add it to your home screen like an app.

There are no subscriptions, no ads, no bank logins and no tracking. Your budget lives in one small database on your own machine, and it goes nowhere you didn't send it.

<p align="center">
  <img src="docs/images/overview.png" width="31%" alt="The Overview on a phone: what's left to spend this month, income, and a progress bar for each category">
  <img src="docs/images/review.png" width="31%" alt="Reviewing a scanned receipt: the store, date and account, and each item with its category">
  <img src="docs/images/stats.png" width="31%" alt="Statistics: the monthly average, the highest month, and a chart of spending by month">
</p>
<p align="center"><img src="docs/images/laptop-dark.png" width="95%" alt="The Overview on a laptop, in dark mode"></p>

## What it does

### Budgeting
- **A monthly spending budget**: a fixed amount, or whatever income comes in that month.
- **Categories and sub-categories**, each with its own budget if you want one, and progress bars that show how you're doing.
- **Temporary categories** for a trip or a one-off project. They disappear after the month you choose, and stay in the months you used them.
- **Your own order**: drag categories into the order you like.
- **Changes don't rewrite history**: raise a budget from next month, and past months keep the budget they had.
- **Merge categories** when two turn out to be the same thing.

### Tracking spending
- **Quick to add**: expenses and income, with a note, a date and the card or account you paid with.
- **Recurring transactions** (rent, subscriptions, paychecks) add themselves, with an Upcoming list so nothing surprises you.
- **Payment accounts**: see what you spent on each card, bank account or cash.
- **Search and filters** across everything you've recorded.
- **Undo** a deletion, or restore it from Recently deleted for 30 days.

### Receipt scanning (optional)
- **Photograph a receipt** and Ledger reads the store, the date and every item, then splits them across your categories, tax and discounts included.
- **Screenshots of online orders** work too: Amazon, delivery apps, order confirmation emails.
- **Gas pumps**: take a photo of the pump's display after filling up.
- **It learns**: once you've put an item in a category, it remembers for next time, so reviewing gets quicker.
- **You always check before anything is saved.** Entering a receipt by hand works without any AI at all.
- Scanning uses AI models on your own [Ollama](https://ollama.com) server, so receipts stay on your network. No graphics card? Use an online AI instead, such as Google Gemini or ChatGPT. See [Receipt scanning](docs/receipts.md).

### Seeing where it goes
- **Overview**: what's left this month, income, what you saved, and every category at a glance. Tap one to see what you bought.
- **Stats**: trends month by month, spending by category, store, item and day of the week, your largest purchases, and spending on each account.

### Sharing
- **Everyone gets their own private budget.** Invite family or roommates with a link.
- **Shared budgets** for things you pay for together, alongside each person's own.

### Privacy and security
- **Encryption, if you want it**: each person can encrypt their budget so only their password (or recovery code) can open it, not even the server's administrator.
- **Passkeys**: sign in with Face ID, Touch ID, Windows Hello or your phone's screen lock instead of a password.
- **App lock**: ask for Face ID or the password whenever Ledger is opened on a device.
- **Two-factor sign-in** with an authenticator app, for anyone who wants it, or required for everyone.
- **Security alerts** when a new device signs in or a password changes.

### Looking after itself
- **Daily backups**, checked and kept for 30 days, with a warning if they ever stop.
- **One-tap updates** from Settings. Ledger backs up first, and goes back by itself if an update doesn't start.
- **Notifications** on your phone when a receipt is ready to review.
- **Light and dark mode**, and a layout made for phones first that still feels right on a tablet or laptop.

## What you need

- **A small Debian 12+ or Ubuntu 22.04+ machine with systemd**: a virtual machine, a container (such as a Proxmox LXC), or a spare computer. Ledger is light: 512 MB of memory is plenty, and it needs only a little disk space, plus room for your receipt photos and backups.
- **Optional, for HTTPS and your own web address**: a domain name and a reverse proxy such as [Caddy](https://caddyserver.com). Ledger works without one on your home network. You'll want one for passkeys, Face ID and notifications, and before letting it be reached from outside your home.
- **Optional, for receipt scanning**: an [Ollama](https://ollama.com) server, ideally on a computer with a graphics card, or an API key for an online AI such as Google Gemini.

## Setting it up

**1. Install.** On the server, run:

```sh
curl -fsSL https://raw.githubusercontent.com/nerdienate42/ledger/main/install.sh | sudo bash
```

It installs what Ledger needs, sets it up as a service, and starts it on port 8080. Running it again later repairs the installation without touching your data. For options (another port, your domain, following beta releases), see the [install guide](docs/install.md).

**2. Create your account.** Open the address the installer prints, such as `http://192.168.1.50:8080`. The first account becomes the administrator, and asks for the setup code the installer printed (`sudo ledger setup-code` shows it again). Ledger then asks for your monthly budget and the categories you spend on. You can change all of it later.

**3. Add it to your phone.** Open Ledger in your phone's browser and add it to your home screen. On an iPhone or iPad that's Share, then Add to Home Screen. It opens full screen, like an app.

**4. Invite people.** In Settings > Admin > People, *Invite someone* makes a link to send them. To share a budget, open Settings > Sharing.

**5. Give it HTTPS (recommended).** Point a reverse proxy at Ledger and tell Ledger your domain. The [reverse proxy guide](docs/reverse-proxy.md) has a ready-made Caddy setup, and covers nginx and Cloudflare.

**6. Set up receipt scanning (optional).** Install [Ollama](https://ollama.com) on a machine with a graphics card, and let it accept connections from your network (`OLLAMA_HOST=0.0.0.0`). Then in Ledger, open Settings > Receipts and press *Set up scanning*, enter Ollama's address, and press Install on the recommended models. Ledger asks Ollama to download them. To use an online AI instead, choose it there and paste its API key. See [Receipt scanning](docs/receipts.md).

## Keeping it up to date

When a new release is out, Ledger tells the administrator on the Overview. Update from Settings > Admin > Updates, or on the server with:

```sh
sudo ledger update
```

Every update backs up your data first. If the new version doesn't start, Ledger goes back to the old one by itself. `sudo ledger status` shows what's running, and the [install guide](docs/install.md) has the rest, including automatic updates and how to follow beta releases.

## Your data

- **It stays on your server.** Ledger doesn't track you or report back to anyone. It only reaches out to:
  - GitHub, once a day, to check for a new release;
  - the AI you choose, if you set up scanning: your own Ollama server, or an online service such as Google Gemini or OpenAI, which then receives your receipt photos;
  - your phone's notification service, if you turn notifications on. Messages are encrypted, so Apple or Google can't read them.
- **Backups** are made every day in `/var/lib/ledger/backups`. They're on the same disk as your data, so copy them somewhere else too, such as a NAS. `sudo ledger restore` brings one back.
- **Forgot a password?** If encryption is off, the administrator can run `sudo ledger reset-password USERNAME`. If it's on, only your recovery code can get you back in. That's the point of encryption, so keep the code somewhere safe.

More detail: [Security and privacy](docs/security.md) · [Backups and logs](docs/backups-and-logs.md)

## Documentation

- [Install guide](docs/install.md): options, updates, main and beta releases, uninstalling
- [Reverse proxy](docs/reverse-proxy.md): HTTPS and your own domain with Caddy, nginx or Cloudflare
- [Receipt scanning](docs/receipts.md): setting up Ollama, which models work best, and what Ledger can read
- [Security and privacy](docs/security.md): encryption, passkeys, app lock, two-factor sign-in, notifications
- [Backups and logs](docs/backups-and-logs.md)
- [Development](docs/development.md): working on Ledger, tests, and how releases are made
- [Changelog](CHANGELOG.md)

## License

Ledger is free software under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only). You're free to use it, change it and share it. If you run a changed version for other people, offer them its source too. Settings links to a download of the code that's running, which makes that easy.
