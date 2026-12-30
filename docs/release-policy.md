# Release policy

How changes move from an idea to the version most people use.

## Branches

| Branch | What it is | Runs where |
|---|---|---|
| `development` | Where changes are built and tried | The development instance |
| `beta` | Versions refined enough for daily use, to find what testing missed | Production on this server |
| `main` | Versions proven on beta; what most people will use | Published (GitHub, once Ledger is there) |

Changes only ever move in one direction: **development → beta → main**. The one exception is an urgent fix (see [Fixes](#fixes)).

## Working on development
- **Feature branches.** Anything bigger than a small fix gets its own short-lived branch from `development`, named for what it does (such as `passkeys`), and merged back when it's done. An idea that doesn't work out is dropped by deleting its branch, without unpicking `development`. Small fixes can go straight onto `development`.
- **Every build is tested.** All automated tests pass before a build is handed over for review, and new behavior gets new tests.
- **Builds are numbered.** `BUILD` in `server.py` goes up by one for each build handed over, and never resets. The development instance shows it, such as "v0.4.0 (build 23)".
- **Merged branches are deleted.** Their history stays in `development`.

## Promoting to beta
When a development build is ready for daily use, it's merged into `beta`, tagged, and released to production:
```
git switch beta && git merge --no-ff development
git tag v0.4.0-beta.1
ledger-deploy --check v0.4.0-beta.1
ledger-deploy v0.4.0-beta.1
```
- **Tags:** `vX.Y.Z-beta.N`, counting up from 1 for each beta of the same version.
- **`ledger-deploy` checks it.** It only releases tags on `beta` (including a main release once `main` is merged into `beta`), runs the tests first, backs up the production database, and goes back to the previous release if the new one doesn't start. Going back to an earlier release that ran here before is also allowed.

## Promoting to main
**This is the owner's decision.** There's no minimum time on beta: promote when you're confident it works the way you want. A few weeks of daily use without new problems, including at least one month-end, is a good sign, but it's guidance, not a rule.
```
ledger-promote --check v0.4.0-beta.3
ledger-promote v0.4.0-beta.3
```
- **Only a beta that has run in production** can be promoted. `ledger-promote` refuses anything else.
- **The exact commit you ran becomes the release.** It's merged into `main` and tagged with the plain version (`v0.4.0-beta.3` becomes `v0.4.0`), so what's published is exactly what you used.
- **Nothing is ever committed directly to `main`.** It only receives `beta`.

## GitHub
The repository on GitHub holds `main` and `beta`, with their version tags. `development` stays on the server.
- After a beta release: `git push origin beta vX.Y.Z-beta.N`
- After promoting to main: `git push origin main vX.Y.Z`
- Never force-push either branch, so what's on GitHub only ever moves forward.

## Fixes
- **Usually:** fix on `development` and promote as usual.
- **Urgent** (wrong figures, lost data, security): fix directly on `beta` (or a short branch from it), tag the next beta and release it. Then merge `beta` back into `development` straight away, so the fix isn't lost.

## Version numbers
`vMAJOR.MINOR.PATCH`, set in `VERSION` in `server.py` at the start of each cycle to the release being worked towards:
- **PATCH** (0.4.0 → 0.4.1): fixes only
- **MINOR** (0.4 → 0.5): new features
- **MAJOR** (0.x → 1.0): when Ledger is ready to be trusted with real money by people other than its owner. Before 1.0, anything may still change.

| Where | Shows |
|---|---|
| Development | v0.4.0 (build 23) |
| Production (beta) | v0.4.0-beta.1 (build 23) |
| Main | v0.4.0 |

## Database changes
**Upgrades only go forward.** Once a release has upgraded the database, an earlier release can't use it, so going back means restoring the backup `ledger-deploy` made just before the upgrade (`ledger-restore prod FILE`). That loses anything entered since. So:
- Database changes are additive (new tables or columns), never removing or renaming what's there.
- Each is appended to `MIGRATIONS` in `server.py`; one that has been released is never edited.
- Release notes say when a release changes the database.

## History before this policy
Up to v0.3.4, everything was released from `main`, tagged `vX.Y.Z-build.N`. `development` and `beta` both started from that `main` on 2026-11-26.
