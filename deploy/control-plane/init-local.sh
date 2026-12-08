#!/usr/bin/env bash
set +x
set +v
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
HOME_DIR="${LIWAN_CONTROL_HOME:-$HOME/.local/share/liwan-saas-control-local}"
NODE_BIN="${LIWAN_NODE_BIN:-$(dirname "$(command -v node)")}"
NODE="$NODE_BIN/node"
NODE_VERSION="$("$NODE" --version 2>/dev/null || true)"; NODE_VERSION="${NODE_VERSION#v}"
if [[ ! -x "$NODE" ]] || [[ ! "${NODE_VERSION%%.*}" =~ ^[0-9]+$ ]] || (( ${NODE_VERSION%%.*} < 22 )); then printf 'Node 22 or newer is required; set LIWAN_NODE_BIN to its bin directory.\n' >&2; exit 2; fi
for port in 55432 14179; do if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then printf 'Required loopback port %s is occupied.\n' "$port" >&2; exit 3; fi; done
mkdir -p "$HOME_DIR"; chmod 700 "$HOME_DIR"
HOME_DIR="$(cd "$HOME_DIR" && pwd -P)"
for path in "$HOME_DIR/logs" "$HOME_DIR/operator-state" "$HOME_DIR/processes"; do mkdir -p "$path"; chmod 700 "$path"; done
for f in control-db-password control-db-owner-password control-db-app-password control-service-key control-database-url control-migration-database-url inventory-v2.json worker-permit runtime.env; do if [[ -e "$HOME_DIR/$f" || -L "$HOME_DIR/$f" ]]; then printf 'Refusing to overwrite existing runtime file: %s\n' "$f" >&2; exit 4; fi; done
if docker inspect liwan-saas-control-local-control-db-1 >/dev/null 2>&1 || docker volume inspect liwan-saas-control-local-db >/dev/null 2>&1 || docker network inspect liwan-saas-control-local-private >/dev/null 2>&1; then printf 'Refusing to initialize: isolated Compose resources already exist.\n' >&2; exit 5; fi
commit="$(git -C "$ROOT" rev-parse HEAD)"
umask 077
set -o noclobber  # refuse concurrent initialization between preflight and file creation
openssl rand -hex 32 > "$HOME_DIR/control-db-password"
openssl rand -hex 32 > "$HOME_DIR/control-db-owner-password"
openssl rand -hex 32 > "$HOME_DIR/control-db-app-password"
openssl rand -hex 48 > "$HOME_DIR/control-service-key"
# The bootstrap superuser (control-db-password) creates the roles and runs the tests' scratch databases. The services run as the
# runtime role (control-database-url); only the migration connects as the owner (control-migration-database-url).
printf 'postgresql://liwan_control_app:%s@127.0.0.1:55432/liwan_control' "$(<"$HOME_DIR/control-db-app-password")" > "$HOME_DIR/control-database-url"
printf 'postgresql://liwan_control_owner:%s@127.0.0.1:55432/liwan_control' "$(<"$HOME_DIR/control-db-owner-password")" > "$HOME_DIR/control-migration-database-url"
printf '{"version":2,"targets":{}}\n' > "$HOME_DIR/inventory-v2.json"
# Isolated local worker admission uses the production permit shape, not the host's permit.
printf '{"commit":"%s","state":"committed","at":"%s"}\n' \
  "$commit" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$HOME_DIR/worker-permit"
ring_id=k1
ring="$ring_id:$(openssl rand -hex 32)"
cat > "$HOME_DIR/runtime.env" <<EOF
export CONTROL_INSTALLATION_ID=liwan-local-management
export CONTROL_HOST=127.0.0.1
export CONTROL_PORT=14179
export CONTROL_DATABASE_URL='$(<"$HOME_DIR/control-database-url")'
export CONTROL_SERVICE_KEY='$(<"$HOME_DIR/control-service-key")'
export PAYMENT_TOKEN_KEYS='$ring'
export PAYMENT_TOKEN_KEY_ID=$ring_id
export LIWAN_CLI_INVENTORY='$HOME_DIR/inventory-v2.json'
export LIWAN_CLI_STATE_DIR='$HOME_DIR/operator-state'
export LIWAN_LOCAL_WORKER_PERMIT='$HOME_DIR/worker-permit'
export LIWAN_REPOSITORY_ROOT='$ROOT'
export LIWAN_CLI_PYTHON='${LIWAN_CLI_PYTHON:-$(command -v python3)}'
EOF
chmod 600 "$HOME_DIR"/{control-db-password,control-db-owner-password,control-db-app-password,control-service-key,control-database-url,control-migration-database-url,runtime.env,inventory-v2.json}
unset ring ring_id
printf 'Initialized private runtime configuration at %s; no service was started.\n' "$HOME_DIR"
printf 'Credentials are synthetic, stored mode 0600, and never printed. Inventory starts empty.\n'
