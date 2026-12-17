# How deployment works

This page follows a change from a feature branch to the live app on my home
server. The GitHub settings are in [GITHUB_CICD.md](GITHUB_CICD.md) and the
server runbook is in [self-hosting.md](self-hosting.md).

## Two branches

`main` is the development branch. Feature branches are merged into it through
pull requests, and every pull request and every push to `main` runs the tests.
Nothing is deployed from `main`.

`release` is what runs in production. It only changes through a pull request
from `main`, and that pull request can only be merged when the tests pass.
Merging it is the release.

```mermaid
flowchart LR
    F[feature branch] -- PR, tests --> M[main]
    M -- PR, tests --> R[release]
    R -- GitHub Actions --> G[(GHCR image vX.Y.Z)]
    G -- Tailscale + SSH --> S[home server]
```

## What happens when `release` changes

The workflow is `.github/workflows/pipeline.yml`. It has two jobs.

**Test.** It starts a throwaway PostgreSQL 18, applies all migrations, loads the
seed data and runs ruff and pytest. Then it builds the Docker image once to
make sure the Dockerfile still works.

**Deploy** runs only after the tests pass:

1. It picks the version. If the release pull request's title contains a version
   such as `v0.3.0`, that one is used. Otherwise the patch number of the latest
   tag goes up by one (`v0.2.1` becomes `v0.2.2`). If the tag already exists,
   the job stops here.
2. It builds the image and pushes it to the GitHub Container Registry as
   `ghcr.io/terriljoel/expense-intelligence:<version>`.
3. It joins my Tailscale network as a temporary device tagged `tag:ci`. The
   device disappears again when the job ends.
4. It connects over SSH as the user `deploy` and sends just the version number.
5. If the server reports success, it tags the commit with the version.

## What happens on the server

The SSH key can't open a shell. Whatever the runner sends is handed to one
script, `expense-deploy` (`deploy/deploy.sh` in the repo), which accepts
nothing but a version like `v1.2.3`. The script then:

1. pulls the new image;
2. makes sure the database container is healthy;
3. runs the database migrations in a one-off container from the new image;
4. tags the new image `expense-intelligence:current` and keeps the old one as
   `:previous`;
5. restarts the app and waits up to two minutes for it to report healthy.

If the migrations fail, the running app isn't touched. If the new app doesn't
become healthy, the script puts `:previous` back and the deploy fails, so the
old version keeps running and the commit doesn't get a tag. Old images beyond
the last three are deleted.

The site is down only for the few seconds the app container takes to restart.

## Rolling back

In GitHub go to Actions → *Test and deploy* → **Run workflow**, choose the
`release` branch and type an existing version, for example `v0.2.1`. That image
is deployed again without building anything. Migrations are not undone, so only
roll back to a version with the same database schema, or restore a backup
(see [self-hosting.md](self-hosting.md)).

## Why this is safe with a public repository

- The runner can reach exactly one thing on my network: port 22 on the server.
  The Tailscale policy allows nothing else for `tag:ci`.
- The SSH key only works from Tailscale addresses, can't open a shell or
  forward ports, and can only run the deploy script.
- The `deploy` user has no password and isn't in the `docker` group. It can
  run the deploy script as root and nothing else.
- The secrets for this (the Tailscale credential and the SSH key) are stored
  in a GitHub environment that only the `release` branch can use. Pull
  requests from forks never see them.
- The app's own secrets (database password, Azure keys) never leave the
  server. The image only contains code that is already public.

## Before December 2026

Until then a version tag deployed the app to an Azure App Service, with images
in Azure Container Registry and the database on Neon. Why that changed is
described in [self-hosting.md](self-hosting.md#why-it-is-self-hosted).
