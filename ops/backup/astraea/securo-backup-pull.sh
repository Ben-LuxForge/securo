#!/usr/bin/env bash
# Securo backup pull (runs on Astraea, 03:30 UTC).
#
# Copies the ready dumps from Dreadnaught (/srv/spare/securo, read-only rrsync
# key) into a staging folder, checks every SHA-256, and backs each dump up into
# the IrHalak restic store (append-only) tagged `securo`, host `dreadnaught`,
# with a pinned restic container. A dump already in restic is skipped, so a
# missed night is picked up the next night. Staging is emptied afterwards.
set -euo pipefail
umask 077

SRC='securo-pull@10.10.180.0:'
KEY=/etc/securo-pull/id_ed25519
STAGE=/var/lib/securo-pull/staging
RESTIC_IMAGE='restic/restic:0.17.3'
ENV_FILE=/etc/securo-pull/restic.env        # RESTIC_REPOSITORY=rest:http://user:pass@10.10.98.203:8000/luxhome/
PASS_FILE=/etc/securo-pull/restic-password  # the repository password

mkdir -p "$STAGE"
rm -rf "${STAGE:?}"/*
rsync -rt --timeout=120 --include='securo-*' --exclude='*' \
  -e "ssh -i $KEY -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/etc/securo-pull/known_hosts" "$SRC" "$STAGE/"

restic() {
  docker run --rm --env-file "$ENV_FILE" -e RESTIC_PASSWORD_FILE=/pw -v "$PASS_FILE:/pw:ro" \
    -v "$STAGE:/data:ro" -w /data "$RESTIC_IMAGE" "$@"
}

already="$(restic snapshots --tag securo --json --no-lock | tr ',' '\n' | grep -o 'securo-[0-9TZ]*\.dump' | sort -u || true)"
done_any=0
for ready in "$STAGE"/securo-*.ready; do
  [ -e "$ready" ] || { echo "no ready dumps on Dreadnaught"; break; }
  name="$(basename "${ready%.ready}")"
  if grep -qx "$name.dump" <<<"$already"; then
    continue
  fi
  (cd "$STAGE" && sha256sum --quiet -c "$name.sha256")
  restic backup --tag securo --host dreadnaught --no-scan "$name.dump" "$name.counts" "$name.sha256" \
    | grep -E '^snapshot .* saved' || { echo "restic backup failed for $name"; exit 1; }
  echo "backed up $name"
  done_any=1
done
[ "$done_any" = 1 ] || echo "nothing new to back up"
rm -rf "${STAGE:?}"/*
