# Self-hosting runbook (server-nazareth)

Production runs on my OpenMediaVault server, reachable only over
Tailscale at **https://server-nazareth.tailbc5159.ts.net**. Decisions and
requirements: `specs/self-hosting/spec.md` (SH1–SH11).

## Why it is self-hosted

Until December 2026 the app ran on Azure. The API was on a free-tier App
Service, the images were in Azure Container Registry, and the database was on
Neon's free tier. The registry was the one paid part, at about €5 a month. The
free tiers were also slow: the App Service and Neon both go to sleep when
nobody is using them, so the first page after a break could take tens of
seconds to load.

So I moved it to my home server. It's an OpenMediaVault machine that runs the
app and PostgreSQL 18 in Docker. There's no monthly bill, and pages open in
well under a second because nothing has to wake up first. The server is only
reachable over Tailscale, which also provides the HTTPS certificate; no port
is open to the internet. Receipt images and OCR still go to Azure Blob storage
and Azure Document Intelligence for now.

Releases go through a `release` branch. When a pull request from `main` is
merged into `release`, GitHub Actions runs the tests, builds the image, joins
the tailnet and deploys to the server. Merging into `main` only runs the
tests. The database is backed up once a week. The rest of this document is the
runbook: server setup, releases, rollbacks and restoring a backup.

## What runs where

| Piece | Where |
|---|---|
| Host | `server-nazareth`: OMV 8 on Debian 13, Tailscale IP `100.112.110.21` |
| Docker | from omv-extras + the `openmediavault-compose` plugin; Docker root dir in shared folder `docker` (HDD) |
| Stack folder | `/srv/dev-disk-by-uuid-1d3df319-1067-45ba-9149-60c7dcfb44b7/appdata/expense-intelligence` (root-only): `expense-intelligence.yml` (= `deploy/compose.prod.yml`), `app.env`, `db.env` (both mode 600) |
| Postgres 18 data | `/var/lib/expense-intelligence/pgdata` on the system SSD, owned by uid/gid **70**, mode 700 |
| Backups | shared folder `db_backups` on the HDD, `expense-YYYY-MM-DD_HHMM.dump`, newest 14 kept |
| HTTPS | `tailscale serve --bg 8000` (no Funnel); the app listens on `127.0.0.1:8000` only, Postgres has no published port |
| Receipt images, OCR | still Azure Blob storage and Azure Document Intelligence (keys in `app.env`) |
| Deploy entry point | `/usr/local/sbin/expense-deploy` (= `deploy/deploy.sh`), config `/etc/default/expense-deploy` |
| Backup | `/usr/local/sbin/expense-backup` (= `deploy/backup.sh`), `expense-backup.timer`, Sundays 02:30 |

Shell helpers used below (bash on the server; `appdata` is root-only, so never `cd` into it):

```bash
STACK=/srv/dev-disk-by-uuid-1d3df319-1067-45ba-9149-60c7dcfb44b7/appdata/expense-intelligence
DC="sudo docker compose --project-directory $STACK -f $STACK/expense-intelligence.yml"
BK=/srv/dev-disk-by-uuid-1d3df319-1067-45ba-9149-60c7dcfb44b7/db_backups
```

## Releasing

The full flow is explained in `docs/DEPLOYMENT.md`; the short version:

1. Merge feature PRs into `main` (tests only).
2. Open a PR from `main` into `release`. Put `vX.Y.Z` in the title to pick the
   version; without one, the latest tag's patch number goes up by one.
3. Merge it. The pipeline tests, builds `ghcr.io/terriljoel/expense-intelligence:<version>`,
   joins the tailnet as an ephemeral `tag:ci` node, runs `ssh deploy@100.112.110.21 <version>`
   and tags the commit. Watch it under **Actions**.

`deploy.sh` pulls the image, runs `alembic upgrade head` in a one-off
container, retags the image as `expense-intelligence:current` (the old one
becomes `:previous`) and restarts the app. If the new app isn't healthy within
2 minutes, it switches back to `:previous` and fails. A failed migration
leaves the running app untouched.

**Rollback:** Actions → *Test and deploy* → **Run workflow**, *Use workflow
from* `release`, version `vX.Y.Z` (an existing tag). It redeploys that image
without building. Migrations are not downgraded: roll back only to a release
with the same Alembic head, or restore a backup.

## Day-to-day

```bash
$DC ps                          # both containers should be (healthy)
$DC logs --tail 50 app
curl -s https://server-nazareth.tailbc5159.ts.net/health/ready; echo
sudo docker image ls expense-intelligence     # :current and :previous
systemctl list-timers expense-backup.timer --no-pager
sudo journalctl -u expense-backup.service -n 5 --no-pager
```

Up/Down in the OMV compose page also works: the compose file always runs `:current`.
After editing `app.env`, apply it with `$DC up -d --wait app`.

## Backups and restore

The timer runs `expense-backup` every Sunday at 02:30 (a missed run happens at the next boot), so up to a week of entries can be lost. Run one by hand before risky changes.
Run one now with `sudo systemctl start expense-backup.service`.

Restore test into a scratch database (keeps production untouched):

```bash
NEW=$(sudo ls -1 $BK/expense-*.dump | tail -1)
$DC exec -T db sh -c 'createdb -U "$POSTGRES_USER" restore_test'
sudo cat "$NEW" | $DC exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d restore_test --no-owner'
$DC exec -T db sh -c 'psql -U "$POSTGRES_USER" -d restore_test -Atc "select version_num from alembic_version" && dropdb -U "$POSTGRES_USER" restore_test'
```

Restoring over production (data since that dump is lost):

```bash
$DC stop app
$DC exec -T db sh -c 'dropdb -U "$POSTGRES_USER" --force "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
sudo cat "$NEW" | $DC exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges --single-transaction --exit-on-error'
$DC up -d --wait app
```

Backups are on another disk of the same machine. Offsite copies are a follow-up.

## Rebuilding the server from scratch

1. **Docker:** OMV → System → Plugins: install omv-extras, then
   `openmediavault-compose`. In Services → Compose → Settings choose the shared
   folders for compose files (`appdata`) and the Docker root dir (`docker`),
   then Apply.
2. **Data folder:** `sudo install -d -m 700 -o 70 -g 70 /var/lib/expense-intelligence/pgdata`.
   It must belong to uid 70 (the image's `postgres` user); a root-owned folder
   makes the database fail with `mkdir: can't create directory '/var/lib/postgresql/18/': Permission denied`.
3. **Stack:** in Services → Compose → Files add `expense-intelligence` with the
   contents of `deploy/compose.prod.yml`. Create `db.env` and `app.env` in the
   stack folder from `deploy/*.env.example` (`sudo nano`, then `sudo chmod 600`).
   Plain `NAME=value` lines, no quotes. Copy secrets straight from their source,
   never through chat or a shared editor.
4. **Deploy user** (no password, not in the `docker` group, OMV's `_ssh` group so it may log in):
   ```bash
   sudo useradd --create-home --shell /bin/bash --groups _ssh deploy && sudo passwd -l deploy
   sudo install -m 755 -o root -g root deploy/deploy.sh /usr/local/sbin/expense-deploy
   printf 'STACK_DIR=%s\nBACKUP_DIR=%s\n' "$STACK" "$BK" | sudo tee /etc/default/expense-deploy
   echo 'deploy ALL=(root) NOPASSWD: /usr/local/sbin/expense-deploy' | sudo tee /etc/sudoers.d/expense-deploy
   sudo chmod 440 /etc/sudoers.d/expense-deploy && sudo visudo -c
   ```
5. **Deploy key:** make a key pair on a laptop (`ssh-keygen -t ed25519 -N "" -f deploy_key`),
   put the private key into the GitHub secret `DEPLOY_SSH_KEY`, then delete it locally.
   On the server, `/home/deploy/.ssh/authorized_keys` (owner `deploy`, mode 600) holds one line:
   ```
   restrict,from="100.64.0.0/10",command="sudo -n /usr/local/sbin/expense-deploy \"$SSH_ORIGINAL_COMMAND\"" ssh-ed25519 AAAA... github-deploy
   ```
   Don't use OMV's per-user "Public keys" field: it can't hold these restrictions.
   Check: `ssh -i deploy_key deploy@100.112.110.21 latest` must answer `refusing ref 'latest'`.
6. **Backups:** install `deploy/backup.sh` as `/usr/local/sbin/expense-backup` (root, 755),
   copy `deploy/expense-backup.{service,timer}` to `/etc/systemd/system/`, then
   `sudo systemctl daemon-reload && sudo systemctl enable --now expense-backup.timer`.
7. **HTTPS:** `sudo tailscale serve --bg 8000`. The first request after that
   takes ~15 s while the certificate is issued.
8. **Tailscale and GitHub:** see `docs/GITHUB_CICD.md`. Then trigger a deploy
   (Run workflow with the latest tag) to pull the image.
9. **Data:** restore the newest backup over the empty database (above).

## Known quirks

- `docker compose up` reuses an unhealthy container; after fixing its cause use `$DC down` then `$DC up -d --wait`.
- OMV writes `compose.override.yml` and an `expense-intelligence.env` next to the stack; both only hold OMV headers and can be ignored.
- `sudo` resets the environment: pass variables into containers with `--env-file`, not `-e VAR`.
- The app needs `postgresql+psycopg://` URLs; `psql`/`pg_dump` need plain `postgresql://`.

## Cutover from Azure and Neon (done 2026-12-17)

Azure App Service stopped, `pg_dump -Fc --no-owner --no-privileges` from Neon
(PostgreSQL 18.7) restored with `--single-transaction --exit-on-error`, row
counts equal on all 30 tables, Alembic head `027_expense_groups`, login checked.
The dump is kept as `$BK/neon-cutover.dump`. Azure and Neon stay idle until
2026-12-31 as a fallback; to fall back, start the App Service again (data
written on the server since the cutover would have to be copied back).
