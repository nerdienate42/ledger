# Changelog

Newest first. Every build is a git tag; "released" means it went to production.

## v0.5.0-beta.1 (build 54), released 2027-01-01
No database change. Covers builds 41 to 54, below. New since v0.4.1:

- Scanning can use an online AI instead of Ollama: Google Gemini, OpenAI, or another service that accepts OpenAI's requests.
- Tap a category on the Overview to see what was bought in it that month.
- Put categories in your own order: Budget, then Reorder.
- Categories without a budget show their share of the month's budget.
- The lock screen asks for Face ID or Touch ID by itself, and its button is within reach of a thumb.
- A scanned receipt's account is chosen while reviewing it, filled in from the card's digits.

### Build 54
From a review before release:

- An online AI's API key is never passed on if the service redirects somewhere else.
- Reordering keeps up with a quick flick, instead of moving one place.
- Choosing another AI while Ledger is still connecting to the first no longer shows the first one's models.
- Tapping the biometrics button repeatedly no longer starts several requests at once.
- Long model lists, such as OpenRouter's, are no longer cut short at 400.

## Build 53 (development, towards v0.5.0)
No database change. Merges v0.4.1 from main. Most of its fixes came from here; new to development:

- Updating Ledger now updates the `ledger` command too, and `ledger status` says to use sudo instead of claiming Ledger isn't installed.
- The new README, screenshots and guides in docs/, with this version's features added, and SECURITY.md.

## v0.4.1 (build 52), released 2026-12-30
No database change. Fixes for new installs, and for scanning:

- A new server's first account needs a setup code, so a stranger who finds the server before you can't make themselves administrator. The installer prints it; it's also in the log, or run `sudo ledger setup-code`. Servers that already have accounts aren't affected.
- The source download in Settings now includes every file, including passkeys.py.
- install.sh makes /etc/ledger/ledger.env readable only by root, since it can hold the proxy's shared secret. `ledger status` now needs sudo.
- Updating Ledger now updates the `ledger` command too. Before, it stayed at the version first installed. **If you installed v0.4.0, run the installer again once** to get the new command and make the settings file private; your data and settings are kept.
- Pressing Scan no longer holds the screen while the photo uploads: it's sent in the background, and the Receipts card shows "Sending…". If it can't be sent, the card keeps it to try again, as long as Ledger stays open.
- A receipt could, very rarely, show "Reading was interrupted" for a moment as its scan finished.

## v0.4.0, released 2026-12-30
The first public release. The app is exactly v0.4.0-beta.5, after three weeks of daily use; the README and docs are new. New since v0.3.4 (each beta and build is below):

- An installer, and updates from Settings or with the `ledger` command.
- Passkeys (Face ID, Touch ID and others), and app lock.
- Receipts: screenshots of online orders; separate tax, tips and discounts; savings printed under items; gift cards.
- Temporary categories, a budget that follows income, and what was saved each month.
- **Changes the database** when coming from v0.3.4.

Known problem: the source download in Settings leaves out passkeys.py (fixed in v0.4.1).

## Build 51 (development, towards v0.5.0)
No database change.

- Scanning no longer holds the screen after pressing Scan. Photos are prepared in the background as they're added, the sheet closes straight away, and the photos upload in the background; the Receipts card shows "Sending…" until the server has them. If they can't be sent, the card keeps them ("Couldn't send. Tap to try again", or Remove) until you try again, as long as Ledger stays open.
- Fixed: a receipt could still, very rarely, show "Reading was interrupted" for a split second as its scan finished (beta.5's fix cleared the scan's mark just before its result was saved). Now the mark stays until the result is saved, and Try again may start a new scan as soon as the old one is finished.

## Build 50 (development, towards v0.5.0)
Merges beta.4 and beta.5 from beta. Development already had their changes: build 47 (savings in Discounts) and the fixes below.

- Fixed: a receipt could wrongly show "Reading was interrupted": when Try again was pressed straight after it failed (the new scan was ignored), or when the app checked on it at the moment its scan started or finished.
- Tests that sometimes failed on a busy server now wait properly (the request log, and two-factor codes near the end of their 30 seconds).

## v0.4.0-beta.5 (build 49), released 2026-12-09
Build 47's savings change and the fixes in build 50, on their own for v0.4.0.

## v0.4.0-beta.4 (build 48), not released
Build 47's savings change for v0.4.0; a release check failed, so beta.5 replaced it.

## Build 47 (development, towards v0.5.0)
No database change.

- Savings printed under items (Costco's) now show in the Discounts box on the review screen, and each item keeps its printed price, with "Savings −$2.00, in Discounts" under it, so the screen matches the paper receipt. When saved, each saving still comes off its own item's category. Removing an item takes its saving out of Discounts too; lowering Discounts below those savings shares all discounts out in proportion instead.
- The note about those savings is no longer an orange warning at the top: it's a plain line under the Discounts box.

## Build 46 (development, towards v0.5.0)
Merges build 45 from beta: the same Costco fix as build 44 below, released on its own for v0.4.0. Nothing else changes.

## v0.4.0-beta.3 (build 45), released 2026-12-09
The Costco savings fix (build 44) and the tests' date fix (build 41), on their own for production before v0.5.0.

## Build 44 (development, towards v0.5.0)
No database change.

- Fixed: Costco's instant savings lines (such as `TPD/1234567 3.00-` or `0000356789 / 1234567 3.00-`) could be read as items of their own, asking for a category. Each is now taken off the item printed above it, however the AI listed it (with or without its minus sign, and whether or not it also reported the total savings). Other coupon and savings lines listed as items become a discount on the whole receipt. The review screen says how much was taken off.

## Build 43 (development, towards v0.5.0)
No database change.

- Scanning: the account is chosen on the review screen, not before scanning. It's filled in from the card digits on the receipt, or the default account, and says so; change it there if it's wrong. A gas pump uses the default account.
- Categories can be put in any order: Budget, then Reorder. Drag a category by its handle (or use the arrow keys); its sub-categories move with it, and can be reordered within it. The order is used everywhere, and in a shared budget it's the same for everyone. New categories go at the end.

## Build 42 (development, towards v0.5.0)
No database change.

- Overview: tap a category to see what was bought in it that month, newest first. Tap a purchase to open it.
- Overview: a category with no budget of its own now has a gray bar showing its share of the monthly spending budget (or of income, when the budget follows income), such as "10% of your monthly budget".
- Receipt scanning can use an online AI instead of Ollama: Google Gemini, OpenAI, or another service that accepts OpenAI's requests (OpenRouter, Groq, LM Studio and others). Paste an API key in Settings. Settings warns that photos then leave your network. The key stays on the server.

## Build 41 (development, towards v0.5.0)
No database change.

- App lock: the lock screen asks for Face ID or Touch ID straight away when Ledger opens or comes back on screen, so there's nothing to tap. If you cancel, or it doesn't recognise you, the button is still there to try again, along with the password.
- The button is now "Unlock with Biometrics", and on a phone or iPad it sits at the bottom of the screen, within reach of your thumb.

## Build 40 (development)
No database change.

- A new server's first account needs a setup code, so a stranger who finds the server before you can't make themselves administrator. The installer prints it; it's also in the log, or run `sudo ledger setup-code`. Servers that already have accounts aren't affected.
- The source download (Settings > About) now includes every file Ledger needs, including passkeys.py, which v0.4.0-beta.1 and beta.2 left out.
- install.sh makes /etc/ledger/ledger.env readable only by root, since it can hold the proxy's shared secret.

## v0.4.0-beta.2 (build 39), released 2026-11-28
No database change.

- Temporary categories, for a trip or anything one-off: tick Temporary when adding or editing a category, and choose its last month. After that month it disappears from new months and from the lists to choose from, and stays in the months it was used, in Stats too. Its sub-categories end with it. Recently ended ones are listed on the Budget page, to extend if a trip runs long.

## v0.4.0-beta.1 (build 38), released 2026-11-28
Covers builds 23 to 38, below. **Changes the database:** adds a passkeys table and an app lock setting per device. Going back to v0.3.4 means restoring the backup ledger-deploy makes just before upgrading.

### Build 38
- Fixed before release: a locked device could switch app lock off and so unlock itself. Only locking, unlocking and signing out are allowed while locked.
- The `ledger` command, run as root by updates, now does everything in the data folder as Ledger's own user, so a file link planted there can't reach root's files. ledger-deploy doesn't follow links either.
- App lock's record of recent activity forgets sessions idle for a day.

## v0.4.0 (build 37)
- App lock (optional, per device): Face ID, Touch ID or the password every time Ledger opens, or after 1, 5 or 15 minutes away. Enforced by the server, which gives a locked device nothing until it unlocks. Settings > General.

## v0.4.0 (build 36)
- Income now shows what's left over: the Overview's Income card says how much was saved this month (or how much more was spent than came in), and Stats can chart Saved (income − spending) by month, with months below zero in red.
- Optional: the spending budget can be this month's income instead of a fixed amount (Budget page). It grows as income is recorded; the fixed amount is kept for switching back. Off by default.

## v0.4.0 (build 35)
- A receipt split across categories is one row in Activity and Recent, with its full total and its categories ("Groceries + Home"). Budgets still count each category's share. Filtered to a category, it shows that share, and what the whole receipt came to. Search counts it once.

## v0.4.0 (build 34)
- Tapping a saved receipt shows it to read: store, date, account, each item with its category, tax, tips and discounts, any gift card left out, the total and the photo. Edit opens the editor; Delete can be undone.

## v0.4.0 (build 33)
- This server: each instance has its own settings file, /etc/ledger/ledger.env for production and /etc/ledger/ledger-dev.env for development, chosen by a systemd drop-in (ops/ledger@prod.conf, ops/ledger@dev.conf). The shared proxy.env is gone. ledger-deploy and ledger-restore read the new names.

## v0.4.0 (build 32)
- Proxy only (optional, off by default): with LEDGER_PROXY_ONLY=1, Ledger only answers its reverse proxy and its own machine; anyone opening its IP address directly is pointed to the web address. LEDGER_PROXY_SECRET adds a shared secret the proxy sends in a header. Settings that would lock everyone out stop Ledger from starting. install.sh --proxy-only sets it up.

## v0.4.0 (build 31)
- No proxy is bundled or needed: Ledger serves HTTP itself, and works with a reverse proxy for HTTPS (Caddy, nginx, Cloudflare...) on the same machine or another. This server's own Caddy is retired: development listens on port 8082 itself, and production moves to port 80 with this release. Ledger's own certificate authority is no longer used, and "Require HTTPS" is only offered once Ledger is reached through an HTTPS proxy.
- Logs in the system journal: a line per request (never searches, bodies or cookies), what every thread is doing when a request is slow, and timings for scans, notifications and backups. LEDGER_LOG and LEDGER_SLOW adjust them.
- ledger-deploy no longer manages Caddy, and checks production on the port in its settings.

## v0.4.0 (build 30)
- Receipts have separate Tax, Tips and fees, and Discounts fields instead of one. Scans fill them in separately; when the printed subtotal and total correct a misread, the fees or discounts are corrected, not the tax.
- Receipt photos are kept for 60 days instead of 14.

## v0.4.0 (build 29)
- Passkeys: sign in with Face ID, Touch ID or another device's screen lock instead of the password, set up in Settings > General. They count as two-factor sign-in. For encrypted accounts, the passkey unlocks the data too (iOS 18 or later on iPhones). They need Ledger's web address with HTTPS, so they can be tried on production once it's there.

## v0.4.0 (build 28)
- Fixed: a quantity line such as "3 @ 7.99" could be read as an extra item, and then hidden as a discount so the receipt still seemed to add up. Quantity lines are never items now, and a total is never balanced by inventing a discount when an item could explain the difference.
- Store numbers such as "#112" are left out of store names.
- Saving a receipt dated in another month, such as an online order from weeks ago, says which month it went to, with a button to show it.
- Notices use the screen's width instead of wrapping early.

## v0.4.0 (build 27)
- When part of a receipt was paid with a gift card, store credit or points, a checkbox chooses whether that part counts as spending. It starts with your last choice, and can be changed later on the saved receipt.

## v0.4.0 (build 26)
- Screenshots of online orders, such as Amazon order pages, delivery apps and order emails, are read properly: the site as the store, the order date, quantities, and no recommended or refunded items. A screenshot of several orders asks for one at a time.
- Long screenshots are sent in overlapping pieces. Before, a tall phone screenshot could fail or crash the model.
- Tax, fees and discounts are worked out from the printed subtotal and total when the items match the subtotal.

## v0.4.0 (build 25)
- An installer: one command sets up Ledger and what it needs on Debian or Ubuntu, from GitHub. Ledger listens on port 8080; a proxy for HTTPS is left to you. See docs/install.md.
- The administrator chooses main or beta releases, in Settings > Admin > Updates or with `sudo ledger channel`.
- Updates from GitHub: the server checks daily, and the administrator updates from Settings > Admin or with `sudo ledger update`. Each update is backed up first, and goes back by itself if the new version doesn't start. Automatic updates are optional.
- The `ledger` command: status, check, update, restore, reset-password.
- LEDGER_BIND chooses the address Ledger listens on; a proxy at LEDGER_PROXY_IP is trusted only for its forwarded headers.

## v0.4.0 (build 23, in development)
- A release workflow: development, then beta (production), then main. See docs/release-policy.md.
- Production shows its beta release name, such as "v0.4.0-beta.1 (build 23)".
- The source download includes the docs.

## v0.3.4 (build 22)
- Two-factor sign-in with an authenticator app, optional for each person, with backup codes and "don't ask again on this device for 30 days". The administrator can require it for everyone, and turn it off for someone who's lost their phone.
- Failed sign-ins are also limited per account, from any address, and the limit survives restarts.

## v0.3.4 (build 21)
- Devices unused for 14 days sign in again; every session still ends after 30 days.
- Security alerts: a notification when a new device signs in, or a password is changed or reset. On by default; turn off in Settings > General.

## v0.3.3 (build 20)
- Phone layout: date boxes no longer overlap on iPhones, form fields match, and every screen was checked for overlaps, clipped text and small buttons.

## v0.3.3 (build 19)
- Fixed: gas pump purchases were left out of spending totals. Ones already saved now count too.
- Merge one category into another, with its entries, receipts, learned items, recurring items, sub-categories and budget.

## v0.3.2 (build 18)
- Push notifications when a receipt is ready, turned on per device (needs HTTPS).
- Prices are no longer remembered; familiar items are judged by category alone.

## v0.3.2 (build 17)
- Every line item is learned when a receipt is saved, including from receipts saved earlier.
- Reviewing shows only new items and inconsistencies, such as a total that doesn't add up; familiar items are tucked away.
- A warning if the same receipt seems to be saved already.
- New checkbook icon.

## v0.3.1 (build 16)
- Budget has its own page; Settings is split into General, Sharing, Receipts and Admin.
- Scan receipt and Gas pump are always offered, and explain what's needed if scanning isn't set up.
- New icon, including a proper home-screen icon for phones.
- On phones, adding a transaction is a floating button.

## v0.3 (build 15)
- Payment accounts: track which card, bank account or cash each purchase used. Scanned receipts can file themselves by a card's last 4 digits.
- Security and reliability fixes from a full review: hidden second requests are refused, searches no longer appear in system logs, sign-in guessing limits are stricter, and simultaneous receipt changes are safe.
- Statistics: purchases by category, store, item and day, with comparisons, and spending on each account.

## v0.3 (build 14)
- Install models on your Ollama server from Settings, with progress.
- Upload an image of a receipt or pump, or drag and paste one on a computer.

## v0.3 (build 13)
- Gas pumps: photograph the display to add the purchase. The sale, gallons and price check each other.
- Optional second opinion on receipt categories: you're asked when two models disagree.
- Clear messages when a chosen model is no longer on the Ollama server.

## v0.3 (build 12)
- Budget history: changing a budget no longer changes past months. Choose whether it applies from this month, from next month, or to every month.

## v0.3 (build 11)
- Receipt progress: a live bar with stages and time left, on every page.
- Receipts can be entered by hand, item by item, without AI.
- Photos are kept 14 days after scanning, saved or not; the items are kept for good.
- Smaller photos, so reading is faster.

## v0.3 (build 10)
- Receipt scanning with your own Ollama server: photograph a receipt, review its items, and have them split between categories. Choices are remembered.

## v0.3 (build 9)
- Recurring transactions that add themselves, with an Upcoming list.
- Search and filters across all transactions.
- Trends: spending and income by month and category.
- Undo for deletions, and Recently deleted in Settings.

## v0.1 (build 8)
- Automatic daily backups, built in, with status in Settings and a warning if they stop.
- `ledger-restore` to list and restore backups.

## v0.1 (build 7)
- Project management: automated tests, this changelog, a to-do list, and a branch workflow.
- `ledger-deploy` refuses to release anything that isn't on `main` or fails its tests.
- No changes to the app itself.

## v0.1 (build 6)
- People choose a name at signup; the app shows it instead of the username.

## v0.1 (build 5)
- Data encryption is off unless chosen.

## v0.1 (build 4)
- HTTPS is off by default, with a checkbox at first setup.
- Data encryption is optional per account; the administrator can reset unencrypted accounts' passwords.
- Support for running behind another reverse proxy.
- Licensed under AGPL 3.

## v0.1 (build 3)
- Optional shared budgets.
- HTTPS can be made optional.
- Build numbers.

## v0.1 (build 2)
- Redesign for laptop, iPad and phone, with light and dark modes.
- Accounts, sign-in, encryption and HTTPS.
- First-time setup instead of sample data.
- Settings, spending budget and sub-categories.

## v0.1 (released)
- First mockup.
