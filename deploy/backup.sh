#!/usr/bin/env bash
# Weekly database backup of Expense Intelligence on this server.
# Spec: specs/self-hosting/spec.md (SH9).
#
# Installed root-owned as /usr/local/sbin/expense-backup and run by
# expense-backup.timer on Sundays at 02:30. Writes a pg_dump custom-format archive to
# BACKUP_DIR (on the HDD, a different disk from the live data), checks that
# pg_restore can read it, and keeps the newest KEEP_BACKUPS archives.
set -euo pipefail

CONFIG=${EXPENSE_DEPLOY_CONFIG:-/etc/default/expense-deploy}
# shellcheck source=/dev/null
[[ -r "$CONFIG" ]] && source "$CONFIG"
: "${STACK_DIR:?STACK_DIR must be set in $CONFIG}"
: "${BACKUP_DIR:?BACKUP_DIR must be set in $CONFIG}"
STACK_FILE=${STACK_FILE:-$STACK_DIR/expense-intelligence.yml}
KEEP_BACKUPS=${KEEP_BACKUPS:-14}

log() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }
db() { docker compose --project-directory "$STACK_DIR" -f "$STACK_FILE" exec -T db "$@"; }

[[ -d "$BACKUP_DIR" ]] || die "backup folder $BACKUP_DIR does not exist"
umask 077
out="$BACKUP_DIR/expense-$(date +%Y-%m-%d_%H%M).dump"
tmp="$out.partial"
trap 'rm -f "$tmp"' EXIT

log "dumping to $out"
# shellcheck disable=SC2016  # expanded inside the db container
db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' >"$tmp"
db pg_restore --list <"$tmp" >/dev/null || die "the new dump is not readable"
mv "$tmp" "$out"
log "wrote $(du -h "$out" | cut -f1)"

# Keep the newest KEEP_BACKUPS archives; other files are left alone.
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'expense-*.dump' | sort -r \
  | tail -n +"$((KEEP_BACKUPS + 1))" | while read -r old; do
    log "removing $old"
    rm -f -- "$old"
  done
