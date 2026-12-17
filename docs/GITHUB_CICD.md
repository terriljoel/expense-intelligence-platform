# GitHub CI/CD setup

The workflow `.github/workflows/pipeline.yml` (*Test and deploy*) tests every
pull request and every push to `main` and `release`. Only `release` deploys:

| Event | What runs |
|---|---|
| PR, or push to `main` | tests (ruff, migrations, pytest on Postgres 18, image build) |
| push to `release` (merging a `main` → `release` PR) | tests, then build, push to GHCR, deploy to server-nazareth, git tag |
| **Run workflow** with a `version` | redeploys that existing release without building (rollback) |

How the whole flow works: `docs/DEPLOYMENT.md`. Server side and day-to-day operation: `docs/self-hosting.md`.

## Versions

The version is the first `vX.Y.Z` in the merge commit message, which includes
the release PR's title. Without one, the latest tag's patch number goes up by
one (`v0.2.1` → `v0.2.2`). The run fails before building if that tag exists
or isn't newer than the latest. The image is
`ghcr.io/terriljoel/expense-intelligence:<version>`; the package is public,
like the repo, and holds no secrets (they live in `app.env` on the server).

## Branch `release`

Created from `main`. **Settings → Rules → Rulesets**, a branch ruleset for
`release`: restrict deletions, block force pushes, require a pull request,
require the status check `test`.

## Environment `production`

**Settings → Environments → production.** Deployment branches: `release`.
Only the deploy job uses it.

| Secret | Value |
|---|---|
| `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` | Tailscale → Settings → Trust credentials → OAuth, scope *Keys → Auth Keys: Write*, tag `tag:ci` |
| `DEPLOY_SSH_KEY` | private half of the deploy key (`pbcopy < deploy_key`); the public half is in the server's `authorized_keys` |
| `DEPLOY_KNOWN_HOSTS` | `ssh-keyscan -t ed25519 100.112.110.21`, without the `#` line |

| Variable | Value |
|---|---|
| `DEPLOY_HOST` | `100.112.110.21` |

Workflow permissions (Settings → Actions → General) stay at the read-only
default; the deploy job asks for `contents: write` (tag) and `packages: write`
(GHCR) itself.

## Tailscale

The tailnet policy needs `tag:ci` in `tagOwners` and a grant from `tag:ci` to
the server's port 22 only; see `deploy/tailscale-policy.example.hujson`. The
runner joins as an ephemeral node and is removed after the job.

## Rotating credentials

- Deploy key: new pair, update `DEPLOY_SSH_KEY` and the server's `authorized_keys`.
- Tailscale: revoke the OAuth credential, make a new one, update both secrets.
- Paste secrets straight from their source into GitHub, never through chat,
  screenshots or an editor tab.

## Left over from Azure

The old `production` secrets and variables (`NEON_DATABASE_URL`, `ACR_*`,
`AZURE_WEBAPP_*`) are unused. Delete them when the Azure fallback ends
(after 2026-12-31).
