#!/usr/bin/env bash
# CI stage: the whole release installed on a scratch database with its Odoo tests.
#   deploy/ci/odoo.sh                run the tests of every release module (single run, the local full check)
#   deploy/ci/odoo.sh --shard k/N    install every release module, run only shard k of N (tools/odoo_shards.py)
#   ODOO_TEST_MODULES=a,b deploy/ci/odoo.sh --shard k/N
#                                    same, but N shards split only the modules a,b (a pull request's affected set)
set -euo pipefail
cd "$(dirname "$0")/../.."
# Pinned OCA repositories (deploy/oca-addons.json), fetched by the setup action; appended after the LiwanOS addons.
OCA_PATH="$(python3 -B tools/oca_addons.py path --check)"
# The vendor layer's addons (tools/arch_layers.json `vendor`) join the path of the platform-center run only: a release or
# probe database must not list an uninstalled vendor module.
LIWAN_PATH="$PWD/odoo-addons"
VENDOR_ADDONS="$PWD/$(python3 -B -c 'import json; print(json.load(open("tools/arch_layers.json"))["vendor"]["root"])')odoo-addons"
: "${ODOO_ROOT:?}" "${ODOO_PYTHON:?}" "${ODOO_PORT:?}" "${PGHOST:?}" "${PGPORT:?}" "${PGUSER:?}" "${PGPASSWORD?}" "${GITHUB_RUN_ID:?}"
SHARD=""
case "${1:-}" in
  "") ;;
  --shard) SHARD="${2:?usage: odoo.sh --shard k/N}" ;;
  *) echo "usage: odoo.sh [--shard k/N]" >&2; exit 2 ;;
esac
MODULES="$(python3 -B tools/catalog_check.py --release-modules)"
if [ -n "$SHARD" ]; then
  SCRATCH_DB="liwan_scratch_ci_${GITHUB_RUN_ID}_s${SHARD%/*}"
  TAGS="$(python3 -B tools/odoo_shards.py tags "$SHARD" ${ODOO_TEST_MODULES:+--modules "$ODOO_TEST_MODULES"})"
else
  SCRATCH_DB="liwan_scratch_ci_${GITHUB_RUN_ID}"
  TAGS="$(python3 -B tools/odoo_shards.py tags 1/1)"
fi
# The image starts Odoo through deploy/security/odoo_secure.py, which must keep pypdf's bounded decompressor after Odoo's
# import-time patch. Its test needs this stage's Odoo checkout and virtualenv; one run is enough, so only shard 1 (or the
# single run) executes it.
if [ -z "$SHARD" ] || [ "${SHARD%/*}" = 1 ]; then
  LIWAN_ODOO_ROOT="$ODOO_ROOT" "$ODOO_PYTHON" -B -m unittest discover -s deploy/security -p 'test_odoo_secure.py' -v
  # The real-Odoo cases of the shared database selection (liwan_shared_dbselect) need this Python and a throwaway PostgreSQL
  # server (initdb/pg_ctl/psql, which the case skips without); the static stage runs the rest of that file.
  PYTHONPATH="$ODOO_ROOT" "$ODOO_PYTHON" -B -m unittest deploy/shared/test_dbselect.py -v
  # The stock signatures behind our private-method overrides of stock models (tools/odoo_override_signatures.json) need this
  # stage's pinned Odoo checkout; the static stage skips that test. With the variable set, a missing or wrong checkout fails.
  LIWAN_REQUIRE_ODOO_SIGNATURES=1 "$ODOO_PYTHON" -B -m unittest discover -s tools -p 'test_odoo_override_signatures.py' -v
  # Check the file-tag selector form against this stage's pinned Odoo. With the variable set, a missing checkout or a selector
  # that cannot be imported fails instead of skipping.
  LIWAN_REQUIRE_ODOO_SELECTOR=1 "$ODOO_PYTHON" -B -m unittest discover -s tools -p 'test_odoo_shards.py' -v
fi
SCRATCH_ROOT="$(mktemp -d)"
mkdir -p "$SCRATCH_ROOT/data" "$SCRATCH_ROOT/logs"
PROBE_DB="${SCRATCH_DB}_probe"
CENTER_DB="${SCRATCH_DB}_center"
cleanup() {
  for db in "$SCRATCH_DB" "$PROBE_DB" "$CENTER_DB"; do dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$db" 2>/dev/null || true; done
  # The daily QA run reads per-test outcomes from these logs.
  [ -z "${LIWAN_TEST_REPORT_DIR:-}" ] || cp "$SCRATCH_ROOT"/logs/*.log "$LIWAN_TEST_REPORT_DIR"/ 2>/dev/null || true
  rm -rf "$SCRATCH_ROOT"
}
trap cleanup EXIT
# run_tests LABEL DATABASE INSTALL_MODULES TEST_TAGS [LIWAN_ADDONS_PATH]: install the modules on a fresh scratch database and
# run the tagged tests; the LiwanOS addons path defaults to the release one.
# The stage passes only when Odoo exited 0 AND its log carries a green verdict with at least one test. The exit
# code is captured (not discarded) so a crash after a green result line still fails, and a failing run reaches
# the report below before the scratch root is removed.
# --logfile keeps Odoo's log out of stdout, so the verdict is read from the logfile itself.
run_tests() {
  local label="$1" db="$2" install="$3" tags="$4" liwan_path="${5:-$LIWAN_PATH}" odoo_rc=0
  local key="${label//[^A-Za-z0-9]/_}"
  local log="$SCRATCH_ROOT/logs/$key.log"
  dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$db" || true
  python3 deploy/classification.py fixture --database "$db" --mode saas --output "$SCRATCH_ROOT/$key-classification.json"
  LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/$key-classification.json" "$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" \
    --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$liwan_path,$OCA_PATH" \
    --db_host="$PGHOST" --db_port="$PGPORT" --db_user="$PGUSER" \
    -d "$db" --db-filter="^${db}$" \
    --data-dir="$SCRATCH_ROOT/data" --logfile="$log" \
    -i "$install" \
    --test-tags "$tags" \
    --http-port="$ODOO_PORT" --workers=0 --max-cron-threads=0 --stop-after-init --log-level=test 2>&1 | tee "$SCRATCH_ROOT/$key-test.log" || odoo_rc=$?
  [ "$odoo_rc" -eq 0 ] \
    && grep -Eq 'odoo.tests.result: 0 failed, 0 error\(s\) of [1-9][0-9]* tests when loading database' "$log" \
    || { echo "$label: odoo exited $odoo_rc or did not report 0 failures; errors and last log lines:" >&2; grep -E ' (ERROR|CRITICAL) ' "$log" | head -n 40 >&2 || true; tail -n 80 "$log" >&2; exit 1; }
  echo "$label: $(grep -E "odoo.tests.result: " "$log" | tail -n 1 | sed -E "s/.*odoo.tests.result: //")"
  # Print Odoo's per-module test statistics from the log so the job log shows where the time went.
  grep -E 'odoo\.tests\.stats' "$log" | sed -E 's/^.*odoo\.tests\.stats: //' || true
}
run_tests "shard ${SHARD:-all}" "$SCRATCH_DB" "$MODULES" "$TAGS"
# liwan_registry_probe is test-only (tools/catalog_check.py TEST_ONLY_MODULES) and adds registry entries, so its tests need their own database.
# Only the extras shard (the lightest shard of the plan, named by tools/odoo_shards.py extras-shard, or shard 1 of a single-shard run) runs them.
EXTRAS_SHARD=1
[ -z "$SHARD" ] || EXTRAS_SHARD="$(python3 -B tools/odoo_shards.py extras-shard "${SHARD#*/}" ${ODOO_TEST_MODULES:+--modules "$ODOO_TEST_MODULES"})"
if [ -z "$SHARD" ] || [ "${SHARD%/*}" = "$EXTRAS_SHARD" ]; then
  run_tests "registry-probe" "$PROBE_DB" liwan_registry_probe /liwan_registry_probe
  # liwan_platform_center is a vendor addon (vendor/odoo-addons): it never enters the release database or module list,
  # and registers a feature, capabilities and a role of its own, so its tests run on a database of their own. That
  # database installs every release module beside it, so its negative tests see the role grants of every application.
  run_tests "platform-center" "$CENTER_DB" "$MODULES,liwan_platform_center" /liwan_platform_center "$LIWAN_PATH,$VENDOR_ADDONS"
fi
