#!/usr/bin/env bash
# Securo nightly database dump (runs on Dreadnaught, 02:15 UTC).
#
# Opens a LuxRail database tunnel to the `securo` project's Postgres with an
# environment token (handed in by systemd as a credential, never on disk in
# the clear outside /etc/securo-backup), dumps it with pg_dump 17 from a
# pinned container, and leaves in /srv/spare/securo:
#   securo-<UTC>.dump        pg_dump custom format
#   securo-<UTC>.counts      "table=rows" for every table, for the restore test
#   securo-<UTC>.sha256      checksums of the two files above
#   securo-<UTC>.ready       written last: the pull only takes ready dumps
# Keeps the newest 14 dumps. Never prints the database URL or the token.
set -euo pipefail
umask 027

DEST=/srv/spare/securo
KEEP=14
PG_IMAGE='pgvector/pgvector:0.8.7-pg17-bookworm'
API=http://127.0.0.1:5050/api/v1
ENV_ID=env_01m8q7yn7ry1mddk4r5e22fanf   # LuxRail project securo, environment dev
TOKEN_FILE="${CREDENTIALS_DIRECTORY:?run me through systemd}/luxrail-token"

work="$(mktemp -d)"
cleanup() { rm -rf "$work"; rm -f "$DEST"/.counts-*.sql; }
trap cleanup EXIT

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
base="$DEST/securo-$stamp"

# `luxrail connect` cannot run on an environment token (the CLI lists every
# project first, which such a token may not do), so ask LuxRail's local API
# directly, using only routes inside this environment. The database URL names
# postgres.internal, which resolves on the environment's own network, so the
# pg_dump container joins that network with the environment's DNS.
api() { curl -fsS -m 20 -H "Authorization: Bearer $(cat "$TOKEN_FILE")" "$API$1"; }
svc="$(api "/environments/$ENV_ID/canvas" | python3 -c 'import json,sys
d = json.load(sys.stdin)
print(next(s["id"] for s in d["services"] if (s.get("name") or s.get("config", {}).get("name")) == "Postgres"))')"
# connect-info masks the password, so read the service's own DATABASE_URL
# (resolved). LuxRail records the reveal in its audit log.
url="$(curl -fsS -m 20 -X POST -H "Authorization: Bearer $(cat "$TOKEN_FILE")" -H 'Content-Type: application/json' \
  -d '{"names":["DATABASE_URL"],"resolved":true}' "$API/environments/$ENV_ID/services/$svc/variables/reveal" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["values"]["DATABASE_URL"])')"
case "$url" in postgresql://*) ;; *) echo "no database URL from LuxRail"; exit 1 ;; esac
printf 'PGURL=%s\n' "$url" > "$work/pg.env"
NET="5050-$ENV_ID"
DNS="$(docker network inspect "$NET" --format '{{(index .IPAM.Config 0).Gateway}}')"

# Docker mounts host paths, and this service has a private /tmp, so the query
# file lives beside the dumps for the run.
queries="$DEST/.counts-$stamp.sql"
cat > "$queries" <<'SQL'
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

docker run --rm --network "$NET" --dns "$DNS" --env-file "$work/pg.env" -u "$(id -u):$(id -g)" \
  -v "$DEST:/out" -v "$queries:/counts.sql:ro" "$PG_IMAGE" sh -c "
    set -e
    pg_dump -Fc --no-owner -d \"\$PGURL\" -f /out/securo-$stamp.dump.part
    psql -X -At -v ON_ERROR_STOP=1 -d \"\$PGURL\" -f /counts.sql > /out/securo-$stamp.counts.part"
mv "$base.dump.part" "$base.dump"
rm -f "$queries"
mv "$base.counts.part" "$base.counts"
(cd "$DEST" && sha256sum "securo-$stamp.dump" "securo-$stamp.counts" > "securo-$stamp.sha256")
date -u +%FT%TZ > "$base.ready"
echo "dump ok: securo-$stamp ($(stat -c %s "$base.dump") bytes, $(wc -l < "$base.counts") tables)"

# Retention: the newest $KEEP dumps (with their companion files).
ls -1 "$DEST"/securo-*.ready 2>/dev/null | sort -r | tail -n +$((KEEP + 1)) | while read -r old; do
  rm -f "${old%.ready}".{dump,counts,sha256,ready}
  echo "removed old dump $(basename "${old%.ready}")"
done
rm -f "$DEST"/*.part
