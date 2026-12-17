# Spec: Self-hosting on the OMV server

Status: Implemented (2026-12-17)   ·   Owner: Terril   ·   Date: 2026-12-16

## Problem & goal
Production runs on the Azure Web App free tier with the database on Neon's free tier. Both sleep when idle, so the first request after a break takes tens of seconds. We will move the app **and** its database to the owner's OpenMediaVault server, reachable only over Tailscale. Releases move to a `release` branch: `main` stays the development branch, and merging `main` into `release` deploys.

## Users / context
- A few known people and devices, all on Tailscale: the owner's tailnet plus the server shared with other households.
- One admin (the owner) runs the moves and the releases.

## Decisions (2026-12-16)
- **One host:** `server-nazareth`, running OpenMediaVault on Debian 13, x86_64, 7.6 GB RAM, 211 GB free on `/`. It runs both the app and Postgres.
- **Docker through OMV:** omv-extras plus the `openmediavault-compose` plugin. No Docker install from the command line beside OMV's.
- **Postgres 18 everywhere** (decision 2026-12-17): Neon runs PostgreSQL 18.7, and a restore into 16 would be an unsupported downgrade. The server runs `postgres:18-alpine` on an internal compose network with **no published port**. CI and `scripts/test-local.sh` move from 16 to 18 so tests match production.
- **Branches (decision 2026-12-17):** `main` is the development branch; feature PRs into `main` run the tests only. A PR from `main` into a protected `release` branch is a release: merging it runs the tests, builds, deploys and tags. The version is the `vX.Y.Z` in the release PR title if there is one, otherwise the latest tag with the patch number raised. A separate release repo was ruled out (code sync and doubled secrets, no gain for a public repo). This replaces the earlier tag-push trigger.
- **Image handling on the server:** `deploy.sh` pulls `ghcr.io/…:<tag>` and retags it `expense-intelligence:current` (the old one becomes `:previous`). The compose file always runs `:current`, so it never needs editing per release, and **Up/Down** in the OMV web page keeps working.
- Access is through **Tailscale only**: `tailscale serve` for HTTPS at `https://server-nazareth.tailbc5159.ts.net`, no Funnel, other people through node sharing. (MAC filtering was ruled out because MAC addresses don't cross the internet.)
- The **repo stays public**. Deploys use a GitHub-hosted runner that joins the tailnet for the length of the job. No self-hosted runner.
- **Cutover:** a short planned downtime. Azure and Neon stay idle for 2 weeks as a fallback.
- **Disks:** the live Postgres data is in the plain folder `/var/lib/expense-intelligence/pgdata` on the system SSD (`sdc2`, `/`; deliberately not an OMV shared folder, so it can never be shared by accident), mounted at `/var/lib/postgresql` (the Postgres 18 image keeps data in `18/docker` below it). Weekly dumps go to shared folder `db_backups` on the HDD (`sda1`, 931 GB). Docker storage and the compose files (`docker`, `appdata`) are on the HDD. The NTFS disk `sdb` is not used.
- **Backups** are local (on the other disk) for now; offsite copies are a follow-up. Weekly, not nightly (decision 2026-12-17): the owner accepts losing up to a week of entries.
- Receipt images **stay in Azure Blob storage**, and OCR stays on Azure Document Intelligence.

## Requirements & acceptance criteria
| ID | Requirement | Acceptance criteria (testable) | Test(s) |
|----|-------------|--------------------------------|---------|
| SH1 | Postgres runs privately on the server | WHEN the stack is up THE SYSTEM SHALL run `postgres:18-alpine` with data in a host folder, healthy through `pg_isready`, and reachable only from the compose network (`docker compose port db 5432` shows nothing; `ss -ltn` shows no 5432) | manual: runbook step 3 |
| SH2 | The app runs from a compose file in the repo | WHEN the stack from `deploy/compose.prod.yml` is brought up THE SYSTEM SHALL start `expense-intelligence:current` after the database is healthy, publish its port only on `127.0.0.1:8000`, read secrets from `app.env` and `db.env` next to the stack (never in the repo or image), restart unless stopped, and report healthy through `/health/ready` | manual: runbook step 4 |
| SH3 | HTTPS through Tailscale | WHEN a tailnet device opens `https://server-nazareth.tailbc5159.ts.net` THE SYSTEM SHALL serve the app with a valid certificate, login SHALL set a `Secure` cookie (`SESSION_COOKIE_SECURE=true`), and POST requests SHALL pass the same-origin check (needs `X-Forwarded-Proto: https` from `tailscale serve`) | manual: login in a browser, inspect the cookie |
| SH4 | Only allowed devices and users get in | WHEN a device is not in the tailnet and the node is not shared with it THE SYSTEM SHALL be unreachable; shared users SHALL reach only port 443 on the server; device approval SHALL be on; an example policy lives in `deploy/tailscale-policy.example.hujson` | manual: test from a shared account and from a non-tailnet network |
| SH5 | Release-branch deploy without Azure | WHEN a commit lands on `release` THE SYSTEM SHALL run the tests, choose the version (PR title `vX.Y.Z`, else patch bump of the latest tag), push `ghcr.io/<owner>/expense-intelligence:<version>` (public), push the git tag `<version>`, join the tailnet as an ephemeral `tag:ci` node, and over SSH run `deploy.sh <tag>`, which pulls the image, runs `alembic upgrade head` in a one-off container, switches `:current`, restarts the app and waits for it to be healthy; WHEN the tests or migrations fail THE SYSTEM SHALL NOT restart the app; WHEN the new app is not healthy THE SYSTEM SHALL switch back to `:previous`; WHEN a pull request is merged to main THE SYSTEM SHALL NOT deploy; WHEN the chosen version tag already exists THE SYSTEM SHALL fail before building | manual: first release PR; `pipeline.yml` review |
| SH6 | The CI network path is minimal | `tag:ci` SHALL reach only the server's port 22; the SSH key of a `deploy` user (not in the `docker` group) SHALL be limited by `command=` in `authorized_keys` to `sudo -n /usr/local/sbin/expense-deploy <ref>`, sudo SHALL allow that one root-owned script only, and the script SHALL reject any argument that is not `vX.Y.Z` or `sha-<12 hex>` | manual: an SSH attempt with another command is refused |
| SH7 | Rollback | WHEN the workflow is run manually with `version=vX.Y.Z` (an existing tag) THE SYSTEM SHALL deploy that image without building it (the migration step is a no-op on the same Alembic head and fails safely across one) | manual: roll back to the previous tag and forward again |
| SH8 | Data moved from Neon without loss | WHEN the runbook cutover is done THE SYSTEM SHALL show `alembic current` = head and equal row counts for every table on Neon and the server, and an existing user SHALL log in and open a receipt image | manual: runbook step 5, count script |
| SH9 | Weekly local backups | WHEN Sunday 02:30 passes THE SYSTEM SHALL write `pg_dump -Fc` to `db_backups` on the HDD (a different disk from `pgdata`), keep the newest 14, and a restore into a scratch database SHALL succeed once | manual: timer status and a restore test |
| SH11 | Tests run on the production Postgres major | WHEN CI or `scripts/test-local.sh` runs THE SYSTEM SHALL use `postgres:18-alpine` | CI run, `scripts/test-local.sh` |
| SH10 | Docs match reality | `docs/self-hosting.md` (runbook), `docs/GITHUB_CICD.md` and the AGENTS.md "Gotchas" SHALL describe the new deploy; the Azure and Neon steps SHALL be removed from `pipeline.yml` | review |

## Non-goals (explicitly out of scope)
- Moving receipt images off Azure Blob storage, or OCR off Azure Document Intelligence.
- Offsite backups, high availability, monitoring and alerting.
- Public access (Funnel, port forwarding), a self-hosted runner, making the repo private.
- Changes to app code. If one turns out to be needed, stop and amend this spec.
- Deleting Azure and Neon resources. The owner does that after the 2-week fallback.

## Constraints
- Stack: `postgres:18-alpine`, Python 3.11 image unchanged, Docker through the OMV compose plugin.
- Must reuse: `apps/api/Dockerfile`, the `test` job, the tag rules in `pipeline.yml`, `/health/ready`, and `X-Forwarded-Proto` handling (`request_scheme`).
- New GitHub Actions (to verify and pin by version or SHA before use): `tailscale/github-action`. `docker/login-action` replaces `azure/login` for GHCR.
- GitHub secrets: `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`, `DEPLOY_HOST`. The database password lives only in the env file on the server. `NEON_DATABASE_URL` is removed after cutover.
- The `docker` group is effectively root, so the `deploy` user is **not** in it; it gets root only through the one sudo rule in SH6.

## Edge cases & errors
- Neon is PostgreSQL 18.7: run `pg_dump` from `postgres:18-alpine` (same major).
- Neon-specific roles or extensions in the dump: restore with `--no-owner --no-privileges`.
- The database is unhealthy at deploy time: the migration fails, and the old app container keeps running.
- A device connects through a Tailscale relay (DERP) instead of directly: slower but works; `tailscale ping` shows which.
- The disk is full: Docker images pile up, so `deploy.sh` prunes images older than the last 3 tags.
- A rollback across a migration: SH7 doesn't downgrade the schema. Only roll back to a tag with the same Alembic head, or restore a backup.
- The database and its backups share one machine: a server loss loses both until offsite backups exist (follow-up).

## Open questions
- [x] Neon's Postgres major version: 18.7 (answered 2026-12-17).
- [x] Tailnet: `tailbc5159.ts.net` (answered 2026-12-17).
- [x] `tailscale serve` sends `X-Forwarded-Proto: https` and the original host (2026-12-17 smoke test: same-origin POST reached auth with 401; foreign and `http://` origins got 403). The `Secure` cookie was confirmed on the first real login after cutover.

## Proposed follow-ups (not in this feature)
- Move receipt images to local storage (`RECEIPT_STORAGE_PROVIDER=local`, a volume on the server) and copy over existing blobs.
- Offsite backup copies (USB, another site or cloud), and backup alerts.
- Install `tesseract-ocr` in the image if OCR moves off Azure.
- Remove the Azure and Neon resources and their config once the fallback ends.
- Move the local-dev `docker-compose.yml` to Postgres 18. That needs a dump and restore of each developer's existing 16 volume, so it isn't done here.

## Implementation steps
Server steps are done by the owner with guidance; repo steps are one commit each, after approval.
1. Server: install omv-extras and the compose plugin, enable Docker.
2. Server: choose the data and backup folders, and the `deploy` user.
3. Repo: CI and `test-local.sh` on Postgres 18 [SH11]; then `deploy/compose.prod.yml` (db + app), `deploy/deploy.sh`, `deploy/app.env.example`, `deploy/db.env.example`, `deploy/tailscale-policy.example.hujson` [SH1, SH2, SH4, SH6]
4. Server: first start with an empty database, `tailscale serve`, smoke test [SH1–SH3]
5. Repo: `pipeline.yml` deploy job on `release`: version choice, GHCR, tag, Tailscale, SSH deploy, rollback input [SH5, SH7]; owner creates the `release` branch from `main` and protects it (PRs only, tests must pass)
6. Server: cutover from Neon with the row-count check; backup timer [SH8, SH9]
7. Repo: `docs/self-hosting.md` runbook, `GITHUB_CICD.md`, AGENTS.md [SH10]

## Verification (2026-12-17)
- SH5, SH6: first release `v0.2.1` ran test, build, GHCR push, Tailscale, SSH deploy and tag; the deploy key is refused for `latest` and `bash -i`; `deploy` can't run other commands through sudo.
- SH8: Azure stopped, Neon dumped and restored with exit 0; row counts equal on all 30 tables; Alembic `027_expense_groups`; real login and receipt images checked.
- SH9: first backup 1.4 MB; restore into `restore_test` succeeded; timer active (weekly).
- Not yet exercised: SH7 rollback, SH4 test from a shared account and from outside the tailnet.
