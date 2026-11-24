# To do

## Before real data goes in
- [x] Daily backups, and a tested restore
- [ ] A copy of the backups somewhere other than this server
- [ ] Try it on a real phone, iPad and laptop
- [ ] Release to production (the release script's web server step has never run for real)

## Before opening it outside the home network
- [ ] Two-factor sign-in
- [ ] Test behind the real Caddy server

## Before GitHub
- [ ] Release only builds that have been tried in production first (see README); add a publish script that enforces it
- [ ] Check daily backups are running in production before trials
- [ ] Move this server's address out of ops/*.caddy, ops/Caddyfile and README.md
- [ ] Install instructions for other people
- [ ] Check the whole history for secrets; decide whether to publish it or start fresh
- [ ] Decide on author details and co-author credits in commits

## Known limits
- A budget has one amount for every month, so changing it changes how past months look
- Deleting an account can't be undone
- Recurring entries appear when someone opens the budget, because the server can't read encrypted data on its own
- Removing a member from a shared budget doesn't change its encryption key
- Browser behavior isn't covered by the automated tests, only the server

## Ideas
- Basic receipt reading without AI (Tesseract), so scanning works for people without Ollama
- One-command install (Docker Compose) with an optional Ollama service
- Keep receipt photos, as an option
