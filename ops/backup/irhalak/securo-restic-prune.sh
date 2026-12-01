#!/bin/sh
# Prune the Securo snapshots in the restic repository on the backup store (CT 102 on IrHalak).
#
# Securo's nightly dumps go into LuxHome's repository tagged `securo`. LuxHome's own prune
# (luxhome-restic-prune, Sundays 04:00 UTC) groups by host and paths; every Securo snapshot has a
# timestamped path, so that rule keeps each one forever. This keeps, per host, 14 daily, 8 weekly
# and 12 monthly Securo snapshots, and only ever touches snapshots tagged `securo`. LuxHome's
# prune runs `restic check` afterwards each week.
#
#   /usr/local/sbin/securo-restic-prune            # forget and prune
#   /usr/local/sbin/securo-restic-prune --dry-run  # show what would go, change nothing
#
# Runs as the restic user with LuxHome's prune settings (/etc/luxhome-restic-prune.env).
set -eu
ENV_FILE=/etc/luxhome-restic-prune.env
[ -r "$ENV_FILE" ] || { echo "securo-restic-prune: $ENV_FILE is missing" >&2; exit 2; }
# shellcheck disable=SC1090
. "$ENV_FILE"
export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
[ -n "${RESTIC_CACHE_DIR:-}" ] && export RESTIC_CACHE_DIR
PATH=/usr/local/bin:/usr/bin:/bin

MODE="--prune"
[ "${1:-}" = "--dry-run" ] && MODE="--dry-run"

echo "securo-restic-prune: forgetting old securo snapshots ${MODE#--}"
restic forget "$MODE" --retry-lock 30m --tag securo --group-by host,tags \
  --keep-daily 14 --keep-weekly 8 --keep-monthly 12
echo "securo-restic-prune: done"
