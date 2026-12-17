#!/usr/bin/env bash
# Deploy one released image of Expense Intelligence on this server.
# Spec: specs/self-hosting/spec.md (SH5, SH6, SH7).
#
# Installed root-owned as /usr/local/sbin/expense-deploy and run by CI as
#   ssh deploy@server <ref>   ->   sudo -n /usr/local/sbin/expense-deploy <ref>
# where <ref> is a release tag (v1.2.3) or a commit image (sha-0123456789ab).
#
# Steps: pull the image, migrate the database with it, retag it as :current,
# restart the app and wait until it is healthy. If the new app is not healthy,
# :previous is restored and the script fails.
set -euo pipefail

CONFIG=${EXPENSE_DEPLOY_CONFIG:-/etc/default/expense-deploy}
# shellcheck source=/dev/null
[[ -r "$CONFIG" ]] && source "$CONFIG"
# Set in $CONFIG on the server; the defaults suit the repo's compose file.
: "${STACK_DIR:?STACK_DIR must be set in $CONFIG}"
STACK_FILE=${STACK_FILE:-$STACK_DIR/expense-intelligence.yml}
IMAGE_REPO=${IMAGE_REPO:-ghcr.io/terriljoel/expense-intelligence}
LOCAL_IMAGE=${LOCAL_IMAGE:-expense-intelligence}
NETWORK=${NETWORK:-expense-intelligence}
KEEP_IMAGES=${KEEP_IMAGES:-3}
WAIT_SECONDS=${WAIT_SECONDS:-120}

log() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

[[ $# -eq 1 ]] || die "usage: expense-deploy <vX.Y.Z | sha-<12 hex>>"
ref=$1
[[ "$ref" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ || "$ref" =~ ^sha-[0-9a-f]{12}$ ]] \
  || die "refusing ref '$ref' (expected vX.Y.Z or sha-<12 hex>)"
[[ -f "$STACK_FILE" ]] || die "compose file not found: $STACK_FILE"

image="$IMAGE_REPO:$ref"
compose=(docker compose --project-directory "$STACK_DIR" -f "$STACK_FILE")

log "Pulling $image"
docker pull --quiet "$image" >/dev/null

log "Starting the database"
"${compose[@]}" up -d --wait --wait-timeout "$WAIT_SECONDS" db

log "Migrating the database with $ref"
docker run --rm --network "$NETWORK" --env-file "$STACK_DIR/app.env" \
  "$image" python -m alembic upgrade head

had_current=0
if docker image inspect "$LOCAL_IMAGE:current" >/dev/null 2>&1; then
  had_current=1
  docker tag "$LOCAL_IMAGE:current" "$LOCAL_IMAGE:previous"
fi
docker tag "$image" "$LOCAL_IMAGE:current"

log "Restarting the app on $ref"
if ! "${compose[@]}" up -d --wait --wait-timeout "$WAIT_SECONDS" app; then
  "${compose[@]}" logs --tail 50 app >&2 || true
  if [[ $had_current -eq 1 ]]; then
    log "New app is not healthy; restoring the previous image" >&2
    docker tag "$LOCAL_IMAGE:previous" "$LOCAL_IMAGE:current"
    "${compose[@]}" up -d --wait --wait-timeout "$WAIT_SECONDS" app \
      || log "the previous image did not become healthy either" >&2
  fi
  die "deploy of $ref failed"
fi

log "Removing old images (keeping the newest $KEEP_IMAGES)"
docker image ls "$IMAGE_REPO" --format '{{.Repository}}:{{.Tag}}' \
  | tail -n +"$((KEEP_IMAGES + 1))" \
  | xargs -r docker image rm >/dev/null 2>&1 || true

log "Deployed $ref"
