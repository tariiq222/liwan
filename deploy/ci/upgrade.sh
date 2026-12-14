#!/usr/bin/env bash
# CI stage: install the previous release, upgrade to this commit, and run the post-upgrade smoke.
# Needs the release tags (the workflow checks out the full history).
set -euo pipefail
cd "$(dirname "$0")/../.."
# Pinned OCA repositories (deploy/oca-addons.json), fetched by the setup action; appended after the LiwanOS addons.
OCA_PATH="$(python3 -B tools/oca_addons.py path --check)"
: "${ODOO_ROOT:?}" "${ODOO_PYTHON:?}" "${ODOO_PORT:?}" "${PGHOST:?}" "${PGPORT:?}" "${PGUSER:?}" "${PGPASSWORD?}"
MODULES="$(python3 -B tools/catalog_check.py --release-modules)"
BASE_TAG="$(python3 -B tools/upgrade_baseline.py)"
test -n "$BASE_TAG" || { echo "no LiwanOS-namespace release baseline: the upgrade gate cannot run" >&2; exit 1; }
SCRATCH_DB="liwan_ci_upgrade_scratch"
SCRATCH_ROOT="$(mktemp -d)"
mkdir -p "$SCRATCH_ROOT/data" "$SCRATCH_ROOT/logs"
cleanup() { dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$SCRATCH_DB" 2>/dev/null || true; rm -rf "$SCRATCH_ROOT"; }
trap cleanup EXIT
dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$SCRATCH_DB" || true
ODOO_DB_ARGS=(--db_host="$PGHOST" --db_port="$PGPORT" --db_user="$PGUSER")
mkdir "$SCRATCH_ROOT/baseline"
git archive "$BASE_TAG" | tar -x -C "$SCRATCH_ROOT/baseline"
BASE_ODOO_ROOT="$ODOO_ROOT"
BASE_ODOO_COMMIT="$(cat "$SCRATCH_ROOT/baseline/deploy/odoo/ODOO_COMMIT")"
if [ "$BASE_ODOO_COMMIT" != "$(cat deploy/odoo/ODOO_COMMIT)" ]; then
  mkdir "$SCRATCH_ROOT/old-odoo"
  # The CI checkout of Odoo is shallow and holds only the current pin.
  git -C "$ODOO_ROOT" cat-file -e "$BASE_ODOO_COMMIT^{commit}" 2>/dev/null \
    || git -C "$ODOO_ROOT" fetch -q --depth 1 https://github.com/odoo/odoo.git "$BASE_ODOO_COMMIT"
  git -C "$ODOO_ROOT" archive "$BASE_ODOO_COMMIT" | tar -x -C "$SCRATCH_ROOT/old-odoo"
  BASE_ODOO_ROOT="$SCRATCH_ROOT/old-odoo"
fi
# Install the previous release. Releases from 19.0.1.0.1 depend on the pinned OCA addons (dms, ...) and
# refuse to install without a commercial classification, so the baseline gets the same OCA path as the
# upgrade and its own explicit fixture; it never inherits one from the environment.
if [ -n "${LIWAN_COMMERCIAL_CONFIG:-}" ]; then
  echo "previous release must not inherit a commercial classification" >&2
  exit 1
fi
python3 deploy/classification.py fixture --database "$SCRATCH_DB" --mode saas --output "$SCRATCH_ROOT/baseline-classification.json"
LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/baseline-classification.json" "$ODOO_PYTHON" "$BASE_ODOO_ROOT/odoo-bin" "${ODOO_DB_ARGS[@]}" \
  --addons-path="$BASE_ODOO_ROOT/odoo/addons,$BASE_ODOO_ROOT/addons,$SCRATCH_ROOT/baseline/odoo-addons,$OCA_PATH" \
  --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/odoo.log" \
  -d "$SCRATCH_DB" -i "$MODULES" --without-demo=all --http-port="$ODOO_PORT" --workers=0 --max-cron-threads=0 --stop-after-init
# Use the baseline's real writers to create pre-upgrade secrets. These random keys exist only for this scratch run.
box_fixture="$SCRATCH_ROOT/secret-box.json"
legacy_master="$(python3 -B -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')"
current_master="$(python3 -B -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')"
baseline_id=k1
current_id=k2
ring="$baseline_id:$legacy_master,$current_id:$current_master"
export LIWAN_SECRET_KEYS="$ring"
LIWAN_INBOX_SECRET_KEY="$legacy_master" LIWAN_SECRET_KEY_ID="$baseline_id" \
  LIWAN_UPGRADE_BOX_STAGE=seed LIWAN_UPGRADE_BOX_FIXTURE="$box_fixture" \
  LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/baseline-classification.json" \
  "$ODOO_PYTHON" "$BASE_ODOO_ROOT/odoo-bin" shell "${ODOO_DB_ARGS[@]}" \
  --addons-path="$BASE_ODOO_ROOT/odoo/addons,$BASE_ODOO_ROOT/addons,$SCRATCH_ROOT/baseline/odoo-addons,$OCA_PATH" \
  --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/seed-secret-box.log" \
  -d "$SCRATCH_DB" --no-http < deploy/ci/upgrade_secret_box_fixture.py | tee "$SCRATCH_ROOT/secret-box-seed.log"
grep -qxE 'SECRET_UPGRADE_(BARE_FERNET|BASELINE)_OK' "$SCRATCH_ROOT/secret-box-seed.log"
export LIWAN_SECRET_KEY_ID="$current_id"
unset legacy_master baseline_id ring LIWAN_INBOX_SECRET_KEY
# One stock and one OCA module left behind their manifest version, without a migration script: only `-u base` raises them.
LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/baseline-classification.json" \
  "$ODOO_PYTHON" "$BASE_ODOO_ROOT/odoo-bin" shell "${ODOO_DB_ARGS[@]}" \
  --addons-path="$BASE_ODOO_ROOT/odoo/addons,$BASE_ODOO_ROOT/addons,$SCRATCH_ROOT/baseline/odoo-addons,$OCA_PATH" \
  --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/seed-lagging-modules.log" \
  -d "$SCRATCH_DB" --no-http < deploy/ci/upgrade_lagging_modules_fixture.py | tee "$SCRATCH_ROOT/lagging-modules-seed.log"
grep -q '^UPGRADE_LAGGING_MODULES_OK stock=[a-z0-9_]* oca=[a-z0-9_]*$' "$SCRATCH_ROOT/lagging-modules-seed.log"
fixture="$SCRATCH_ROOT/document-approval.json"
if [ -f "$SCRATCH_ROOT/baseline/odoo-addons/liwan_documents_hr/__manifest__.py" ] \
  && [ -f "$SCRATCH_ROOT/baseline/odoo-addons/liwan_hr_operations/__manifest__.py" ]; then
  LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/baseline-classification.json" \
    "$ODOO_PYTHON" "$BASE_ODOO_ROOT/odoo-bin" shell "${ODOO_DB_ARGS[@]}" \
    --addons-path="$BASE_ODOO_ROOT/odoo/addons,$BASE_ODOO_ROOT/addons,$SCRATCH_ROOT/baseline/odoo-addons,$OCA_PATH" \
    --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/seed-document-approval.log" \
    -d "$SCRATCH_DB" --no-http < deploy/odoo/seed_document_approval_upgrade.py > "$fixture"
  python3 -m json.tool "$fixture" >/dev/null
fi
# Upgrade to this commit like the release does: -u base raises every installed module (stock and OCA included, so the
# cron schema gate finds none behind); -i installs the addons the previous release did not have (liwan_meetings,
# liwan_meetings_pmo); Odoo skips the installed ones.
python3 deploy/classification.py fixture --database "$SCRATCH_DB" --mode saas --output "$SCRATCH_ROOT/upgrade-classification.json"
export LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/upgrade-classification.json"
"$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" "${ODOO_DB_ARGS[@]}" \
  --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$PWD/odoo-addons,$OCA_PATH" \
  --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/upgrade.log" \
  -d "$SCRATCH_DB" -u base -i "$MODULES" --http-port="$ODOO_PORT" --workers=0 --max-cron-threads=0 --stop-after-init 2>&1 | tee "$SCRATCH_ROOT/upgrade-output.log"
python3 -B tools/upgrade_log_guard.py "$SCRATCH_ROOT/logs/upgrade.log"
# Each shell opens a new scratch connection. The CI PostgreSQL bootstrap role can set log_min_error_statement.
tenant_shell() {
  "$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" shell "${ODOO_DB_ARGS[@]}" \
    --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$PWD/odoo-addons,$OCA_PATH" \
    --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/$1.log" \
    -d "$SCRATCH_DB" --http-port="$ODOO_PORT" --no-http
}

box_stage() {
  LIWAN_UPGRADE_BOX_STAGE="$1" LIWAN_UPGRADE_BOX_FIXTURE="$box_fixture" \
    tenant_shell "box-$1" < deploy/ci/upgrade_secret_box_fixture.py | tee "$SCRATCH_ROOT/box-$1.log"
  grep -Fxq "$2" "$SCRATCH_ROOT/box-$1.log"
}

reseal_stage() {
  LIWAN_RESEAL_CHECK="$2" tenant_shell "$1" < deploy/odoo/reseal_secrets.py | tee "$SCRATCH_ROOT/$1.log"
}

smoke_stage() {
  LIWAN_SMOKE_REQUIRE_SEALED=1 tenant_shell "$1" < deploy/odoo/upgrade_smoke.py | tee "$SCRATCH_ROOT/$1.log"
}

smoke_stage smoke
grep -Fxq 'UPGRADE_SMOKE_SEALED inspected=5' "$SCRATCH_ROOT/smoke.log"
grep -q UPGRADE_SMOKE_OK "$SCRATCH_ROOT/smoke.log"
box_stage check SECRET_UPGRADE_FIXTURE_OK

reseal_stage reseal 0
grep -Fxq '{"by_key_id": {"k1": 5}, "failed": 0, "opened": 5}' "$SCRATCH_ROOT/reseal.log"
box_stage record-reseal SECRET_RESEAL_OK
reseal_stage reseal-rerun 0
grep -Fxq '{"by_key_id": {"k2": 5}, "failed": 0, "opened": 5}' "$SCRATCH_ROOT/reseal-rerun.log"
box_stage verify-rerun SECRET_RESEAL_RERUN_OK

box_stage seed-rollback SECRET_RESEAL_ROLLBACK_SEED_OK
if smoke_stage smoke-missing-key; then
  echo 'upgrade smoke accepted a missing key id' >&2
  exit 1
fi
grep -Fxq 'UPGRADE_SMOKE_FAIL stored values name key ids absent from the ring: absent' "$SCRATCH_ROOT/smoke-missing-key.log"
if reseal_stage reseal-rollback 0; then
  echo 're-seal accepted a missing key id' >&2
  exit 1
fi
grep -Fxq '{"by_key_id": {"absent": 1, "k1": 1, "k2": 3}, "failed": 1, "opened": 4}' "$SCRATCH_ROOT/reseal-rollback.log"
box_stage verify-rollback SECRET_RESEAL_ROLLBACK_OK

export LIWAN_SECRET_KEYS="$current_id:$current_master"
unset current_master current_id
reseal_stage reseal-retired 1
grep -Fxq '{"by_key_id": {"k2": 5}, "failed": 0, "opened": 5}' "$SCRATCH_ROOT/reseal-retired.log"
box_stage verify-retired SECRET_RESEAL_RETIRED_OK

if [ -s "$fixture" ]; then
  LIWAN_DOC_FIXTURE="$fixture" tenant_shell check-document-approval \
    < deploy/odoo/check_document_approval_upgrade.py | tee "$SCRATCH_ROOT/document-approval-check.log"
  grep -qx DOCUMENT_UPGRADE_FIXTURE_OK "$SCRATCH_ROOT/document-approval-check.log"
fi
