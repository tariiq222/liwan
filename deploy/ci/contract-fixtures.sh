#!/usr/bin/env bash
# One contract-fixture recording shard in full CI (main push or full dispatch). A separate job compares the
# recordings from the Odoo serializers against the committed fixtures.
#   CONTRACT_FIXTURES_OUT=/abs/dir deploy/ci/contract-fixtures.sh --shard k/N     (1/1 is the single run)
# Installs every release module on a fresh scratch database and runs the test tags of shard k of N ONLY
# (`tools/contract_fixtures.py --tags --shard k/N`, from packages/contracts/fixtures/manifest.json; a heavy addon is
# divided by test file), with LIWAN_CONTRACT_FIXTURES set so LiwanApiCase records each listed route into
# CONTRACT_FIXTURES_OUT (an absolute path, missing or empty, outside the scratch root so it survives this script). The
# recorder keeps the largest response any running test produced, so the result depends on which addons run together and
# must not be mixed with other tests.
# After the green Odoo verdict the directory is marked as finished shard k/N (`--mark`). This script never compares:
# `tools/contract_fixtures.py --compare DIR [DIR ...]` merges the N shard directories and compares their structure
# (key paths, JSON types, nullness) with the committed fixtures, and fails unless exactly the N finished shards are
# given. Refresh locally with `python3 -B tools/contract_fixtures.py`.
set -euo pipefail
cd "$(dirname "$0")/../.."
[ "$#" -eq 2 ] && [ "$1" = "--shard" ] || { echo "usage: contract-fixtures.sh --shard k/N" >&2; exit 2; }
SHARD="$2"
OCA_PATH="$(python3 -B tools/oca_addons.py path --check)"
: "${ODOO_ROOT:?}" "${ODOO_PYTHON:?}" "${ODOO_PORT:?}" "${PGHOST:?}" "${PGPORT:?}" "${PGUSER:?}" "${PGPASSWORD?}" "${GITHUB_RUN_ID:?}" "${CONTRACT_FIXTURES_OUT:?set it to an absolute directory for the recorded fixtures}"
case "$CONTRACT_FIXTURES_OUT" in /*) ;; *) echo "contract fixtures: CONTRACT_FIXTURES_OUT must be an absolute path, got $CONTRACT_FIXTURES_OUT" >&2; exit 2 ;; esac
[ -z "$(ls -A "$CONTRACT_FIXTURES_OUT" 2>/dev/null)" ] \
  || { echo "contract fixtures: $CONTRACT_FIXTURES_OUT is not empty; a recording must start from nothing" >&2; exit 2; }
mkdir -p "$CONTRACT_FIXTURES_OUT"
MODULES="$(python3 -B tools/catalog_check.py --release-modules)"
TAGS="$(python3 -B tools/contract_fixtures.py --tags --shard "$SHARD")"
SCRATCH_DB="liwan_scratch_ci_cf_${GITHUB_RUN_ID}_s${SHARD%/*}"
SCRATCH_ROOT="$(mktemp -d)"
mkdir -p "$SCRATCH_ROOT/data" "$SCRATCH_ROOT/logs"
cleanup() {
  dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$SCRATCH_DB" 2>/dev/null || true
  rm -rf "$SCRATCH_ROOT"
}
trap cleanup EXIT
dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$SCRATCH_DB" || true
python3 deploy/classification.py fixture --database "$SCRATCH_DB" --mode saas --output "$SCRATCH_ROOT/classification.json"
LOG="$SCRATCH_ROOT/logs/odoo.log"
odoo_rc=0
# Same verdict rule as deploy/ci/odoo.sh: Odoo exited 0 AND its log carries a green result with at least one test.
LIWAN_CONTRACT_FIXTURES="$CONTRACT_FIXTURES_OUT" LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/classification.json" \
  "$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" \
  --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$PWD/odoo-addons,$OCA_PATH" \
  --db_host="$PGHOST" --db_port="$PGPORT" --db_user="$PGUSER" \
  -d "$SCRATCH_DB" --db-filter="^${SCRATCH_DB}$" \
  --data-dir="$SCRATCH_ROOT/data" --logfile="$LOG" \
  -i "$MODULES" \
  --test-tags "$TAGS" \
  --http-port="$ODOO_PORT" --workers=0 --max-cron-threads=0 --stop-after-init --log-level=test 2>&1 | tee "$SCRATCH_ROOT/odoo-test.log" || odoo_rc=$?
[ "$odoo_rc" -eq 0 ] \
  && grep -Eq 'odoo.tests.result: 0 failed, 0 error\(s\) of [1-9][0-9]* tests when loading database' "$LOG" \
  || { echo "contract fixtures: odoo exited $odoo_rc or did not report 0 failures; errors and last log lines:" >&2
       grep -E ' (ERROR|CRITICAL) ' "$LOG" | head -n 40 >&2 || true; tail -n 80 "$LOG" >&2; exit 1; }
echo "contract fixtures: $(grep -E 'odoo.tests.result: ' "$LOG" | tail -n 1 | sed -E 's/.*odoo.tests.result: //')"
# Print Odoo's per-module test statistics from the log so the job log shows where the time went.
grep -E 'odoo\.tests\.stats' "$LOG" | sed -E 's/^.*odoo\.tests\.stats: //' || true
python3 -B tools/contract_fixtures.py --mark "$SHARD" "$CONTRACT_FIXTURES_OUT"
