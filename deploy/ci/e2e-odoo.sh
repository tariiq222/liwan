#!/usr/bin/env bash
# CI stage: the real-Odoo Playwright specs. Every release module is installed on a scratch database, tools/e2e_seed.py
# and the acceptance fixture create the accounts and records through Odoo, then a production Nuxt build serves the UI
# against that Odoo and the specs that write real data run in a browser. Deterministic: no model call, no API key.
# With E2E_QA_PLAN (the daily QA run) it then explores that plan, with the scripted assistant on AI_MOCK_PORT.
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT="$PWD"
OCA_PATH="$(python3 -B tools/oca_addons.py path --check)"
: "${ODOO_ROOT:?}" "${ODOO_PYTHON:?}" "${ODOO_PORT:?}" "${PGHOST:?}" "${PGPORT:?}" "${PGUSER:?}" "${PGPASSWORD?}"
# The daily dev stack owns 8069 and 3000; test traffic never goes there (as tools/e2e_isolated.mjs).
[ "$ODOO_PORT" != 8069 ] || { echo "e2e-odoo: refusing ODOO_PORT 8069, the daily dev stack" >&2; exit 2; }
# The specs pin the origin (localhost:44300) and tools/e2e_seed.py and the fixture refuse any other database name.
SCRATCH_DB="liwan_scratch_e2e"
WEB_PORT=44300
[ "$WEB_PORT" != 3000 ] || { echo "e2e-odoo: refusing web port 3000" >&2; exit 2; }
SCRATCH_ROOT="$(mktemp -d)"
mkdir -p "$SCRATCH_ROOT/data" "$SCRATCH_ROOT/logs"
# A listener left on either port would take the traffic while our own server dies at start-up, and the stage
# would report a failure from the previous run's process. Refuse it up front, naming the port.
# The daily exploration alone visits the assistant's pages, against the scripted service of the mock stack.
[ -z "${E2E_QA_PLAN:-}" ] || : "${AI_MOCK_PORT:?}"
for port in "$ODOO_PORT" "$WEB_PORT" ${E2E_QA_PLAN:+"$AI_MOCK_PORT"}; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "e2e-odoo: port $port is already in use; stop that process before running this stage" >&2
    exit 2
  fi
done
FIXTURE_DIR="$ROOT/.superpowers/real-odoo"
mkdir -p "$FIXTURE_DIR"
stop() {
  [ -n "$1" ] || return 0
  kill "$1" 2>/dev/null || true
  for _ in $(seq 1 20); do kill -0 "$1" 2>/dev/null || break; sleep 0.5; done
  kill -9 "$1" 2>/dev/null || true
  wait "$1" 2>/dev/null || true
}
cleanup() {
  # Stop the servers first (Nuxt, then Odoo) so no connection holds the scratch database, then drop it.
  for pid in "${WEB_PID:-}" "${ODOO_PID:-}" "${AI_MOCK_PID:-}"; do stop "$pid"; done
  dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists --force "$SCRATCH_DB" 2>/dev/null || true
  rm -rf "$SCRATCH_ROOT"; rm -f "$FIXTURE_DIR/fixtures.json"
}
trap cleanup EXIT
# Returns rather than exits on failure, so a top-level call still reaches the ERR trap below.
wait_for() {
  for _ in $(seq 1 60); do
    kill -0 "$1" || return 1
    if curl -fs "$2" >/dev/null; then return 0; fi
    sleep 2
  done
  return 1
}
dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" --if-exists "$SCRATCH_DB"
export LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/odoo-classification.json"
python3 deploy/classification.py fixture --database "$SCRATCH_DB" --mode saas --output "$LIWAN_COMMERCIAL_CONFIG"
cat > "$SCRATCH_ROOT/odoo.conf" <<CONF
[options]
addons_path = $ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$ROOT/odoo-addons,$OCA_PATH
db_host = $PGHOST
db_port = $PGPORT
db_user = $PGUSER
db_name = $SCRATCH_DB
dbfilter = ^${SCRATCH_DB}$
data_dir = $SCRATCH_ROOT/data
logfile = $SCRATCH_ROOT/logs/odoo.log
http_port = $ODOO_PORT
http_interface = 127.0.0.1
workers = 0
max_cron_threads = 0
list_db = False
CONF
odoo() { "$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" -c "$SCRATCH_ROOT/odoo.conf" -d "$SCRATCH_DB" "$@"; }
odoo_shell() { "$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" shell -c "$SCRATCH_ROOT/odoo.conf" -d "$SCRATCH_DB" --no-http; }
dump_log() { tail -n 80 "$SCRATCH_ROOT/logs/odoo.log" >&2 || true; }
trap 'dump_log' ERR
odoo -i "$(python3 -B tools/catalog_check.py --release-modules)" --without-demo=all --stop-after-init
odoo_shell < tools/e2e_seed.py
E2E_REAL_FIXTURE_OUTPUT="$FIXTURE_DIR/fixtures.json" odoo_shell < apps/web/e2e/fixtures/real-odoo-acceptance.py
test -s "$FIXTURE_DIR/fixtures.json"
# Odoo and the web server derive the usage recorder's credential from one root, made for this run only.
if [ -n "${E2E_QA_PLAN:-}" ]; then
  LIWAN_AI_USAGE_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  export LIWAN_AI_USAGE_KEY
fi
# Started directly, not through odoo(): a backgrounded shell function would make $! the subshell, and the cleanup
# would leave Odoo running on the port.
"$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" -c "$SCRATCH_ROOT/odoo.conf" -d "$SCRATCH_DB" > "$SCRATCH_ROOT/logs/odoo-stdout.log" 2>&1 &
ODOO_PID=$!
wait_for "$ODOO_PID" "http://127.0.0.1:$ODOO_PORT/web/health"
npm -w apps/web run postinstall
npx playwright install chromium
cd apps/web
export NUXT_ODOO_URL="http://127.0.0.1:$ODOO_PORT" NUXT_ODOO_DB="$SCRATCH_DB"
# No edge here and the specs drive each session far faster than a person: raise its request budget.
export NUXT_SESSION_BUDGET_PER_MINUTE=60000
# The websocket goes through the same host the specs browse (localhost): a browser session cookie is bound
# to `localhost`, so a socket opened at `127.0.0.1` connects as the public user, delivers no push and leaves
# the realtime journeys to the polling fallback. Odoo answers on the loopback interface for both names.
export NUXT_PUBLIC_WS_URL="ws://localhost:$ODOO_PORT/websocket"
NODE_OPTIONS=--max-old-space-size=4096 npx nuxt build
start_web() {
  PORT="$WEB_PORT" node .output/server/index.mjs > "$SCRATCH_ROOT/logs/nuxt.log" 2>&1 &
  WEB_PID=$!
}
start_web
wait_for "$WEB_PID" "http://localhost:$WEB_PORT/login"
export E2E_REAL_ODOO=1 E2E_BASE_URL="http://localhost:$WEB_PORT" E2E_REAL_FIXTURE="$FIXTURE_DIR/fixtures.json"
# A spec joins REAL_ODOO_SPECS only after it passes on a scratch database. `grep -rl E2E_REAL_ODOO apps/web/e2e` lists
# every guarded spec, and `tools/test_ci_scope.py` fails when one is in neither list, so a new spec cannot be forgotten.
# Every guarded spec now runs: each signs in through apps/web/e2e/support/realOdooSession.ts, which finishes the
# mandatory second step with the remembered device apps/web/e2e/fixtures/real-odoo-acceptance.py seeds per account.
# docs/verification/2026-11-08-e2e-odoo-specs.md records the per-file result.
REAL_ODOO_SPECS=(
  e2e/real-odoo-acceptance.spec.ts
  e2e/real-odoo-services.spec.ts
  e2e/access-admin.spec.ts
  e2e/account.spec.ts
  e2e/activity.spec.ts
  e2e/appearance-user.spec.ts
  e2e/board.spec.ts
  e2e/hr-leave.spec.ts
  e2e/hr-people-access.spec.ts
  e2e/inbox-opportunity.spec.ts
  e2e/notifications.spec.ts
  e2e/project-admin.spec.ts
  e2e/projects-phase2.spec.ts
  e2e/realtime.spec.ts
  e2e/task-lifecycle.spec.ts
)
# Document the reason beside any explicitly excluded spec. Currently every guarded spec runs.
EXCLUDED_REAL_ODOO_SPECS=(
)
if [ "${#REAL_ODOO_SPECS[@]}" -eq 0 ]; then
  echo "e2e-odoo: REAL_ODOO_SPECS is empty; a green stage must run at least one journey" >&2; exit 2
fi
journeys=0
npx playwright test "${REAL_ODOO_SPECS[@]}" || journeys=$?
# The daily QA run (.github/workflows/daily-qa.yml) explores this same stack, also after a failed journey.
if [ -n "${E2E_QA_PLAN:-}" ]; then
  # The journeys above run without an assistant, as in ci. For the exploration the web server restarts with the
  # scripted one: loopback only, no model, values made for this run.
  stop "$WEB_PID"
  node e2e/ai-service-mock.mjs > "$SCRATCH_ROOT/logs/ai-mock.log" 2>&1 &
  AI_MOCK_PID=$!
  wait_for "$AI_MOCK_PID" "http://127.0.0.1:$AI_MOCK_PORT/healthz"
  NUXT_AI_SERVICE_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
  NUXT_AI_TOKEN_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  export NUXT_AI_SERVICE_URL="http://127.0.0.1:$AI_MOCK_PORT" NUXT_AI_SERVICE_TOKEN NUXT_AI_TOKEN_KEY
  start_web
  wait_for "$WEB_PID" "http://localhost:$WEB_PORT/login"
  npx playwright test -c playwright.qa.config.ts || journeys=1
fi
[ "$journeys" -eq 0 ] || dump_log
exit "$journeys"
