#!/usr/bin/env bash
# Creates or converges the control database roles (control-roles.sql) and, with --database, hands that database to its owner
# role (control-database.sql). Safe to repeat. Run before every migration: the release does (deploy/release/release.py), the
# local harness and the CI stage do for their scratch clusters.
#
#   ensure-roles.sh [--database NAME] -- <psql command as the bootstrap superuser>
#
# The command is everything up to psql's own options, for example
#   docker compose -p liwan-control -f ... exec -T control-db psql -U liwan_control
#   psql -h 127.0.0.1 -p 5432 -U liwan_test
# The passwords are read from the files named by LIWAN_CONTROL_OWNER_PASSWORD_FILE and LIWAN_CONTROL_APP_PASSWORD_FILE and are
# handed to psql on its standard input, never on a command line or in the environment.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
database=""
if [[ "${1:-}" == --database ]]; then database="${2:?--database needs a name}"; shift 2; fi
[[ "${1:-}" == -- ]] || { printf 'usage: %s [--database NAME] -- <psql command>\n' "$0" >&2; exit 2; }
shift
(($# > 0)) || { printf 'usage: %s [--database NAME] -- <psql command>\n' "$0" >&2; exit 2; }
psql=("$@")

# Only a plain word goes into the psql variable inside quotes; anything else is refused.
read_password() {
  local variable="$1" file="${!2:?$2 is required}" value
  local LC_ALL=C  # the ranges below mean ASCII only; psql runs outside this function and keeps the caller's locale
  [[ -f "$file" ]] || { printf 'ensure-roles: %s is not a file\n' "$2" >&2; exit 2; }
  value="$(<"$file")"
  [[ "$value" =~ ^[A-Za-z0-9._~-]{16,}$ ]] || { printf 'ensure-roles: the password in %s must be 16 or more of A-Z a-z 0-9 . _ ~ -\n' "$2" >&2; exit 2; }
  printf '\\set %s %s\n' "$variable" "'$value'"
}
settings="$(read_password owner_password LIWAN_CONTROL_OWNER_PASSWORD_FILE; read_password app_password LIWAN_CONTROL_APP_PASSWORD_FILE)"

run() { "${psql[@]}" -X -q -v ON_ERROR_STOP=1 -d "$1" -f -; }
{ printf '%s\n' "$settings"; cat "$here/control-roles.sql"; } | run postgres
if [[ -n "$database" ]]; then run "$database" < "$here/control-database.sql"; fi
