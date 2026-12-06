#!/usr/bin/env bash
# Securo weekly restore test (runs on Kemel, Sunday 04:30 UTC).
#
# Takes the newest `securo` snapshot from the restic store, restores the dump
# into a throwaway pgvector:pg17 container, and compares every table's row
# count with the counts file saved at dump time. Removes the container and the
# restored files whatever happens. Exit 0 = pass. One line per run is appended
# to /var/log/securo-restore-test.log.
set -euo pipefail
umask 077

RESTIC_IMAGE='restic/restic:0.17.3'
PG_IMAGE='pgvector/pgvector:0.8.7-pg17-bookworm'
ENV_FILE=/etc/securo-restore-test/restic.env
PASS_FILE=/etc/securo-restore-test/restic-password
LOG=/var/log/securo-restore-test.log
NAME="securo-restore-test-$$"
# Docker mounts host paths and this service has a private /tmp, so work under
# its state directory.
work="$(mktemp -d /var/lib/securo-restore-test/run.XXXXXX)"
chmod 755 "$work"
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT

result() { echo "$(date -u +%FT%TZ) $*" | tee -a "$LOG"; }

restic() {
  docker run --rm --env-file "$ENV_FILE" -e RESTIC_PASSWORD_FILE=/pw -v "$PASS_FILE:/pw:ro" \
    -v "$work:/out" "$RESTIC_IMAGE" "$@"
}

snap="$(restic snapshots --tag securo --latest 1 --json --no-lock | grep -o '"short_id":"[0-9a-f]*"' | tail -1 | cut -d'"' -f4)"
[ -n "$snap" ] || { result "FAIL no securo snapshot"; exit 1; }
restic restore "$snap" --target /out >/dev/null
chmod -R a+rX "$work"   # the throwaway Postgres reads the dump as its own user
dump="$(find "$work" -name 'securo-*.dump' | head -1)"
counts="${dump%.dump}.counts"
[ -s "$dump" ] && [ -s "$counts" ] || { result "FAIL snapshot $snap has no dump or counts"; exit 1; }
(cd "$(dirname "$dump")" && sha256sum --quiet -c "$(basename "${dump%.dump}").sha256") || { result "FAIL checksum $snap"; exit 1; }

cat > "$work/counts.sql" <<'SQL'
SELECT format('select %L || ''='' || count(*) from public.%I;', table_name, table_name)
FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
ORDER BY table_name
\gexec
SELECT format('select %L || ''#ids='' || md5(coalesce(string_agg(id::text, '','' ORDER BY id), '''')) from public.%I;', table_name, table_name)
FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
  AND table_name LIKE 'hh\_%' AND table_name <> 'hh_alembic_version'
ORDER BY table_name
\gexec
SELECT 'select ''hh_alembic_version#head='' || version_num from public.hh_alembic_version;'
WHERE to_regclass('public.hh_alembic_version') IS NOT NULL
\gexec
SQL
docker run -d --name "$NAME" -e POSTGRES_PASSWORD=throwaway -v "$work:/data" "$PG_IMAGE" >/dev/null
for _ in $(seq 1 60); do docker exec "$NAME" pg_isready -q -U postgres && break; sleep 1; done
sleep 2
docker exec "$NAME" createdb -U postgres railway
docker exec "$NAME" pg_restore -U postgres -d railway --no-owner "/data/${dump#"$work"/}"
docker exec "$NAME" psql -X -At -U postgres -d railway -f /data/counts.sql > "$work/restored.counts"
if diff -q "$counts" "$work/restored.counts" >/dev/null; then
  result "PASS snapshot $snap $(basename "$dump") $(wc -l < "$counts") lines, row counts and household fingerprints match"
else
  result "FAIL snapshot $snap row counts differ: $(diff "$counts" "$work/restored.counts" | head -5 | tr '\n' ' ')"
  exit 1
fi
