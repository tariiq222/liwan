#!/usr/bin/env bash
set +x
set +v
set -euo pipefail
mode="${1:-}"; name="${2:-}"
case "$mode:$name" in start:api|start:worker|start:shared-worker|start:runtime|stop:api|stop:worker|stop:shared-worker|stop:runtime|status:api|status:worker|status:shared-worker|status:runtime|recover:runtime) ;; *) printf 'Usage: local-process.sh start|stop|status|recover api|worker|shared-worker|runtime\n' >&2; exit 2;; esac
HOME_DIR="${LIWAN_CONTROL_HOME:-$HOME/.local/share/liwan-saas-control-local}"
ROOT="${LIWAN_REPOSITORY_ROOT:-$(cd "$(dirname "$0")/../.." && pwd -P)}"
NODE_BIN="${LIWAN_NODE_BIN:-$(dirname "$(command -v node)")}"
state="$HOME_DIR/processes"; mkdir -p "$HOME_DIR"; chmod 700 "$HOME_DIR"; [[ ! -e "$state" || ( -d "$state" && ! -L "$state" ) ]] || { printf 'Process path is not a private directory; refusing.\n' >&2; exit 12; }; [[ -d "$state" ]] || mkdir -m 700 "$state"; chmod 700 "$state"
# `shared-worker` is the commercial scheduler (`run-local.sh` starts it only for
# LIWAN_TENANCY_MODE=shared); a dedicated generation never records it.
RECORD_NAMES=(generation runtime.pid runtime.start api.pid api.start api.generation worker.pid worker.start worker.generation shared-worker.pid shared-worker.start shared-worker.generation)
if [[ -z "${LIWAN_PROCESS_LOCK_FD:-}" ]]; then exec python3 "$(dirname "$0")/process_lock.py" --hold /bin/bash "$0" "$@"; fi
proc_start() { ps -p "$1" -o lstart= 2>/dev/null | xargs || true; }
expected() { case "$1" in api) printf '%s' "$NODE_BIN/node $ROOT/node_modules/tsx/dist/cli.mjs $ROOT/apps/control-plane/src/main.ts";; worker) printf '%s' "$NODE_BIN/node $ROOT/node_modules/tsx/dist/cli.mjs $ROOT/apps/control-plane/src/worker-main.ts";; shared-worker) printf '%s' "$NODE_BIN/node $ROOT/node_modules/tsx/dist/cli.mjs $ROOT/apps/control-plane/src/shared-worker-main.ts";; runtime) printf '%s' "bash $ROOT/deploy/control-plane/run-local.sh";; esac; }
source "$(dirname "$0")/runtime-tenancy.sh"
# Seconds a child gets to exit after SIGTERM before the stop is reported as timed out
# (nothing is ever killed). The variable exists so tests and operators can shorten it.
STOP_SECONDS="${LIWAN_STOP_SECONDS:-30}"
# Each pattern check runs in a subshell: LC_ALL=C makes its ranges ASCII only without reaching ps, node or psql.
( LC_ALL=C; [[ "$STOP_SECONDS" =~ ^[1-9][0-9]*$ ]] ) || { printf 'LIWAN_STOP_SECONDS must be a positive integer.\n' >&2; exit 2; }
# A shared-worker stop waits for the scheduled mail in flight, which ends within
# SCHEDULED_MAIL_SEND_TIMEOUT_MS (apps/control-plane/src/commercial/mail-adapter.ts, 60 s);
# the scheduler starts no further message after SIGTERM. A deployment test keeps both equal.
SHARED_WORKER_INFLIGHT_SECONDS=60
stop_budget() { if [[ "$1" == shared-worker ]]; then printf '%s' "$((SHARED_WORKER_INFLIGHT_SECONDS + STOP_SECONDS))"; else printf '%s' "$STOP_SECONDS"; fi; }
command_matches() {
 local name="$1" command="$2" expected_command index
 local -a actual expected_argv
 expected_command="$(expected "$name")"
 read -r -a actual <<< "$command"
 read -r -a expected_argv <<< "$expected_command"
 [[ ${#actual[@]} -eq ${#expected_argv[@]} && ${#actual[@]} -gt 0 ]] || return 1
 [[ "${actual[0]}" == "${expected_argv[0]}" || "${actual[0]}" -ef "${expected_argv[0]}" ]] || return 1
 for ((index=1; index<${#expected_argv[@]}; index++)); do
   [[ "${actual[$index]}" == "${expected_argv[$index]}" ]] || return 1
 done
}
# The supervisor is exec'd through startup_handoff as /bin/bash, while a direct
# launch uses bash; both name this exact script with these exact arguments.
runtime_command_ok() {
 local command="$1" script="$ROOT/deploy/control-plane/run-local.sh"; local -a argv
 read -r -a argv <<< "$command"
 [[ ${#argv[@]} -ge 2 && ${#argv[@]} -le 3 ]] || return 1
 case "$(basename "${argv[0]}")" in bash|sh) ;; *) return 1;; esac
 [[ "${argv[1]}" == "$script" ]] || return 1
 [[ ${#argv[@]} -eq 2 || "${argv[2]}" == runtime ]] || return 1
}
# bash may duplicate the held lock to a high descriptor, so closing only fd 3 in a
# child subshell does not release it. Close every inherited descriptor that is the
# lifecycle lock file (process_lock.py compares device and inode with fstat, which
# `stat -f` and `-ef` cannot do the same way on macOS and Linux) and drop the
# inherited capability.
close_lock_descriptors() {
 local n
 unset LIWAN_PROCESS_LOCK_FD
 for n in $(python3 "$(dirname "$0")/process_lock.py" --fds); do
  eval "exec ${n}>&-"
 done
}
valid() {
 local n="$1" pid start actual command gen
 [[ -f "$state/$n.pid" && -f "$state/$n.start" ]] || return 1
 pid="$(<"$state/$n.pid")"; start="$(<"$state/$n.start")"; start="$(printf '%s' "$start" | xargs)"; ( LC_ALL=C; [[ "$pid" =~ ^[0-9]+$ && -n "$start" ]] ) || return 1
 actual="$(proc_start "$pid")"; [[ "$actual" == "$start" ]] || return 1
 command="$(ps -p "$pid" -o command= 2>/dev/null || true)"
 if [[ "$n" == runtime ]]; then runtime_command_ok "$command" || return 1
 else
   command_matches "$n" "$command" || return 1
   [[ -f "$state/$n.generation" && -f "$state/generation" ]] || return 1
   gen="$(<"$state/$n.generation")"; ( LC_ALL=C; [[ "$gen" == "$(<"$state/generation")" && "$gen" =~ ^[a-f0-9]{32}$ ]] ) || return 1
 fi
}
start_one() {
 python3 "$(dirname "$0")/process_lock.py" --check >/dev/null || { printf 'Lifecycle lock capability is invalid.\n' >&2; return 12; }
 local n="$1" pid start script
 [[ ! -e "$state/$n.pid" && ! -e "$state/$n.start" ]] || { printf 'Existing %s owner record; refusing duplicate start.\n' "$n" >&2; return 3; }
 [[ -f "$HOME_DIR/runtime.env" ]] || { printf 'Missing private runtime environment.\n' >&2; return 4; }
 if [[ "$n" == runtime ]]; then
   if valid api || valid worker || valid shared-worker; then printf 'Existing child process; refusing overlap.\n' >&2; return 5; fi
   (umask 077; exec 3>&- bash "$ROOT/deploy/control-plane/run-local.sh" runtime) >>"$HOME_DIR/logs/runtime.log" 2>&1 &
 else
   valid runtime && { printf 'Runtime supervisor owns children.\n' >&2; return 6; }
   [[ -f "$state/generation" ]] || { printf 'Runtime generation marker missing.\n' >&2; return 7; }
   # A dedicated runtime has no tenant registry or shared runtime config, so the
   # shared worker would refuse its own start; refuse here instead of orphaning it.
   if [[ "$n" == shared-worker && "$(runtime_tenancy_mode)" != shared ]]; then printf 'Shared worker requires LIWAN_TENANCY_MODE=shared in runtime.env.\n' >&2; return 13; fi
   cat "$state/generation" > "$state/$n.generation"; chmod 600 "$state/$n.generation"
   case "$n" in worker) script=worker-main;; shared-worker) script=shared-worker-main;; *) script=main;; esac
   (umask 077; set -a; . "$HOME_DIR/runtime.env"; set +a; export PATH="$NODE_BIN:$PATH"; close_lock_descriptors; exec "$NODE_BIN/node" "$ROOT/node_modules/tsx/dist/cli.mjs" "$ROOT/apps/control-plane/src/$script.ts") >>"$HOME_DIR/logs/$n.log" 2>&1 &
 fi
 pid=$!; printf '%s\n' "$pid" > "$state/$n.pid"
 for _ in $(seq 1 30); do
   if ! kill -0 "$pid" 2>/dev/null; then printf '%s start failed; owner record kept.\n' "$n" >&2; return 8; fi
   start="$(proc_start "$pid")"
   if [[ -n "$start" ]]; then printf '%s\n' "$start" > "$state/$n.start"; chmod 600 "$state/$n.pid" "$state/$n.start"; valid "$n" && return 0; fi
   sleep 1
 done
 printf '%s identity uncertain; owner record retained.\n' "$n" >&2; return 9
}
if [[ -z "${LIWAN_PROCESS_LOCK_FD:-}" ]]; then
  exec python3 "$(dirname "$0")/process_lock.py" /bin/bash "$0" "$@"
fi
if [[ "$mode" != recover ]]; then
  python3 "$(dirname "$0")/process_lock.py" --check >/dev/null || { printf 'Lifecycle lock capability is invalid.\n' >&2; exit 12; }
fi

recover_dead_generation() {
 python3 "$(dirname "$0")/recover_generation.py" "$HOME_DIR" "$state" || return $?
 return 0
}

# ESRCH-only proof for one recorded PID, reusing the recover_generation helper so
# there is no second definition of "definitively gone".
owner_absent() {
 python3 - "$(dirname "$0")" "$1" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from recover_generation import pid_is_absent
print('absent' if pid_is_absent(int(sys.argv[2])) else 'present')
PY
}

# Classify every owner BEFORE any signal: exactly live (valid) or definitively
# ESRCH-absent. Reused-live, mismatched, EPERM/uncertain or incomplete records
# refuse. Sets OWNER_STATE_<name>; returns 1 on any uncertainty.
prevalidate_owners() {
 local n pid gen names
 for n in runtime api worker shared-worker; do printf -v "OWNER_STATE_${n//-/_}" '%s' missing; done
 # A dedicated generation recorded no shared worker; its absence is not damage.
 names="runtime api worker"
 if [[ -f "$state/shared-worker.pid" || -f "$state/shared-worker.start" || -f "$state/shared-worker.generation" ]]; then names="$names shared-worker"; fi
 [[ -f "$state/generation" && -f "$state/api.generation" && -f "$state/worker.generation" ]] || { printf 'Generation records are incomplete; refusing partial stop.\n' >&2; return 1; }
 gen="$(<"$state/generation")"
 ( LC_ALL=C; [[ "$gen" =~ ^[a-f0-9]{32}$ && "$(<"$state/api.generation")" == "$gen" && "$(<"$state/worker.generation")" == "$gen" ]] ) || { printf 'Generation records are incoherent; refusing partial stop.\n' >&2; return 1; }
 if [[ "$names" == *shared-worker* ]]; then
  [[ -f "$state/shared-worker.generation" && "$(<"$state/shared-worker.generation")" == "$gen" ]] || { printf 'Generation records are incoherent; refusing partial stop.\n' >&2; return 1; }
 fi
 for n in $names; do
  [[ -f "$state/$n.pid" && -f "$state/$n.start" ]] || { printf 'Owner %s record is incomplete; refusing partial stop.\n' "$n" >&2; return 1; }
  if valid "$n"; then
   printf -v "OWNER_STATE_${n//-/_}" '%s' live
  else
   pid="$(<"$state/$n.pid")"
   if ( LC_ALL=C; [[ "$pid" =~ ^[0-9]+$ ]] ) && [[ "$(owner_absent "$pid")" == absent ]]; then
    printf -v "OWNER_STATE_${n//-/_}" '%s' dead
   else
    printf 'Owner %s is neither exactly owned nor provably gone; refusing signal.\n' "$n" >&2
    return 1
   fi
  fi
 done
 return 0
}
# Owner state of one prevalidated name; `-` is not legal in a shell variable name.
owner_state() { local var="OWNER_STATE_${1//-/_}"; printf '%s' "${!var}"; }

# Preserve the complete historical record set before touching anything. Used only
# when at least one owner is already gone; copied, never edited or invented.
archive_record_set() {
 local gen="$1" archive="$HOME_DIR/processes-archive-mixed-$1-$$" f
 [[ -e "$archive" ]] && { printf 'Archive destination already exists.\n' >&2; return 1; }
 mkdir -m 700 "$archive" || return 1
 for f in "${RECORD_NAMES[@]}"; do
  [[ -e "$state/$f" ]] || continue
  cp -p "$state/$f" "$archive/$f" || return 1
 done
 chmod -R go-rwx "$archive" 2>/dev/null || true
 printf '%s' "$archive"
}

# The operation the ordinary worker is running, "<id> <type>", from the control database
# container run-local.sh owns; empty when none. Read-only, and local sockets are trusted.
running_operation() {
 docker exec liwan-saas-control-local-control-db-1 psql -U liwan_control -d liwan_control -Atc \
  "SELECT id::text || ' ' || type FROM operations WHERE status = 'running' ORDER BY updated_at, id LIMIT 1"
}
# SIGTERM one exactly owned child and wait for it to exit within its stop budget. Its
# records are left for the caller: a stop that times out must never leave a record set
# with some children already deleted, because the next stop refuses an incomplete set.
terminate_owner() {
 python3 "$(dirname "$0")/process_lock.py" --check >/dev/null || { printf 'Lifecycle lock capability is invalid.\n' >&2; return 12; }
 local n="$1" pid start
 valid "$n" || { printf 'Exact process identity mismatch for %s; refusing signal.\n' "$n" >&2; return 10; }
 pid="$(<"$state/$n.pid")"; start="$(<"$state/$n.start")"; command kill -TERM "$pid" 2>/dev/null || [[ "$(proc_start "$pid")" != "$start" ]] || return 10
 for _ in $(seq 1 "$(stop_budget "$n")"); do if ! kill -0 "$pid" 2>/dev/null || [[ "$(proc_start "$pid")" != "$start" ]]; then return 0; fi; sleep 1; done
 if [[ "$n" == worker ]]; then
  # An operation is a long operator job (up to 2 hours) that cannot be interrupted or resumed:
  # a worker that dies mid-run leaves its mutation needs_intervention. Name it and keep waiting.
  local busy
  busy="$(running_operation)" || { printf 'Stop timeout for worker; its running operation could not be read; owner records retained.\n' >&2; return 11; }
  if [[ -n "$busy" ]]; then
   printf 'Worker is finishing operation %s (%s); it claims nothing more and nothing is aborted or killed. Owner records retained; repeat this stop after the operation ends.\n' "${busy%% *}" "${busy#* }" >&2
   return 14
  fi
 fi
 printf 'Stop timeout for %s; owner records retained.\n' "$n" >&2; return 11
}
stop_one() {
 local n="$1"
 if [[ -e "$state/$n.pid" || -e "$state/$n.start" ]]; then
   terminate_owner "$n" || return $?
   rm -f "$state/$n.pid" "$state/$n.start" "$state/$n.generation"
 fi
}
case "$mode" in
 start) start_one "$name";;
 recover) [[ "$name" == runtime ]] || { printf 'Recovery is generation-wide; use runtime.\n' >&2; exit 2; }; recover_dead_generation;;
 stop)
    if [[ "$name" == runtime ]]; then
      prevalidate_owners || exit 10
      names="runtime api worker"; [[ "$(owner_state shared-worker)" == missing ]] || names="$names shared-worker"
      all_dead=1 mixed=0
      for n in $names; do
        case "$(owner_state "$n")" in
          dead) mixed=1;;
          live) all_dead=0;;
        esac
      done
      if [[ "$all_dead" == 1 ]]; then
        recover_dead_generation || exit $?
        printf 'Owned runtime stopped; dead generation archived; DB/data retained.\n'
        exit 0
      fi
      if [[ "$mixed" == 1 ]]; then archive="$(archive_record_set "$(<"$state/generation")")" || exit 10; fi
      for n in api worker shared-worker; do
        [[ "$(owner_state "$n")" == live ]] && { terminate_owner "$n" || exit $?; }
      done
      if [[ "$(owner_state runtime)" == live ]]; then
        pid="$(<"$state/runtime.pid")"; start="$(<"$state/runtime.start")"
        printf '%s %s\n' "$pid" "$(<"$state/generation")" > "$state/stop-handoff"
        chmod 600 "$state/stop-handoff"
        command kill -TERM "$pid" 2>/dev/null || [[ "$(proc_start "$pid")" != "$start" ]] || exit 10
        for _ in $(seq 1 "$STOP_SECONDS"); do if ! kill -0 "$pid" 2>/dev/null || [[ "$(proc_start "$pid")" != "$start" ]]; then break; fi; sleep 1; done
        [[ "$(proc_start "$pid")" != "$start" ]] || { printf 'Stop timeout for runtime; owner records retained.\n' >&2; exit 11; }
      fi
      rm -f "$state/runtime.pid" "$state/runtime.start" "$state/stop-handoff" "$state/generation" \
            "$state/api.pid" "$state/api.start" "$state/api.generation" \
            "$state/worker.pid" "$state/worker.start" "$state/worker.generation" \
            "$state/shared-worker.pid" "$state/shared-worker.start" "$state/shared-worker.generation"
      if [[ "$mixed" == 1 ]]; then printf 'Owned runtime stopped; dead owner records archived; DB/data retained.\n'
      else printf 'Owned runtime stopped; DB/data retained.\n'; fi
    else stop_one "$name"; fi;;
 status) valid "$name" || { printf '%s process is not confirmed.\n' "$name" >&2; exit 1; }; printf '%s exact argv/start-time ownership verified.\n' "$name"; if [[ "$name" == runtime ]]; then valid api && valid worker || { printf 'Child identity mismatch.\n' >&2; exit 2; }; tenancy_mode="$(runtime_tenancy_mode)"; if shared_worker_expected "$tenancy_mode" "$state"; then valid shared-worker || { printf 'Shared worker identity mismatch.\n' >&2; exit 2; }; fi; curl -fsS http://127.0.0.1:14179/healthz >/dev/null && printf 'API/database HTTP 200.\n' || exit 3; fi;;
 *) printf 'Usage: local-process.sh start|stop|status|recover api|worker|shared-worker|runtime\n' >&2; exit 2;;
esac
