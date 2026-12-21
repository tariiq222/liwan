#!/usr/bin/env bash
# CI stage: back up a scratch release database, restore it, boot Odoo on it, and prove a missing attachment is caught.
set -euo pipefail
cd "$(dirname "$0")/../.."
# Pinned OCA repositories (deploy/oca-addons.json), fetched by the setup action; appended after the LiwanOS addons.
OCA_PATH="$(python3 -B tools/oca_addons.py path --check)"
: "${ODOO_ROOT:?}" "${ODOO_PYTHON:?}" "${ODOO_PORT:?}" "${PGHOST:?}" "${PGPORT:?}" "${PGUSER:?}" "${PGPASSWORD?}"
W="$(mktemp -d)"
mkdir -p "$W/data" "$W/restored" "$W/logs"
SRC_DB="liwan_drill_src_scratch"
# The role that restores: a tenant dump runs code as whoever restores it, so verify refuses one with power over the server.
RST_USER="liwan_drill_restore"
RST_DB="liwan_drill_restored_scratch"
RST2_DB="liwan_drill_restored2_scratch"
MODULES="$(python3 -B tools/catalog_check.py --release-modules)"
cleanup() {
  if [ -n "${SERVER_PID:-}" ]; then kill "$SERVER_PID" 2>/dev/null || true; wait "$SERVER_PID" 2>/dev/null || true; fi
  for db in "$SRC_DB" "$RST_DB" "$RST2_DB"; do dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$db" 2>/dev/null || true; done
  dropuser -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$RST_USER" 2>/dev/null || true
  rm -rf "$W"
}
trap cleanup EXIT
for db in "$SRC_DB" "$RST_DB" "$RST2_DB"; do dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$db" || true; done
# The workflow points PG_BIN_DIR at the versioned client because Debian's pg_wrapper fails against the service container.
B="${PG_BIN_DIR:-$(dirname "$(command -v pg_dump)")}"
export PATH="$B:$PATH"
# psql of PG_BIN_DIR (the CI job's PostgreSQL 16 client) reads the password from its own environment with \getenv (psql 15 and later).
psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -q -v ON_ERROR_STOP=1 -v role="$RST_USER" <<'SQL'
\getenv secret PGPASSWORD
DROP ROLE IF EXISTS :"role";
SELECT format('CREATE ROLE %I LOGIN CREATEDB PASSWORD %L', :'role', :'secret') \gexec
SQL
export LIWAN_COMMERCIAL_CONFIG="$W/restore-classification.json"
python3 deploy/classification.py fixture --database "$SRC_DB" --mode non_saas --output "$LIWAN_COMMERCIAL_CONFIG"
"$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" --db_host="$PGHOST" --db_port="$PGPORT" --db_user="$PGUSER" \
  --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$PWD/odoo-addons,$OCA_PATH" --data-dir="$W/data" \
  -d "$SRC_DB" -i "$MODULES" \
  --without-demo=all --http-port="$ODOO_PORT" --workers=0 --max-cron-threads=0 --stop-after-init
# The backup package's keyring: a mode-0700 directory with one key file (one random line, mode 0600), never an argument.
export LIWAN_BACKUP_KEYRING_DIR="$W/backup-keyring" LIWAN_BACKUP_KEY_ID=k1
(umask 077 && mkdir "$LIWAN_BACKUP_KEYRING_DIR" && openssl rand -hex 32 > "$LIWAN_BACKUP_KEYRING_DIR/$LIWAN_BACKUP_KEY_ID")
# The capture's lock directory defaults to root's /run/liwan-backup-locks; this stage is no root party, so it names its own.
export LIWAN_BACKUP_LOCK_DIR="$W/backup-locks"
backup() { python3 -B -m deploy.backup "$@"; }
# Captured encrypted into a local store through the same registry-bound path a release runs,
# then fetched back as the plaintext artifact this stage restores.
export LIWAN_TENANT_REGISTRY_PATH="$W/registry.json"
printf '{"schemaVersion":1,"snapshotRevision":1,"targets":[{"host":"drill.invalid","tenantId":"%s","database":"%s","filestore":"%s","enabled":true,"registryRevision":1}]}\n' \
  "$SRC_DB" "$SRC_DB" "$SRC_DB" > "$LIWAN_TENANT_REGISTRY_PATH"
backup capture --kind hourly --tenant "$SRC_DB" --data-dir "$W/data" \
  --store-root "$W/store" --work-root "$W/work" \
  --pg-dump "$B/pg_dump" --pg-host "$PGHOST" --pg-port "$PGPORT" --pg-user "$PGUSER"
backup fetch --tenant "$SRC_DB" --kind hourly --store-root "$W/store" --destination "$W/backup"
cp "$W/backup/manifest.json" "$W/original-manifest.json"
verify() { backup verify --backup-dir "$W/backup" --target-db "$1" \
  --target-filestore "$W/restored/filestore/$1" --pg-restore "$B/pg_restore" \
  --psql "$B/psql" --pg-host "$PGHOST" --pg-port "$PGPORT" --pg-user "$RST_USER"; }
verify "$RST_DB"
# Classified restored databases must start without a mapping or billing service.
unset LIWAN_COMMERCIAL_CONFIG
"$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" --db_host="$PGHOST" --db_port="$PGPORT" --db_user="$RST_USER" \
  --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$PWD/odoo-addons,$OCA_PATH" --data-dir="$W/restored" \
  -d "$RST_DB" --http-port="$ODOO_PORT" --workers=0 --max-cron-threads=0 > "$W/restored-odoo.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 60); do
  kill -0 "$SERVER_PID"
  if curl -fsS "http://127.0.0.1:$ODOO_PORT/web/health" >/dev/null; then break; fi
  sleep 1
done
curl -fsS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:$ODOO_PORT/web/health"
kill "$SERVER_PID"; wait "$SERVER_PID" || true; SERVER_PID=
missing="$(psql -h "$PGHOST" -p "$PGPORT" -U "$RST_USER" -d "$RST_DB" -At -v ON_ERROR_STOP=1 -c 'SELECT store_fname FROM ir_attachment WHERE store_fname IS NOT NULL ORDER BY store_fname LIMIT 1')"
test -n "$missing"
rm "$W/backup/objects/$missing"
if verify "$RST2_DB"; then echo "negative case passed unexpectedly"; exit 1; fi
python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["restore_verified"] is False; assert sys.argv[2] in r["checks"]["missing_objects"]; assert sys.argv[2] in r["checks"]["missing_attachment_files"]' "$W/backup/restore-verification.json" "$missing"
cmp "$W/original-manifest.json" "$W/backup/manifest.json"
