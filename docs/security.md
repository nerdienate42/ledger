# Security and privacy

## What leaves your server

Ledger doesn't track you or report back to anyone. It only connects to:

- **GitHub**, once a day, to check for a new release (and to download one when you update);
- **the AI you choose**, if you set up receipt scanning: your own Ollama server, or an online service such as Google Gemini or OpenAI, which then receives receipt photos, their items and your category names, for encrypted accounts too;
- **your devices' notification services** (Apple, Google, Mozilla or Microsoft), if you turn notifications on. Messages are encrypted for your device, so those services can't read them, though they can see that a message was sent and from which internet address.

## Encryption

Encryption is each person's choice, made when they create their account, and can be changed later in Settings > General. It's off by default.

- Each account has a random AES-256-GCM data key. With encryption on, it's locked by your password and your recovery code (using scrypt), so only you can open your budget: not the administrator, and not anyone with a copy of the database or a backup.
- Amounts, dates, notes, categories, payment accounts, receipts and settings are encrypted. Names, usernames and the month of each transaction are not.
- **No one can reset your password without your recovery code.** Keep it somewhere safe.
- With encryption off, the data key is stored beside the data, so anyone with the database file can read it, and the administrator can reset your password (`sudo ledger reset-password USERNAME`). Turning encryption on later doesn't protect older backups.
- A shared budget has its own key, handed over inside the invitation link. Removing a member ends their access through the app, but doesn't change the key.

## Signing in

- A sign-in lasts 30 days at most, and ends sooner if the device isn't used for 14 days.
- **Security alerts**: a notification when a new device signs in, or a password is changed or reset. On by default; turn them off in Settings > General. Each browser is recognised by a long-lived cookie holding a random id, of which only a hash is stored.
- **Too many wrong passwords**: after 10 failed sign-ins in a day, an account makes each further try wait, doubling from a minute up to an hour, wherever the tries come from. Each internet address is limited too.

### Passkeys (Face ID and Touch ID)

Optional, in Settings > General. A passkey signs in without the password: Face ID, Touch ID, Windows Hello, an Android screen lock or a security key confirms it's you, so it counts as two factors and no authenticator code is asked for. Passkeys are saved in the device's password manager (iCloud Keychain on Apple devices), so they reach your other devices too.

- Passkeys belong to a web address, so Ledger must be opened at its domain name with HTTPS, such as `https://ledger.example.com`. They don't work at an IP address, and one made at one address doesn't work at another.
- For accounts with encryption on, the passkey also unlocks the data (using the WebAuthn PRF extension). That needs iOS or iPadOS 18, a current Mac, or a recent Chrome or password manager; elsewhere Ledger says it can't, and the password still works. Turning encryption on removes passkeys that can't unlock.
- Only the public key is stored, plus the sealed data key for encrypted accounts. Any passkey provider works.
- Adding one needs your current password, and sends a security alert. Removing one in Ledger doesn't delete it from your device's passwords.

### Two-factor sign-in

Optional for each person (Settings > General), or required for everyone (Settings > Admin). It works with any authenticator app, and gives you backup codes; you can also skip the code on a device for 30 days. The secret and backup codes are sealed with the account's data key. A recovery code turns it off too, and the administrator can turn it off for someone, but still can't sign in as them.

### App lock

Optional for each device, in Settings > General: ask for Face ID, Touch ID or the password every time Ledger opens, or after 1, 5 or 15 minutes away.

- The server enforces it: a locked device gets no budget data, however the page is reloaded, until it unlocks with one of your passkeys or your password.
- With "every time" on, the page is covered as soon as Ledger is put away, so the phone's app switcher doesn't show your budget.
- After the server restarts, every device with app lock starts locked.

## Notifications

Optional, for each device, in Settings > General. They use Web Push, so Ledger must be opened over HTTPS with a certificate the device trusts (your own domain is easiest), and the server needs to reach the internet. On iPhones and iPads, Ledger must be added to the home screen first.

## HTTPS and your network

- Ledger serves plain HTTP itself, which is fine for trying it out at home. Your passwords and budget then cross your network unencrypted, so for everyday use, and always before it can be reached from outside your home, put a reverse proxy in front for HTTPS. See the [reverse proxy guide](reverse-proxy.md).
- Ledger only believes forwarded addresses and HTTPS from a proxy on the same machine or at `LEDGER_PROXY_IP`. `LEDGER_PROXY_ONLY=1` makes it answer only its proxy, and `LEDGER_PROXY_SECRET` has the proxy prove itself with a header too. Ledger won't start with settings that would lock everyone out.
- HTTPS can be required at first setup or later in Settings. Plain-HTTP sign-ins then end.
- Cookies ignore ports, so two copies of Ledger at the same address see each other's cookies; each only reads its own. A separate domain name for each keeps them fully apart.

## Deleted data

Deleted transactions, recurring items and shared budgets can be restored for 30 days, then they're erased. Data from deleted accounts stays in backups until they expire, and accounts without encryption can be read from a backup.

## Reporting a problem

If you find a security problem, please report it privately rather than in a public issue: see [SECURITY.md](../SECURITY.md).

## Credits

The QR code for two-factor sign-in is drawn by [qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator) 1.4.4 (MIT).
