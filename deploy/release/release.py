#!/usr/bin/env python3
"""Release command: apply the candidate commit of one environment to this server. An Openship job runs it, and
``liwan-snapshot-prune@<environment>.timer`` runs ``prune-snapshots`` every hour; nothing else starts it.

  release.py run      --environment <name> [--tag <tag>]   resolve, verify, pull, back up, stop, snapshot, upgrade, start, open, commit
  release.py status   --environment <name> [--pool <id>]   print every pool's served release, unfinished run and halt record
  release.py rollback --environment <name> [--pool <id>]   clear a halt and finish the rollback of an unfinished run
  release.py prune-snapshots --environment <name> [--pool <id>]   drop the kept snapshots of a committed release once their grace period ended
  release.py settle-copy --environment <name> [--pool <id>] --copy <id> --note <text>   record that an unsettled copy was disposed of by hand
  release.py emergency-restore --environment <name> --release <commit|tag> [--pool <id>]   restore the kept snapshots of a committed release
  release.py rebuild  --environment <name> --tag <tag>   bring a host rebuilt after a loss, whose restored control plane lists tenants, back to serving; run twice
  release.py rehearse-web --environment lab [--action preflight|switch|reverse|retire]   isolated loopback rehearsal from bounded JSON stdin

A host serves one pool today (``deploy/release/pools.py``): the release upgrades the pools in sequence with the owner's
pool first, a failing pool stops the remaining ones and rolls back only itself, and a pool that already committed keeps
the new release. Each pool has its own state directory, its own ``current`` link and its own maintenance marker, so an
untouched pool keeps serving while another one is upgraded.

An environment with ``LIWAN_RELEASE_TAG_POLICY=highest`` follows the highest ``release/19.0.X.Y.Z`` tag; one with
``explicit`` applies only the tag it is given with ``--tag`` and refuses to run without one. The
candidate and its release document (the image ``liwan-release:<commit>`` in the private GHCR registry) are read with
the read-only credentials in ``LIWAN_GHCR_READ_USER``, ``LIWAN_GHCR_READ_TOKEN`` and, optionally,
``LIWAN_GITHUB_READ_TOKEN`` (the source repository is public today). Operational commands never wait for
input; the isolated lab rehearsal reads bounded JSON stdin. The last operational log line is ``RESULT: committed <commit>``, ``RESULT: rolled back <reason>``, ``RESULT: nothing to do``,
``RESULT: settled <id>``, ``RESULT: refused <reason>``, ``RESULT: halted <reason>``, ``RESULT: waiting <commit> restore`` or ``RESULT: incomplete <commit> <reason>``;
the exit code is 0 (committed, settled, nothing to do), 2 (refused), 3 (halted, or waiting for the operator's restores), 4 (rolled back or
incomplete) or 5 (rollback failed).

An environment with both ``LIWAN_RELEASE_REQUIRE_PROOF_URL`` and ``LIWAN_RELEASE_PROOF_PUBLIC_KEY`` applies a candidate
only with the staging proof that another environment served it (``deploy/release/proof.py``): the proof is fetched before
the document image is pulled and checked before the run records its first phase, and nothing skips it. An environment
with ``LIWAN_RELEASE_PROOF_KEY_FILE`` signs the release it serves, at the commit step, into ``LIWAN_RELEASE_PROOF_DIR``.
A pool on the customer image set (the default) also applies a candidate only with the upstream proof the Liwan host signed,
except for the protected ``LIWAN_RELEASE_STAGING_ROOT=1`` role, which lets customer-image x86 staging sign first without
incoming proofs and is bound to the verified run. Ordinary pools use the upstream pair
(``LIWAN_RELEASE_UPSTREAM_PROOF_URL`` and ``LIWAN_RELEASE_UPSTREAM_PROOF_PUBLIC_KEY``); the Liwan host is the pool on the
vendor image set (``LIWAN_RELEASE_POOL_IMAGE_SETS``), which skips its own upstream gate and must sign.

The environment name selects the root-only config ``/etc/liwan-release/<name>.env`` (mode 0600). Every phase is written
to ``run.json`` before it acts, so a killed run resumes from real state: forward up to ``snapshotted``, rollback from
``upgrading`` and ``starting``, forward again from ``opening``. Rollback swaps the pre-upgrade database snapshots and
filestore copies back and restarts the previous release. Arguments never carry a secret.

A run holds every database against the backup timer (``deploy/backup/lock.py``) from the start of its own captures until it
records ``opened`` or rolls back, so no other capture runs while it captures, closes, copies or swaps a database, and no
session of a database it does not hold is ever terminated. Its own captures inherit the hold. A capture of the timer still
running when the wait (``BACKUP_HOLD_WAIT_SECONDS``) ends is refused as ``backup_in_progress`` before anything stops.

With two or more tenants, the one ``LIWAN_RELEASE_CANARY_TENANT`` names is upgraded and probed alone while the others stay
closed; a failed probe takes the ordinary rollback (``RESULT: rolled back canary_probe_failed``). The Odoo secret ring, the
platform API allowlist and the env a rollback would restore are checked before anything stops (``secret_ring_invalid``,
``platform_allowlist_invalid``, ``previous_env_unrenderable``).

After a commit the pre-upgrade snapshots are kept for ``LIWAN_RELEASE_SNAPSHOT_GRACE_HOURS`` (default 24; 0 drops them at the
commit) when the disk allows. ``emergency-restore --release <commit|tag>`` swaps them back inside that period and loses everything
written since the commit; the next run or the hourly ``prune-snapshots`` drops them once the period has ended, and preparing the next
release drops them whenever it happens.
"""
from __future__ import annotations

import argparse
import hmac
import io
import ipaddress
import json
import os
import platform
import re
import secrets
import select
import shlex
import shutil
import stat
import sys
import uuid
import tempfile
import time
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from deploy.backup import cli, lock as backup_lock  # noqa: E402 - path set just above
from deploy.backup.control_drill_report import control_exercise  # noqa: E402
from deploy.backup.dump import MAINTENANCE_DATABASE, valid_database_oid  # noqa: E402
from deploy.backup.errors import BackupError, ObjectStorageUnsupportedError  # noqa: E402
from deploy import s3_client  # noqa: E402
from deploy.image_pins import VENDOR_SUFFIX  # noqa: E402 - the rule that names a vendor build; the module runs nothing on import
from deploy.backup.manifest import CONTROL_PLANE_SOURCE, KIND_HOURLY  # noqa: E402
from deploy.backup.recover import PinnedArtifact, strict_json  # noqa: E402
from deploy.backup.reports import REPORT_DIR_ENV  # noqa: E402
from deploy.release import control_schema, databases, demo_state, demo_template, image_prune, kept_copies, pools, proof, rebuild_recovery, tenant_template, tenant_upgrade  # noqa: E402
from deploy.release.common import (  # noqa: E402
    EXIT_FAILED, EXIT_HALTED, EXIT_OK, EXIT_REFUSED, EXIT_ROLLBACK_FAILED, FAILURE_TAIL_LINES, TIMED_OUT, CommandFailed, Lock,
    ReleaseError, Runner, free_bytes, make_log, now, read_env_file, read_json, replace_synced, sensitive_values,
    sync_mkdir, sync_path, unlink_synced, unreadable_by_worker, write_atomic, write_json, zoned_time)
from deploy.release.source import (  # noqa: E402
    COMMIT, ENVIRONMENT_NAME, GITHUB_TOKEN_VAR, TAG_POLICY_KEY, TOKEN_VAR, USER_VAR, Credential, Source, explicit_tag,
    host_architecture)
from deploy.release.tenant_postgres import (  # noqa: E402
    AI_DATABASE, ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE, ALL_RULES, RULES_AT_ANY_TIME, RUNTIME_ROLE_RULES, identifier, runtime_role_assertion_sql,
    tenant_isolation_statements)
from deploy.restore import workspace_copy  # noqa: E402 - the rule that names a restored copy; the module runs nothing on import

TENANT_DATABASE = re.compile(r'^[a-z][a-z0-9_]{0,62}$')
# What psql prints when the host's volume has no usable admin role: the role is missing, its login is refused, or
# DB_ADMIN_PASSWORD does not match the password the volume was bootstrapped with. The other refusals print the reason of
# RUNTIME_ROLE_RULES. A transient connection failure (the container restarting, the server still starting) names none of
# these, so the next run retries it instead of recording the candidate as failed.
ROLE_PROBLEM_OUTPUT = re.compile(
    rf'role "{POSTGRES_ADMIN_ROLE}" does not exist'
    rf'|password authentication failed for user "{POSTGRES_ADMIN_ROLE}"'
    rf'|role "{POSTGRES_ADMIN_ROLE}" is not permitted to log in')
RELEASE_FOLDER = re.compile(r'^([0-9a-f]{40})(\.partial|\.tar)?$')
CONTROL_DB = 'liwan_control'
CONTROL_DB_USER = 'liwan_control'
# The role that owns the control database and runs control-migrate and the restore session; the services connect as
# `liwan_control_app` (deploy/control-plane/control-roles.sql). `liwan_control` stays the bootstrap superuser for tooling.
CONTROL_OWNER_ROLE = 'liwan_control_owner'
CONTROL_PROJECT = 'liwan-control'
CONTROL_MIGRATE_SERVICE = 'control-migrate'
STAGING_MAINTENANCE_COMMIT_KEY = 'LIWAN_RELEASE_STAGING_MAINTENANCE_COMMIT'
# Creates the roles and hands the database to its owner before every migration, from the files init-host.sh writes.
ENSURE_ROLES_SCRIPT = 'deploy/control-plane/ensure-roles.sh'
CONTROL_PRIVATE_DIR_KEY = 'LIWAN_CONTROL_PRIVATE_DIR'
OWNER_PASSWORD_FILE, APP_PASSWORD_FILE = 'control-db-owner-password', 'control-db-app-password'
# Prefix for a new rehearsal database and the old fixed name we still refuse to overwrite.
CONTROL_REHEARSAL_DB = 'liwan_control_rehearsal'
# The databases the product itself makes in the tenant cluster and, under True, in the control cluster, besides the live ones and the
# snapshots: patterns of the names they are given where they are made. One of them with the number of a kept copy is not the copy.
RESERVED_DATABASES = {
    False: (MAINTENANCE_DATABASE, AI_DATABASE, tenant_template.TEMPLATE_DATABASE.pattern, demo_template.DEMO_TEMPLATE_DATABASE.pattern,
            demo_state.DEMO_DATABASE.pattern, workspace_copy.DATABASE_NAME),
    True: (MAINTENANCE_DATABASE, f'{CONTROL_REHEARSAL_DB}_(?:drop_)?[a-f0-9]{{32}}')}
# The migration gate refuses an empty database unless its creator declares it fresh (apps/control-plane/src/db.ts). Only a
# host's first deploy may declare it: it has no control database yet, so an empty one is what that release must migrate.
CONTROL_ALLOW_EMPTY_DATABASE = 'CONTROL_ALLOW_EMPTY_DATABASE'
# Runs inside the candidate's control-migrate container. The owner's URL is the only database URL it holds; the rehearsal URL is
# derived from it there, so the password never reaches a command line, and a URL that cannot be pointed at another database
# refuses instead of migrating production.
REHEARSAL_MIGRATE_SCRIPT = (
    'set -e; CONTROL_MIGRATION_DATABASE_URL="$(node -e \''
    'try { '
    'const url = new URL(process.env.CONTROL_MIGRATION_DATABASE_URL); '
    'const target = process.argv[1]; '
    f'if (!["postgres:", "postgresql:"].includes(url.protocol) || url.pathname !== "/{CONTROL_DB}" || '
    f'!/^{CONTROL_REHEARSAL_DB}_[a-f0-9]{{32}}$/.test(target) || '
    'url.searchParams.has("database") || url.searchParams.has("dbname")) throw new Error(); '
    'url.pathname = "/" + target; process.stdout.write(url.href); '
    '} catch { console.error("Could not address the rehearsal database"); process.exitCode = 2; }'
    '\' "$1")"; export CONTROL_MIGRATION_DATABASE_URL; exec node --import tsx src/migrate.ts')
SHARED_WORKER_UNIT = 'liwan-shared-worker.service'
APP_SERVICES = ('odoo', 'web', 'ai')
PROXY_SERVICE = 'proxy'
EDGE_SERVICE = 'guard'
UP = ('up', '-d', '--wait', '--no-build', '--pull', 'never')
WORKER_WORKSPACE = 'apps/control-plane'
# The control project's long-running services the release manages. The shared stack joins the networks the project creates
# (control and console edge) as external, so both start before it; the console waits for the API's health itself.
CONTROL_SERVICES = ('control-api', 'vendor-console')
WORKER_DRAIN_SECONDS = 310  # the unit allows 300 seconds for SIGTERM; leave time to verify its result
FOUNDING_ADMISSION_SECONDS = 30
FOUNDING_ADMISSION_VERSION = 1
UNPROVEN_DRAIN_WAIT_SECONDS = 90  # above the 60 seconds the effect gate gives a killed effect to clean up (effect_gate.KILL_GRACE)
UNPROVEN_DRAIN_POLL_SECONDS = 5
RUNNING_UNIT_STATES = ('active', 'activating', 'deactivating', 'reloading')
EDGE_PROBE_SECONDS = 10
MAINTENANCE_MOUNT = '/srv/liwan-maintenance'
MAINTENANCE_PHASES = ('stopping', 'snapshotted', 'upgrading', 'starting', 'opening')
PRE_SNAPSHOT_PHASES = ('verified', 'restoring', 'quiescing', 'captured')
# From `opened` on, customers can write to the new release: a failure never rolls back, the next run resumes.
POST_OPEN_PHASES = ('opened', 'committed', 'cleanup')
ROLLBACK_PHASES = ('upgrading', 'starting', 'rolling_back')
# A rebuild brings a host that was lost and rebuilt, whose restored control plane lists tenants, back to serving (README, "Rebuild").
# Its run record says so, and its first call ends in the phase where the operator restores the control plane and every tenant.
REBUILD_MODE = 'rebuild'
RESTORING_PHASE = 'restoring'
# The phases ``resume`` checks the image set in: every one before the upgrade (a rebuild's wait is checked by ``rebuild`` itself).
IMAGE_SET_CHECKED_PHASES = ('verified', 'quiescing', 'captured', 'stopping', 'snapshotted')
# What the operator's restores leave under ``runs/<commit>/restore/`` of the pool state: one record per tenant named
# ``<tenantId>.json`` by ``deploy/backup/tenant_restore.py`` and the control plane's own by ``restore_control_plane.py``.
CONTROL_RESTORE_RECORD = 'control/control-plane-restore.json'
# Piped into an Odoo shell on every restored tenant database before anything upgrades: it refuses a database whose installed
# LiwanOS modules are newer than the checkout, prints the marker when none is.
RESTORED_VERSION_SCRIPT = 'deploy/odoo/restored_version_check.py'
RESTORED_VERSION_MARKER = 'RESTORED_VERSION_OK'
RESTORED_VERSION_REFUSAL = 'RESTORED_VERSION_REFUSED '
RESTORED_VERSION_TIMEOUT_SECONDS = 300  # the Odoo shell loads one registry; a guard above its start
# With two or more tenants one of them is upgraded and probed alone before any other is touched (README, "The canary tenant").
CANARY_KEY = 'LIWAN_RELEASE_CANARY_TENANT'
CANARY_PROBE_SCRIPT = 'deploy/odoo/canary_probe.py'
CANARY_MARKER = 'CANARY_PROBE_OK'
SIGN_IN_MARKER = 'CANARY_SIGN_IN_OK'
CANARY_PROBE_TIMEOUT_SECONDS = 300  # a guard above Odoo's start and the script's own 90 second wait for the cron worker
SIGN_IN_TIMEOUT_SECONDS = 30
# Runs inside the candidate's `web` container with the canary's tenantId as its argument: the proxy is down, so the page is
# asked of Nitro itself, with the Host, proxy token and revision the registry gives that tenant. Prints a marker or one reason.
SIGN_IN_PROBE_SCRIPT = (
    "const fs = require('node:fs'), http = require('node:http');"
    "const fail = reason => { process.stdout.write('CANARY_SIGN_IN_FAIL ' + reason + '\\n'); process.exit(1); };"
    "const target = JSON.parse(fs.readFileSync(process.env.LIWAN_TENANT_REGISTRY_PATH, 'utf8')).targets"
    ".find(row => row.tenantId === process.argv[1] && row.enabled && !row.retired);"
    "if (!target) fail('the canary is not an enabled tenant of the registry');"
    "const request = http.get({ host: '127.0.0.1', port: 3000, path: '/login', timeout: 20000, headers: { host: target.host,"
    " 'x-liwan-proxy-token': process.env.LIWAN_SHARED_PROXY_TOKEN, 'x-liwan-tenant-revision': String(target.registryRevision) } },"
    " response => { response.resume(); response.on('end', () => {"
    " if (response.statusCode !== 200) fail('status ' + response.statusCode);"
    " if (!String(response.headers['content-type']).startsWith('text/html')) fail('not an HTML page');"
    " process.stdout.write('CANARY_SIGN_IN_OK\\n'); }); });"
    "request.on('timeout', () => request.destroy(new Error('timeout')));"
    "request.on('error', () => fail('no answer'));")
PULL_TIMEOUT_SECONDS = 600  # one attempt; a stuck pull was seen to hang past 7 minutes
PULL_ATTEMPTS = 3
PULL_RETRY_PAUSE_SECONDS = 10
# npm writes node_modules/.package-lock.json last, so its presence marks a finished install of the worker's workspace.
DEPENDENCY_MARKER = 'node_modules/.package-lock.json'
# The wait between `systemctl start` and the check of the worker. The unit restarts a crashed worker only after
# RestartSec=10, and until then it is `activating (auto-restart)`, which `is-active` reports as not active; the wait
# must stay below that delay, or a worker that crashed at once is seen again as active.
WORKER_SETTLE_SECONDS = 5
AI_DATABASE_URL_KEY = 'AI_DATABASE_URL'
ODOO_CONFIG_KEY = 'LIWAN_SHARED_ODOO_CONFIG'
RESTORE_ODOO_CONFIG_KEY = 'LIWAN_RESTORE_ODOO_CONFIG'
VENDOR_ADMIN_ENV_KEY = 'LIWAN_VENDOR_ADMIN_ENV_FILE'
MIGRATE_ENV_KEY = 'LIWAN_CONTROL_MIGRATE_ENV_FILE'
CONTROL_ENV_KEY = 'LIWAN_CONTROL_ENV_FILE'
PLATFORM_ALLOWLIST_KEY = 'PLATFORM_API_ALLOWED_ADDRESSES'
IPV4_MAPPED = ipaddress.ip_network('::ffff:0:0/96')  # an IPv4 caller matches a range of the allowlist that holds its mapped form
ALERT_REASON_PREFIX = 'alerts: '  # how deploy/alerts.py starts the reason it writes to stderr
ALERT_DELIVERED = '"delivered": true'  # what its report says of a channel that delivered, also when another one failed
KEPT_COPIES_CHECK = 'kept_copies'  # the check a `check_failed` alert names for the copies that are not settled
BACKUP_COPIES = 3  # the encrypted capture stages a dump, a plain tar and a ciphertext under the work root
DISK_MARGIN = 1.5  # free space must cover every snapshot (database plus filestore) with half again as much
# Each release renders its own stack: `python3 -B -m deploy.stack.render bundle` run inside its checkout writes the files and the
# `stack.json` manifest this command reads, so no release's template is ever read by another release's code.
STACK_RENDERER = 'deploy/stack/render.py'
# The candidate's own scripts for the tenant template (deploy/release/tenant_template.py describes it): the release that
# is served builds the template of the release it applies, with that release's naming and install.
TEMPLATE_SCRIPT = 'deploy/release/tenant_template.py'
RELEASE_MODULES_SCRIPT = 'tools/catalog_check.py'
# One alert, sent while the locks are held: email and then Telegram have 30 seconds for each network step, so a silent relay still leaves
# Telegram its turn, and a prune that starts by :41 has ended before the idle stop looks at :43 (liwan-snapshot-prune@.timer).
ALERT_TIMEOUT_SECONDS = 90
CHECK_SCRIPT_TIMEOUT_SECONDS = 60  # ``check_script``: such a script takes a second or two, so a longer one hangs
TEMPLATE_BUILD_TIMEOUT_SECONDS = 3000  # above the script's own worst case (tenant_template.BUILD_WORST_CASE_SECONDS), so its own timeouts end a build first
# The golden template of the 24-hour demos (deploy/release/demo_template.py), built and pruned the same way.
DEMO_TEMPLATE_SCRIPT = 'deploy/release/demo_template.py'
DEMO_TEMPLATE_BUILD_TIMEOUT_SECONDS = demo_template.DEMO_BUILD_WORST_CASE_SECONDS + 300  # above the script's own worst case, as above
DEMO_DRAIN_TIMEOUT_SECONDS = 180  # a guard above the container's start and a few control database writes
CONTROL_STATE_KEY = 'LIWAN_CONTROL_STATE_DIR'
STACK_MANIFEST = 'stack.json'
STACK_CONTRACT = 1
# The first line of a config this command rendered: a live config without it is a hand-written one, adopted only when it
# says what the render says (`odoo_config_drift`). Both lines of the template header carry it.
RENDERED_MARKER = '; Rendered by deploy/stack/render.py'
CONFIG_KEYS = ('LIWAN_RELEASE_PROJECT', 'LIWAN_SHARED_ENV_FILE', 'LIWAN_RELEASE_PG_DUMP', 'LIWAN_RELEASE_PG_HOST',
               'LIWAN_RELEASE_CONTROL_PG_HOST', 'LIWAN_RELEASE_ODOO_DATA_DIR', 'LIWAN_RELEASE_DISK_PATH')
# The loopback ports the two host-link overlays publish; the shared env file sets them, these are the overlays' defaults.
TENANT_DB_PORT = ('LIWAN_DB_HOST_PORT', '15433')
CONTROL_DB_PORT = ('LIWAN_CONTROL_DB_HOST_PORT', '15432')
# The staging proof: the environment that serves a commit signs it, and an environment that applies the same commit
# verifies that signature before it prepares or stops anything. An environment whose tag policy is `explicit` (the
# production policy) always verifies one, so a config without the pair is refused instead of releasing ungated; one with
# `highest` (staging) may sign without verifying and says so in the log.
PROOF_URL_KEY, PROOF_PUBLIC_KEY_KEY = 'LIWAN_RELEASE_REQUIRE_PROOF_URL', 'LIWAN_RELEASE_PROOF_PUBLIC_KEY'
PROOF_KEY_FILE_KEY, PROOF_DIR_KEY = 'LIWAN_RELEASE_PROOF_KEY_FILE', 'LIWAN_RELEASE_PROOF_DIR'
# Protected release config only: the x86 customer-image staging host may root the proof chain before the company host.
STAGING_ROOT_KEY = 'LIWAN_RELEASE_STAGING_ROOT'
# The upstream proof: the Liwan host (the pool on the vendor image set) takes every release before ordinary customer pools and signs
# it like any signing environment; a pool on the customer image set verifies that signature in the same way, and without the
# pair it is refused rather than released ungated, except for the explicit staging root above. Both proofs apply when both
# pairs are configured on an ordinary environment.
UPSTREAM_PROOF_URL_KEY = 'LIWAN_RELEASE_UPSTREAM_PROOF_URL'
UPSTREAM_PROOF_PUBLIC_KEY_KEY = 'LIWAN_RELEASE_UPSTREAM_PROOF_PUBLIC_KEY'
# After a commit the pre-upgrade snapshots stay for this many hours, so a release that proves bad after customers wrote to it can
# still be undone by `emergency-restore`; 0 drops them at the commit.
GRACE_HOURS_KEY = 'LIWAN_RELEASE_SNAPSHOT_GRACE_HOURS'
DEFAULT_GRACE_HOURS = 24
MAX_GRACE_HOURS = 720  # thirty days
MAX_NOTE_CHARACTERS = 200  # of `settle-copy --note`


@dataclass(frozen=True)
class ProofGate:
    """One proof a candidate must carry before the document image is pulled: the config pair that names where it is
    fetched and who signed it, and the scope its refusal reasons use (``<scope>_proof_missing``, ``<scope>_proof_invalid``)."""
    scope: str
    url_key: str
    public_key_key: str


STAGING_GATE = ProofGate(proof.STAGING_SCOPE, PROOF_URL_KEY, PROOF_PUBLIC_KEY_KEY)
UPSTREAM_GATE = ProofGate('upstream', UPSTREAM_PROOF_URL_KEY, UPSTREAM_PROOF_PUBLIC_KEY_KEY)


def runtime_role_failure_output(output: str) -> bool:
    """Whether a failed role check names a problem with the host's volume — a rule of RUNTIME_ROLE_RULES, or a missing,
    unloggable or wrongly authenticated admin role — rather than a transient connection error the next run can retry."""
    return any(reason in output for reason, _ in RUNTIME_ROLE_RULES) or bool(ROLE_PROBLEM_OUTPUT.search(output))


def snapshots_identified(snapshots: object) -> bool:
    """Whether every recorded snapshot carries the identities the swap back needs: an oid, and a tenant's filestore inode."""
    return isinstance(snapshots, dict) and all(
        isinstance(copy, dict) and type(copy.get('oid')) is int and copy['oid'] > 0
        and (database == CONTROL_DB or (type(copy.get('filestoreInode')) is int and copy['filestoreInode'] > 0))
        for database, copy in snapshots.items())


def kept_tenant(tenant: object) -> bool:
    """A tenant as ``checked_tenant`` records it: its copies are named from these values, so nothing else may stand in them."""
    return (isinstance(tenant, dict) and bool(tenant.get('tenantId')) and isinstance(tenant.get('filestore'), str)
            and bool(TENANT_DATABASE.fullmatch(str(tenant.get('database'))))
            and Path(tenant['filestore']).is_absolute() and Path(tenant['filestore']).name == tenant['database'])


def grace_problems(record: object) -> list[str]:
    """The fields of a kept-snapshot record that are not as ``write_grace`` writes them, of all that a drop or an emergency restore
    reads. A record that names fewer copies than the release made would leave the others behind for good."""
    if not isinstance(record, dict):
        return ['the whole record']
    previous, tenants, access = (record.get(key) for key in ('previous', 'tenants', 'access'))
    previous = previous if isinstance(previous, dict) else {}
    tenants_known = isinstance(tenants, list) and all(map(kept_tenant, tenants))
    names = {CONTROL_DB, *(tenant['database'] for tenant in tenants)} if tenants_known else set()
    usable = {
        'commit': COMMIT.fullmatch(str(record.get('commit'))),
        'ref': isinstance(record.get('ref'), str),
        'previous': (COMMIT.fullmatch(str(previous.get('commit'))) and 'version' in previous
                     and ('odooCommit' in previous or bool(record.get('previousReleaseEnv')))),
        'previousReleaseEnv': 'previousReleaseEnv' in record and isinstance(record['previousReleaseEnv'], (str, type(None))),
        'committedAt': zoned_time(record.get('committedAt')),
        'expiresAt': zoned_time(record.get('expiresAt')),
        'tenants': tenants_known,
        'snapshots': snapshots_identified(record.get('snapshots')) and (not tenants_known or set(record['snapshots']) == names),
        'access': isinstance(access, dict) and all(isinstance(access.get(name), dict) and {'owner', 'grants'} <= access[name].keys()
                                                   for name in names),
        'bound': isinstance(record.get('bound', []), list),
        'copiesToken': 'copiesToken' not in record or bool(kept_copies.TOKEN.fullmatch(str(record['copiesToken']))),
    }
    return [field for field, holds in usable.items() if not holds]


def read_grace(path: Path) -> dict | None:
    """The record of the kept snapshots, or None. A damaged one is refused by the name of its file: nothing may be dropped, or
    restored, on a guess."""
    try:
        record = read_json(path)
    except ValueError:
        problems = ['it is not JSON']
    else:
        if record is None:
            return None
        problems = grace_problems(record)
    if problems:
        raise ReleaseError('grace_record_invalid', EXIT_REFUSED,
                           f'{path} is not a usable record of kept snapshots, so nothing was dropped; damaged or missing: '
                           f'{", ".join(problems)} (deploy/release/README.md, "A damaged grace record")')
    return record


def cause_of(error: Exception) -> str:
    """One line for a log that names ``error`` as the cause of another: a release error with its reason and its detail."""
    return f'{error.reason}: {error.detail}' if isinstance(error, ReleaseError) and error.detail else str(error)


def nameless_cause(error: Exception) -> str:
    """``cause_of`` for a line that prints a command root runs: an OS error without its file name, which the Odoo user can choose."""
    return error.strerror or type(error).__name__ if isinstance(error, OSError) else cause_of(error)


def rebuilding(run: dict) -> bool:
    return run.get('mode') == REBUILD_MODE


class FencePersistenceError(ReleaseError):
    """An ambiguous durable write is never handled as a failed release step or rolled back from memory."""

    def __init__(self, path: Path):
        super().__init__('fence_persistence_failed', detail=f'could not sync {path}; retry from the on-disk journal')


@dataclass(frozen=True)
class StackBundle:
    """What a release's renderer wrote for one environment (``stack.json`` names every file, relative to its directory)."""
    compose: Path
    env_files: list
    odoo_conf: Path
    project_directory: Path


class Paths:
    def __init__(self, config_root=Path('/etc/liwan-release'), state_root=Path('/var/lib/liwan-release'),
                 releases=Path('/opt/liwan/releases'), current=Path('/opt/liwan/current')):
        self.config_root, self.state_root, self.releases = config_root, state_root, releases
        self.current = current


def load_config(paths: Paths, environment: str) -> dict[str, str]:
    """The root-only config of one environment; a readable-by-others or foreign-owned file is refused."""
    if not ENVIRONMENT_NAME.fullmatch(environment):
        raise ReleaseError('invalid_environment', EXIT_REFUSED, 'an environment name is lowercase letters, digits and hyphens')
    path = paths.config_root / f'{environment}.env'
    if not path.is_file():
        raise ReleaseError('missing_config', EXIT_REFUSED, f'{path} does not exist')
    info = path.stat()
    if info.st_mode & 0o077 or info.st_uid != os.geteuid():
        raise ReleaseError('config_not_private', EXIT_REFUSED, f'{path} must be mode 0600 and owned by the running user')
    config = read_env_file(path)
    missing = [key for key in CONFIG_KEYS if not config.get(key)]
    if missing:
        raise ReleaseError('invalid_config', EXIT_REFUSED, f'{path} lacks {", ".join(missing)}')
    return config


def release_env_text(commit: str, odoo_commit: str) -> str:
    return f'LIWAN_IMAGE_TAG={commit}\nODOO_COMMIT={odoo_commit}\n'


def normalize_tree(root: Path) -> None:
    """Release trees are read by the liwan-worker user: 0755 directories, 0644 files, exec bits kept."""
    root.chmod(0o755)
    for directory, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(directory) / name
            if path.is_symlink():
                continue
            mode = path.stat().st_mode
            path.chmod(0o755 if path.is_dir() or mode & 0o111 else 0o644)


def allowlist_network(entry: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    """The range one allowlist entry names (an address, with an optional 1 to 3 digit prefix), or None when the control API
    would not accept the entry. The zone id of an IPv6 address is accepted and plays no part in the range."""
    address, slash, prefix = entry.partition('/')
    address, percent, zone = address.partition('%')
    if percent and not (':' in address and re.fullmatch(r'[0-9A-Za-z.:-]+', zone)):
        return None
    if slash and not re.fullmatch(r'[0-9]{1,3}', prefix):
        return None
    try:
        parsed = ipaddress.ip_address(address)
        return ipaddress.ip_network(f'{parsed}/{prefix if slash else parsed.max_prefixlen}', strict=False)
    except ValueError:
        return None


def platform_allowlist_problem(environment: dict[str, str | None]) -> str | None:
    """Why the control API would refuse to start with the environment compose passes to it, or None. It mirrors
    ``requireProductionAllowlist`` and the entry parsing of ``apps/control-plane/src/platform/config.ts``: change both
    together. ``config`` prints a ``$`` of a value as ``$$``, which changes no answer here. The answer holds no value."""
    node_env = environment.get('NODE_ENV')
    if node_env is None:
        node_env = 'production'  # the control image's own value, which an empty one would override
    issuer = (environment.get('PLATFORM_SERVICE_ISSUER') or '').strip()
    if not (issuer and environment.get('PLATFORM_SERVICE_KEY') and node_env == 'production'):
        return None
    listed = environment.get(PLATFORM_ALLOWLIST_KEY) or ''
    entries = [entry for entry in (part.strip() for part in listed.split(',')) if entry]
    if not entries:
        return f'{PLATFORM_ALLOWLIST_KEY} lists no address while the platform API issuer and key are set'
    networks = [allowlist_network(entry) for entry in entries]
    if None in networks:
        return f'{PLATFORM_ALLOWLIST_KEY} holds an entry that is not an IPv4 or IPv6 address or CIDR range'
    if any(network.prefixlen == 0 or (network.version == 6 and IPV4_MAPPED.subnet_of(network)) for network in networks):
        return f'{PLATFORM_ALLOWLIST_KEY} holds a /0 range or an IPv6 range that holds every IPv4-mapped address'
    return None


def founding_upgrade_rows_sql(tracked: bool) -> str:
    """Read only attempt identities, never founding/customer values, credentials or complete job payloads."""
    def fields(alias, names):
        return 'jsonb_build_object(' + ','.join(f"'{name}',{alias}.{name}" for name in names.split()) + ')'

    onboarding = fields('o', 'request_id control_tenant_id database_name host job_id job_digest stage founding_sha256')
    binding = fields('r', 'control_tenant_id tenant_id database_name filestore host registry_revision')
    execution = ('CASE WHEN e.job_id IS NULL THEN NULL ELSE '
                 + fields('e', 'job_id request_id control_tenant_id attempt_id fence payload_digest founding_digest database_name filestore host state')
                 + ' END') if tracked else 'NULL'
    join = 'LEFT JOIN public.billing_source_founding_executions e ON e.job_id=o.job_id' if tracked else ''
    return f"""-- FOUNDING_UPGRADE_ROWS
SELECT COALESCE(jsonb_agg(jsonb_build_object('onboarding', {onboarding}, 'binding', {binding}, 'execution', {execution},
 'job', CASE WHEN j.id IS NULL THEN NULL ELSE jsonb_build_object(
 'id',j.id,'control_tenant_id',j.control_tenant_id,'state',j.state,'attempt_id',j.attempt_id,'fence',j.fence,
 'payload_digest',j.payload_digest,'journal_present',j.journal IS NOT NULL,
 'receipt',CASE WHEN j.receipt IS NULL THEN NULL ELSE jsonb_build_object('status',j.receipt->'status',
 'payloadDigest',j.receipt->'payloadDigest','attemptId',j.receipt->'attemptId') END,
 'payload',jsonb_build_object('operation',j.payload->'operation','requestId',j.payload->'requestId',
 'foundingSha256',j.payload->'foundingSha256','binding',j.payload->'binding')) END)), '[]'::jsonb)
FROM public.shared_onboardings o LEFT JOIN public.shared_jobs j ON j.id=o.job_id
LEFT JOIN public.shared_registry_bindings r ON r.control_tenant_id=o.control_tenant_id {join}
WHERE o.founding_sha256 IS NOT NULL;"""


def founding_upgrade_targets(rows: object) -> tuple[list[str], list[str]]:
    """Return all founding targets and those requiring positive absence. Unresolved legacy history is a hold.

    A label like queued/active alone is no evidence. Untouched means no physical attempt ever claimed the job;
    delivered means the original verified receipt and binding agree. Tracked executions already enforce closure.
    """
    if not isinstance(rows, list):
        raise ValueError('unknown founding attempts')
    targets, untouched = set(), set()
    for row in rows:
        o, job, binding, execution = (row[key] for key in ('onboarding', 'job', 'binding', 'execution'))
        database = o['database_name']
        if (not isinstance(database, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', database)
                or not isinstance(o['founding_sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', o['founding_sha256'])):
            raise ValueError('unknown founding identity')
        targets.add(database)
        target_matches = (binding['control_tenant_id'] == o['control_tenant_id'] and binding['database_name'] == database
                          and binding['filestore'] == database and binding['host'] == o['host'])
        if not target_matches:
            raise ReleaseError('founding_upgrade_unresolved', EXIT_REFUSED)
        if job is None and o['job_id'] is None and o['stage'] == 'reserved' and execution is None:
            untouched.add(database)
            continue
        if not isinstance(job, dict):
            raise ReleaseError('founding_upgrade_unresolved', EXIT_REFUSED)
        payload, receipt = job['payload'], job['receipt']
        original = (job['id'] == o['job_id'] and job['control_tenant_id'] == o['control_tenant_id']
                    and job['payload_digest'] == o['job_digest'] and payload['operation'] == 'provision'
                    and payload['requestId'] == o['request_id'] and payload['foundingSha256'] == o['founding_sha256']
                    and payload['binding']['tenantId'] == binding['tenant_id']
                    and payload['binding']['database'] == database and payload['binding']['filestore'] == database)
        if not original:
            raise ReleaseError('founding_upgrade_unresolved', EXIT_REFUSED)
        if (o['stage'] in ('reserved', 'queued') and job['state'] == 'queued' and job['fence'] == 0
                and job['attempt_id'] is None and job['journal_present'] is False and receipt is None and execution is None):
            untouched.add(database)
            continue
        if (o['stage'] == 'active' and job['state'] == 'verified' and job['attempt_id'] is not None and job['fence'] > 0
                and isinstance(receipt, dict) and receipt == {'status': 'verified', 'payloadDigest': job['payload_digest'],
                                                             'attemptId': job['attempt_id']}
                and binding['registry_revision'] > payload['binding']['registryRevision']):
            continue
        if job['attempt_id'] is not None and job['fence'] > 0 and isinstance(execution, dict) and execution == {
                'job_id': job['id'], 'request_id': o['request_id'], 'control_tenant_id': o['control_tenant_id'],
                'attempt_id': job['attempt_id'], 'fence': job['fence'], 'payload_digest': job['payload_digest'],
                'founding_digest': o['founding_sha256'], 'database_name': database, 'filestore': database, 'host': o['host'],
                'state': execution['state']} and execution['state'] in (
                    'issuing', 'issued', 'consumed', 'publishing', 'delivered', 'confirmed', 'confirmed_held', 'closing', 'closed'):
            continue
        raise ReleaseError('founding_upgrade_unresolved', EXIT_REFUSED,
                           'an untracked founding attempt has no verified delivery or untouched proof; reconcile it before upgrading')
    return sorted(targets), sorted(untouched)


class Releaser:
    def __init__(self, environment: str, config: dict[str, str], paths: Paths, runner, log, environ: dict, machine: str,
                 tag: str | None = None, plan: pools.Plan | None = None, pool: pools.PoolPaths | None = None):
        self.environment = environment
        self.tag = tag
        self.config = config
        self.paths = paths
        self.runner = runner
        self.log = log
        self.environ = environ
        self.machine = machine
        self.plan = plan or pools.plan(config, environment, paths.state_root)
        self.pool = pool or self.plan.owner_paths
        self.state = self.pool.state
        self.docker_config = self.state / 'docker-config'
        credentials = (USER_VAR, TOKEN_VAR, GITHUB_TOKEN_VAR)
        # The pool's own maintenance directory is part of every compose invocation this run makes, so a marker written
        # here is the one the edge of this pool reads and no other pool's edge does.
        self.child_env = {**{k: v for k, v in environ.items() if k not in credentials}, **config,
                          'DOCKER_CONFIG': str(self.docker_config),
                          'LIWAN_MAINTENANCE_DIR': str(self.pool.maintenance)}
        self.platform = ''
        self.source: Source | None = None
        self.bundles: dict = {}
        self.hold: backup_lock.ReleaseHold | None = None  # taken at the start of `captured`, dropped at `opened` or on any exit
        self.owes_alert = False  # set by the two commands that list copies: their end tells the owner of those that entered

    def run_command(self, argv: list[str], *, env: dict | None = None, **options) -> tuple[int, str]:
        """Every subprocess gets an explicit environment: a call that names none gets ``child_env``, which holds no token."""
        return self.runner(argv, env=self.child_env if env is None else env, **options)

    def check_script(self, argv: list[str], **options) -> tuple[int, str]:
        """Run one of a checkout's own scripts that only reads a few files, or renders them into its own folder: it can be killed
        at any moment and run again, so one that hangs is ended, by one name whichever it is. The services and the worker may be
        stopped meanwhile. The README says which commands have no ceiling and why ("Commands without a ceiling")."""
        try:
            code, output = self.run_command(argv, timeout=CHECK_SCRIPT_TIMEOUT_SECONDS, **options)
        except CommandFailed as error:
            if error.returncode != TIMED_OUT:
                raise
            code, output = TIMED_OUT, ''
        if code == TIMED_OUT:
            raise ReleaseError('check_script_timed_out', EXIT_REFUSED,
                               f'{" ".join(argv)} did not end within {CHECK_SCRIPT_TIMEOUT_SECONDS} seconds')
        return code, output

    # --- results and state files -----------------------------------------------------------------------
    def finish(self, code: int, result: str) -> int:
        self.release_hold()  # a silent mail relay must not keep the backups out
        self.announce_unsettled()
        self.log(f'RESULT: {result}')
        return code

    def file(self, name: str) -> Path:
        return self.state / name

    def save_run(self, run: dict) -> None:
        path = self.file('run.json')
        try:
            write_json(path, run)
        except OSError as error:
            raise FencePersistenceError(path) from error

    def read_run(self) -> dict | None:
        # A failed directory sync can leave the new journal visible but not durable. Confirm it before acting.
        path = self.file('run.json')
        if self.state.exists():
            try:
                sync_path(self.state)
            except OSError as error:
                raise FencePersistenceError(path) from error
        run = read_json(path)
        if run is not None:
            if not snapshots_identified(run.get('snapshots', {})):
                reason = 'run_journal_unsupported'
                halted = read_json(self.file('halted.json')) or {}
                if (halted.get('reason'), halted.get('commit')) != (reason, run['commit']):
                    self.halt(run, run['phase'], reason, 'deploy_failed')
                raise ReleaseError(reason, EXIT_HALTED, f'{path} lacks snapshot identities; operator recovery required')
        return run

    def set_phase(self, run: dict, phase: str) -> None:
        updated = {**run, 'phase': phase, 'updatedAt': now()}
        self.save_run(updated)
        run.update(updated)
        self.log(f'phase {phase} ({run["commit"]})')

    def current_release_env(self) -> str | None:
        path = self.pool.release_env
        return path.read_text(encoding='utf-8') if path.exists() else None

    # --- maintenance marker (the Caddy of this pool shows its maintenance page only while it exists) ---------
    def enter_maintenance(self) -> None:
        marker = self.pool.marker
        try:
            sync_mkdir(marker.parent, 0o755)
            marker.parent.chmod(0o755)
            write_atomic(marker, '', mode=0o644)
        except OSError as error:
            raise FencePersistenceError(marker) from error

    def leave_maintenance(self) -> None:
        try:
            unlink_synced(self.pool.marker)
        except OSError as error:
            self.enter_maintenance()
            raise FencePersistenceError(self.pool.marker) from error

    @property
    def worker_permit(self) -> Path:
        return self.paths.state_root / 'worker-permit'

    def fence_worker(self) -> None:
        try:
            unlink_synced(self.worker_permit)
        except OSError as error:
            # If unlink was visible but unsynced, still stop the running unit; never advance the journal.
            self.stop_worker()
            raise FencePersistenceError(self.worker_permit) from error

    def permit_matches(self, commit: str, state: str) -> bool:
        try:
            info = self.worker_permit.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o644:
                return False
            permit = read_json(self.worker_permit)
        except (FileNotFoundError, ValueError):
            return False
        return bool(permit and set(permit) == {'commit', 'state', 'at'} and permit['commit'] == commit
                    and permit['state'] == state and isinstance(permit['at'], str)
                    and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00', permit['at']))

    def permit_worker(self, commit: str, state: str) -> None:
        try:
            if not self.permit_matches(commit, state):
                write_json(self.worker_permit, {'commit': commit, 'state': state, 'at': now()}, mode=0o644)
            else:
                sync_path(self.worker_permit.parent)
        except (ReleaseError, OSError) as error:  # a permit that cannot be read is one of them
            self.fence_worker()
            raise FencePersistenceError(self.worker_permit) from error
        self.start_worker()

    # --- run -------------------------------------------------------------------------------------------
    def require_current_symlink(self) -> None:
        """``current`` is only ever replaced by a symlink into releases/; a real directory would fail mid-upgrade. The
        pool has its own link; the host's job path is the owner pool's, so only the owner checks it."""
        self.require_symlink(self.pool.current)
        served = self.file('served.json')
        if served.exists() and not self.pool.current.is_symlink():
            # The migration seeds the link from the host's; one that could not is refused here, before anything stops,
            # because the previous release is read and stopped through this link.
            raise ReleaseError('current_missing', EXIT_REFUSED,
                               f'{self.pool.current} is missing although {served} records the release this pool '
                               f'serves; link it to that release folder under {self.paths.releases} before the next run')
        if self.pool.id == self.plan.owner:
            self.require_symlink(self.paths.current)

    def require_symlink(self, current: Path) -> None:
        if current.exists() and not current.is_symlink():
            raise ReleaseError('current_not_symlink', EXIT_REFUSED,
                               f'{current} must be a symlink into {self.paths.releases}, not a directory')
        if current.is_symlink() and not current.exists():
            raise ReleaseError('current_dangling', EXIT_REFUSED,
                               f'{current} points at {os.readlink(current)}, which does not exist; relink it to a release folder')

    def set_platform(self) -> None:
        """The platform this host runs; an unsupported machine is refused here."""
        self.platform = f'linux/{host_architecture(self.machine)}'

    def require_platform(self) -> None:
        """Refused when the pool's image set does not allow this host's platform."""
        pools.require_platform(self.plan.image_set(self.pool.id), self.platform, self.pool.id)

    def run(self) -> int:
        self.owes_alert = True
        tag = explicit_tag(self.shared_env().get(TAG_POLICY_KEY), self.tag)
        credential = Credential.from_environment(self.environ)
        self.set_platform()
        self.staging_root()  # reject an inconsistent root role before any command or candidate activity
        # Refused before any command, unless a run is unfinished: a pool whose set changed under it must still reach `resume`,
        # which ends or rolls back that run.
        if not self.file('run.json').exists():
            self.require_platform()
        self.require_worker_fence()
        # Before the served and unfinished records are read: a host that predates pools would otherwise look like a
        # first deploy, whose run skips the backup, the stop and the snapshots.
        pools.migrate(self.paths.state_root / self.environment, self.plan, self.log, current=self.paths.current)
        self.require_current_symlink()
        unfinished = self.read_run()
        if unfinished is not None and rebuilding(unfinished):
            raise ReleaseError('rebuild_in_progress', EXIT_REFUSED,
                               'a rebuild is unfinished: finish it with "rebuild", or abandon it with "rollback"')
        halted = read_json(self.file('halted.json'))
        if halted is not None:
            self.log('halted: fix the cause, then run "rollback" to finish and clear it')
            return self.finish(EXIT_HALTED, f'halted {halted.get("reason", "unknown")}')
        if unfinished is not None and (code := self.finish_ended(unfinished)) is not None:
            return code
        if (unfinished is not None and unfinished['phase'] in (*PRE_SNAPSHOT_PHASES, 'stopping')
                and not unfinished.get('emergency') and not rebuilding(unfinished)
                and unfinished.get('document', {}).get('release', {}).get('mode') != 'online'):
            try:
                self.require_staging_maintenance(unfinished['commit'], unfinished['previous'])
            except ReleaseError as error:
                if unfinished['phase'] in PRE_SNAPSHOT_PHASES:
                    # Before the stop, cancellation can safely return the served worker's permit.
                    # A stopping journal may already have stopped services: leave it for explicit recovery.
                    return self.cancel_pending(unfinished, error.reason, error.exit_code)
                raise
        staging_resume = (unfinished is not None and self.protects_staging_trials(unfinished)
                          and unfinished.get('document', {}).get('release', {}).get('mode') != 'online')
        if staging_resume and unfinished['previous'] is not None and unfinished['phase'] in ('snapshotted', 'upgrading', 'starting'):
            # A resumed process owns no hold. No inventory/admission statement runs while a capture contests these data.
            self.require_bound(unfinished)
            try:
                self.take_hold(unfinished)
            except ReleaseError as error:
                unfinished.update(failedPhase=unfinished.get('failedPhase', unfinished['phase']), failure=error.reason)
                self.save_run(unfinished)
                self.enter_maintenance()
                self.fence_worker()
                return self.rollback_halt(unfinished, error)
        if staging_resume and unfinished['phase'] != 'verified' and (unfinished['phase'] not in POST_OPEN_PHASES or self.pool.marker.exists()
                                                                   or unfinished.get('foundingAdmissionVersion') != FOUNDING_ADMISSION_VERSION):
            # A healthy post-open resume may already have admitted trials with its committed worker. It only completes
            # the journal; inventory is required when recovery would fence that worker or restart private services.
            self.require_bound(unfinished)  # an old journal must bind its data before even read-only inventory
            try:
                self.require_staging_trials_clear(unfinished)
            except ReleaseError as error:
                if (unfinished['phase'] in PRE_SNAPSHOT_PHASES
                        and error.reason not in ('staging_trials_present', 'staging_trials_unknown')):
                    return self.fail(unfinished, unfinished['phase'], error.reason, error.exit_code)
                raise
        self.open_source(tag, credential)
        if unfinished is not None:  # an unfinished emergency restore needs its snapshots, expired or not
            return self.resume(unfinished)
        if self.environment != 'staging':
            self.settle_expired()
        served = read_json(self.file('served.json'))
        candidate = self.source.candidate()
        if candidate is None:
            if self.environment == 'staging':
                self.settle_expired()
            return self.finish(EXIT_OK, 'nothing to do: no release tag exists')
        if served is not None and served['commit'] == candidate['commit']:
            if self.environment == 'staging':
                self.settle_expired()
            return self.finish(EXIT_OK, f'nothing to do: serving {served["commit"]}')
        self.require_staging_maintenance(candidate['commit'], served)
        if self.environment == 'staging':
            self.settle_expired()
        if (failed := self.failed_before(candidate)) is not None:
            return failed
        run = self.candidate_run(candidate, served)
        self.set_phase(run, 'verified')
        return self.forward(run)

    def require_staging_maintenance(self, commit: str, previous: dict | None) -> None:
        """Only the protected host config grants separately authorized maintenance for this exact candidate.

        There is no CLI or inherited-environment alternative. Bootstrap and actual post-stop recovery use their
        existing paths; a no-op never reaches this gate. This permission never weakens the independent trial guard.
        """
        if self.environment != 'staging' or previous is None:
            return
        approved = self.config.get(STAGING_MAINTENANCE_COMMIT_KEY, '')
        if not COMMIT.fullmatch(approved) or approved != commit:
            raise ReleaseError('staging_maintenance_not_authorized', EXIT_REFUSED,
                               'serving staging requires separately authorized maintenance for the exact full candidate SHA '
                               f'in protected staging.env ({STAGING_MAINTENANCE_COMMIT_KEY}); no services were stopped by this refusal')

    def open_source(self, tag: str | None, credential: Credential) -> None:
        """The pool's state directory and private docker config, and the source of this command, logged in to the registry."""
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state.chmod(0o700)
        self.docker_config.mkdir(exist_ok=True, mode=0o700)
        self.docker_config.chmod(0o700)
        github_token = self.environ.get(GITHUB_TOKEN_VAR) or None
        self.source = Source(tag, self.state, credential, github_token, self.run_command, self.log,
                             self.child_env)
        self.source.login()

    def failed_before(self, candidate: dict) -> int | None:
        """The answer for a candidate that failed after the stop and has not been cleared by ``rollback``, else None."""
        failed = read_json(self.file('failed.json'))
        if failed is not None and failed['commit'] == candidate['commit']:
            return self.finish(EXIT_HALTED, f'nothing to do: {failed["commit"]} failed before ({failed["reason"]}); '
                               'run "rollback" to try it again')
        return None

    def candidate_run(self, candidate: dict, served: dict | None) -> dict:
        """The run record of a candidate that passed every check before anything is prepared: fetched, on main, its staging
        and upstream proofs verified before the document image is pulled, and the document itself. The record names the
        image set the candidate was verified for, and ``prepare`` pulls that set, so a config changed after the checks
        cannot pull images the checks did not cover."""
        staging_root = self.staging_root()
        self.source.fetch(candidate['commit'])
        self.source.refuse_older(candidate, served)
        self.source.require_on_main(candidate)
        image_set = self.plan.image_set(self.pool.id)
        gates = [(STAGING_GATE, self.proof_config()), (UPSTREAM_GATE, self.upstream_proof_config(image_set))]
        fetched = [(gate, self.fetch_proof(candidate, gate, pair)) for gate, pair in gates]  # before the document image is pulled
        document = self.source.document(candidate, self.platform.removeprefix('linux/'))
        digest = proof.document_digest(self.source.document_bytes)
        for gate, raw in fetched:
            self.require_proof(candidate, digest, gate, raw)
        return {**candidate, 'document': document, 'releaseDocumentDigest': digest, 'imageSet': image_set,
                'stagingRoot': staging_root,
                'previous': served, 'previousReleaseEnv': self.current_release_env(), 'startedAt': now()}

    # --- the proofs ---------------------------------------------------------------------------------------
    def staging_root(self) -> bool:
        """The sole customer pool allowed to sign first is explicitly configured x86 staging, never production.

        Only the private release config selects this role. Incoming proof keys contradict it even if half-set; a root
        cannot quietly change which chain it establishes. Ordinary configurations keep their existing proof rules.
        """
        if STAGING_ROOT_KEY not in self.config:
            return False
        if self.config[STAGING_ROOT_KEY] != '1':
            raise ReleaseError('invalid_config', EXIT_REFUSED, f'{STAGING_ROOT_KEY} must be exactly 1 when set')
        if (self.environment != 'staging' or self.platform != 'linux/amd64'
                or self.plan.image_set(self.pool.id) != pools.CUSTOMER_SET
                or self.shared_env().get(TAG_POLICY_KEY) != 'highest'):
            raise ReleaseError('invalid_config', EXIT_REFUSED,
                               f'{STAGING_ROOT_KEY}=1 requires environment staging, linux/amd64, '
                               f'the customer image set and {TAG_POLICY_KEY}=highest')
        if any(key in self.config for key in (PROOF_URL_KEY, PROOF_PUBLIC_KEY_KEY,
                                              UPSTREAM_PROOF_URL_KEY, UPSTREAM_PROOF_PUBLIC_KEY_KEY)):
            raise ReleaseError('invalid_config', EXIT_REFUSED,
                               f'{STAGING_ROOT_KEY}=1 cannot name staging or upstream proof inputs')
        if not all(self.config.get(key, '').strip() for key in (PROOF_KEY_FILE_KEY, PROOF_DIR_KEY)):
            raise ReleaseError('invalid_config', EXIT_REFUSED,
                               f'{STAGING_ROOT_KEY}=1 requires {PROOF_KEY_FILE_KEY} and {PROOF_DIR_KEY}')
        return True

    def require_verified_staging_root(self, run: dict) -> None:
        """A durable verified run cannot acquire or lose permission to root the chain during resume or rebuild."""
        if run.get('stagingRoot', False) is not self.staging_root():
            recovery = ('restore its original release config before resuming; this run has opened and cannot roll back'
                        if run['phase'] in POST_OPEN_PHASES else
                        'restore its original release config or use rollback to abandon it')
            raise ReleaseError('staging_root_changed', EXIT_REFUSED,
                               f'the run of {run["commit"]} was verified with another staging root role; '
                               f'{recovery}')

    def proof_pair(self, gate: ProofGate) -> tuple[str, str] | None:
        """The proof URL and pinned public key a gate names, validated, or None when neither key is set."""
        url, public_key = self.config.get(gate.url_key, ''), self.config.get(gate.public_key_key, '')
        if not url and not public_key:
            return None
        if not url or not public_key:
            raise ReleaseError('invalid_config', EXIT_REFUSED,
                               f'{gate.url_key} and {gate.public_key_key} are set together or not at all')
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname:
            raise ReleaseError('invalid_config', EXIT_REFUSED, f'{gate.url_key} must be an HTTPS URL')
        key_file = self.config.get(PROOF_KEY_FILE_KEY, '').strip()
        if key_file:
            self.refuse_own_public_key(key_file, public_key, gate)
        return url, public_key

    def proof_config(self) -> tuple[str, str] | None:
        """The staging proof URL and pinned public key of an environment that verifies one. An `explicit` environment (the
        production policy) always verifies: without the pair it would release with the gate silently off, so that is a
        config error refused before the document is pulled. A `highest` one may sign without verifying, and says so."""
        pair = self.proof_pair(STAGING_GATE)
        if pair is None:
            policy = self.shared_env().get(TAG_POLICY_KEY)
            if policy == 'explicit':
                raise ReleaseError('invalid_config', EXIT_REFUSED,
                                   f'set {PROOF_URL_KEY} and {PROOF_PUBLIC_KEY_KEY}: an environment with '
                                   f'{TAG_POLICY_KEY}=explicit releases only with the proof its source served')
            self.log(f'{PROOF_URL_KEY} and {PROOF_PUBLIC_KEY_KEY} are unset: this {TAG_POLICY_KEY}={policy} environment '
                     'releases without requiring a proof from the environment that served the commit')
        return pair

    def upstream_proof_config(self, image_set: str) -> tuple[str, str] | None:
        """The upstream proof pair of a pool that must verify one, or None for the Liwan host. A pool on the customer image set
        is refused without the pair unless it is the strictly validated staging root. The pool on the vendor image set
        never waits for its own proof, and it must be able to sign the release it serves."""
        if self.staging_root():
            return None
        pair = self.proof_pair(UPSTREAM_GATE)
        if image_set == pools.CUSTOMER_SET:
            if pair is None:
                raise ReleaseError('upstream_proof_not_configured', EXIT_REFUSED,
                                   f'set {UPSTREAM_PROOF_URL_KEY} and {UPSTREAM_PROOF_PUBLIC_KEY_KEY}: a pool on the '
                                   f'{pools.CUSTOMER_SET} image set releases only with the proof the Liwan host signed')
            return pair
        if pair is not None:
            raise ReleaseError('invalid_config', EXIT_REFUSED,
                               f'{UPSTREAM_PROOF_URL_KEY} and {UPSTREAM_PROOF_PUBLIC_KEY_KEY} are set on a pool of the '
                               f'{pools.VENDOR_SET} image set: the Liwan host never waits for its own proof')
        if not self.config.get(PROOF_KEY_FILE_KEY, '').strip() or not self.config.get(PROOF_DIR_KEY, '').strip():
            raise ReleaseError('liwan_host_not_signing', EXIT_REFUSED,
                               f'set {PROOF_KEY_FILE_KEY} and {PROOF_DIR_KEY}: a pool on the {pools.VENDOR_SET} image set '
                               'signs every release for the customer pools')
        return None

    def refuse_own_public_key(self, key_file: str, public_key: str, gate: ProofGate) -> None:
        """Refuse a pinned key that is this environment's own signing key, whatever encoding either file uses.

        The literal same-file pin is caught cheaply first, before any openssl call. Everything else is compared as DER
        derived from the private key, so an extra trailing newline, CRLF line endings or a DER file cannot pass as
        another environment's key, and the ``.pub`` beside the private key does not have to exist for the refusal to
        fire. A signing key that cannot be read is refused rather than trusted: without it no pin can be shown not to be
        this environment's own.
        """
        own_pub = Path(key_file).with_name(Path(key_file).name + '.pub')
        own_real = os.path.realpath(own_pub)
        try:
            own_stat = os.lstat(own_pub)
        except OSError:
            own_stat = None
        own_regular = own_stat is not None and stat.S_ISREG(own_stat.st_mode)
        try:
            key_stat = os.lstat(key_file)
        except OSError:
            return  # `prepare` refuses the missing or malformed signing key as proof_key_invalid before anything stops
        if not stat.S_ISREG(key_stat.st_mode):
            return  # a symlink or a directory is refused there too; only a real file can be derived from
        with tempfile.TemporaryDirectory(prefix='liwan-proof-key-') as work:
            own_der: bytes | None = None
            derived = False
            for entry in public_key.split(','):
                candidate = entry.strip()
                if not candidate:
                    continue
                same = os.path.realpath(candidate) == own_real
                if not same and own_regular:
                    try:
                        cand_stat = os.lstat(candidate)
                    except OSError:
                        cand_stat = None
                    if cand_stat is not None and stat.S_ISREG(cand_stat.st_mode):
                        same = (cand_stat.st_dev, cand_stat.st_ino) == (own_stat.st_dev, own_stat.st_ino)
                if not same:
                    if not derived:
                        own_der = self.own_public_key_der(Path(key_file), Path(work, 'own.der'), gate)
                        derived = True
                    pinned = proof.public_key_der(candidate, Path(work, 'pinned.der'), run=self.run_command)
                    same = pinned is not None and pinned == own_der
                if same:
                    raise ReleaseError('invalid_config', EXIT_REFUSED,
                                       f'{gate.public_key_key} ({candidate}) is this environment\'s own signing public '
                                       f'key ({key_file}): pin the source environment\'s key instead')

    def own_public_key_der(self, key_file: Path, out: Path, gate: ProofGate) -> bytes:
        """This environment's own public key as DER, derived from the private key it signs with.

        A key it cannot read is a refusal, not a skipped check: without the derived key no pinned key can be shown not to
        be this environment's own. The message names the file and never its contents.
        """
        own_der = proof.public_key_der(key_file, out, run=self.run_command, private=True)
        if own_der is None:
            raise ReleaseError('invalid_config', EXIT_REFUSED,
                               f'{PROOF_KEY_FILE_KEY} ({key_file}) cannot be read as a private key: '
                               f'{gate.public_key_key} cannot be checked against it')
        return own_der

    def fetch_proof(self, candidate: dict, gate: ProofGate, pair: tuple[str, str] | None) -> tuple[bytes, str] | None:
        """The proof file of the candidate, or None when the gate has no pair. The detail names the commit, never the URL:
        a proof that cannot be obtained is ``<scope>_proof_missing``."""
        if pair is None:
            return None
        url, public_key = pair
        try:
            return proof.https_get(f'{url}{candidate["commit"]}.json'), public_key
        except proof.ProofError as error:
            raise proof.scoped(proof.ProofError(error.reason, f'{candidate["commit"]}: {error.detail}'), gate.scope) from None

    def require_proof(self, candidate: dict, digest: str, gate: ProofGate, fetched: tuple[bytes, str] | None) -> None:
        """The fetched proof must sign exactly this tag, commit and document digest: nothing else establishes the candidate."""
        if fetched is None:
            return
        raw, public_key = fetched
        try:
            proof.require(raw, tag=candidate['ref'].removeprefix('refs/tags/'), commit=candidate['commit'], digest=digest,
                          public_key_files=public_key, run=self.run_command)
        except proof.ProofError as error:
            raise proof.scoped(error, gate.scope) from None

    def resume(self, run: dict) -> int:
        # This driver has only a maintenance forward path. Refuse online journals before
        # fail() can cancel or roll them back: an interrupted stop may already have acted.
        # Recovery and post-open completion keep their existing paths and data boundaries.
        if (run.get('document', {}).get('release', {}).get('mode') == 'online'
                and run['phase'] not in (*ROLLBACK_PHASES, 'rolled_back', *POST_OPEN_PHASES)
                and not run.get('emergency')):
            raise ReleaseError('online_release_unavailable', EXIT_REFUSED,
                               'online forward delivery is unavailable; the unfinished journal is unchanged. '
                               'Inspect its recorded phase and use the supported rollback recovery if needed')
        self.log(f'resuming {run["commit"]} at {run["phase"]}')
        if run['phase'] in IMAGE_SET_CHECKED_PHASES:  # a changed image set ends the run, or rolls it back once the stop began
            try:
                self.require_verified_image_set(run)
            except ReleaseError as error:
                self.log(error.detail or error.reason)
                return self.fail(run, run['phase'], error.reason, error.exit_code)
        if run['phase'] not in (*ROLLBACK_PHASES, 'rolled_back') and not run.get('emergency'):
            try:
                self.require_verified_staging_root(run)
                if run['phase'] != 'verified':  # prepare validates the complete image document before this gate
                    self.require_managed_image_set(run['document'], run.get('imageSet'))
            except ReleaseError as error:
                self.log(error.detail or error.reason)
                return self.fail(run, run['phase'], error.reason, error.exit_code)
        self.require_bound(run)
        if run['phase'] in (*ROLLBACK_PHASES, 'rolled_back'):
            self.require_staging_trials_clear(run)  # upgrading/starting are still forward until rollback actually begins
            return self.roll_back(run, run.get('failure', 'interrupted'))
        return self.forward(run)

    def forward_steps(self, run: dict) -> list:
        """The phases of a run in order, each with the step that does its work. A rebuild prepares the host for the operator's
        restores in `verified` and waits in `restoring`, a phase with no work of its own; every phase after it is the ordinary
        one."""
        steps = [('verified', self.prepare), ('quiescing', self.quiesce), ('captured', self.capture), ('stopping', self.stop),
                 ('snapshotted', self.snapshot), ('upgrading', self.upgrade), ('starting', self.start),
                 ('opening', self.open), ('opened', self.prepare_commit), ('committed', self.commit), ('cleanup', self.cleanup)]
        if rebuilding(run):
            steps[:1] = [('verified', self.prepare_rebuild), (RESTORING_PHASE, None)]
        return steps

    def forward(self, run: dict) -> int:
        steps = self.forward_steps(run)
        names = [name for name, _ in steps]
        initial = run['phase']
        for name, step in steps[names.index(initial):]:
            if name == 'stopping' and run['phase'] == 'captured':
                try:
                    self.require_staging_trials_clear(run)
                except ReleaseError as error:
                    return self.cancel_pending(run, error.reason, error.exit_code)
            if run['phase'] != name:
                try:
                    self.set_phase(run, name)
                except FencePersistenceError:
                    if name == 'committed':  # ingress opened, but the permit must still be absent
                        self.enter_maintenance()
                    raise
                if name == 'opened':  # the point of no rollback: nothing of this run touches a database again
                    self.release_hold()
            if name == RESTORING_PHASE:  # the first call of a rebuild ends here; the second call starts the next phase
                return self.finish(EXIT_HALTED, f'waiting {run["commit"]} restore')
            if name in MAINTENANCE_PHASES:
                self.enter_maintenance()
            try:
                if name == initial and name in ('captured', 'stopping', 'snapshotted', 'opening'):
                    self.fence_worker()
                    self.drain_worker()
                    if name == 'snapshotted' and (run['previous'] is not None or rebuilding(run)):
                        # A resumed process owns no backup hold. A contested snapshot resume must halt before
                        # even the read-only admission SQL; snapshot() keeps this hold when it resumes below.
                        self.take_hold(run)
                    self.require_founding_admission(run)
                    if name == 'opening':
                        checkout = self.checkout(run['commit'])
                        self.stop_proxy(self.compose(checkout))
                        self.start_private(checkout, run)
                if name == initial and name in POST_OPEN_PHASES:
                    # An old driver's post-open journal never passed the admission boundary. Fence it before
                    # reopening or granting a permit; a current driver's ordinary post-open recovery stays ordinary.
                    if run.get('foundingAdmissionVersion') != FOUNDING_ADMISSION_VERSION:
                        self.enter_maintenance()
                        self.fence_worker()
                        self.drain_worker()
                        self.require_founding_admission(run)
                    self.verify_opened(run)
                    if name == 'cleanup':  # a previous ingress failure may have revoked the committed permit
                        self.permit_worker(run['commit'], 'committed')
                step(run)
                if name == 'verified':
                    self.require_staging_trials_clear(run)
                    # Record intent while the old release still serves. A crash here can still prepare or cancel.
                    run['workerFenceStarted'] = True
                    self.save_run(run)
                    self.fence_worker()
            except FencePersistenceError:
                raise
            except (ReleaseError, CommandFailed, OSError, ValueError) as error:
                reason = error.reason if isinstance(error, ReleaseError) else f'{name}_failed'
                code = error.exit_code if isinstance(error, ReleaseError) else EXIT_FAILED
                if isinstance(error, ReleaseError) and error.detail:
                    self.log(error.detail)
                if reason in ('staging_trials_present', 'staging_trials_unknown') and name not in PRE_SNAPSHOT_PHASES:
                    raise  # a refusal must never enter the destructive rollback path
                return self.fail(run, name, reason, code)
        return self.finish(EXIT_OK, f'committed {run["commit"]}')

    def fail(self, run: dict, phase: str, reason: str, code: int) -> int:
        if phase in PRE_SNAPSHOT_PHASES:  # nothing but the worker was stopped, and the served release never moved
            return self.cancel_pending(run, reason, code)
        if phase in POST_OPEN_PHASES or reason in ('worker_drain_uncertain', 'worker_drain_timed_out',
                                                  'founding_upgrade_unproven', 'founding_upgrade_unresolved'):
            self.alert('deploy_failed', run['commit'], phase, reason)
            return self.finish(EXIT_FAILED, f'incomplete {run["commit"]} {reason}')
        self.require_staging_trials_clear(run)  # an automatic failure must not turn a newly admitted trial into cleanup
        return self.roll_back(run, reason)

    def record_failure(self, commit: str, reason: str) -> None:
        """A candidate that failed after the stop is not retried until the candidate changes or ``rollback`` clears it."""
        write_json(self.file('failed.json'), {'commit': commit, 'reason': reason, 'at': now()})

    def halt(self, run: dict, phase: str, reason: str, event: str) -> None:
        write_json(self.file('halted.json'), {'commit': run['commit'], 'phase': phase, 'reason': reason,
                                              'event': event, 'at': now()})
        self.alert(event, run['commit'], phase, reason)

    def alert(self, event: str, commit: str, phase: str, reason: str) -> None:
        self.send_alert(event, '--environment', self.environment, '--release', commit, '--phase', phase, '--reason', reason)

    def send_alert(self, event: str, *options: str) -> bool:
        """Whether a channel delivered the alert; one that did not is logged with the reason alerts gave, and so is an alert that ran past
        its ceiling, which counts as not delivered."""
        code, output = self.run_command(['python3', '-B', str(ROOT / 'deploy/alerts.py'), event, *options], env=self.child_env, check=False,
                                        timeout=ALERT_TIMEOUT_SECONDS)
        if code != 0:
            reasons = [line.removeprefix(ALERT_REASON_PREFIX) for line in output.splitlines()
                       if line.startswith(ALERT_REASON_PREFIX)]
            self.log(f'alert {event} was not delivered (exit {code})' + (f': {reasons[-1]}' if reasons else ''))
        return code == EXIT_OK or ALERT_DELIVERED in output

    # --- steps -----------------------------------------------------------------------------------------
    def checkout(self, commit: str) -> Path:
        return self.paths.releases / commit

    def prepare(self, run: dict) -> None:
        """Checkout with the worker's dependencies, every image by digest, and the disk checks; nothing running changes."""
        self.require_verified_image_set(run)  # the proofs of the record cover one set; no other set is pulled
        self.require_verified_staging_root(run)
        self.require_plain_runs()  # the end of the run removes a plain dump below it
        self.require_platform()  # a resumed run skipped the gate of `run`: nothing is pulled for a disallowed platform
        self.snapshot_grace_hours()  # a malformed value is refused here, not at the cleanup after customers wrote
        self.require_secret_ring()  # a ring Odoo refuses would fail every upgrade and every rollback, after the stop
        self.require_proof_target()  # a signing environment publishes at the very last step, after customers write
        self.shared_compose_target()  # a render that can only fail after the stop is refused here
        self.require_config_target(ODOO_CONFIG_KEY)
        self.require_host_file(VENDOR_ADMIN_ENV_KEY)
        self.require_host_file(MIGRATE_ENV_KEY)
        self.control_private_dir()
        self.require_classification_dir()
        if run['previous'] is not None:  # a served release that cannot render its own stack cannot be stopped or rolled back to
            self.stack(self.pool.current.resolve(), self.file('release.env'), 'previous_not_stack')
            self.require_previous_renderable(run)
        target = self.checkout(run['commit'])
        if not target.exists():
            self.extract(run['commit'], target)
        elif not (target / DEPENDENCY_MARKER).exists():  # a folder made by hand, or by an install that never finished
            self.install_dependencies(target)
            normalize_tree(target)
        self.prepare_odoo_config(target)
        self.require_renderable(run, target)
        self.require_platform_allowlist(run, target)  # the control API would refuse to start only inside the maintenance window
        if run['previous'] is not None:  # before the first image pull and the first size query, both of which assume the admin role
            # The worker still runs: a tenant being provisioned holds CONNECT before the registry binds it, so the binding rule waits for the capture.
            self.assert_runtime_role(self.pool.current.resolve(), self.bound_databases(target), RULES_AT_ANY_TIME)
        self.require_staging_trials_clear(run)  # config, candidate rendering and role validation precede every inventory query
        images = self.images(target, run['document'], run['imageSet'])
        for image in self.external_images(target):  # not recorded below: no old release's prune may remove one
            self.pull(image)
            self.require_image_platform(image)
        pulled = []
        for reference, image in images:
            self.pull(image)
            self.require_image_platform(image)
            self.run_command(['docker', 'tag', image, f'{reference}:{run["commit"]}'])
            pulled += [image, f'{reference}:{run["commit"]}']
        write_json(self.file(f'releases/{run["commit"]}.json'), {'images': pulled})
        self.free_snapshot_names(run, target)  # what is kept would count against the disk check below
        self.check_disk(run, target)

    def require_verified_image_set(self, run: dict) -> None:
        """A run is verified for the image set its pool had when the candidate was checked. A pool whose config names another
        set now (a vendor pool turned customer, or the reverse) is refused, so the pull never covers images the proofs of
        the record did not. What follows depends on the phase: at ``verified`` the run just ends and the next one verifies the
        candidate for the new set; at the rebuild's wait nothing changes and the call can be repeated; at any later phase the
        refusal leaves a failed (or, on a first deploy at the stop, a halt) record, so the next run answers ``nothing to do`` until ``rollback`` clears it."""
        configured = self.plan.image_set(self.pool.id)
        recorded = run.get('imageSet')  # a record written before the set was recorded names none: verified for no set
        if recorded != configured:
            verified_for = f'the {recorded} image set' if recorded else 'no recorded image set'
            if run['phase'] == 'verified':
                after = f'the next run verifies the candidate again for the {configured} set'
            elif run['phase'] == RESTORING_PHASE:
                back = f'the {recorded} image set' if recorded else 'its recorded image set'
                after = f'the rebuild keeps waiting: set the pool back to {back} and call "rebuild" again, or run "rollback" to abandon it'
            else:
                after = (f'the failed or halt record stays until "rollback" clears it, then the next run verifies the candidate '
                         f'again for the {configured} set')
            raise ReleaseError('image_set_changed', EXIT_REFUSED,
                               f'the run of {run["commit"]} was verified for {verified_for} and this pool now runs the '
                               f'{configured} one; {after}')

    def prepare_rebuild(self, run: dict) -> None:
        """The ordinary prepare, then only what the operator's restores need: the release's env, the shared compose file the
        restore tools read, the ``current`` link, the tenant database and the control database up, and the control roles. No
        application starts and no worker permit is written."""
        if 'recovery' in run:
            rebuild_recovery.require_empty_registry(self.registry_file())
            rebuild_recovery.Recovery(self, run, ROOT).require_idle(require_databases=False)
        self.prepare(run)
        checkout = self.checkout(run['commit'])
        self.activate(run['commit'], run['document']['release']['odooCommit'])
        self.start_database(run, checkout, [])  # the registry is not recovered yet: no database is bound, so none may exist
        self.ensure_control_roles(checkout)
        if 'recovery' in run:
            recovery = rebuild_recovery.Recovery(self, run, ROOT)
            recovery.require_idle()
            oid = self.database_oid(checkout, CONTROL_DB, True)
            prior = run['recovery'].get('control_bootstrap_oid', oid)
            if oid is None or oid != prior:
                raise ReleaseError('rebuild_control_bootstrap_changed', EXIT_REFUSED)
            run['recovery']['control_bootstrap_oid'] = oid
            self.save_run(run)

    def pull(self, image: str) -> None:
        """One image, a bounded number of attempts each with a timeout: a stuck or reset connection must not stall the run."""
        for attempt in range(1, PULL_ATTEMPTS + 1):
            try:
                self.run_command(['docker', 'pull', '--quiet', image], env=self.child_env, timeout=PULL_TIMEOUT_SECONDS)
                return
            except CommandFailed as error:
                how = 'timed out' if error.returncode == TIMED_OUT else 'failed'
                self.log(f'pull of {image} {how} (attempt {attempt} of {PULL_ATTEMPTS})')
                if attempt < PULL_ATTEMPTS:
                    time.sleep(PULL_RETRY_PAUSE_SECONDS)
        raise ReleaseError('image_pull_failed')

    def require_image_platform(self, image: str) -> None:
        """A pull by digest succeeds for an image of another architecture, so the pulled image itself must be this host's."""
        try:
            _, output = self.run_command(['docker', 'image', 'inspect', '--format', '{{.Os}}/{{.Architecture}}', image],
                                         env=self.child_env)
        except CommandFailed:
            raise ReleaseError('image_platform_mismatch', EXIT_REFUSED, f'{image} cannot be inspected for its platform') from None
        if output.strip() != self.platform:
            raise ReleaseError('image_platform_mismatch', EXIT_REFUSED,
                               f'{image} is {output.strip() or "of no platform"} and this host runs {self.platform}')

    def external_images(self, checkout: Path) -> list[str]:
        """Every third-party image the stacks run as ``reference@digest``, from the pins of the candidate's checkout."""
        _, output = self.check_script(['python3', '-B', str(checkout / 'deploy/image_pins.py'), '--print-external'])
        return output.split()

    def extract(self, commit: str, target: Path) -> None:
        """git archive, the shared worker's node dependencies, readable modes."""
        staging = target.with_name(target.name + '.partial')
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        archive = staging.parent / f'{commit}.tar'
        self.source.archive(commit, archive)
        self.run_command(['tar', '-x', '-f', str(archive), '-C', str(staging)])
        archive.unlink()
        self.install_dependencies(staging)
        normalize_tree(staging)
        self.paths.releases.chmod(0o755)
        os.replace(staging, target)

    def install_dependencies(self, root: Path) -> None:
        """The shared worker's node dependencies (tsx is a dev dependency needed at run time, so dev packages are installed
        even when NODE_ENV=production). A failed install removes what it left, so no later run takes it as complete."""
        try:
            self.run_command(['npm', '--prefix', str(root), 'ci', '--ignore-scripts', '--no-audit', '--no-fund',
                              '--include=dev', '--workspace', WORKER_WORKSPACE], env=self.child_env)
        except CommandFailed:
            shutil.rmtree(root / 'node_modules', ignore_errors=True)
            raise ReleaseError('worker_dependencies_failed') from None

    def require_managed_image_set(self, document: dict, image_set: str | None) -> None:
        """Managed customer hosts cannot select company-private builds, including from an older driver's journal.

        A historical vendor setting may still consume an ordinary-images-only release. A missing recorded set cannot
        be inferred from today's config once private builds exist. Rollback does not select a new candidate and
        deliberately bypasses this forward-only gate so recovery remains possible.
        """
        if (self.environment in ('staging', 'production') and image_set != pools.CUSTOMER_SET
                and any(reference.endswith(VENDOR_SUFFIX) for reference in document['images'])):
            raise ReleaseError('managed_vendor_images_forbidden', EXIT_REFUSED,
                               f'environment {self.environment} cannot verify a customer-only selection for this release; configure its pool '
                               'for customer images and the required proof chain before starting a new run. '
                               'An unfinished run may be abandoned with rollback; a post-open run needs operator inspection')

    def images(self, checkout: Path, document: dict, image_set: str) -> list[tuple[str, str]]:
        """(local name, registry image@digest of the host's architecture) of the image set this pool runs. The document must
        list exactly every published build, customer and vendor alike. The customer set is the non-vendor builds; the vendor set
        is the same list with ``liwan-odoo`` and ``liwan-web`` supplied by their vendor builds, still under the customer-facing
        names the stack runs. A document with no vendor build gives the vendor set the customer images, so the Liwan host can
        root the proof chain before the first vendor build exists; with any vendor build the set is exactly the two mapped
        ones, never a partial set. A set never includes an image of the other one."""
        images = document['images']
        _, output = self.check_script(['python3', '-B', str(checkout / 'deploy/image_pins.py'), '--print-builds'])
        published = {}
        for line in output.splitlines():
            registry_image, reference = line.split('\t')[:2]
            if registry_image != '-':
                published[reference] = registry_image
        if set(published) != set(images) or any(not images[ref].startswith(published[ref] + '@') for ref in published):
            raise ReleaseError('document_images_mismatch', EXIT_REFUSED)
        vendor_builds = {reference for reference in published if reference.endswith(VENDOR_SUFFIX)}
        by_name = {reference: reference for reference in published if reference not in vendor_builds}
        if image_set == pools.VENDOR_SET and vendor_builds:  # no vendor build at all: the vendor pool runs the customer images
            if vendor_builds != set(pools.VENDOR_IMAGES):  # a vendor build with no twin to replace, or a twin without its build
                raise ReleaseError('document_images_mismatch', EXIT_REFUSED)
            by_name.update({name: vendor for vendor, name in pools.VENDOR_IMAGES.items()})
        digests = {reference: document['platforms'].get(reference, {}).get(self.platform) for reference in by_name.values()}
        missing = sorted(reference for reference, digest in digests.items() if digest is None)
        if missing:  # never another architecture's digest, never an image the document does not record for this host
            raise ReleaseError('document_invalid', EXIT_REFUSED,
                               f'the release document has no {self.platform} image of {", ".join(missing)}')
        self.require_managed_image_set(document, image_set)
        return sorted((name, f'{published[reference]}@{digests[reference]}') for name, reference in by_name.items())

    def check_disk(self, run: dict, checkout: Path) -> None:
        """Refuse before anything stops when the free space cannot hold a snapshot of every database and filestore."""
        if run['previous'] is None:
            return
        required = self.disk_requirement(checkout)
        free = free_bytes(self.config['LIWAN_RELEASE_DISK_PATH'])
        if free < required:
            raise ReleaseError('insufficient_disk', EXIT_REFUSED,
                               f'{free} bytes are free but a snapshot of every database and filestore needs {required}')

    def disk_requirement(self, checkout: Path) -> int:
        """The free bytes one release needs: a snapshot of every database and filestore, one encrypted capture of the largest
        database, and the margin."""
        current = self.pool.current.resolve()
        tenants = self.tenants(checkout)
        names = {item['database']: item for item in tenants}
        quoted = ','.join(databases.literal(name) for name in names)
        sizes = {} if not names else dict(row.split('|') for row in self.psql(
            current, f'SELECT datname, pg_database_size(datname) FROM pg_database WHERE datname IN ({quoted});\n').splitlines())
        control = self.psql(current, f'SELECT pg_database_size({databases.literal(CONTROL_DB)});\n', control=True)
        needed = int(control) + sum(int(size) for size in sizes.values())
        filestores = {item['database']: databases.tree_bytes(Path(item['filestore'])) for item in tenants}
        needed += sum(filestores.values())
        largest = max([int(control)] + [int(size) + filestores[name] for name, size in sizes.items()])
        needed += BACKUP_COPIES * largest  # the encrypted capture of the largest database, one at a time
        return int(needed * DISK_MARGIN)

    def quiesce(self, run: dict) -> None:
        """Drain the worker/effects before tenant inventory. Ordinary staging refuses trials; other paths clean them up."""
        self.fence_worker()
        self.drain_worker()
        self.require_staging_trials_clear(run)
        self.require_founding_admission(run)
        if run['previous'] is not None:  # nothing of the stack ran before a first deploy; a rebuild dropped them when its database started
            self.drop_ephemeral_demos(run, self.pool.current.resolve())
        run['tenants'] = self.tenants(self.checkout(run['commit']))
        run['bound'] = self.bound_databases(self.checkout(run['commit']))
        if run['previous'] is None and run['tenants'] and not rebuilding(run):  # a rebuild's tenants are the ones it restored
            raise ReleaseError('bootstrap_with_tenants', EXIT_REFUSED)
        run['canary'] = self.resolve_canary(run['tenants'])
        self.save_run(run)
        if run['previous'] is not None:  # nothing else makes copies; last, with the inventory final and nothing stopped but the worker
            self.write_copies_token(run)

    def write_copies_token(self, run: dict) -> None:
        """Mark every place this run copies in, so that a later look can tell it from another disk or cluster. The token is journaled
        first. The tokens no record names any more go: one host serves one pool, so none of them is another pool's."""
        run.setdefault('copiesToken', secrets.token_hex(kept_copies.TOKEN_BYTES))
        self.save_run(run)
        named = {entry.copy.token for entry in self.unsettled()} | {(self.kept_snapshots() or {}).get('copiesToken')}
        token, keep, items = run['copiesToken'], named - {None}, self.databases(run)
        try:
            for control in sorted({item['control'] for item in items}):
                self.psql(self.pool.current.resolve(), databases.write_token_sql(token, keep), control=control)
            for folder in sorted({Path(item['filestore']).parent for item in items if item['filestore']}):
                kept_copies.write_token_file(folder, token, keep)
        except (CommandFailed, OSError) as error:
            raise ReleaseError('copies_token_not_written', detail=f'the places of the copies could not be marked ({nameless_cause(error)}); '
                               'nothing but the worker was stopped') from error

    def resolve_canary(self, tenants: list[dict]) -> str | None:
        """The tenantId upgraded and probed alone before any other is touched. A host with fewer than two tenants has nothing
        to hold back and no canary; with two or more the config must name one that the registry holds."""
        if len(tenants) < 2:
            return None
        config_file = self.paths.config_root / f'{self.environment}.env'
        canary = self.config.get(CANARY_KEY, '').strip()
        if not canary:
            raise ReleaseError('canary_required', EXIT_REFUSED,
                               f'this host serves {len(tenants)} tenants: set {CANARY_KEY} in {config_file} to the tenantId '
                               'of the one that is upgraded and probed before the others')
        chosen = next((tenant for tenant in tenants if tenant['tenantId'] == canary), None)
        if chosen is None:
            raise ReleaseError('canary_unknown', EXIT_REFUSED,
                               f'{CANARY_KEY} in {config_file} names a tenant the registry does not hold')
        if not chosen['enabled']:
            raise ReleaseError('canary_disabled', EXIT_REFUSED,
                               f'{CANARY_KEY} in {config_file} names a tenant the registry has suspended: its sign-in page '
                               'cannot pass the probe, so name an enabled one')
        return canary

    def registry_file(self) -> Path:
        return Path(read_env_file(Path(self.config['LIWAN_SHARED_ENV_FILE']))['LIWAN_TENANT_REGISTRY_DIR']) / 'registry.json'

    def registry_listing(self, checkout: Path, option: str) -> str | None:
        """What ``backup-binding.mjs`` of ``checkout`` prints for ``option``; None when no tenant was ever created on this host."""
        registry_file = self.registry_file()
        if not registry_file.exists():
            return None
        return self.read_registry(['node', str(checkout / 'deploy/shared/backup-binding.mjs'), option, str(registry_file)])[1]

    def read_registry(self, argv: list[str]) -> tuple[int, str]:
        """Run one ``backup-binding.mjs`` listing. The worker may be stopped meanwhile, so one that hangs is ended and refused by
        the same name as one that fails."""
        try:
            return self.run_command(argv, timeout=cli.REGISTRY_TIMEOUT_SECONDS)
        except CommandFailed as error:
            detail = (f'the registry listing did not answer within {cli.REGISTRY_TIMEOUT_SECONDS} seconds'
                      if error.returncode == TIMED_OUT else '')
            raise ReleaseError('tenant_registry_unavailable', detail=detail) from None

    def tenants(self, checkout: Path) -> list[dict]:
        output = self.registry_listing(checkout, '--list')
        if output is None:
            return []
        try:
            items = json.loads(output)
        except ValueError:
            raise ReleaseError('tenant_registry_unavailable') from None
        return [self.checked_tenant(item) for item in items]

    def bound_databases(self, checkout: Path) -> list[str]:
        """Every database the registry binds, retired tenants included: a retired tenant keeps its database until the drop."""
        try:
            return cli.registry_databases(self.registry_file(), checkout / 'deploy/shared/backup-binding.mjs', self.read_registry)
        except BackupError:
            raise ReleaseError('invalid_tenant_registry', EXIT_REFUSED) from None

    def run_bound(self, run: dict) -> list[str]:
        """``run['bound']``, the registry's bound list the inventory recorded. A record written before that field existed (a run
        or a kept-snapshot record of the previous tool version) has none: this transition reads the registry once, here, and
        refuses when it cannot."""
        if 'bound' not in run:
            try:
                run['bound'] = self.bound_databases(self.checkout(run['commit']))
            except ReleaseError as error:
                raise ReleaseError('bound_databases_unreadable', EXIT_REFUSED,
                                   f'the record of {run["commit"]} has no bound database list and the registry cannot be read '
                                   f'({cause_of(error)})') from None
        return run['bound']

    def require_bound(self, run: dict) -> None:
        """Services may be stopped: a record without the list is refused here, before anything of the run or its halt record
        changes, not halfway through a restart or swap. A run that ends as cancelled restarts and swaps nothing."""
        phase = run['failedPhase'] if run['phase'] == 'rolled_back' else run['phase']
        if run['previous'] is not None and phase not in (*PRE_SNAPSHOT_PHASES, *POST_OPEN_PHASES):
            self.run_bound(run)

    def checked_tenant(self, item: dict) -> dict:
        """The registry names the filestore like the database; the backup package places it at <data>/filestore/<name>."""
        if not isinstance(item, dict) or not isinstance(item.get('tenantId'), str) or not item['tenantId']:
            raise ReleaseError('invalid_tenant_registry', EXIT_REFUSED, 'a registry entry has no tenantId')
        database, name = str(item.get('database', '')), str(item.get('filestore', ''))
        if not TENANT_DATABASE.fullmatch(database) or name != database:
            raise ReleaseError('invalid_tenant_registry', EXIT_REFUSED)
        filestore = Path(self.config['LIWAN_RELEASE_ODOO_DATA_DIR']).resolve() / 'filestore' / name
        return {'tenantId': item['tenantId'], 'database': database, 'filestore': str(filestore),
                'enabled': item.get('enabled') is True}

    def capture(self, run: dict) -> None:
        """Encrypted disaster copy of every tenant and the control plane, through the existing pipeline, then the control
        migration rehearsed on that copy. Both happen before anything enters maintenance."""
        if run['previous'] is None:
            return  # first deploy: no stack has run, so there is no data to copy
        if 'controlBackup' in run:
            # The capture phase leaves the old edge open. A process restart loses its hold and
            # cannot establish that no newer writes occurred after this attempt's pinned copy.
            raise ReleaseError('control_capture_interrupted',
                               detail='clear the failed candidate with rollback before a fresh release capture')
        self.assert_runtime_role(self.pool.current.resolve(), self.run_bound(run))  # refused before anything but the worker stopped
        self.take_hold(run)  # before the captures: a timer capture running now is waited for, and a later one yields
        self.mark_copies(run)
        work = self.file(f'runs/{run["commit"]}/backup')
        common = ['--kind', 'hourly', '--work-root', str(work), '--pg-dump', self.config['LIWAN_RELEASE_PG_DUMP']]
        if self.config.get('LIWAN_RELEASE_BACKUP_STORE_ROOT'):
            common += ['--store-root', self.config['LIWAN_RELEASE_BACKUP_STORE_ROOT']]
        pipeline = ['python3', '-B', '-m', 'deploy.backup', 'capture']
        # The package is a module of this checkout, so the child imports it from ROOT wherever it is started.
        env = {**self.child_env, 'PYTHONPATH': str(ROOT)}
        try:
            for tenant in run['tenants']:
                self.run_held_capture(tenant['tenantId'], tenant['database'], pipeline + common + [
                    '--tenant', tenant['tenantId'], '--data-dir', self.config['LIWAN_RELEASE_ODOO_DATA_DIR'],
                    '--pg-host', self.config['LIWAN_RELEASE_PG_HOST'], '--pg-port', self.db_port(TENANT_DB_PORT),
                    '--pg-user', POSTGRES_ADMIN_ROLE],
                    {**env, cli.REGISTRY_ENVIRONMENT_VARIABLE: str(self.registry_file())})
            pin = self.run_held_capture(CONTROL_PLANE_SOURCE, CONTROL_DB, pipeline + common + [
                '--control-plane', '--db-name', CONTROL_DB, '--pg-host', self.config['LIWAN_RELEASE_CONTROL_PG_HOST'],
                '--pg-port', self.db_port(CONTROL_DB_PORT), '--pg-user', CONTROL_DB_USER], env)
            run['controlBackup'] = pin.payload()
            self.save_run(run)
        except CommandFailed as failed:
            # A workspace on object storage is no fault of the host: no second run of this release will capture it either.
            raise ReleaseError(ObjectStorageUnsupportedError.CODE if failed.returncode == cli.EXIT_OBJECT_STORAGE else 'backup_failed') from None
        except BackupError:
            raise ReleaseError('backup_failed') from None
        self.ensure_control_roles(self.checkout(run['commit']))  # the rehearsal restores into the owner role
        self.rehearse_control_migration(run, pin)

    def mark_copies(self, run: dict) -> None:
        """Name the databases this run is about to copy where the deletion of a workspace can read it (``databases.COPIES_DIRECTORY``):
        a killed capture leaves a plain dump under the root-only state. The state directory is writable by the worker's group, so
        a marker directory that is not this account's own is refused before anything is copied. Its path is journaled first."""
        marker = databases.copies_marker(Path(self.compose_env_value(CONTROL_STATE_KEY)), self.pool.id, run['commit'])
        directory = marker.parent
        try:
            with suppress(FileExistsError):
                directory.mkdir(mode=0o755)
            info = os.lstat(directory)
            if not stat.S_ISDIR(info.st_mode) or not databases.only_owner_writes(info, os.geteuid()):
                raise ReleaseError('release_copies_unusable', EXIT_REFUSED,
                                   f'{directory} must be a directory owned by the running user that no group or other may write: '
                                   'find out what made it, remove it as root and run "rollback", then run the release again')
            directory.chmod(0o755)
            sync_path(directory.parent)
            run['copiesMarker'] = str(marker)
            self.save_run(run)
            write_json(marker, databases.copies_payload([tenant['database'] for tenant in run['tenants']]), mode=0o644)
        except OSError as error:
            raise ReleaseError('release_copies_unusable', EXIT_REFUSED, f'{marker} could not be written ({error})') from error

    def run_held_capture(self, source: str, database: str, argv: list[str], env: dict) -> PinnedArtifact:
        """One of this run's own captures: the child inherits this process's hold on ``database``, so it skips the shared step
        the timer's captures must take, and still takes the exclusive capture lock. See ``backup_lock.holds_exclusively``."""
        descriptor = self.hold.descriptor(database)
        _code, output = self.run_command(argv, env={**env, backup_lock.RELEASE_HOLD_FD_ENV: str(descriptor)},
                                         pass_fds=(descriptor,))
        payload = strict_json(output)
        if not isinstance(payload, dict) or payload.get('status') != 'captured':
            raise BackupError('release capture did not return a receipt')
        pin = PinnedArtifact.from_payload(payload.get('artifact_ref'))
        pin.require_binding(source, database)
        if pin.kind != KIND_HOURLY:
            raise BackupError('release capture returned the wrong kind')
        return pin

    def control_private_dir(self) -> Path:
        """The directory of the control plane's private files (``init-host.sh``), or a refusal: the role passwords are read from it."""
        path = self.shared_env().get(CONTROL_PRIVATE_DIR_KEY, '')
        if not os.path.isabs(path):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED, f'{self.config["LIWAN_SHARED_ENV_FILE"]} needs {CONTROL_PRIVATE_DIR_KEY} set to an absolute path')
        return Path(path)

    def ensure_control_roles(self, checkout: Path, release_env: Path | None = None) -> None:
        """Create the control database roles and hand the database to its owner role, before anything migrates.

        Idempotent, and run as the bootstrap superuser inside ``control-db``: on a host whose control database predates the
        roles it moves ownership and changes no data, so the build that still serves keeps working. The grants themselves are
        a migration (the runtime grants migration), applied afterwards by ``control-migrate`` as the owner. The passwords are read from
        the files ``init-host.sh`` wrote and reach psql on its standard input only.
        """
        private = self.control_private_dir()
        compose = self.control_compose(checkout, release_env)
        env = {**self.child_env, 'LIWAN_CONTROL_OWNER_PASSWORD_FILE': str(private / OWNER_PASSWORD_FILE),
               'LIWAN_CONTROL_APP_PASSWORD_FILE': str(private / APP_PASSWORD_FILE)}
        try:
            self.run_command(compose + [*UP, 'control-db'])  # a first deploy has no database yet; a running one is left as it is
            self.run_command([str(checkout / ENSURE_ROLES_SCRIPT), '--database', CONTROL_DB, '--',
                              *compose, 'exec', '-T', 'control-db', 'psql', '-U', CONTROL_DB_USER], env=env)
        except CommandFailed:
            raise ReleaseError('control_roles_failed') from None

    def control_restore_command(self, target: str, scratch: Path, pin: PinnedArtifact) -> list[str]:
        client_bin = Path(self.config['LIWAN_RELEASE_PG_DUMP']).parent
        return ['python3', '-B', str(ROOT / 'deploy/control-plane/restore_control_plane.py'), 'restore',
                '--target-db', target, '--source-db', CONTROL_DB, '--scratch-root', str(scratch),
                '--artifact-ref', json.dumps(pin.payload()),
                '--psql', str(client_bin / 'psql'), '--pg-restore', str(client_bin / 'pg_restore'),
                '--pg-host', self.config['LIWAN_RELEASE_CONTROL_PG_HOST'],
                '--pg-port', self.db_port(CONTROL_DB_PORT), '--pg-user', CONTROL_DB_USER,
                '--owner-role', CONTROL_OWNER_ROLE]

    def rehearse_control_migration(self, run: dict, pin: PinnedArtifact) -> None:
        """Migrate a restored copy of the control backup this run captured, before the maintenance window touches production.

        The real migration runs in ``upgrade``, after the stop, so a database the new build refuses, a statement it breaks
        or a lock it waits on would be discovered only inside maintenance, after the snapshot. This rehearsal restores the
        copy into a scratch database with ``restore_control_plane.py`` (the disaster-drill tool, so there is one restore
        path) and runs the candidate's own ``control-migrate`` on it. The rehearsal database has a name unique to this
        attempt and is dropped after the attempt, its oid checked in the drop transaction, including when the restore
        tool fails after creating it and prints no record. A database that was already present is never touched and
        stays for inspection.
        """
        checkout = self.checkout(run['commit'])
        scratch_root = self.file(f'runs/{run["commit"]}/backup')
        sync_mkdir(scratch_root)
        local_store = self.config.get('LIWAN_RELEASE_BACKUP_STORE_ROOT')
        # The name is private to this attempt, including the interval between CREATE
        # DATABASE and the restore tool's first catalog read.
        target = f'{CONTROL_REHEARSAL_DB}_{uuid.uuid4().hex}'
        # The candidate's image, not the served one: compose takes the image tag from this file for interpolation.
        candidate = self.file(f'runs/{run["commit"]}/rehearsal.env')
        write_atomic(candidate, release_env_text(run['commit'], run['document']['release']['odooCommit']))
        migrate = self.control_compose(checkout, candidate) + [
            '--profile', 'migrate', 'run', '--rm', '--pull', 'never', '-T', '--entrypoint', 'sh', CONTROL_MIGRATE_SERVICE,
            '-c', REHEARSAL_MIGRATE_SCRIPT, 'sh', target]
        environment = {**self.child_env, 'PYTHONPATH': str(ROOT)}
        environment.pop(REPORT_DIR_ENV, None)
        with (tempfile.TemporaryDirectory(prefix='rehearsal-', dir=scratch_root) as temporary,
              control_exercise(self.child_env, enabled=not local_store) as attempt):
            attempt.captured_at = pin.ref.captured_at
            restore = self.control_restore_command(target, Path(temporary) / 'restore', pin)
            if local_store:
                restore += ['--store-root', local_store]
            created_oid = None
            attempted = False
            try:
                try:
                    if (self.database_oid(checkout, CONTROL_REHEARSAL_DB, True) is not None
                            or self.database_oid(checkout, target, True) is not None):
                        raise ReleaseError('control_rehearsal_target_occupied', detail='inspect the existing rehearsal database')
                    attempted = True
                    self.log('rehearsing the control migration on the captured backup')
                    _code, output = self.run_command(restore, env=environment)
                    try:
                        record = strict_json(output)
                    except BackupError:
                        raise ReleaseError('control_migration_rehearsal_failed') from None
                    if (not isinstance(record, dict) or record.get('restore_verified') is not True
                            or record.get('target_db') != target
                            or not valid_database_oid(record.get('target_db_oid'))):
                        raise ReleaseError('control_migration_rehearsal_failed')
                    created_oid = record['target_db_oid']
                    if self.database_oid(checkout, target, True) != created_oid:
                        raise ReleaseError('control_rehearsal_target_changed')
                    self.log_schema_versions(self.run_command(migrate)[1])
                    attempt.verified = True
                except CommandFailed:
                    raise ReleaseError('control_migration_rehearsal_failed') from None
            finally:
                candidate.unlink(missing_ok=True)
                if attempted:
                    try:
                        # A restore that fails after its CREATE DATABASE prints no record. The name is private to this attempt and
                        # was free above, so whatever holds it now was created by this run; the drop still checks the oid.
                        if created_oid is None:
                            created_oid = self.database_oid(checkout, target, True)
                        if created_oid is not None:
                            self.drop_control_rehearsal(checkout, target, created_oid)
                    except (CommandFailed, ReleaseError):
                        attempt.verified = False
                        raise ReleaseError('control_rehearsal_cleanup_failed',
                                           detail=f'{target} cleanup was not verified; inspect it before retrying') from None

    def drop_control_rehearsal(self, checkout: Path, target: str, created_oid: int) -> None:
        """Park the identified database under the release lock before dropping it."""
        parked = f'{CONTROL_REHEARSAL_DB}_drop_{uuid.uuid4().hex}'
        name = identifier(parked)
        # RENAME locks the database until commit. A mismatch aborts the transaction, so a
        # replacement keeps its original name and never reaches the final DROP (no FORCE).
        self.psql(checkout,
                  f'BEGIN;\nALTER DATABASE {identifier(target)} RENAME TO {name};\n'
                  f'SELECT 1 / count(*) FROM pg_database WHERE datname = {databases.literal(parked)} AND oid = {created_oid};\n'
                  f'ALTER DATABASE {name} ALLOW_CONNECTIONS false;\nCOMMIT;\nDROP DATABASE {name};\n',
                  control=True)

    def log_schema_versions(self, output: str) -> None:
        """The migration's own record of the version it found and the one it left: the release log names both."""
        for line in output.splitlines():
            if line.startswith('[control-plane] schema_migrations '):
                self.log(line.strip())

    def stack(self, checkout: Path, release_env: Path, missing: str = 'candidate_not_stack') -> StackBundle:
        """The stack of ``checkout`` for this environment, rendered by that checkout's own renderer into ``stack/<commit>/`` of the
        state directory (cleared first, so a refused or older render leaves nothing behind). A checkout without a renderer is
        ``missing`` (refused before anything stops); a renderer that cannot render the environment's values is
        ``invalid_shared_env``; a manifest of another contract is ``stack_contract_mismatch``."""
        if not (checkout / STACK_RENDERER).is_file():
            raise ReleaseError(missing, EXIT_REFUSED, f'{checkout.name} has no {STACK_RENDERER}; it predates the stack definition '
                               f'(deploy/release/README.md, "Pre-stack cutover")')
        directory = self.file(f'stack/{checkout.name}')
        shared_env = Path(self.config['LIWAN_SHARED_ENV_FILE'])
        # A render is a pure function of the checkout and the two env files, so unchanged inputs reuse the files on disk. The
        # directory is one per commit, so one entry per commit: new inputs render over it and replace the entry.
        inputs = (shared_env.read_bytes(), release_env.read_bytes() if release_env.exists() else None)
        cached = self.bundles.get(checkout.name)
        if cached is not None and cached[0] == inputs and (directory / STACK_MANIFEST).exists():
            return cached[1]
        self.bundles.pop(checkout.name, None)
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, mode=0o700)
        directory.chmod(0o700)
        command = ['python3', '-B', '-m', 'deploy.stack.render', 'bundle', '--env-file', self.config['LIWAN_SHARED_ENV_FILE']]
        if release_env.exists():
            command += ['--env-file', str(release_env)]
        # A render that is killed leaves a half bundle that nothing reads: it is not remembered here, and the folder is cleared
        # before the next render of this commit, in this process or another.
        code, output = self.check_script(command + ['--out', str(directory)], env={**self.child_env, 'PYTHONPATH': str(checkout)},
                                         cwd=checkout, check=False)
        if code != 0:
            for line in output.splitlines()[-FAILURE_TAIL_LINES:]:
                self.log('  ' + line)
            if code == 1:
                raise ReleaseError('invalid_shared_env', EXIT_REFUSED,
                                   f'{self.config["LIWAN_SHARED_ENV_FILE"]} cannot render the stack of {checkout.name} (see above)')
            raise ReleaseError('stack_render_failed', EXIT_REFUSED, f'the renderer of {checkout.name} exited {code}')
        bundle = self.read_bundle(checkout, directory)
        self.bundles[checkout.name] = (inputs, bundle)
        return bundle

    def read_bundle(self, checkout: Path, directory: Path) -> StackBundle:
        try:
            manifest = json.loads((directory / STACK_MANIFEST).read_text(encoding='utf-8'))
            contract = manifest.get('contract')
            names = [manifest['compose'], manifest['odooConf'], *manifest['envFiles']]
            project = manifest['projectDirectory']
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise ReleaseError('stack_contract_mismatch', EXIT_REFUSED, f'{checkout.name} wrote no readable {STACK_MANIFEST}') from None
        if contract != STACK_CONTRACT:
            raise ReleaseError('stack_contract_mismatch', EXIT_REFUSED,
                               f'{checkout.name} renders stack contract {contract!r}, this command reads {STACK_CONTRACT}')
        if not all(isinstance(name, str) and name and '/' not in name and name != '..' for name in names + [project.replace('/', '')]) \
                or Path(project).is_absolute() or '..' in Path(project).parts \
                or not all((directory / name).is_file() for name in names):
            raise ReleaseError('stack_contract_mismatch', EXIT_REFUSED, f'{checkout.name} wrote an invalid {STACK_MANIFEST}')
        return StackBundle(compose=directory / manifest['compose'], env_files=[directory / name for name in manifest['envFiles']],
                           odoo_conf=directory / manifest['odooConf'], project_directory=checkout / project)

    def compose(self, checkout: Path, release_env: Path | None = None) -> list[str]:
        """``docker compose`` on the stack ``checkout`` rendered, run from the project directory its manifest names so the
        stack's relative paths resolve. Later ``--env-file`` wins: the bundle's own, the shared env file, then the release env."""
        release_env = release_env or self.pool.release_env
        bundle = self.stack(checkout, release_env)
        command = ['docker', 'compose', '--project-directory', str(bundle.project_directory), '-p', self.config['LIWAN_RELEASE_PROJECT'],
                   '-f', str(bundle.compose)]
        for env_file in bundle.env_files:
            command += ['--env-file', str(env_file)]
        return command + ['--env-file', self.config['LIWAN_SHARED_ENV_FILE'], '--env-file', str(release_env)]

    def shared_env(self) -> dict[str, str]:
        return read_env_file(Path(self.config['LIWAN_SHARED_ENV_FILE']))

    def compose_env_value(self, key: str) -> str:
        """The value compose will substitute for ``key``: the process environment (``child_env``) over the later
        ``--env-file`` (release.env) over the shared env file; a key present but empty still wins."""
        release_env = self.file('release.env')
        for source in (self.child_env, read_env_file(release_env) if release_env.exists() else {}, self.shared_env()):
            if key in source:
                return source[key]
        return ''

    def db_port(self, setting: tuple[str, str]) -> str:
        key, default = setting
        return self.shared_env().get(key) or default

    def shared_compose_target(self) -> Path:
        """Where the worker's compose file goes, or a refusal: an absolute path in a writable directory, and a shared env
        file the worker can read (the file takes its owner and mode)."""
        env_path = Path(self.config['LIWAN_SHARED_ENV_FILE'])
        compose_file = self.shared_env().get('LIWAN_SHARED_COMPOSE_FILE')
        if not compose_file or not os.path.isabs(compose_file):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED,
                               f'{env_path} needs LIWAN_SHARED_COMPOSE_FILE set to an absolute path')
        target = Path(compose_file)
        if not os.access(target.parent, os.W_OK | os.X_OK):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED, f'{target.parent} does not exist or is not writable')
        if unreadable_by_worker(env_path.stat()):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED,
                               f'{env_path} is root-owned and unreadable by group and others: the worker could not read '
                               'the compose file rendered from it')
        return target

    def require_host_file(self, key: str) -> None:
        """The compose files read or bind-mount the file this shared env key names (the vendor console's env file); Docker would create a directory at a missing bind path, or fail only after the stop. Only the path is named."""
        env_path = Path(self.config['LIWAN_SHARED_ENV_FILE'])
        path = self.shared_env().get(key)
        if not path or not os.path.isabs(path):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED, f'{env_path} needs {key} set to an absolute path')
        if not Path(path).is_file():
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED, f'{path} ({key}) is not a file')

    def require_config_target(self, key: str) -> None:
        """The path this shared env key names is where the release writes the rendered Odoo config: absolute, in a writable
        directory, and a file if it exists (Docker would create a directory at a missing bind path). Only the path is named."""
        env_path = Path(self.config['LIWAN_SHARED_ENV_FILE'])
        path = self.shared_env().get(key)
        if not path or not os.path.isabs(path):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED, f'{env_path} needs {key} set to an absolute path')
        if Path(path).exists() and not Path(path).is_file():
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED, f'{path} ({key}) is not a file')
        if not os.access(Path(path).parent, os.W_OK | os.X_OK):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED, f'{Path(path).parent} ({key}) does not exist or is not writable')

    def rendered_odoo_config(self, checkout: Path) -> str:
        """The Odoo config the candidate's own renderer wrote for this environment."""
        return self.stack(checkout, self.file('release.env')).odoo_conf.read_text(encoding='utf-8')

    @staticmethod
    def config_options(text: str) -> dict[str, str]:
        options = {}
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith((';', '#', '[')) and '=' in line:
                name, _, value = line.partition('=')
                options[name.strip()] = value.strip()
        return options

    def config_drift(self, live_text: str, rendered_text: str) -> list[str]:
        """Names of the options the hand-written live config and the render disagree on. Values are compared in constant time
        (a secret included) and only the names are ever reported."""
        live, rendered = self.config_options(live_text), self.config_options(rendered_text)
        return sorted(name for name in live.keys() | rendered.keys()
                      if (name in live) != (name in rendered)
                      or not hmac.compare_digest(live[name].encode(), rendered[name].encode()))

    def prepare_odoo_config(self, checkout: Path, check_drift: bool = True) -> None:
        """Render the candidate's Odoo config beside the live file (``<file>.next``), validate it with the candidate's own
        validator as the container's launcher will run it, and refuse a hand-written live file that differs from it. Nothing
        running changes: ``activate`` renames it into place. The live file must exist (the operator creates it as root with the
        Odoo group, A4.7): a file this command made would not be readable by the container. The render takes the live file's
        owner, group and mode exactly. One this command rendered earlier is replaced freely; a hand-written one is adopted only
        when it says what the render says, option by option (names are logged, never values). A rollback skips that guard
        (``check_drift`` false): it replaces the failed release's config with the previous release's own render, and the
        validator still runs."""
        live = Path(self.shared_env()[ODOO_CONFIG_KEY])
        pending = live.with_name(live.name + '.next')
        if not live.exists():
            raise ReleaseError('odoo_config_missing', EXIT_REFUSED,
                               f'{live} ({ODOO_CONFIG_KEY}) does not exist; create it as the bring-up guide row A4.7 says '
                               f'(owner root, the Odoo group, mode 0440) before this release')
        text = self.rendered_odoo_config(checkout)
        owner = live.stat()
        if check_drift and RENDERED_MARKER not in live.read_text(encoding='utf-8'):
            drift = self.config_drift(live.read_text(encoding='utf-8'), text)
            if drift:
                raise ReleaseError('odoo_config_drift', EXIT_REFUSED,
                                   f'{live} ({ODOO_CONFIG_KEY}) was not rendered by this command and differs from the render of '
                                   f'{checkout.name} in: {", ".join(drift)}; move it aside so the release renders it, or make it match')
        pending.unlink(missing_ok=True)
        os.close(os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        pending.write_text(text, encoding='utf-8')
        pending.chmod(stat.S_IMODE(owner.st_mode))
        if (owner.st_uid, owner.st_gid) != (pending.stat().st_uid, pending.stat().st_gid):
            os.chown(pending, owner.st_uid, owner.st_gid)
        self.require_odoo_config(checkout, pending)

    def require_classification_dir(self) -> None:
        """Odoo bind-mounts ``<LIWAN_CONTROL_STATE_DIR>/classifications`` read-only without creating it (``create_host_path:
        false``), so a missing directory would stop ``compose up`` after the stop. An unset key is the compose render's refusal."""
        state = self.shared_env().get(CONTROL_STATE_KEY)
        if state and not (Path(state) / 'classifications').is_dir():
            raise ReleaseError('classification_dir_missing', EXIT_REFUSED,
                               f'{Path(state) / "classifications"} (LIWAN_CONTROL_STATE_DIR) is not a directory; '
                               f'create it before this release')

    def require_proof_target(self) -> None:
        """A signing environment needs both its private key and the directory the edge serves. Either problem would
        otherwise fail only at the last step, after customers already write to the new release."""
        key_file = self.config.get(PROOF_KEY_FILE_KEY, '').strip()
        if not key_file:
            self.log(f'{PROOF_KEY_FILE_KEY} is unset: this environment signs nothing, so no other environment can pin '
                     'its releases')
            return
        try:
            proof.private_key_path(key_file)
        except proof.ProofError as error:
            raise ReleaseError('proof_key_invalid', EXIT_REFUSED, error.detail) from None
        directory = self.config.get(PROOF_DIR_KEY, '')
        if not directory or not Path(directory).is_dir():
            raise ReleaseError('proof_dir_missing', EXIT_REFUSED,
                               f'{directory or PROOF_DIR_KEY} must be an existing directory for the signed proof')

    def require_odoo_config(self, checkout: Path, pending: Path) -> None:
        """The rendered Odoo config, and the restore profile's external one when it is set, must pass the candidate's own
        validator: a config the new release rejects makes ``odoo`` exit and restart in a loop after the stop. Only the path is
        named, never content."""
        validator = str(checkout / 'deploy/shared/validate_odoo_config.py')
        # The restore profile is the external file `restore-odoo` mounts when LIWAN_RESTORE_ODOO_CONFIG is set (the validator
        # picks the profile from LIWAN_RESTORE_ROLE); unset, compose mounts the incomplete reference, which only `--profile restore` starts.
        restore = self.compose_env_value(RESTORE_ODOO_CONFIG_KEY)
        checks = [(ODOO_CONFIG_KEY, str(pending), self.child_env)]
        if restore:
            restore_path = str(Path(restore) if os.path.isabs(restore) else checkout / 'deploy' / restore)
            checks.append((RESTORE_ODOO_CONFIG_KEY, restore_path, {**self.child_env, 'LIWAN_RESTORE_ROLE': '1'}))
        for key, path, env in checks:
            try:
                self.check_script(['python3', '-B', validator, path], env=env)
            except CommandFailed:
                raise ReleaseError('odoo_config_invalid', EXIT_REFUSED,
                                   f'{path} ({key}) is rejected by deploy/shared/validate_odoo_config.py of '
                                   f'{checkout.name}; fix the file before this release') from None

    def adopt_odoo_config(self) -> None:
        """The rendered config replaces the live one (owner, group and mode were set when it was rendered); a second call, after
        a resume, finds nothing left to rename."""
        live = Path(self.shared_env()[ODOO_CONFIG_KEY])
        pending = live.with_name(live.name + '.next')
        if pending.exists():
            replace_synced(pending, live)

    def install_odoo_config(self, checkout: Path, check_drift: bool = True) -> None:
        """Render, validate and put in place the Odoo config of ``checkout``: ``activate`` does it for the candidate through
        ``prepare`` and ``adopt``, a rollback does it again for the previous release, whose own renderer then decides what its
        Odoo runs with."""
        self.prepare_odoo_config(checkout, check_drift)
        self.adopt_odoo_config()

    def require_secret_ring(self) -> None:
        """The Odoo secret ring of the shared env file has the shape Odoo requires (the check of bring-up, so one rule). Only
        the key names are ever logged."""
        # Bring-up imports the release constants; load it only when the ring is checked.
        from deploy.release.bringup import odoo_secret_ring_problem

        problem = odoo_secret_ring_problem(self.shared_env())
        if problem:
            raise ReleaseError('secret_ring_invalid', EXIT_REFUSED, f'{self.config["LIWAN_SHARED_ENV_FILE"]}: {problem}')

    def compose_renders(self, checkout: Path, env_text: str, name: str) -> bool:
        """Whether both compose projects of ``checkout`` render as later steps run them with ``env_text`` as the release env (a
        temporary ``<name>.env``, nothing activated). ``--quiet`` prints nothing, so no interpolated secret reaches the log; a
        failure logs the tail, which names the missing variable."""
        env_file = self.file(f'{name}.env')
        write_atomic(env_file, env_text)
        try:
            for command in (self.compose(checkout, env_file) + ['--profile', '*'],
                            self.control_compose(checkout, env_file) + ['--profile', 'migrate']):
                try:
                    self.run_command(command + ['config', '--quiet'], env=self.child_env)
                except CommandFailed:
                    return False
            return True
        finally:
            env_file.unlink(missing_ok=True)

    def require_renderable(self, run: dict, checkout: Path) -> None:
        """Both compose projects of the candidate render with its own image tag. A required key the shared env file lacks is
        refused here, not after the stop."""
        if not self.compose_renders(checkout, release_env_text(run['commit'], run['document']['release']['odooCommit']),
                                    'candidate'):
            raise ReleaseError('invalid_shared_env', EXIT_REFUSED,
                               f'{self.config["LIWAN_SHARED_ENV_FILE"]} does not satisfy the compose files of '
                               f'{run["commit"]} (see the compose error above)')

    def require_platform_allowlist(self, run: dict, checkout: Path) -> None:
        """In production the control API refuses to start on a platform API allowlist that is missing, malformed or open, and
        a release first starts it after the stop and the migration: refused here instead, while the served release runs. The
        rule is the API's own (``platform_allowlist_problem``), applied to the values compose passes to ``control-api``
        with the candidate's files. The resolved config holds every secret, so it goes to a 0600 file that is removed at
        once. Only the control env file and the key are named, never a value."""
        env_file, resolved = self.file('candidate.env'), self.file('control-config.json')
        try:
            write_atomic(env_file, release_env_text(run['commit'], run['document']['release']['odooCommit']))
            os.close(os.open(resolved, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
            try:
                self.run_command(self.control_compose(checkout, env_file) + ['config', '--format', 'json',
                                                                             '--output', str(resolved)], env=self.child_env)
            except CommandFailed:
                raise ReleaseError('invalid_shared_env', EXIT_REFUSED,
                                   f'the control compose of {run["commit"]} could not be resolved to check '
                                   f'{PLATFORM_ALLOWLIST_KEY} (see the compose error above)') from None
            environment = json.loads(resolved.read_text(encoding='utf-8'))['services']['control-api']['environment']
        finally:
            resolved.unlink(missing_ok=True)
            env_file.unlink(missing_ok=True)
        problem = platform_allowlist_problem(environment)
        if problem:
            raise ReleaseError('platform_allowlist_invalid', EXIT_REFUSED,
                               f'{self.compose_env_value(CONTROL_ENV_KEY)}: {problem}')

    def require_previous_renderable(self, run: dict) -> None:
        """A rollback starts the previous release on the env a rollback restores; one that cannot render it halts the rollback
        after the stop, with every database already swapped. Refused here instead, while the served release still runs."""
        previous = run['previous']['commit']
        if not self.compose_renders(self.checkout(previous), self.previous_release_env(run), 'previous'):
            raise ReleaseError('previous_env_unrenderable', EXIT_REFUSED,
                               f'{self.config["LIWAN_SHARED_ENV_FILE"]} does not satisfy the compose files of the served '
                               f'release {previous}, which a rollback would start (see the compose error above)')

    @staticmethod
    def previous_release_env(run: dict) -> str:
        """The release env of the served release a rollback puts back: the one recorded at the start, else the one its commit names."""
        previous = run['previous']
        return run['previousReleaseEnv'] or release_env_text(previous['commit'], previous['odooCommit'])

    def write_shared_compose(self, checkout: Path) -> None:
        """The file ``composeFile`` of shared-runtime.json names: the shared stack of ``checkout`` as one resolved compose file
        (every profile), which the host worker and its effects run ``docker compose --file`` on. It holds the interpolated
        secrets of the shared env file, so it takes that file's owner, group and mode."""
        target = self.shared_compose_target()
        owner = Path(self.config['LIWAN_SHARED_ENV_FILE']).stat()
        temporary = target.with_name(target.name + '.tmp')
        os.close(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        try:
            try:
                self.run_command(self.compose(checkout) + ['--profile', '*', 'config', '--format', 'json',
                                                           '--output', str(temporary)], env=self.child_env)
            except CommandFailed:
                raise ReleaseError('shared_compose_render_failed') from None
            os.chown(temporary, owner.st_uid, owner.st_gid)
            temporary.chmod(stat.S_IMODE(owner.st_mode))
            replace_synced(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    def control_compose(self, checkout: Path, release_env: Path | None = None) -> list[str]:
        return ['docker', 'compose', '-p', CONTROL_PROJECT,
                '-f', str(checkout / 'deploy/control-plane/compose.production.yml'),
                '-f', str(checkout / 'deploy/control-plane/compose.host-link.yml'),
                '--env-file', self.config['LIWAN_SHARED_ENV_FILE'],
                '--env-file', str(release_env or self.file('release.env'))]

    def require_proxy_down(self, command: list[str]) -> None:
        _, running = self.run_command(command + ['ps', '--status', 'running', '--status', 'restarting',
                                                 '--status', 'paused', '--quiet', PROXY_SERVICE])
        if running.strip():
            raise ReleaseError('old_proxy_still_running')

    def stop_proxy(self, command: list[str]) -> None:
        self.run_command(command + ['stop', PROXY_SERVICE])
        self.require_proxy_down(command)

    def stop_services(self, checkout: Path) -> None:
        command = self.compose(checkout)
        self.stop_proxy(command)  # includes existing WebSockets, SSE, uploads and telephony connections
        self.run_command(command + ['stop', EDGE_SERVICE, *APP_SERVICES])
        self.run_command(self.control_compose(checkout) + ['stop', *CONTROL_SERVICES])

    def require_worker_fence(self) -> None:
        # Bring-up imports the release constants; load its effective-unit check only when inspecting the host.
        from deploy.release.bringup import worker_unit_fence_problem

        def inspect(argv):
            return self.run_command(argv, check=False, timeout=EDGE_PROBE_SECONDS)

        problem = worker_unit_fence_problem(inspect, self.paths.state_root)
        if problem:
            raise ReleaseError('worker_unit_unfenced', EXIT_REFUSED, problem)

    def stop_worker(self, timeout: float = WORKER_DRAIN_SECONDS) -> None:
        self.run_command(['systemctl', 'stop', SHARED_WORKER_UNIT], timeout=timeout)

    def running_effects(self, remaining: Callable[[], float]) -> Iterator[str]:
        """The effect units and then the effect containers still running, by name. ``remaining`` gives each listing its timeout."""
        _, units = self.run_command(['systemctl', 'list-units', '--no-legend', '--no-pager', '--plain',
                                     '--state=active,activating,deactivating,reloading,maintenance',
                                     'liwan-effect@*.service', 'liwan-effect-network@*.service',
                                     'liwan-tenant-backup-now@*.service'], timeout=remaining())
        yield from (line.split()[0] for line in units.splitlines() if line.strip())
        _, containers = self.run_command(['docker', 'ps', '--filter',
                                          'label=com.docker.compose.project=' + self.config['LIWAN_RELEASE_PROJECT'],
                                          '--format', '{{.Names}}'], timeout=remaining())
        yield from (name for name in containers.splitlines() if '-effect-' in name)

    def drain_worker(self) -> None:
        """A successful systemd stop is not enough: systemd can kill the worker or leave an effect to finish separately."""
        deadline = time.monotonic() + WORKER_DRAIN_SECONDS

        def remaining() -> float:
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise ReleaseError('worker_drain_timed_out', EXIT_REFUSED)
            return seconds

        state_dir = Path(self.compose_env_value(CONTROL_STATE_KEY))
        try:
            stop_failed = False
            try:
                self.stop_worker(remaining())
            except CommandFailed as error:
                if error.returncode == TIMED_OUT:
                    raise
                stop_failed = True
            _, status = self.run_command(['systemctl', 'show', '--property=ActiveState,Result', SHARED_WORKER_UNIT],
                                         timeout=remaining())
            fields = set(status.splitlines())
            if 'Result=timeout' in fields:
                raise ReleaseError('worker_drain_timed_out', EXIT_REFUSED)
            if stop_failed or fields != {'ActiveState=inactive', 'Result=success'} or not state_dir.is_absolute():
                raise ReleaseError('worker_drain_uncertain', EXIT_REFUSED)
            while list(self.running_effects(remaining)):
                time.sleep(min(1, remaining()))
            try:
                (state_dir / 'runtime-gate').lstat()
            except FileNotFoundError:
                state_dir.stat()  # a missing state directory is not a proof of drain
                return
        except CommandFailed as error:
            reason = 'worker_drain_timed_out' if error.returncode == TIMED_OUT else 'worker_drain_uncertain'
            raise ReleaseError(reason, EXIT_REFUSED) from error
        except OSError as error:
            raise ReleaseError('worker_drain_uncertain', EXIT_REFUSED) from error
        # Only the gate owner may clear it, even if the worker is inactive.
        raise ReleaseError('worker_drain_uncertain', EXIT_REFUSED)

    def start_worker(self) -> None:
        """The worker can charge a saved card on its first tick, so it runs only on a committed release."""
        self.run_command(['systemctl', 'start', SHARED_WORKER_UNIT])
        time.sleep(WORKER_SETTLE_SECONDS)
        code, _ = self.run_command(['systemctl', 'is-active', '--quiet', SHARED_WORKER_UNIT], check=False)
        if code != 0:
            raise ReleaseError('worker_not_ready')

    def require_founding_admission(self, run: dict) -> None:
        """Prove old untracked provisioning cannot outlive this upgrade. This never kills or reconciles an attempt.

        Systemd and the new runtime gate cannot account for a legacy orphan ``compose exec``. Docker must positively
        describe every container in the two owned projects with no ExecIDs. Durable legacy attempts must then be
        delivered or provably untouched; the latter also require an absent physical target. Recheck on pre-open resumes,
        even when a previous invocation passed. The journal version only identifies post-open runs already admitted.
        """
        deadline = time.monotonic() + FOUNDING_ADMISSION_SECONDS

        def remaining():
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise ReleaseError('founding_upgrade_unproven', EXIT_REFUSED)
            return seconds

        def query(sql, *, control=False):
            command = self.psql_command(checkout, control=control, database=CONTROL_DB if control else 'postgres')
            return self.run_command(command + ['-q'], stdin='BEGIN READ ONLY;\n' + sql + '\nCOMMIT;\n',
                                    timeout=remaining())[1].strip()

        checkout = self.pool.current.resolve() if run['previous'] is not None else self.checkout(run['commit'])
        try:
            # A first deploy has no control DB until upgrade creates it. Its worker has never had a permit;
            # a rebuild and a post-open old journal must inspect their restored/existing control database.
            fresh = run['previous'] is None and not rebuilding(run) and run['phase'] in (*PRE_SNAPSHOT_PHASES, 'upgrading')
            if not fresh:
                schema = query("""-- FOUNDING_UPGRADE_SCHEMA
SELECT CASE WHEN NOT EXISTS (
 SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid=to_regclass('public.shared_onboardings')
 AND attname='founding_sha256' AND NOT attisdropped
) THEN 'absent' WHEN to_regclass('public.billing_source_founding_executions') IS NULL
 THEN 'legacy' ELSE 'tracked' END;""", control=True)
                if schema not in ('absent', 'legacy', 'tracked'):
                    raise ValueError('unknown founding schema')
                if schema != 'absent':
                    targets, untouched = founding_upgrade_targets(json.loads(query(founding_upgrade_rows_sql(schema == 'tracked'), control=True)))
                    if targets:
                        names = ','.join(databases.literal(name) for name in targets)
                        absent = ','.join(databases.literal(name) for name in untouched)
                        target_statement = databases.literal('(^|[^a-z0-9_])(' + '|'.join(targets) + ')([^a-z0-9_]|$)')
                        # Normal Odoo runtime sessions are expected. Only administrative writers on founding targets,
                        # or statements naming those exact targets on postgres, belong to this check; other databases do not.
                        physical = json.loads(query(f"""-- FOUNDING_UPGRADE_DATABASES
SELECT json_build_object('existing', ARRAY(SELECT datname FROM pg_catalog.pg_database
 WHERE datname IN ({absent or 'NULL'})), 'writers', EXISTS (
 SELECT 1 FROM pg_catalog.pg_stat_activity WHERE pid<>pg_backend_pid() AND usename={databases.literal(POSTGRES_ADMIN_ROLE)}
 AND backend_type='client backend' AND (datname IN ({names}) OR
 (datname='postgres' AND query ~ {target_statement}))));"""))
                        if (not isinstance(physical, dict) or set(physical) != {'existing', 'writers'}
                                or not isinstance(physical['existing'], list) or type(physical['writers']) is not bool):
                            raise ValueError('unknown physical state')
                        if physical['writers']:
                            raise ReleaseError('founding_upgrade_unproven', EXIT_REFUSED)
                        if physical['existing']:
                            raise ReleaseError('founding_upgrade_unresolved', EXIT_REFUSED)
                        if untouched:
                            filestores = Path(self.config['LIWAN_RELEASE_ODOO_DATA_DIR']) / 'filestore'
                            if not filestores.is_dir():
                                raise ValueError('unknown filestore root')
                            for database in untouched:
                                try:
                                    (filestores / database).lstat()
                                except FileNotFoundError:
                                    continue
                                raise ReleaseError('founding_upgrade_unresolved', EXIT_REFUSED)
            # Inspect after our own read-only psql execs have exited. Never scan unrelated projects or assume an
            # absent/malformed inspect field means empty. A nonempty ExecIDs is uncertain even if its caller is gone.
            for project in dict.fromkeys((self.config['LIWAN_RELEASE_PROJECT'], CONTROL_PROJECT)):
                _, output = self.run_command(['docker', 'ps', '--all', '--no-trunc', '--filter',
                                             'label=com.docker.compose.project=' + project, '--format', '{{.ID}}'], timeout=remaining())
                ids = output.splitlines()
                if len(set(ids)) != len(ids) or any(not re.fullmatch(r'[a-f0-9]{64}', item) for item in ids):
                    raise ValueError('unknown project containers')
                if not ids:
                    continue
                _, output = self.run_command(['docker', 'inspect', '--type=container', *ids], timeout=remaining())
                containers = json.loads(output)
                if not isinstance(containers, list) or len(containers) != len(ids):
                    raise ValueError('unknown project containers')
                seen = []
                for container in containers:
                    if (not isinstance(container, dict) or container.get('Id') not in ids
                            or container.get('Config', {}).get('Labels', {}).get('com.docker.compose.project') != project
                            or 'ExecIDs' not in container or container['ExecIDs'] not in (None, [])):
                        raise ValueError('unproven project execs')
                    seen.append(container['Id'])
                if set(seen) != set(ids):
                    raise ValueError('unknown project containers')
        except (CommandFailed, OSError, ValueError, TypeError, AttributeError, KeyError) as error:
            raise ReleaseError('founding_upgrade_unproven', EXIT_REFUSED,
                               'legacy founding quiescence could not be proved; inspect the project execs and reconcile durable attempts') from error
        run['foundingAdmissionVersion'] = FOUNDING_ADMISSION_VERSION
        self.save_run(run)

    # --- the 24-hour demos ---------------------------------------------------------------------------------
    def protects_staging_trials(self, run: dict | None = None) -> bool:
        """Ordinary staging forward delivery, never the existing explicit emergency/rollback recovery."""
        return (self.environment == 'staging' and (run is None or
                (not run.get('emergency') and not rebuilding(run)
                 and run.get('phase') not in ('rolling_back', 'rolled_back'))))

    def require_staging_trials_clear(self, run: dict | None = None) -> None:
        """Read counts, database names and the registry; unknown is never permission to interrupt staging trials.

        Polling does not close public admission. Rechecks bound the race, and the staging cleanup path itself is disabled;
        a full release admission guard must additionally exclude new requests across the maintenance window.
        """
        if not self.protects_staging_trials(run):
            return
        if run is not None and run['previous'] is None and run.get('phase') not in POST_OPEN_PHASES:
            return  # bootstrap has not opened or permitted a worker, and its control schema may not exist yet
        checkout = self.pool.current.resolve()
        try:
            registry = Path(self.compose_env_value(CONTROL_STATE_KEY)) / demo_state.REGISTRY_DIRECTORY
            published = demo_state.staging_databases(registry)
            _, counts = self.run_command(self.psql_command(checkout, control=True, database=CONTROL_DB) + ['-q'],
                                         stdin=demo_state.STAGING_TRIAL_INVENTORY_SQL, timeout=CHECK_SCRIPT_TIMEOUT_SECONDS)
            if not re.fullmatch(r'[0-9]{1,19}(?:\|[0-9]{1,19}){3}\n?', counts):
                raise ValueError('invalid aggregate inventory')
            _, names = self.run_command(self.psql_command(checkout), stdin=demo_state.DEMO_DATABASES_SQL,
                                        timeout=CHECK_SCRIPT_TIMEOUT_SECONDS)
            names = names.splitlines()
            if any(not TENANT_DATABASE.fullmatch(name) for name in names):
                raise ValueError('invalid database inventory')
        except (CommandFailed, OSError, ValueError, demo_state.DemoRegistryError):
            raise ReleaseError('staging_trials_unknown', EXIT_REFUSED,
                               'staging trial inventory is missing, pending or unreadable; leave trials in place') from None
        if published or any(int(count) for count in counts.split('|')) or any(demo_state.DEMO_DATABASE.fullmatch(name) for name in names):
            raise ReleaseError('staging_trials_present', EXIT_REFUSED,
                               'staging has trials or pending registration/quote work; leave them in place until naturally cleared')

    def drop_ephemeral_demos(self, run: dict, checkout: Path) -> None:
        """Protect ordinary staging; otherwise drop live demos and template builds only with the worker stopped.

        A demo is never captured, upgraded or bound by the tenant registry, so one that is still there would fail the binding
        rule of ``assert_runtime_role`` and with it the capture, the start or the restore that follows. A database that cannot be
        listed or dropped is therefore an error; the control plane's own record, the registry and the leftover files are not:
        each is logged and the next release tries again. With no demo on the host this is one query and nothing changes.
        Sealed demo templates stay: they accept no connection and ``prune_demo_templates`` owns them."""
        if self.protects_staging_trials(run):
            self.require_staging_trials_clear(run)
            return  # no drain, registry reset, database drop or file removal, including a late trial
        try:
            names = [name for name in self.psql(checkout, demo_state.DEMO_DATABASES_SQL).splitlines()
                     if demo_state.is_ephemeral(name)]
        except CommandFailed:
            raise ReleaseError('demo_drop_failed', detail='the demo databases could not be listed') from None
        state = Path(self.compose_env_value(CONTROL_STATE_KEY))
        registry = state / demo_state.REGISTRY_DIRECTORY
        if any(demo_state.DEMO_DATABASE.fullmatch(name) for name in names) or demo_state.registry_in_use(registry):
            self.drain_demo_sessions(run)
            self.reset_demo_registry(registry)
        for name in names:
            try:
                self.psql(checkout, tenant_template.drop_sql(name))  # no backup hold: no capture ever reads a demo
            except CommandFailed:
                raise ReleaseError('demo_drop_failed', detail=f'the demo database {name} could not be dropped') from None
            self.log(f'demo database {name} dropped')
        for directory in (Path(self.config['LIWAN_RELEASE_ODOO_DATA_DIR']).resolve() / 'filestore', state / 'classifications'):
            self.remove_demo_files(directory)

    def drain_demo_sessions(self, run: dict) -> None:
        """Tell the control plane its demos end now, so it revokes their cooldowns. Best effort: a session whose database is
        gone is ended by the control plane's own reconcile job. The image is the one the live control schema was migrated by:
        ``current`` and ``release.env`` move together, and between that move and the migration no demo exists (``quiesce``)."""
        command = self.control_compose(self.pool.current.resolve()) + [
            '--profile', 'admin', 'run', '--rm', '--pull', 'never', '-T', 'control-admin', 'demo-drain',
            '--reason', f'release {run["commit"]}', '--operator', 'release']
        code, _ = self.run_command(command, check=False, timeout=DEMO_DRAIN_TIMEOUT_SECONDS)
        if code != 0:
            self.log(f'demo sessions were not drained (exit {code}); the control plane ends the ones whose database is gone')

    def reset_demo_registry(self, registry: Path) -> None:
        try:
            demo_state.reset_registry(registry)
        except OSError as error:  # demo hosts only: the tenant registry is another file, and a missing demo database serves nobody
            self.log(f'the demo registry {registry} was not reset ({type(error).__name__}); the next release resets it')

    def remove_demo_files(self, directory: Path) -> None:
        try:
            removed, kept = demo_state.remove_files(directory)
        except OSError as error:
            self.log(f'demo files in {directory} were not removed ({type(error).__name__}); the next release removes them')
            return
        for entry in removed:
            self.log(f'demo files {directory / entry} removed')
        for entry in kept:
            self.log(f'demo files {directory / entry} were not removed; the next release removes them')

    def stop(self, run: dict) -> None:
        """Stop public ingress and its connections first, then private backends; the databases stay up."""
        if run['previous'] is not None:
            self.stop_services(self.pool.current.resolve())

    def psql_command(self, checkout: Path, *, control: bool = False, database: str = 'postgres') -> list[str]:
        if control:
            base = self.control_compose(checkout) + ['exec', '-T', 'control-db', 'psql', '-U', CONTROL_DB_USER]
        else:
            base = self.compose(checkout) + ['exec', '-T', 'db', 'psql', '-U', POSTGRES_ADMIN_ROLE]
        return base + ['-d', database, '-v', 'ON_ERROR_STOP=1', '-At', '-f', '-']

    def psql(self, checkout: Path, sql: str, *, control: bool = False) -> str:
        """Tooling SQL runs as the admin role (the runtime role is no superuser), always in database ``postgres``: the release
        never opens a session inside a tenant database, where tenant-controlled code could run with admin rights."""
        return self.run_command(self.psql_command(checkout, control=control), stdin=sql, env=self.child_env)[1].strip()

    def assert_runtime_role(self, checkout: Path, bound: list[str], reasons: tuple[str, ...] = ALL_RULES) -> None:
        """Odoo's database role must be a plain login role that owns no database and has no CONNECT on a database the
        registry does not bind (``bound``: every database it binds, retired tenants included): Odoo serves and runs cron on
        every such database, so a stray one stalls the cron of every tenant. An old volume that still has a privileged
        ``odoo`` (or no admin role at all) is refused here instead of running on, as is a DB_ADMIN_PASSWORD that the
        volume's admin role rejects. Only a failure whose output names the role problem is a refusal about the
        volume (recorded once per candidate); any other failure (a db container that is restarting, a timeout) is an
        ordinary failure that the next run retries. ``reasons`` names the rules asserted: every rule by default, and while the
        worker still runs only RULES_AT_ANY_TIME."""
        sql = runtime_role_assertion_sql(ODOO_RUNTIME_ROLE, bound, reasons) + ';\n'
        code, output = self.run_command(self.psql_command(checkout), stdin=sql, env=self.child_env, check=False)
        if code == 0:
            return
        if runtime_role_failure_output(output):
            raise ReleaseError('runtime_role_rejected', EXIT_REFUSED,
                               '\n'.join(line for line in output.splitlines() if runtime_role_failure_output(line)))  # names the databases
        for line in output.splitlines()[-FAILURE_TAIL_LINES:]:
            self.log('  ' + line)
        raise ReleaseError('runtime_role_check_failed')

    # --- the backup fence --------------------------------------------------------------------------------
    def take_hold(self, run: dict) -> None:
        """Hold every database of this run against the backup timer, waiting a bounded time for a capture that is running.

        All or nothing: on a refusal nothing stays held. A database already held is kept, so a run that took the hold at the
        start of `captured` passes through here at no cost, and a resumed run (a new process, no hold) takes it again."""
        names = [item['database'] for item in self.databases(run)]
        try:
            if self.hold is None:
                self.hold = backup_lock.ReleaseHold(backup_lock.lock_directory(self.environ))
            busy = self.hold.acquire(names, wait_seconds=backup_lock.BACKUP_HOLD_WAIT_SECONDS,
                                     clock=time.monotonic, sleep=time.sleep)
        except BackupError as error:
            raise ReleaseError('backup_lock_dir_unusable', EXIT_REFUSED, str(error)) from error
        if busy:
            raise ReleaseError('backup_in_progress', EXIT_REFUSED,
                               f'a backup of {", ".join(busy)}, or a deploy.restore prepare, upgrade or discard on this host, was still running '
                               f'after {backup_lock.BACKUP_HOLD_WAIT_SECONDS} seconds')

    def release_hold(self) -> None:
        if self.hold is not None:
            self.hold.release()

    def psql_terminating(self, checkout: Path, sql: str, item: dict) -> None:
        """The one way a statement that terminates a database's sessions runs: only on a database this process holds, and
        only while its hold file is still the one it locked (a deleted one means a capture could be running)."""
        database = item['database']
        try:
            if self.hold is None:
                raise BackupError(f'the backup hold on database {database} was never taken')
            self.hold.require(database)
        except BackupError as error:
            raise ReleaseError('backup_hold_lost', detail=str(error)) from error
        self.psql(checkout, sql, control=item['control'])

    def databases(self, run: dict) -> list[dict]:
        tenants = [{'database': t['database'], 'filestore': t['filestore'], 'control': False} for t in run['tenants']]
        return tenants + [{'database': CONTROL_DB, 'filestore': None, 'control': True}]

    def acl(self, checkout: Path, database: str, control: bool) -> dict:
        """Owner, then one ``aclexplode`` row per grant (PUBLIC as ''), NULL read as PostgreSQL's default."""
        name = databases.literal(database)
        rows = self.psql(checkout, f'SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = {name};\n'
                         "SELECT CASE WHEN a.grantee = 0 THEN '' ELSE pg_get_userbyid(a.grantee) END, a.privilege_type, "
                         'a.is_grantable FROM pg_database d, '
                         "LATERAL aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) a "
                         f'WHERE d.datname = {name} ORDER BY 1, 2, 3;\n', control=control).splitlines()
        grants = [[grantee, privilege, grantable == 't']
                  for grantee, privilege, grantable in (row.split('|') for row in rows[1:])]
        return {'owner': rows[0], 'grants': grants}

    def snapshot(self, run: dict) -> None:
        """Copy every database (FILE_COPY template) and hard-link every filestore before anything is upgraded."""
        if run['previous'] is None:
            if rebuilding(run):  # nothing to copy, but the canary closes the other tenants through the databases it holds
                self.take_hold(run)  # here, so a run resumed at `stopping` or `snapshotted` holds them too
            return  # first deploy: nothing to roll back to
        checkout = self.pool.current.resolve()
        self.require_proxy_down(self.compose(checkout))
        self.take_hold(run)  # a resumed run starts with no hold; a run that took it at `captured` keeps it
        run.setdefault('access', {})
        run.setdefault('snapshots', {})
        for item in self.databases(run):
            database = item['database']
            if run['snapshots'].get(database):
                continue
            run['access'][database] = self.acl(checkout, database, item['control'])
            self.save_run(run)
            self.psql_terminating(checkout, databases.snapshot_sql(database), item)
            oid = self.database_oid(checkout, databases.snapshot_name(database), item['control'])
            if oid is None:
                raise ReleaseError('snapshot_missing')
            snapshot = {'oid': oid}
            if item['filestore']:
                copy = Path(item['filestore'] + databases.FILESTORE_SNAPSHOT_SUFFIX)
                if copy.exists():
                    shutil.rmtree(copy)
                self.run_command(['cp', '-al', item['filestore'], str(copy)])
                inode = databases.filestore_inode(copy)
                if inode is None:
                    raise ReleaseError('snapshot_missing')
                databases.sync_filestore_copy(copy)
                snapshot['filestoreInode'] = inode
            run['snapshots'][database] = snapshot
            self.save_run(run)

    def activate(self, commit: str, odoo_commit: str) -> None:
        self.adopt_odoo_config()
        write_atomic(self.file('release.env'), release_env_text(commit, odoo_commit))
        self.write_shared_compose(self.checkout(commit))
        self.point_current(self.checkout(commit))

    def point_current(self, target: Path) -> None:
        """The pool's own link moves to the release it serves; the owner pool also keeps the host's job path on it."""
        self.link_current(self.pool.current, target)
        if self.pool.id == self.plan.owner:
            self.link_current(self.paths.current, target)

    @staticmethod
    def link_current(current: Path, target: Path) -> None:
        link = current.with_name(current.name + '.next')
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)
        os.replace(link, current)
        sync_path(current.parent)

    def upgrade(self, run: dict) -> None:
        """Release env and checkout first, then every tenant with the CI-proven flags (``-u base`` raises every installed
        module of the tenant, stock and OCA included, so the cron schema gate finds none behind; ``-i`` adds the release's
        modules that the tenant lacks), then the control plane. With a canary
        the other tenants are closed first and wait: the canary and the control plane are upgraded, the candidate starts
        privately and is probed, and only a passing probe lets the rest of the tenants be upgraded. A failing step, the probe
        included, takes the ordinary rollback; the closed tenants are untouched and the swap reopens them."""
        try:
            self.require_founding_admission(run)
        except ReleaseError:
            # No activation or schema change began. Keep a resumable admission hold rather than an ``upgrading``
            # journal, whose ordinary crash recovery would automatically swap databases on the next invocation.
            self.set_phase(run, 'snapshotted')
            raise
        self.activate(run['commit'], run['document']['release']['odooCommit'])
        checkout = self.checkout(run['commit'])
        modules = ','.join(run['document']['release']['upgradeModules'])
        canary = self.canary_tenant(run)
        if canary is None:
            for tenant in run['tenants']:
                self.upgrade_tenant(run, checkout, tenant['database'], modules)
            self.migrate_control(run, checkout)
            return
        others = [tenant for tenant in run['tenants'] if tenant is not canary]
        for tenant in others:
            self.psql_terminating(checkout, databases.close_sql(tenant['database']),
                                  {'database': tenant['database'], 'control': False})
        self.upgrade_tenant(run, checkout, canary['database'], modules)
        self.migrate_control(run, checkout)
        self.probe_canary(run, checkout, canary)
        self.stop_services(checkout)
        for tenant in others:
            self.psql(checkout, databases.reopen_sql(tenant['database']))
            self.upgrade_tenant(run, checkout, tenant['database'], modules)

    def canary_tenant(self, run: dict) -> dict | None:
        """The tenant of the run's canary, or None when the run has none (fewer than two tenants)."""
        if not run.get('canary'):
            return None
        for tenant in run['tenants']:
            if tenant['tenantId'] == run['canary']:
                return tenant
        raise ReleaseError('canary_unknown', detail='the run names a canary that its own tenant list does not hold')

    def migrate_control(self, run: dict, checkout: Path) -> None:
        """The control plane after the tenants it serves: roles, migration, the AI control tables and the catalog."""
        self.ensure_control_roles(checkout)
        migrate = self.control_compose(checkout) + ['--profile', 'migrate', 'run', '--rm', '--pull', 'never', '-T']
        if run['previous'] is None and not rebuilding(run):  # a rebuild migrates the control database it restored, never an empty one
            migrate += ['-e', f'{CONTROL_ALLOW_EMPTY_DATABASE}=1']  # the host's first deploy: it has no control database yet
        try:
            self.log_schema_versions(self.run_command(migrate + [CONTROL_MIGRATE_SERVICE], env=self.child_env)[1])
        except CommandFailed:
            raise ReleaseError('control_migrate_failed') from None
        self.initialize_ai_control(checkout)
        self.sync_catalog(run, checkout)

    def sync_catalog(self, run: dict, checkout: Path) -> None:
        """Publish this release's commercial catalog as the final upgrade step, after the control schema is migrated
        and AI control tables are initialized. A tag
        (``run['tag']``, or the tag in ``run['ref']``) becomes ``release-`` plus the rest with every ``/`` replaced by
        ``-``; without one the version is ``commit-`` plus the first 12 characters of the commit. Idempotent in the
        control plane. A non-zero exit fails the release, the same way a failed migration does."""
        tag = run.get('tag')
        if not tag and str(run.get('ref', '')).startswith('refs/tags/'):
            tag = run['ref'].removeprefix('refs/tags/')
        if tag:
            version = 'release-' + tag.removeprefix('release/').replace('/', '-')
        else:
            version = f'commit-{run["commit"][:12]}'
        reason = f'Release {tag or run["commit"][:12]}'
        try:
            self.run_command(self.control_compose(checkout) + ['--profile', 'admin', 'run', '--rm', '--pull',
                                                               'never', '-T', 'control-admin', 'catalog-sync',
                                                               version, reason], env=self.child_env)
        except CommandFailed:
            raise ReleaseError('catalog_sync_failed') from None

    def initialize_ai_control(self, checkout: Path) -> None:
        """The ai service validates its control tables when it starts and refuses to start without them; the per-tenant
        provisioning creates them too late for the first start. Idempotent. Without ``AI_DATABASE_URL`` the service keeps its
        state in memory and has nothing to create. No ``--no-deps``: on a first deploy the database is not running yet."""
        if not self.compose_env_value(AI_DATABASE_URL_KEY):
            return
        try:
            self.run_command(self.compose(checkout) + ['run', '--rm', '--pull', 'never', '-T', 'ai', 'python', '-m',
                                                       'liwan_ai_service.store', '--initialize-control'],
                             env=self.child_env)
        except CommandFailed:
            raise ReleaseError('ai_control_initialization_failed') from None

    def odoo_command(self, checkout: Path, database: str, args: list[str]) -> list[str]:
        return self.compose(checkout) + tenant_upgrade.odoo_run_argv(database, args)

    def odoo_run(self, checkout: Path, database: str, args: list[str], stdin: str | None = None) -> str:
        return self.run_command(self.odoo_command(checkout, database, args), stdin=stdin, env=self.child_env)[1]

    def upgrade_tenant(self, run: dict, checkout: Path, database: str, modules: str) -> None:
        log = self.file(f'runs/{run["commit"]}/upgrade-{database}.log')
        tenant_upgrade.upgrade(partial(self.odoo_run, checkout, database),
                               lambda argv: self.check_script(argv, check=False)[0], checkout, database, modules, log)

    def probe_canary(self, run: dict, checkout: Path, canary: dict) -> None:
        """Start the candidate privately (no proxy: no customer reaches it) and prove it serves the canary tenant: its sign-in
        page, one authenticated API read and a cron job run by the running cron worker. Any failure, a timeout included, is
        ``canary_probe_failed``, and the ordinary rollback follows with the other tenants never touched."""
        self.log(f'canary {canary["tenantId"]} upgraded; probing the candidate before any other tenant is touched')
        try:
            self.start_private(checkout, run)
        except CommandFailed:
            raise ReleaseError('health_check_failed') from None
        self.probe_sign_in(checkout, canary)
        self.probe_api_and_cron(checkout, canary)
        self.log(f'canary {canary["tenantId"]} passed')

    def probe_sign_in(self, checkout: Path, tenant: dict) -> None:
        """The sign-in page of a tenant (the canary, or each enabled tenant of a rebuild), asked of the running `web` container:
        the proxy is down and the marker is set."""
        command = self.compose(checkout) + ['exec', '-T', 'web', 'node', '-e', SIGN_IN_PROBE_SCRIPT, tenant['tenantId']]
        self.require_probe_marker(command, None, SIGN_IN_MARKER, SIGN_IN_TIMEOUT_SECONDS,
                                  f'sign-in page of tenant {tenant["tenantId"]}')

    def probe_api_and_cron(self, checkout: Path, tenant: dict) -> None:
        """The candidate's own ``canary_probe.py`` piped into an Odoo shell on the tenant's database, like the upgrade smoke: it
        reads the API's ``me`` answer as an internal user and waits for the cron worker to run a job (the script bounds
        that wait itself). It prints markers and the names of what failed, never a value."""
        script = (checkout / CANARY_PROBE_SCRIPT).read_text(encoding='utf-8')
        database = tenant['database']
        command = self.odoo_command(checkout, database, tenant_upgrade.shell_args(database))
        self.require_probe_marker(command, script, CANARY_MARKER, CANARY_PROBE_TIMEOUT_SECONDS,
                                  f'API and cron probe of tenant {tenant["tenantId"]}')

    def require_probe_marker(self, command: list[str], stdin: str | None, marker: str, timeout: float, what: str) -> None:
        """Run one probe command: it passes only when it exits 0 and prints ``marker`` on a line of its own. A timeout, a
        failure and a silent success all end the release as ``canary_probe_failed``, a rebuild's probes of every enabled
        tenant included. Of its output only the marker lines the probe scripts print are logged: they name what failed and
        never carry a value."""
        code, output = self.run_command(command, stdin=stdin, env=self.child_env, check=False, timeout=timeout)
        for line in output.splitlines():
            if line.startswith(('CANARY_PROBE', 'CANARY_SIGN_IN')):
                self.log(line)
        if code != 0 or marker not in output.split():
            reason = 'timed out' if code == TIMED_OUT else f'exited {code}' if code != 0 else 'printed no success marker'
            raise ReleaseError('canary_probe_failed', detail=f'the {what} {reason}')

    def start_database(self, run: dict, checkout: Path, bound: list[str]) -> None:
        """Every caller has stopped the worker or never permitted it, except a resumed committed release (``quiet_worker``): that
        one fences the worker, asks it to stop and waits a bounded time without proving it. A resumed run can find a demo here,
        because the worker of an earlier attempt had its permit until the ingress failed."""
        self.require_staging_trials_clear(run)
        self.run_command(self.compose(checkout) + [*UP, 'db'])
        self.drop_ephemeral_demos(run, checkout)
        self.assert_runtime_role(checkout, bound)  # before any application connects

    def start_private(self, checkout: Path, run: dict) -> None:
        command = self.compose(checkout)
        self.start_database(run, checkout, self.run_bound(run))
        if (self.environment == 'staging' and run.get('previous') is not None
                and checkout == self.checkout(run['previous']['commit'])
                and run['phase'] in ('rolling_back', 'rolled_back')):
            self.require_control_restart_schema(checkout)
        # The control project creates three networks the shared stack joins as external.
        self.run_command(self.control_compose(checkout) + [*UP, *CONTROL_SERVICES])
        self.run_command(command + [*UP, *APP_SERVICES])
        self.run_command(command + [*UP, '--no-deps', EDGE_SERVICE])

    def require_control_restart_schema(self, checkout: Path) -> None:
        """After snapshot swaps, and again on interrupted recovery, prove the old build fits the actual database."""
        try:
            expected = control_schema.checkout_versions(checkout)
            _, output = self.run_command(self.psql_command(checkout, control=True, database=CONTROL_DB) + ['-q'],
                                         stdin=control_schema.INVENTORY_SQL, timeout=CHECK_SCRIPT_TIMEOUT_SECONDS)
            actual = control_schema.recorded_versions(output)
        except (CommandFailed, OSError, ValueError):
            raise ReleaseError('control_restart_schema_unknown', EXIT_REFUSED,
                               'cannot prove the restored control database migration inventory; old writers remain fenced') from None
        if actual != expected:
            raise ReleaseError('control_restart_schema_incompatible', EXIT_REFUSED,
                               'restored control database migrations differ from the exact previous checkout; '
                               'old writers remain fenced')

    def start(self, run: dict) -> None:
        checkout = self.checkout(run['commit'])
        self.require_proxy_down(self.compose(checkout))
        try:
            self.start_private(checkout, run)
        except CommandFailed:
            raise ReleaseError('health_check_failed') from None
        if rebuilding(run):  # the canary of an ordinary release is probed alone; a rebuild proves every tenant it brings back
            for tenant in run['tenants']:
                if tenant['enabled']:
                    self.probe_sign_in(checkout, tenant)
                    self.probe_api_and_cron(checkout, tenant)

    def require_maintenance_gate(self, command: list[str]) -> None:
        # Compose's model contains secrets. Capture it without logging stdout, including on failure.
        code, output = self.run_command(command + ['config', '--format', 'json'], check=False)
        try:
            volumes = json.loads(output)['services'][PROXY_SERVICE]['volumes'] if code == 0 else []
            matches = [mount for mount in volumes if mount.get('target') == MAINTENANCE_MOUNT]
            if not (len(matches) == 1 and matches[0].get('type') == 'bind' and matches[0].get('read_only') is True
                    and matches[0].get('source') == str(self.pool.maintenance) and self.pool.marker.is_file()):
                raise ReleaseError('maintenance_binding_invalid')
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ReleaseError('maintenance_binding_invalid') from error
        caddy = [mount for mount in volumes if mount.get('target') == '/etc/caddy/Caddyfile']
        if len(caddy) != 1 or caddy[0].get('type') != 'bind' or caddy[0].get('read_only') is not True:
            raise ReleaseError('maintenance_gate_missing')
        try:
            text = Path(caddy[0]['source']).read_text(encoding='utf-8')
        except (KeyError, TypeError, OSError, ValueError) as error:
            raise ReleaseError('maintenance_gate_missing') from error
        # Require the gate first in the tenant site's ordered route, before even an imported forwarder.
        if not re.search(r'(?m)^\{\$DOMAIN\}\s*\{\s*route\s*\{\s*import[ \t]+maintenance_gate[ \t]*$', text):
            raise ReleaseError('maintenance_gate_missing')

    def ingress_probe_args(self) -> list[str]:
        """Probe the published Docker listener directly, never DNS or an outer edge; keep Host and TLS SNI intact."""
        host = self.compose_env_value('LIWAN_PROSPECT_HOST').lower()
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', host):
            raise ReleaseError('edge_probe_config_invalid')
        sites = [urlsplit(address if '://' in address else 'https://' + address)
                 for address in re.split(r'[,\s]+', self.compose_env_value('DOMAIN').strip())]
        site = next((site for site in sites if site.hostname == host), None)
        if site is None:
            site = next((site for site in sites if site.hostname and site.hostname.startswith('*.')
                         and site.hostname[2:] == host.partition('.')[2]), None)
        if site is None or site.scheme not in ('http', 'https'):
            raise ReleaseError('edge_probe_config_invalid')
        try:
            address = ipaddress.ip_address(self.compose_env_value('LIWAN_EDGE_BIND').strip('[]'))
            port = int(self.compose_env_value(f'LIWAN_EDGE_{site.scheme.upper()}_PORT'))
            if not 1 <= port <= 65535:
                raise ValueError('port out of range')
        except ValueError as error:
            raise ReleaseError('edge_probe_config_invalid') from error
        if address.is_unspecified:
            address = ipaddress.ip_address('127.0.0.1' if address.version == 4 else '::1')
        target = f'[{address}]' if address.version == 6 else str(address)
        source_port = site.port or (443 if site.scheme == 'https' else 80)
        return ['curl', '--disable', '--silent', '--show-error', '--noproxy', '*', '--head', '--dump-header', '-',
                '--output', '/dev/null', '--connect-to', f'{host}:{source_port}:{target}:{port}',
                f'{site.scheme}://{host}:{source_port}/favicon.ico']

    def probe_ingress(self, *, maintenance: bool, retry: bool = True) -> None:
        args = self.ingress_probe_args()
        deadline = time.monotonic() + EDGE_PROBE_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            code, output = self.run_command(args + ['--max-time', f'{remaining:.3f}'], check=False, timeout=remaining)
            lines = output.splitlines()
            if code == 0 and lines:
                status = lines[0].split()[1:2]
                if not maintenance and status == ['200']:
                    return
                headers = dict((name.lower(), value.strip()) for name, _, value in
                               (line.partition(':') for line in lines[1:] if ':' in line))
                if (maintenance and status == ['503'] and headers.get('retry-after') == '60'
                        and headers.get('cache-control') == 'no-store'
                        and headers.get('content-type') == 'text/plain; charset=utf-8'):
                    return
                break  # an HTTP answer from the wrong route is not a startup delay
            if not retry:
                break
            time.sleep(max(0, min(0.25, deadline - time.monotonic())))
        raise ReleaseError('maintenance_probe_failed' if maintenance else 'previous_ingress_not_ready')

    def open(self, run: dict) -> None:
        """Start only the candidate listener and prove its hard gate before recording `opened`."""
        command = self.compose(self.checkout(run['commit']))
        self.require_maintenance_gate(command)
        try:
            self.run_command(command + [*UP, '--no-deps', PROXY_SERVICE])
        except CommandFailed:
            raise ReleaseError('health_check_failed') from None
        self.probe_ingress(maintenance=True)

    def verify_opened(self, run: dict) -> None:
        """On resume, prove live ingress before granting a permit or reporting completion."""
        checkout = self.checkout(run['commit'])
        try:
            if self.pool.marker.exists():
                self.require_staging_trials_clear(run)
                self.quiet_worker()
                self.start_private(checkout, run)
                self.open(run)
                self.reopen(run)
            try:
                self.probe_ingress(maintenance=False, retry=False)
            except ReleaseError:
                self.require_staging_trials_clear(run)
                self.run_command(self.compose(checkout) + [*UP, '--no-deps', PROXY_SERVICE])
                self.probe_ingress(maintenance=False)
        except (ReleaseError, CommandFailed, OSError, ValueError) as error:
            if isinstance(error, ReleaseError) and error.reason in ('staging_trials_present', 'staging_trials_unknown'):
                raise
            self.require_staging_trials_clear(run)
            self.enter_maintenance()
            self.fence_worker()
            self.stop_worker()
            if isinstance(error, FencePersistenceError):
                raise
            raise ReleaseError('candidate_ingress_not_ready', detail=error.detail if isinstance(error, ReleaseError) else '') from error

    def quiet_worker(self) -> None:
        """Fence and stop the worker before a committed release starts again: its permit let it run before the ingress failed, so
        it may have made a demo. A drain that cannot be proven never refuses, because customers wait for this start: what still
        runs gets a bounded time to end, and what is left is logged. ``start_database`` still drops the demos and refuses any
        database the registry does not bind."""
        self.fence_worker()
        try:
            self.drain_worker()
        except ReleaseError as error:
            self.log(f'the worker was not proven drained ({error.reason}); the committed release starts without that proof')
            left = self.wait_for_worker_leftovers()
            if left:
                self.log(f'still there after {UNPROVEN_DRAIN_WAIT_SECONDS} seconds: {", ".join(left)}')

    def wait_for_worker_leftovers(self) -> list[str]:
        """Wait until nothing of the worker runs, for at most ``UNPROVEN_DRAIN_WAIT_SECONDS``; the names of what is left."""
        deadline = time.monotonic() + UNPROVEN_DRAIN_WAIT_SECONDS
        while (left := self.worker_leftovers(lambda: max(1, deadline - time.monotonic()))) and time.monotonic() < deadline:
            time.sleep(UNPROVEN_DRAIN_POLL_SECONDS)
        return left

    def worker_leftovers(self, remaining: Callable[[], float]) -> list[str]:
        """The worker unit while it runs, and its effects. A listing that fails is logged and counts as something left."""
        left = []
        try:
            _, state = self.run_command(['systemctl', 'show', '--property=ActiveState', SHARED_WORKER_UNIT], timeout=remaining())
            if any(f'ActiveState={running}' in state.splitlines() for running in RUNNING_UNIT_STATES):
                left.append(SHARED_WORKER_UNIT)
            for name in self.running_effects(remaining):
                left.append(name)  # one by one: the names listed before a failure are kept
        except (CommandFailed, OSError) as error:
            self.log(f'what the worker left running could not be listed ({error})')
            left.append('what could not be listed')
        return left

    def reopen(self, run: dict) -> None:
        """The phase is written before the marker goes, so a crash here never rolls back customers' new writes."""
        self.leave_maintenance()

    def signed_proof(self, run: dict) -> str:
        """Sign the release the run serves, exactly as the next environment will read it: tag, commit, the digest of the
        document this run pulled, this environment and the time. Only a committed release is signed."""
        digest = run.get('releaseDocumentDigest')
        if not digest:  # a run recorded by a release command that predates the proof carries no digest to sign
            raise ReleaseError('release_proof_failed', detail=f'the run of {run["commit"]} recorded no releaseDocumentDigest')
        payload = {'tag': run['ref'].removeprefix('refs/tags/'), 'commit': run['commit'],
                   'releaseDocumentDigest': digest, 'environment': self.environment, 'at': now()}
        return proof.sign(payload, self.config[PROOF_KEY_FILE_KEY], run=self.run_command).decode('ascii')

    def publish_proof(self, commit: str, body: str) -> None:
        """Write the proof beside its target and rename it, so a reader never sees half a file; the copy in the state
        directory is kept for good, the published one is what another environment fetches."""
        directory = self.config.get(PROOF_DIR_KEY, '')
        if not directory:
            raise ReleaseError('release_proof_failed', detail=f'{PROOF_DIR_KEY} is not set')
        target = Path(directory) / f'{commit}.json'
        temporary = target.with_name(target.name + '.tmp')
        os.close(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644))
        try:
            temporary.write_text(body, encoding='ascii')
            temporary.chmod(0o644)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    def write_proof(self, run: dict) -> None:
        """Sign last: after the release is recorded and its worker is running, so a proof never vouches for a release that
        failed to start. A failure here is post-open: the next run re-runs this step."""
        if not self.config.get(PROOF_KEY_FILE_KEY, '').strip():
            return
        try:
            body = self.signed_proof(run)
            write_atomic(self.file(f'proof/{run["commit"]}.json'), body)
            self.publish_proof(run['commit'], body)
        except (CommandFailed, OSError):
            raise ReleaseError('release_proof_failed') from None

    def prepare_commit(self, run: dict) -> None:
        self.reopen(run)
        write_json(self.file('served.json'), {'commit': run['commit'], 'ref': run['ref'], 'version': run['version'],
                                              'odooCommit': run['document']['release']['odooCommit'], 'at': now()})
        self.build_tenant_template(run)
        self.build_demo_template(run)

    def commit(self, run: dict) -> None:
        try:
            self.permit_worker(run['commit'], 'committed')
        except FencePersistenceError:
            self.enter_maintenance()
            raise
        self.write_proof(run)

    def template_command(self, checkout: Path, script: str, action: str) -> list[str]:
        """A template script of ``checkout`` on the compose file the worker's effects run, so the release and the effect that
        clones it name the same template."""
        return ['python3', '-B', str(checkout / script), action, '--project', self.config['LIWAN_RELEASE_PROJECT'],
                '--compose-file', str(self.shared_compose_target()), '--env-file', self.config['LIWAN_SHARED_ENV_FILE']]

    def build_tenant_template(self, run: dict) -> None:
        """Prepare the database new tenants are copied from, after customers are served and before the worker starts."""
        self.build_template(run, TEMPLATE_SCRIPT, 'tenant template', 'the first provision builds it', TEMPLATE_BUILD_TIMEOUT_SECONDS)

    def build_demo_template(self, run: dict) -> None:
        """Prepare the golden template the 24-hour demos are cloned from, right after the tenant template it is made of. On a
        host whose ``init-host.sh`` was not run since the build lock moved to its own file, the script refuses and builds nothing."""
        self.build_template(run, DEMO_TEMPLATE_SCRIPT, 'demo template', 'the first demo builds it', DEMO_TEMPLATE_BUILD_TIMEOUT_SECONDS)

    def build_template(self, run: dict, script: str, label: str, fallback: str, timeout: int) -> None:
        """The permit is still absent. A failed build never fails the release: the effect that clones the template builds a
        missing one itself, by the same script, and the log says so."""
        checkout = self.checkout(run['commit'])
        state = self.shared_env().get(CONTROL_STATE_KEY)
        if not state:
            self.log(f'{label}: not built, {CONTROL_STATE_KEY} is unset; {fallback}')
            return
        try:
            _, modules = self.check_script(['python3', '-B', str(checkout / RELEASE_MODULES_SCRIPT), '--release-modules',
                                            '--root', str(checkout)])
            _, output = self.run_command(
                self.template_command(checkout, script, 'build') + ['--classification-dir', str(Path(state) / 'classifications'),
                                                                    '--modules', modules.strip()],
                timeout=timeout)
        except (CommandFailed, ReleaseError):
            self.log(f'{label}: not built; {fallback}')
            return
        for line in output.splitlines():
            self.log(f'{label}: {line}')

    def prune_tenant_templates(self, run: dict, keep: set[str]) -> None:
        self.prune_templates(run, keep, TEMPLATE_SCRIPT, 'tenant template')

    def prune_demo_templates(self, run: dict, keep: set[str]) -> None:
        self.prune_templates(run, keep, DEMO_TEMPLATE_SCRIPT, 'demo template')

    def prune_templates(self, run: dict, keep: set[str], script: str, label: str) -> None:
        """Drop the templates of every release whose image is not kept. One that stays is only disk space, so a failure
        is logged and the next release prunes again."""
        command = self.template_command(self.checkout(run['commit']), script, 'prune')
        for commit in sorted(keep):
            command += ['--keep-tag', commit]
        code, output = self.run_command(command, check=False)
        if code != 0:
            self.log(f'{label}s were not pruned; the next release prunes them')
            return
        for line in output.splitlines():
            self.log(f'{label}: {line}')

    def cleanup(self, run: dict) -> None:
        """Keep the snapshots for the grace period or drop them, then prune everything older than the previous release; the
        run is over. The choice is journaled once, so a resumed cleanup repeats it and never reverses it."""
        checkout = self.checkout(run['commit'])
        if 'keepSnapshots' not in run:
            run['keepSnapshots'] = self.snapshots_fit_the_grace(run, checkout)
            self.save_run(run)
        if run['keepSnapshots']:
            self.write_grace(run)
        else:
            self.unsettled()  # a damaged list ends this here: nothing is dropped that could not be noted
            copies = self.copies_of(run)
            self.note(copies, self.settle_all(copies))
        self.prune(run)
        self.record_end(run, EXIT_OK, f'committed {run["commit"]}')
        self.clear_run(run)

    # --- the snapshot grace period ------------------------------------------------------------------------
    def snapshot_grace_hours(self) -> int:
        raw = self.config.get(GRACE_HOURS_KEY, '').strip()
        if not raw:
            return DEFAULT_GRACE_HOURS
        if not re.fullmatch(r'[0-9]{1,3}', raw) or int(raw) > MAX_GRACE_HOURS:
            raise ReleaseError('invalid_snapshot_grace', EXIT_REFUSED,
                               f'{GRACE_HOURS_KEY} is a whole number of hours from 0 to {MAX_GRACE_HOURS}, not {raw!r}')
        return int(raw)

    def snapshots_fit_the_grace(self, run: dict, checkout: Path) -> bool:
        """Whether the snapshots stay after the commit: a grace period is set, and the free space they leave still covers what
        the next release needs (the disk check of ``prepare``). A snapshot that does not fit is dropped now, and says why."""
        if run['previous'] is None or self.snapshot_grace_hours() == 0:
            return False
        required, free = self.disk_requirement(checkout), free_bytes(self.config['LIWAN_RELEASE_DISK_PATH'])
        if free < required:
            self.log(f'the snapshots are dropped at the commit: {free} bytes are free with them kept, '
                     f'the next release needs {required}')
            return False
        return True

    def write_grace(self, run: dict) -> None:
        """What ``emergency-restore`` needs to swap the snapshots back, and when the period ends. The period starts when the
        candidate opened (the time ``served.json`` records), which is when customers began to write to it."""
        committed = read_json(self.file('served.json'))['at']
        expires = (datetime.fromisoformat(committed) + timedelta(hours=self.snapshot_grace_hours())).isoformat(timespec='seconds')
        record = {key: run[key] for key in ('commit', 'ref', 'previous', 'previousReleaseEnv', 'tenants', 'snapshots', 'access')}
        # A run resumed from a journal without one keeps none: emergency-restore reads the registry then, and a copy that is not found stays unknown.
        record.update({key: run[key] for key in ('bound', 'copiesToken') if key in run})
        write_json(self.pool.grace, {**record, 'committedAt': committed, 'expiresAt': expires})
        self.log(f'the snapshots of {run["previous"]["commit"]} are kept until {expires}')

    @staticmethod
    def grace_expired(record: dict) -> bool:
        return datetime.fromisoformat(now()) >= datetime.fromisoformat(record['expiresAt'])

    def kept_snapshots(self) -> dict | None:
        return read_grace(self.pool.grace)

    def settle_expired(self) -> list[kept_copies.Left]:
        """What every ``run`` and every prune does first: look again at the listed copies, then drop the kept snapshots whose period ended."""
        left = self.settle_listed()
        record = self.kept_snapshots()
        if record is not None and self.grace_expired(record):
            left += self.drop_grace(record, f'its grace period ended at {record["expiresAt"]}')
        return left

    def drop_grace(self, record: dict, why: str) -> list[kept_copies.Left]:
        """Drop the kept snapshots, list what could not be settled, then remove their record; a crash in between repeats it. Inside the
        period the first copy that is there and cannot be dropped stops it with the record kept: while the rest is there,
        ``emergency-restore`` may still be possible."""
        self.log(f'dropping the snapshots kept for {record["commit"]}: {why}')
        copies = self.copies_of(record)
        left = self.settle_all(copies, stop_at_failure=not self.grace_expired(record))
        self.note(copies, left)
        unlink_synced(self.pool.grace)
        return left

    # --- the kept copies, one by one ------------------------------------------------------------------------
    def copies_of(self, record: dict) -> list[kept_copies.Copy]:
        return kept_copies.recorded(record, self.databases(record))

    def unsettled(self) -> list[kept_copies.Entry]:
        return kept_copies.read_list(self.pool.unsettled)

    def note(self, copies: list[kept_copies.Copy], left: list[kept_copies.Left]) -> None:
        """Replace what the list says of ``copies`` by the outcome of a look at them."""
        entries = kept_copies.with_outcome(self.unsettled(), copies, [stayed.copy for stayed in left], now())
        kept_copies.write_list(self.pool.unsettled, entries)

    def announce_unsettled(self) -> None:
        """Tell the owner of the copies that entered the list, once: one alert at the end of the command, before its RESULT line. An
        entry is marked only after a delivery, so what a killed command or a failed delivery left untold is told by the next one.
        Nothing here changes how the command ends."""
        if not self.owes_alert:
            return
        self.owes_alert = False
        try:
            entries = self.unsettled()
            entered = [entry for entry in entries if entry.announced is None]
            if entered and self.send_alert('check_failed', '--check', KEPT_COPIES_CHECK, '--target', f'{self.environment} pool {self.pool.id}',
                                           '--reason', kept_copies.alert_reason(entered)):
                kept_copies.write_list(self.pool.unsettled, kept_copies.with_announced(entries, now()))
        except (ReleaseError, OSError, ValueError) as error:
            self.log(f'the alert for the unsettled copies was not sent or not recorded ({nameless_cause(error)}); the next command tries again')

    def claimed(self) -> frozenset:
        """The things ``grace.json`` and ``run.json`` name. A freed inode number is given to the next folder, so an old entry of the list
        can match a newer valid copy."""
        records = (self.kept_snapshots(), read_json(self.file('run.json')))
        return frozenset(copy.thing(copy.identity) for record in records if record and record.get('snapshots') for copy in self.copies_of(record))

    def settle_all(self, copies: list[kept_copies.Copy], *, stop_at_failure: bool = False) -> list[kept_copies.Left]:
        left = []
        for copy in copies:
            stayed = self.settle(copy, record_stays=stop_at_failure)
            if stayed is None:
                continue
            left.append(stayed)
            if stop_at_failure and stayed.state == kept_copies.OURS:
                raise self.not_dropped(left, 'none after it was tried and the record stays, because the period has not ended')
        return left

    def settle_listed(self) -> list[kept_copies.Left]:
        entries, left = self.unsettled(), []
        claimed = self.claimed() if entries else frozenset()
        for copy in (entry.copy for entry in entries):
            stayed = self.settle(copy, claimed)
            if stayed is None:
                self.note([copy], [])
                self.log(f'the unsettled copy {copy.id} is gone and leaves the list')
            else:
                left.append(stayed)
        return left

    def settle(self, copy: kept_copies.Copy, claimed: frozenset = frozenset(), *, record_stays: bool = False) -> kept_copies.Left | None:
        """Drop ``copy`` when it is ours. None when it is gone; else what stays and why, which is logged with the command that settles it.
        With ``record_stays`` a copy that cannot be dropped is not listed, so no command settles it."""
        settle = self.settle_database if copy.kind == kept_copies.DATABASE else kept_copies.settle_files
        holds_name = False
        try:
            state, seen = settle(copy, claimed)
        except kept_copies.NotRemoved as error:
            state, holds_name = kept_copies.OURS, error.seen.at_name == copy.identity
            why = f'it is there and could not be removed ({nameless_cause(error.__cause__)})'
        except (ReleaseError, CommandFailed, OSError) as error:
            state, why = kept_copies.UNKNOWN, f'its place could not be looked into ({nameless_cause(error)})'
        else:
            if state == kept_copies.GONE:
                return None
            why = {kept_copies.WAITING: 'a newer copy that is still recorded has its name, so it waits until that one is dropped',
                   kept_copies.OTHER: 'something else has its name, which this command leaves alone',
                   kept_copies.UNKNOWN: kept_copies.why_unknown(copy, seen)}[state]
        if state == kept_copies.OTHER and copy.thing(seen.at_name) not in claimed | self.listed_things():
            why += f'. When nothing needs it, this removes it as root: {self.removal_command(copy)}'
        command = settle_command(self.environment, self.pool.id, copy.id)
        if state != kept_copies.OURS:
            next_step = f'Only when the copy is known to be gone: {command}'
        elif record_stays:
            next_step = 'Fix the cause, then start the release again'
        else:
            next_step = f'Fix the cause and the next hour removes it. Only when it was removed by hand: {command}'
        self.log(f'unsettled copy {copy.id}, of {copy.workspace} {self.place_of(copy)}: {why}. {next_step}')
        return kept_copies.Left(copy, state, holds_name)

    def listed_things(self) -> frozenset:
        return frozenset(entry.copy.thing(entry.copy.identity) for entry in self.unsettled())

    def removal_command(self, copy: kept_copies.Copy) -> str:
        if copy.kind == kept_copies.FILES:
            return f'rm -rf -- {shlex.quote(copy.path)}'
        role = CONTROL_DB_USER if copy.control else POSTGRES_ADMIN_ROLE
        return f'docker exec {self.container_of(copy)} psql -U {role} -d postgres -c {shlex.quote(databases.drop_snapshot_sql(copy.name).strip())}'

    def settle_database(self, copy: kept_copies.Copy, claimed: frozenset) -> tuple[str, kept_copies.Seen]:
        seen = self.look_at_database(copy)
        state = kept_copies.state(copy, seen, claimed)
        if state != kept_copies.OURS:
            return state, seen
        try:
            self.psql(self.pool.current.resolve(), databases.drop_snapshot_sql(copy.name), control=copy.control)
        except (ReleaseError, CommandFailed, OSError) as error:
            raise kept_copies.NotRemoved(seen) from error
        return kept_copies.GONE, seen

    def look_at_database(self, copy: kept_copies.Copy) -> kept_copies.Seen:
        seen = self.ask_for_database(copy, frozenset())
        return self.ask_for_database(copy, self.other_databases(copy)) if seen.renamed else seen

    def ask_for_database(self, copy: kept_copies.Copy, others: frozenset[str]) -> kept_copies.Seen:
        sql = databases.look_up_sql(copy.workspace, copy.identity, copy.token, others)
        token, at_name, renamed = databases.looked_up(self.psql(self.pool.current.resolve(), sql, control=copy.control))
        return kept_copies.Seen(token, at_name, renamed=renamed)

    def other_databases(self, copy: kept_copies.Copy) -> frozenset[str]:
        """The databases that are known to be something else than ``copy`` when they have its number: a cluster made anew gives the same
        numbers again. The control database, every workspace the registry lists as not retired, the kept copies ``grace.json`` and
        ``run.json`` name with that number, and those the product makes for itself. A deleted workspace has no database, so one with
        its name may be the copy, renamed back."""
        named = {name for kind, control, name, number in self.claimed()
                 if (kind, control, number) == (kept_copies.DATABASE, copy.control, copy.identity)}
        named.update(RESERVED_DATABASES[copy.control])
        if copy.control:  # the registry binds the databases of the tenant cluster
            return frozenset(named | {CONTROL_DB})
        try:
            named.update(tenant['database'] for tenant in self.tenants(self.pool.current.resolve()))
        except (ReleaseError, OSError) as error:
            self.log(f'the tenant registry could not be read ({nameless_cause(error)}), so the database with the number of {copy.id} may be the copy')
        return frozenset(named)

    def container_of(self, copy: kept_copies.Copy) -> str:
        return f'{CONTROL_PROJECT}-control-db-1' if copy.control else f'{self.config["LIWAN_RELEASE_PROJECT"]}-db-1'

    def place_of(self, copy: kept_copies.Copy) -> str:
        return f'in container {self.container_of(copy)}' if copy.kind == kept_copies.DATABASE else f'at {copy.path}'

    @staticmethod
    def not_dropped(left: list[kept_copies.Left], also: str = '') -> ReleaseError:
        names = ', '.join(stayed.copy.id for stayed in left)
        return ReleaseError('snapshot_grace_drop_failed', detail=f'snapshot copies not settled: {names}' + (f'; {also}' if also else ''))

    # --- what the snapshot of the next release needs ----------------------------------------------------------
    def require_plain_runs(self) -> None:
        """``runs`` as a link to a disk that is not mounted would make the work folder of a run look removed."""
        runs = self.file('runs')
        if runs.is_symlink():
            raise ReleaseError('release_state_untrusted', EXIT_REFUSED, f'{runs} must be a plain folder of the pool state: a run leaves '
                               'unencrypted copies below it and removes them at its end. Put a real folder in its place')

    def free_snapshot_names(self, run: dict, target: Path) -> None:
        """Drop everything kept, before anything stops: this release takes its own snapshots under the same names. A copy that is not
        settled refuses nothing, but one that is there and cannot be removed at a name this release needs would fail the snapshot with
        the site stopped, and so would anything but a folder at the name of a filestore copy, recorded or not."""
        needed = [] if run['previous'] is None else self.tenants(target)
        for tenant in needed:
            self.require_plain_copy(Path(tenant['filestore'] + databases.FILESTORE_SNAPSHOT_SUFFIX))
        record, entries = self.kept_snapshots(), self.unsettled()
        for copy in [*(entry.copy for entry in entries), *(self.copies_of(record) if record else [])]:
            if copy.kind == kept_copies.DATABASE:
                try:
                    self.look_at_database(copy)
                except (ReleaseError, CommandFailed, OSError) as error:  # this release needs that service too
                    raise ReleaseError('snapshot_grace_drop_failed', detail=f'nothing was dropped: the database service for {copy.id} '
                                       f'{self.place_of(copy)} could not be asked ({nameless_cause(error)})') from error
        names = {kept_copies.snapshot_place(database, control) for database, control in
                 [(tenant['database'], False) for tenant in needed] + ([(CONTROL_DB, True)] if run['previous'] is not None else [])}
        names |= {kept_copies.files_place(tenant['filestore'] + databases.FILESTORE_SNAPSHOT_SUFFIX) for tenant in needed}
        self.require_free(self.settle_listed(), names)
        if record is not None:
            self.require_free(self.drop_grace(record, 'the release being prepared replaces it'), names)

    def require_free(self, left: list[kept_copies.Left], names: set) -> None:
        stuck = [stayed for stayed in left if stayed.holds_name and stayed.copy.place in names]
        if stuck:
            raise self.not_dropped(stuck, 'this release needs the names, so it ends before anything stops')

    @staticmethod
    def require_plain_copy(path: Path) -> None:
        try:
            with databases.opened_folder(path.parent) as folder:
                if kept_copies.number_at(folder, path.name) != kept_copies.NOT_A_FOLDER:
                    return
                why = 'it is not a folder, so the snapshot of this release could not replace it'
        except FileNotFoundError:
            return
        except OSError as error:
            why = f'its place could not be looked into ({nameless_cause(error)})'
        raise ReleaseError('snapshot_grace_drop_failed', detail=f'{path} stands in the way of the snapshot: {why}. Find out what it is and move it away')

    def prune(self, run: dict) -> None:
        """Keep every commit a pool serves or is upgrading, and the previous one; remove the images, records, run folders
        and release folders of every older one. Host-wide: a checkout or an image one pool still serves is one no other
        pool may remove, so a pool held back by a failed release keeps its commit alive for the rest."""
        keep = self.kept_commits(run)
        self.prune_tenant_templates(run, keep)  # before the images go: a template is named from its image
        self.prune_demo_templates(run, keep)
        outcome = image_prune.prune_images(self.run_command, keep=keep, project=self.config['LIWAN_RELEASE_PROJECT'],
                                           checkout=self.checkout(run['commit']), dry_run=False, log=self.log)
        for pool in self.plan.ordered_paths():
            for record in sorted((pool.state / 'releases').glob('*.json')):
                if record.stem in keep:
                    continue
                if outcome.holds_record((read_json(record) or {}).get('images', [])):  # the only record of the names
                    self.log(f'release record {record.stem} stays: an image of it is still on the host')
                    continue
                record.unlink()
            for runs in sorted((pool.state / 'runs').glob('*')):
                if runs.name not in keep:
                    shutil.rmtree(runs, ignore_errors=True)
            for bundle in sorted((pool.state / 'stack').glob('*')):  # each holds a rendered odoo.conf with the database password
                if bundle.name not in keep:
                    shutil.rmtree(bundle, ignore_errors=True)
        for folder in sorted(self.paths.releases.glob('*')):
            match = RELEASE_FOLDER.match(folder.name)
            if match and match.group(1) not in keep:
                try:
                    shutil.rmtree(folder) if folder.is_dir() else folder.unlink()
                except OSError as error:  # a folder left over is only disk space; the next release removes it
                    self.log(f'release folder {folder.name} was not removed ({type(error).__name__}); the next release removes it')

    def kept_commits(self, run: dict) -> set[str]:
        """The commits of this run and of every pool's served, unfinished or kept-snapshot record: the union prune may never
        remove."""
        keep = {run['commit']} | ({run['previous']['commit']} if run['previous'] else set())
        for pool in self.plan.ordered_paths():
            served = read_json(pool.state / 'served.json')
            if served:
                keep.add(served['commit'])
            unfinished = read_json(pool.state / 'run.json')
            if unfinished:
                keep.add(unfinished['commit'])
                if unfinished.get('previous'):
                    keep.add(unfinished['previous']['commit'])
            grace = read_grace(pool.grace)
            if grace:  # the release an emergency restore starts: its checkout, images and env stay while the snapshots do
                keep.add(grace['previous']['commit'])
        return keep

    # --- rollback --------------------------------------------------------------------------------------
    def remove_capture_work(self, run: dict) -> None:
        """Remove the work folder of the run's captures and migration rehearsal, where a killed one leaves a plain dump, and only
        then the marker that says so (``mark_copies``). Nothing reads the folder once the run is over; the logs and restore records
        beside it stay."""
        work = self.file(f'runs/{run["commit"]}/backup')
        try:
            databases.remove_tree(work)
            if work.parent.exists():
                sync_path(work.parent)
        except OSError as error:
            raise self.capture_work_left(run, f'{work} was not removed ({nameless_cause(error)}) and may hold an unencrypted copy of a database',
                                         f"rm -rf -- '{work}'") from error
        marker = run.get('copiesMarker')
        if marker is None:  # the run captured nothing, or an older tool captured it
            return
        try:
            unlink_synced(Path(marker))
        except OSError as error:
            raise self.capture_work_left(run, f'{marker} was not removed ({nameless_cause(error)}) and holds back the deletion of the workspaces it names',
                                         f"rm -f -- '{marker}'") from error

    def remove_unfinished_copies(self, run: dict) -> None:
        """Remove the filestore copies this run began and never recorded: ``cp -al`` was killed or failed. No rollback uses one. The
        directories of a killed one still belong to root (``cp`` gives a directory its owner last), so the deletion of a workspace,
        which runs as the Odoo user, renames it and cannot remove it: the renamed one goes too. A recorded copy is never touched."""
        unfinished = {database for database in run.get('access', {}) if not run.get('snapshots', {}).get(database)}
        for copy in [Path(item['filestore'] + databases.FILESTORE_SNAPSHOT_SUFFIX) for item in (self.databases(run) if unfinished else [])
                     if item['filestore'] and item['database'] in unfinished]:
            left = None
            try:
                with databases.opened_folder(copy.parent) as folder:
                    left = copy.name
                    databases.remove_tree(Path(left), folder)
                    # Looked up only now: a deletion may rename the copy while it is being removed. No database name holds a dot.
                    for left in databases.renamed_by_deletion(folder, copy.name):
                        databases.remove_tree(Path(left), folder)
                    os.fsync(folder)
            except FileNotFoundError:
                continue  # no filestore folder, so no copy in it
            except OSError as error:
                # Without the folder no command is printed: through a link in its place it would remove what is not the release's.
                path = copy if left is None else copy.with_name(left)
                raise self.capture_work_left(run, f'{path} was not removed ({nameless_cause(error)}) and is an unfinished copy of the files of a workspace',
                                             left and f"rm -rf -- '{path}'") from error

    def capture_work_left(self, run: dict, problem: str, removal: str | None) -> ReleaseError:
        """``problem`` gives only the reason of a failed removal: the Odoo user can choose the name of the file it failed on."""
        by_hand = f' and remove it as root: {removal}' if removal else ''
        return ReleaseError('capture_work_not_removed', detail=(
            f'{problem}. Fix the cause{by_hand}. Then end the run with {self.ending_commands(run)}: that only ends this run, '
            'nothing of it is undone or repeated. Until then emergency-restore is refused, prune-snapshots answers run_unfinished, '
            'expired snapshots stay and no newer release is applied'))

    def ending_commands(self, run: dict) -> str:
        """The commands that end an unfinished run, complete as printed: ``run`` refuses a rebuild, a halt record
        stops everything but ``rollback``, and ``rollback`` refuses a run that opened. They name this checkout's own command,
        because after an emergency restore ``current`` is an older one that may not know a recorded ending."""
        tool, commands = f'python3 -B {ROOT}/deploy/release/release.py', []
        if not self.file('halted.json').exists():
            command = 'rebuild' if rebuilding(run) else 'run'
            named = command == 'rebuild' or self.shared_env().get(TAG_POLICY_KEY) == 'explicit'
            tag = f' --tag {run["ref"].removeprefix("refs/tags/")}' if named else ''
            commands.append(f'"set -a; . {self.paths.config_root}/github-read; set +a; '
                            f'{tool} {command} --environment {self.environment}{tag}"')
        if run['phase'] not in POST_OPEN_PHASES:
            commands.append(f'"{tool} rollback --environment {self.environment} --pool {self.pool.id}"')
        return ' or '.join(commands)

    def record_end(self, run: dict, code: int, result: str) -> None:
        """Journal that the ending of the run is done, with the answer it gives: only its capture work and its journal are left."""
        run['ended'] = {'code': code, 'result': result}
        self.save_run(run)

    def end_run(self, run: dict, code: int, result: str) -> int:
        self.record_end(run, code, result)
        self.clear_run(run)
        return self.finish(code, result)

    def finish_ended(self, run: dict) -> int | None:
        """The one place that takes up a run whose ending is recorded: it removes what ``clear_run`` could not and gives the
        run's own answer. None for every other run."""
        ended = run.get('ended')
        if ended is None:
            return None
        try:
            self.clear_run(run)
        except FencePersistenceError:
            raise
        except ReleaseError as error:
            if run['phase'] not in POST_OPEN_PHASES:
                raise
            self.log(error.detail)
            return self.finish(EXIT_FAILED, f'incomplete {run["commit"]} {error.reason}')
        return self.finish(ended['code'], ended['result'])

    def clear_run(self, run: dict) -> None:
        """Remove what a run leaves once its ending is recorded. The journal goes last, so a run that could not remove its capture
        work or a copy it began, or was killed there, is still unfinished and ``finish_ended`` takes it up."""
        self.remove_unfinished_copies(run)
        self.remove_capture_work(run)
        path = self.file('run.json')
        try:
            unlink_synced(path)
        except OSError as error:
            raise FencePersistenceError(path) from error

    def roll_back(self, run: dict, reason: str) -> int:
        if run['phase'] == 'rolled_back' and run['failedPhase'] in PRE_SNAPSHOT_PHASES:
            return self.finish_cancel(run)
        if run['previous'] is not None:
            # Before maintenance, a stop or a swap: the restore starts the database against this list, so a record without it is
            # refused here (nothing changed, the run stays resumable) instead of halting after the databases were swapped back.
            self.run_bound(run)
        if run['phase'] == 'rolled_back':
            return self.finish_rollback(run, resumed=True)
        run.update(failure=reason, failedPhase=run.get('failedPhase', run['phase']))
        self.set_phase(run, 'rolling_back')
        self.enter_maintenance()
        self.fence_worker()
        try:
            self.drain_worker()
            if run['previous'] is None:
                self.stop_bootstrap(run)
                if rebuilding(run):  # after the stop: the candidate's cron selects databases by `datallowconn`
                    self.reopen_tenants(run)
                self.halt(run, run['failedPhase'], reason, 'deploy_failed')
            else:
                self.restore(run)
                if run.get('emergency'):
                    self.conclude_emergency(run)
        except FencePersistenceError:
            raise
        except (ReleaseError, CommandFailed, OSError, ValueError) as error:
            return self.rollback_halt(run, error)
        if run['previous'] is None:
            return self.end_run(run, EXIT_FAILED, f'halted {reason}')
        self.set_phase(run, 'rolled_back')  # swaps and render are durable; the old edge may now admit writes
        return self.finish_rollback(run, resumed=False)

    def rollback_halt(self, run: dict, error: Exception) -> int:
        reason = error.reason if isinstance(error, ReleaseError) else 'rollback_command_failed'
        if isinstance(error, ReleaseError) and error.detail:
            self.log(error.detail)
        self.halt(run, run['failedPhase'], reason, 'deploy_rollback_failed')
        return self.finish(EXIT_ROLLBACK_FAILED, f'halted {reason}')

    def finish_rollback(self, run: dict, *, resumed: bool) -> int:
        previous = run['previous']['commit']
        checkout = self.checkout(previous)
        try:
            command = self.compose(checkout)
        except (ReleaseError, CommandFailed, OSError, ValueError) as error:
            return self.halt_unrendered_rollback(run, error)
        try:
            if resumed:
                # A permit from an earlier attempt does not prove readiness after a reboot.
                self.fence_worker()
                self.drain_worker()
                self.start_private(checkout, run)
            self.run_command(command + [*UP, '--no-deps', PROXY_SERVICE])
            # An older proxy may not implement the fence. No proxy starts until the journal forbids swaps.
            self.leave_maintenance()
            self.probe_ingress(maintenance=False)
        except (ReleaseError, CommandFailed, OSError, ValueError) as error:
            self.enter_maintenance()
            self.stop_proxy(command)
            if isinstance(error, FencePersistenceError):
                raise
            return self.rollback_halt(run, error)
        try:
            self.permit_worker(previous, 'rolled_back')
        except FencePersistenceError:
            self.enter_maintenance()
            self.stop_proxy(command)
            raise
        except (ReleaseError, CommandFailed):
            return self.finish(EXIT_FAILED, f'incomplete {run["commit"]} worker_not_ready')
        reason = run['failure']
        self.alert('deploy_failed', run['commit'], run['failedPhase'], reason)
        self.record_failure(run['commit'], reason)
        return self.end_run(run, EXIT_FAILED, f'rolled back {reason}')

    def halt_unrendered_rollback(self, run: dict, error: Exception) -> int:
        """Halt an ending whose previous stack cannot be rendered. Only this ending removes the marker once a rollback began, after the
        previous ``proxy`` started: without it that release was opened already, and it, the permit and the worker stay as they are.
        With it no command can stop the proxy without the rendered files, so the marker alone keeps the site closed."""
        if not self.pool.marker.exists():
            self.log('the previous release was opened before this ending stopped: it, the worker and its permit are left as they are')
            return self.rollback_halt(run, error)
        self.enter_maintenance()
        self.fence_worker()
        try:
            self.stop_worker()
        except CommandFailed as stop_error:
            self.log(f'the shared worker may still be running: {stop_error}')
        return self.rollback_halt(run, error)

    def conclude_emergency(self, run: dict) -> None:
        """The snapshots are the databases again: the pool serves the previous release and keeps nothing for the one it left."""
        write_json(self.file('served.json'), run['previous'])
        unlink_synced(self.pool.grace)

    def cancel_pending(self, run: dict, reason: str = '', code: int = EXIT_OK) -> int:
        """No snapshots or service changes yet; the old served release stays in place."""
        run.update(failure=reason, failedPhase=run['phase'], failureCode=code)
        if run['previous'] is not None and (run['phase'] != 'verified' or run.get('workerFenceStarted')):
            self.set_phase(run, 'rolled_back')
        return self.finish_cancel(run)

    def finish_cancel(self, run: dict) -> int:
        phase, reason, code = run['failedPhase'], run['failure'], run['failureCode']
        if run['phase'] == 'rolled_back':
            try:
                self.permit_worker(run['previous']['commit'], 'rolled_back')
            except FencePersistenceError:
                raise
            except (ReleaseError, CommandFailed):
                return self.finish(EXIT_FAILED, f'incomplete {run["commit"]} worker_not_ready')
        if reason:
            self.alert('deploy_failed', run['commit'], phase, reason)
            if ((phase != 'verified' or reason == 'runtime_role_rejected')
                    and reason not in ('staging_trials_present', 'staging_trials_unknown', 'staging_maintenance_not_authorized')):
                # A host role refusal repeats until the volume changes; alert once per candidate.
                self.record_failure(run['commit'], reason)
        if code == EXIT_REFUSED:
            return self.end_run(run, code, f'refused {reason}')
        if reason:
            return self.end_run(run, EXIT_FAILED, f'rolled back {reason}')
        return self.end_run(run, EXIT_OK, f'cancelled {run["commit"]} before anything was stopped or snapshotted')

    def reopen_tenants(self, run: dict) -> None:
        """A rebuild has no snapshot to swap back, and its canary closes every other tenant's database: a halt opens them
        again, or the next attempt could not even connect to check them. Opening an open database changes nothing. The stack is
        stopped first, so no cron of the candidate picks a database up while the old schema is still in it."""
        checkout = self.checkout(run['commit'])
        try:
            for tenant in run.get('tenants', []):
                self.psql(checkout, databases.reopen_sql(tenant['database']))
        except CommandFailed:
            raise ReleaseError('tenant_reopen_failed') from None

    def stop_bootstrap(self, run: dict) -> None:
        """First deploy: nothing older exists, so the failed stack is stopped and left in maintenance."""
        if self.file('release.env').exists():
            self.stop_services(self.checkout(run['commit']))

    def restore(self, run: dict) -> None:
        """Restore data and runtime config, then verify private readiness without public ingress."""
        previous = run['previous']
        checkout = self.checkout(previous['commit'])
        self.take_hold(run)  # before anything is stopped: a rollback never swaps a database a capture may be reading
        self.stop_services(self.pool.current.resolve())
        # A failed start or a reboot can leave the database down, and every step below reads it: it runs as the previous release defines it.
        self.run_command(self.compose(checkout) + [*UP, 'db'])
        self.drop_ephemeral_demos(run, checkout)
        for item in self.databases(run):
            self.swap_back(run, checkout, item)
        with suppress(ReleaseError):  # before the worker may delete a workspace; a copy that will not go holds the end of the run
            self.remove_unfinished_copies(run)
        write_atomic(self.file('release.env'), self.previous_release_env(run))
        self.point_current(checkout)
        self.install_odoo_config(checkout, check_drift=False)
        unlink_synced(self.shared_compose_target())
        self.write_shared_compose(checkout)
        self.start_private(checkout, run)

    def swap_back(self, run: dict, checkout: Path, item: dict) -> None:
        database, snap = item['database'], databases.snapshot_name(item['database'])
        control = item['control']
        live = self.database_oid(checkout, database, control)
        snapshot = run.get('snapshots', {}).get(database)
        if not snapshot:
            if live is None:
                raise ReleaseError('rollback_database_missing')
            if database in run.get('access', {}):
                self.psql(checkout, databases.reopen_sql(database), control=control)  # a failed snapshot may leave it closed
            return  # an older liwan_pre_* is not ours to swap in
        recorded = run['access'][database]
        if live != snapshot['oid']:
            if self.database_oid(checkout, snap, control) != snapshot['oid']:
                raise ReleaseError('rollback_snapshot_missing')
            self.psql_terminating(checkout, databases.swap_sql(database, live is not None), item)
        if self.database_oid(checkout, database, control) != snapshot['oid']:
            raise ReleaseError('rollback_database_missing')
        owner = recorded['owner']
        statements = [f'ALTER DATABASE {identifier(database)} ALLOW_CONNECTIONS true',
                      f'ALTER DATABASE {identifier(database)} OWNER TO {identifier(owner)}']
        if not control:
            isolation = tenant_isolation_statements(database, ODOO_RUNTIME_ROLE)
            statements += list(isolation[:-1])
        statements += databases.grant_statements(database, recorded['grants'], owner)
        if not control:
            statements.append(isolation[-1])  # assert isolation after replaying the recorded grants
        self.psql(checkout, ''.join(statement + ';\n' for statement in statements), control=control)
        if self.acl(checkout, database, control) != recorded:
            raise ReleaseError('acl_mismatch')
        if item['filestore']:
            databases.restore_filestore(Path(item['filestore']), snapshot['filestoreInode'])

    def database_oid(self, checkout: Path, database: str, control: bool) -> int | None:
        oid = self.psql(checkout, f'SELECT oid FROM pg_database WHERE datname = {databases.literal(database)};\n',
                        control=control)
        return int(oid) if oid else None

    # --- rebuild -----------------------------------------------------------------------------------------
    def rebuild(self, *, restore_plan: Path | None = None, confirm_keys=False,
                confirm_financial=False, confirm_services=False) -> int:
        """Operator command, run twice with the same command line. The first call prepares the host and ends ``waiting``; the
        operator then restores the control plane, recovers the registry and restores every tenant; the second call checks
        all of it, refusing with nothing changed when anything is missing, and then runs the ordinary upgrade, start, probes,
        open and commit. A call that finds a rebuild past the wait resumes it like ``run`` resumes its own."""
        tag = explicit_tag(self.shared_env().get(TAG_POLICY_KEY), self.tag, rebuild=True)
        approvals = rebuild_recovery.load_plan(restore_plan, self.environment, tag) if restore_plan is not None else None
        credential = Credential.from_environment(self.environ)
        self.set_platform()
        self.staging_root()
        self.require_platform()
        self.require_worker_fence()
        pools.migrate(self.paths.state_root / self.environment, self.plan, self.log, current=self.paths.current)
        self.require_current_symlink()
        unfinished = self.read_run()
        self.require_rebuildable(unfinished)
        if unfinished is None:
            if confirm_financial or confirm_services:
                raise ReleaseError('rebuild_confirmation_premature', EXIT_REFUSED)
            if approvals is not None and not confirm_keys:
                raise ReleaseError('rebuild_keys_confirmation_missing', EXIT_REFUSED,
                                   'restore and verify external keys, then rerun with --confirm-recovery-keys')
            if approvals is None and confirm_keys:
                raise ReleaseError('rebuild_plan_required', EXIT_REFUSED)
            return self.begin_rebuild(tag, credential, approvals)
        if unfinished['ref'] != f'refs/tags/{tag}':
            raise ReleaseError('rebuild_tag_mismatch', EXIT_REFUSED,
                               f'the unfinished rebuild is of {unfinished["ref"].removeprefix("refs/tags/")}, not {tag}')
        automatic = unfinished.get('recovery')
        if approvals is not None and (automatic is None or automatic.get('targets') != approvals):
            raise ReleaseError('rebuild_plan_changed', EXIT_REFUSED, 'use the original approved references for this rebuild')
        if automatic is None and (confirm_keys or confirm_financial or confirm_services):
            raise ReleaseError('rebuild_plan_required', EXIT_REFUSED)
        if (code := self.finish_ended(unfinished)) is not None:
            return code
        if unfinished['phase'] != RESTORING_PHASE:
            self.open_source(tag, credential)
            return self.resume(unfinished)
        self.require_verified_image_set(unfinished)  # the proofs cover one set: refuse before any restore or check, nothing changed
        self.require_verified_staging_root(unfinished)
        self.require_managed_image_set(unfinished['document'], unfinished['imageSet'])
        if automatic is not None:
            try:
                waiting = rebuild_recovery.Recovery(self, unfinished, ROOT).restore(
                    financial_confirmed=confirm_financial, serve_confirmed=confirm_services)
            except (BackupError, s3_client.StorageError, OSError, ValueError, CommandFailed) as error:
                raise ReleaseError('rebuild_restore_preflight_failed', EXIT_REFUSED,
                                   'could not verify the pinned backup or restore target configuration') from error
            if waiting is not None:
                return waiting
        self.require_restored(unfinished)
        self.set_phase(unfinished, 'quiescing')
        return self.forward(unfinished)

    def require_rebuildable(self, unfinished: dict | None) -> None:
        """A rebuild is for a host that serves nothing: no served release, no halt record and no ordinary run in flight."""
        if unfinished is not None:
            if not rebuilding(unfinished):
                raise ReleaseError('run_unfinished', EXIT_REFUSED, 'an ordinary run is unfinished: finish it with "run" or "rollback" first')
        elif self.file('served.json').exists():
            raise ReleaseError('rebuild_host_serves', EXIT_REFUSED,
                               'this host serves a release (served.json exists); a rebuild is for a host that serves none')
        if self.file('halted.json').exists():
            raise ReleaseError('halt_record_present', EXIT_REFUSED, 'a halt record exists: fix its cause and run "rollback" first')

    def begin_rebuild(self, tag: str, credential: Credential, approvals: dict | None = None) -> int:
        """The first call: the candidate passes every check an ordinary run applies, the staging proof included, then the host is prepared."""
        self.open_source(tag, credential)
        candidate = self.source.candidate()  # a named tag: GitHub has it or the command refuses
        if (failed := self.failed_before(candidate)) is not None:
            return failed
        run = {**self.candidate_run(candidate, None), 'mode': REBUILD_MODE}
        if approvals is not None:
            run['recovery'] = {'targets': approvals, 'completed': {}}
        self.set_phase(run, 'verified')
        return self.forward(run)

    def restore_record(self, run: dict, name: str) -> dict | None:
        """One record the operator's restores left for this run: None when it is not there, a refusal when it is not JSON."""
        path = self.file(f'runs/{run["commit"]}/restore/{name}')
        try:
            record = read_json(path)
        except (ReleaseError, ValueError):
            raise ReleaseError('restore_record_unreadable', EXIT_REFUSED, f'{path} is not a readable JSON record') from None
        if record is not None and not isinstance(record, dict):
            raise ReleaseError('restore_record_unreadable', EXIT_REFUSED, f'{path} is not a JSON object')
        return record

    def require_restored(self, run: dict) -> None:
        """Everything the second call needs before it upgrades anything, each refused with nothing changed: the registry lists
        tenants; each has a verified record of its own restore, its database and its filestore; the control plane's restore
        is verified for ``liwan_control``; the canary is configured; the runtime role owns none of them; no restored tenant is
        newer than this checkout. Only reads, the role assertion and the version check, which change nothing, run here."""
        checkout = self.checkout(run['commit'])
        try:
            tenants = self.tenants(checkout)
            if not tenants:
                raise ReleaseError('rebuild_no_tenants', EXIT_REFUSED,
                                   'the registry lists no tenant: recover it from the restored control plane first')
            for tenant in tenants:
                self.require_tenant_restored(run, checkout, tenant)
            self.require_control_restored(run)
            self.resolve_canary(tenants)
            self.assert_runtime_role(checkout, self.bound_databases(checkout))  # before any Odoo shell opens a restored database
            for tenant in tenants:
                self.require_restored_version(checkout, tenant)
        except CommandFailed as error:
            raise ReleaseError('rebuild_gate_failed', EXIT_REFUSED, f'{error}; nothing was changed') from None
        except ReleaseError as error:  # a check that could not be made (the registry did not answer) is a refusal too
            raise ReleaseError(error.reason, EXIT_REFUSED, error.detail) from None
        self.log(f'{len(tenants)} restored tenants and the control plane are verified')

    def require_tenant_restored(self, run: dict, checkout: Path, tenant: dict) -> None:
        tenant_id, database = tenant['tenantId'], tenant['database']
        if Path(tenant_id).name != tenant_id or tenant_id in ('.', '..'):
            raise ReleaseError('invalid_tenant_registry', EXIT_REFUSED, f'tenant id {tenant_id!r} is not a file name')
        record = self.restore_record(run, f'{tenant_id}.json')
        if record is None:
            path = self.file(f'runs/{run["commit"]}/restore/{tenant_id}.json')
            raise ReleaseError('tenant_restore_record_missing', EXIT_REFUSED,
                               f'no restore record for tenant {tenant_id}: run restore-original with --record {path}')
        references = record.get('bucket_references')
        if (record.get('restore_verified') is not True or record.get('tenant') != tenant_id
                or record.get('database') != database or type(references) is not int):
            raise ReleaseError('tenant_restore_unverified', EXIT_REFUSED,
                               f'the restore record of tenant {tenant_id} does not show a verified restore of {database}')
        verified_objects = record.get('bucket_objects_verified', 0)
        if (references < 0 or type(verified_objects) is not int or verified_objects != references
                or (references and record.get('bucket_binding_verified') is not True)):
            raise ReleaseError('tenant_restore_bucket_references', EXIT_REFUSED,
                               f'the tenant {tenant_id} restore does not prove read-back of every external object')
        if self.database_oid(checkout, database, False) is None:
            raise ReleaseError('tenant_database_missing', EXIT_REFUSED, f'database {database} of tenant {tenant_id} does not exist')
        if self.psql(checkout, f'SELECT datallowconn FROM pg_database WHERE datname = {databases.literal(database)};\n') == 'f':
            raise ReleaseError('tenant_database_closed', EXIT_REFUSED,
                               f'database {database} of tenant {tenant_id} does not accept connections, as a halted attempt '
                               f'left it: open it with ALTER DATABASE {identifier(database)} ALLOW_CONNECTIONS true')
        if not Path(tenant['filestore']).is_dir():
            raise ReleaseError('tenant_filestore_missing', EXIT_REFUSED, f'the filestore of tenant {tenant_id} is missing')

    def require_control_restored(self, run: dict) -> None:
        """``restore_control_plane.py`` left a verified record for the database the release migrates. An empty
        ``liwan_control`` exists on every new host, so only the record tells it from a restored one."""
        record = self.restore_record(run, CONTROL_RESTORE_RECORD)
        if record is None:
            raise ReleaseError('control_restore_missing', EXIT_REFUSED, 'no record of a control plane restore: restore it first')
        if record.get('restore_verified') is not True or record.get('target_db') != CONTROL_DB:
            raise ReleaseError('control_restore_unverified', EXIT_REFUSED,
                               f'the control plane restore record does not show a verified restore into {CONTROL_DB}')

    def require_restored_version(self, checkout: Path, tenant: dict) -> None:
        """The candidate's own version check, piped into an Odoo shell on the restored database: it passes only when it exits 0
        and prints its marker, and the lines it refuses with name modules and versions, never a value."""
        script = (checkout / RESTORED_VERSION_SCRIPT).read_text(encoding='utf-8')
        database = tenant['database']
        code, output = self.run_command(self.odoo_command(checkout, database, tenant_upgrade.shell_args(database)), stdin=script,
                                        env=self.child_env, check=False, timeout=RESTORED_VERSION_TIMEOUT_SECONDS)
        lines = [line.strip() for line in output.splitlines()]
        refused = [line for line in lines if line.startswith(RESTORED_VERSION_REFUSAL)]
        for line in refused:
            self.log(f'tenant {tenant["tenantId"]}: {line}')
        if code != 0 or refused or RESTORED_VERSION_MARKER not in lines:
            reason = 'timed out' if code == TIMED_OUT else f'exited {code}' if code != 0 else 'did not accept the database'
            raise ReleaseError('restored_version_refused', EXIT_REFUSED,
                               f'the version check of tenant {tenant["tenantId"]} {reason}: the restored database may be newer '
                               f'than {checkout.name}, so rebuild with the release it was running')

    # --- status and rollback commands ------------------------------------------------------------------
    def rollback(self) -> int:
        """Operator command: clear the halt and failed-candidate records and finish the rollback of the unfinished run, if there is one."""
        # An unfinished run that predates pools is finished here, so the migration accepts one for this command only.
        pools.migrate(self.paths.state_root / self.environment, self.plan, self.log, current=self.paths.current,
                      resume_unfinished=True)
        self.require_current_symlink()
        run = self.read_run()
        if run is not None:
            if run['phase'] in POST_OPEN_PHASES:
                return self.finish(EXIT_REFUSED, f'refused {run["phase"]}_cannot_roll_back')
            self.require_worker_fence()
            if (code := self.finish_ended(run)) is not None:
                return code
            self.require_bound(run)
        self.file('halted.json').unlink(missing_ok=True)
        self.file('failed.json').unlink(missing_ok=True)
        if run is None:
            return self.finish(EXIT_OK, 'nothing to do: the halt record is cleared and no run is unfinished')
        if run['phase'] in PRE_SNAPSHOT_PHASES:
            return self.cancel_pending(run)
        return self.roll_back(run, run.get('failure', 'operator_rollback'))

    def prune_snapshots(self) -> int:
        """The command of the hourly timer, and of an operator: drop the kept snapshots of a committed release once their grace
        period has ended. An unfinished run is a refusal even when nothing has expired, so the unit shows failed until it ends."""
        self.owes_alert = True
        pools.migrate(self.paths.state_root / self.environment, self.plan, self.log, current=self.paths.current)
        self.require_current_symlink()
        unfinished = self.read_run()
        if unfinished is not None:
            raise ReleaseError('run_unfinished', EXIT_REFUSED, self.unfinished_run_detail(unfinished))
        record = self.kept_snapshots()
        listed = len(self.unsettled())
        if record is None and not listed and read_json(self.file('served.json')) is None:  # a host before its first release, or state that is not mounted
            return self.finish(EXIT_OK, f'nothing to do: {self.state} records no release')
        failed = [stayed for stayed in self.settle_expired() if stayed.state != kept_copies.WAITING]
        if failed:
            raise self.not_dropped(failed, 'the next hour looks at them again (deploy/release/README.md, "A copy that is not settled")')
        if record is not None and self.grace_expired(record):
            return self.finish(EXIT_OK, f'pruned the snapshots of {record["previous"]["commit"]}')
        if record is not None:
            return self.finish(EXIT_OK, f'nothing to do: the snapshots of {record["previous"]["commit"]} are kept until '
                               f'{record["expiresAt"]}')
        return self.finish(EXIT_OK, 'pruned the unsettled copies of earlier releases' if listed else 'nothing to do: no snapshots are kept')

    def settle_copy(self, copy_id: str, note: str) -> int:
        """Operator command: record that one listed copy was disposed of by hand, and take it off the list. It removes nothing: a copy
        that is still there, or something else at its name, is a refusal. The record is written first, so a crash repeats it."""
        pools.migrate(self.paths.state_root / self.environment, self.plan, self.log, current=self.paths.current)
        self.require_current_symlink()
        self.require_no_unfinished_run()
        entries = self.unsettled()
        entry = next((entry for entry in entries if entry.copy.id == copy_id), None)
        if entry is None:
            raise ReleaseError('copy_not_listed', EXIT_REFUSED, f'{self.pool.unsettled} names no such copy: "status" lists those it names, '
                               'and the kept snapshots of the grace record are not among them')
        others = self.claimed() | {other.copy.thing(other.copy.identity) for other in entries if other is not entry}
        seen = self.look_for(entry.copy)
        if seen is not None:
            self.require_not_there(entry.copy, seen, frozenset(others))
        at = now()
        record = {**kept_copies.entry_payload(entry), 'settledAt': at, 'uid': os.getuid(), 'sudoUser': self.environ.get('SUDO_USER'), 'note': note,
                  'seen': None if seen is None else asdict(seen)}
        kept_copies.write_settled(self.pool.settled, record, at)
        kept_copies.write_list(self.pool.unsettled, [other for other in entries if other is not entry])
        return self.finish(EXIT_OK, f'settled {copy_id}')

    def look_for(self, copy: kept_copies.Copy) -> kept_copies.Seen | None:
        """What is there of ``copy``; None when not even the folder of a filestore copy is there. A place that cannot be looked into is a refusal."""
        try:
            return self.look_at_database(copy) if copy.kind == kept_copies.DATABASE else kept_copies.look_at_files(copy)
        except FileNotFoundError as error:
            if copy.kind == kept_copies.FILES:
                return None
            cause = error
        except (ReleaseError, CommandFailed, OSError) as error:
            cause = error
        raise ReleaseError('copy_not_checked', EXIT_REFUSED, f'whether {copy.id} is gone {self.place_of(copy)} could not be checked '
                           f'({nameless_cause(cause)})') from cause

    def require_not_there(self, copy: kept_copies.Copy, seen: kept_copies.Seen, others: frozenset) -> None:
        where = self.place_of(copy)
        if copy.thing(copy.identity) not in others and seen.renamed:
            raise ReleaseError('copy_still_there', EXIT_REFUSED, f'a database with the recorded number of {copy.id} has another name {where}, and '
                               'neither the tenant registry nor a record shows that it is something else: '
                               f'SELECT datname FROM pg_database WHERE oid = {copy.identity} shows the name. Remove it by hand only when it is the copy')
        if copy.thing(copy.identity) not in others and (seen.at_name == copy.identity or seen.deleting):
            raise ReleaseError('copy_still_there', EXIT_REFUSED, f'{copy.id} is still there {where}, with its recorded number: "prune-snapshots" '
                               'removes it when its place shows its token; otherwise remove it by hand first')
        if seen.at_name not in (None, copy.identity) and copy.thing(seen.at_name) not in others:
            raise ReleaseError('copy_name_taken', EXIT_REFUSED, f'something no record names has the name of {copy.id} {where}: find out what '
                               'it is, then remove or rename it')

    def unfinished_run_detail(self, run: dict) -> str:
        """Why ``prune-snapshots`` drops nothing beside ``run``, what that keeps, and the commands that end the run from its state."""
        try:
            record = self.kept_snapshots()
            if record is None:
                kept = 'no snapshots are recorded as kept'
            else:
                when = 'are past their period, which ended at' if self.grace_expired(record) else 'are inside their period, which ends at'
                kept = f'the kept snapshots of {record["previous"]["commit"]} {when} {record["expiresAt"]}'
        except ReleaseError as error:  # the run is what has to end first, whatever its record says
            kept = error.detail
        halted = read_json(self.file('halted.json'))
        if 'ended' in run:
            work = self.file(f'runs/{run["commit"]}/backup')
            state = f'its ending is done except for the removal of {work}, which may hold an unencrypted copy of a database'
        elif halted is not None and run['phase'] in POST_OPEN_PHASES:  # no command writes this pair, so none ends it
            state = (f'it opened, so rollback refuses it, and {self.file("halted.json")} ({halted.get("reason", "unknown")}) stops every other '
                     'command: find out who left that file there and remove it by hand, then this command prints what ends the run')
        elif halted is not None:
            state = f'it halted ({halted.get("reason", "unknown")}): fix the cause first, then rollback finishes it'
        elif run['phase'] == RESTORING_PHASE:
            state = "it is a rebuild that waits for the operator's restores: rebuild continues it once they are done, rollback abandons it"
        else:
            back = '' if run['phase'] in POST_OPEN_PHASES else ', rollback takes it back'
            state = f'it was interrupted: {"rebuild" if rebuilding(run) else "run"} resumes it{back}'
        commands = self.ending_commands(run)
        return (f'the run of {run["commit"]} is unfinished in phase {run["phase"]}, and prune-snapshots drops nothing until it ends; '
                f'{kept}; {state}' + (f'. Continue or end it with {commands}' if commands else ''))

    def emergency_restore(self, release: str) -> int:
        """Operator command: swap the snapshots kept after a commit back in, through the rollback path, and serve the previous
        release again. Everything written since the commit is lost, the control database included. No refusal
        stops a service of the site or changes a tenant's data. Those of ``fence_and_recheck`` come after the shared worker was
        stopped, which then gets its permit back and starts again; every other one comes before the worker is touched."""
        pools.migrate(self.paths.state_root / self.environment, self.plan, self.log, current=self.paths.current)
        self.require_current_symlink()
        record = self.require_grace(release)
        self.require_no_unfinished_run()
        if self.file('halted.json').exists():
            raise ReleaseError('halt_record_present', EXIT_REFUSED, 'a halt record exists: fix its cause and run "rollback" first')
        self.require_same_tenants(record)
        self.require_worker_fence()
        self.require_kept_snapshots(record)
        run = {**{key: record[key] for key in ('commit', 'ref', 'previous', 'previousReleaseEnv', 'tenants', 'snapshots', 'access')},
               'phase': 'committed', 'emergency': True, 'startedAt': now()}
        if 'bound' in record:
            run['bound'] = record['bound']
        self.run_bound(run)  # before anything is stopped: a record without the list is refused here
        self.take_hold(run)  # a capture still running is a refusal here, with the site serving and the worker untouched
        try:
            self.fence_and_recheck(run)
            self.log(f'WARNING: restoring {record["previous"]["commit"]} discards everything written since {record["committedAt"]}: '
                     'the data of every tenant and the control database (subscriptions, tenants created since). It cannot be undone.')
        except BaseException as error:  # an operator's Ctrl-C included: the committed release keeps serving and needs its worker
            self.return_permit(run, error)
            raise
        return self.roll_back(run, 'emergency_restore')

    def return_permit(self, run: dict, cause: BaseException) -> None:
        """Give the worker of the committed release its permit back after ``cause`` stopped the restore. When that fails too, its
        error is the one the command ends with, so ``cause`` is logged here or nobody would see it."""
        try:
            self.permit_worker(run['commit'], 'committed')
        except Exception:
            reason = f'{cause.reason} {cause.detail}'.strip() if isinstance(cause, ReleaseError) else f'{type(cause).__name__} {cause}'
            self.log(f'the emergency restore stopped before the rollback started: {reason}; the shared worker was not started again')
            raise

    def fence_and_recheck(self, run: dict) -> None:
        """The wait for the worker that a rollback makes, made before it starts, so that a worker that will not drain is a refusal
        with the site serving: once the rollback starts only ``rollback`` can end it. The runtime role is asserted with every rule
        against the list the snapshots were taken with, once the worker has drained (a tenant being provisioned holds ``CONNECT``
        before the registry binds it): a database the registry bound after the commit (a tenant created and retired in the grace
        period) would make the restored stack refuse to start after the swap. The demos of the committed release are dropped first: the registry binds none of them, so any live one would refuse
        the restore. They stay dropped when a later check refuses. The registry is compared with the snapshots again as soon as
        the worker has stopped: a workspace deletion that finished during the wait for the backup hold or for the worker would be
        undone by the swap, and from here on none can start."""
        self.fence_worker()
        self.drain_worker()
        self.require_same_tenants(run)
        self.drop_ephemeral_demos(run, self.pool.current.resolve())
        self.assert_runtime_role(self.pool.current.resolve(), self.run_bound(run))

    def require_no_unfinished_run(self) -> None:
        if self.read_run() is not None:
            raise ReleaseError('run_unfinished', EXIT_REFUSED, 'a run is unfinished: finish it with "run" or "rollback" first')

    def require_grace(self, release: str) -> dict:
        """The record the command may act on: one exists, ``release`` names its commit or tag, and its period has not ended."""
        record = self.kept_snapshots()
        if record is None and read_json(self.file('served.json')) is None:
            raise ReleaseError('no_grace_record', EXIT_REFUSED, f'{self.state} records no release, so whether snapshots are kept is '
                               'unknown: no release ran here yet, or its disk is not mounted')
        if record is None:
            raise ReleaseError('no_grace_record', EXIT_REFUSED, 'no snapshots are kept for a committed release of this pool')
        tag = record['ref'].removeprefix('refs/tags/')
        if release not in (record['commit'], record['ref'], tag):
            raise ReleaseError('grace_release_mismatch', EXIT_REFUSED,
                               f'--release {release!r} does not name the release whose snapshots are kept: {record["commit"]} ({tag})')
        if self.grace_expired(record):
            raise ReleaseError('grace_expired', EXIT_REFUSED, f'the grace period of {record["commit"]} ended at {record["expiresAt"]}')
        return record

    def require_same_tenants(self, record: dict) -> None:
        """The registry holds exactly the tenants of the snapshots. One it holds now and they lack would lose its database to
        the swap and keep its registry entry; one they hold and it lacks (deleted since) would come back to life, with its
        crons, while the registry no longer names it. A registry that cannot be read is a refusal too: it proves neither."""
        kept = {tenant['tenantId'] for tenant in record['tenants']}
        try:
            if kept and not self.registry_file().exists():  # `tenants` takes it for a host that never had one
                raise ReleaseError('tenant_registry_unavailable', detail=f'{self.registry_file()} is not there')
            present = {tenant['tenantId'] for tenant in self.tenants(self.pool.current.resolve())}
        except (ReleaseError, OSError) as error:
            reason, detail = ((error.reason, error.detail or error.reason) if isinstance(error, ReleaseError)
                              else ('tenant_registry_unavailable', error))
            raise ReleaseError(reason, EXIT_REFUSED,
                               f'the tenant registry could not be compared with the kept snapshots ({detail})') from error
        if present - kept:
            raise ReleaseError('tenant_created_since', EXIT_REFUSED,
                               f'the registry holds {", ".join(sorted(present - kept))}, created after the kept snapshots were taken')
        if kept - present:
            raise ReleaseError('tenant_deleted_since', EXIT_REFUSED,
                               f'the kept snapshots hold {", ".join(sorted(kept - present))}, deleted since the commit')

    def require_kept_snapshots(self, record: dict) -> None:
        """Every snapshot the record names is still there, with the identity it recorded."""
        checkout = self.pool.current.resolve()
        for item in self.databases(record):
            database, snapshot = item['database'], record['snapshots'].get(item['database'])
            try:
                kept = snapshot is not None and self.database_oid(checkout, databases.snapshot_name(database), item['control']) == snapshot['oid']
                if kept and item['filestore']:
                    kept = databases.filestore_inode(Path(item['filestore'] + databases.FILESTORE_SNAPSHOT_SUFFIX)) == snapshot['filestoreInode']
            except (ReleaseError, CommandFailed, OSError, ValueError) as error:
                raise ReleaseError('grace_snapshots_missing', EXIT_REFUSED,
                                   f'the kept snapshot of {database} could not be checked ({nameless_cause(error)})') from error
            if not kept:
                raise ReleaseError('grace_snapshots_missing', EXIT_REFUSED, f'the kept snapshot of {database} is not there as it was recorded')


def settle_command(environment: str, pool_id: str, copy_id: str) -> str:
    """The command that settles one listed copy, complete but for the operator's own words."""
    return (f'python3 -B {ROOT}/deploy/release/release.py settle-copy --environment {environment} --pool {pool_id} '
            f"--copy {shlex.quote(copy_id)} --note '<what was done with the copy>'")


def status_report(environment: str, plan: pools.Plan, only: str | None = None) -> dict:
    """Every pool's served release, unfinished run, halt record and kept snapshots, or only the pool ``only`` names."""
    selected = [plan.paths(only)] if only is not None else plan.ordered_paths()  # paths() refuses an unknown id
    report = {'order': list(plan.order), 'pools': {}}
    for pool in selected:
        entry = {name: read_json(pool.state / f'{name}.json') for name in ('served', 'run', 'halted')}
        if entry['run']:
            entry['run'] = {key: entry['run'][key] for key in ('commit', 'ref', 'phase', 'updatedAt')}
        try:
            grace = read_grace(pool.grace)
        except ReleaseError as error:  # the rest of the pool's state is what an operator needs to see then
            entry['grace'] = {'invalid': error.detail}
        else:
            entry['grace'] = grace and {'commit': grace['commit'], 'previous': grace['previous']['commit'], 'snapshots': sorted(grace['snapshots']),
                                        'committedAt': grace['committedAt'], 'expiresAt': grace['expiresAt']}
        try:
            entry['unsettled'] = [{**kept_copies.entry_payload(listed), 'settle': settle_command(environment, pool.id, listed.copy.id)}
                                  for listed in kept_copies.read_list(pool.unsettled)]
        except ReleaseError as error:
            entry['unsettled'] = {'invalid': error.detail}
        if not any(entry.values()):  # before the first release, or the state is not mounted: that does not say that nothing is kept
            entry['grace'] = {'unknown': f'{pool.state} records no release'}
        report['pools'][pool.id] = entry
    return report


def rollback_target(plan: pools.Plan, only: str | None) -> pools.PoolPaths:
    """The pool a rollback names: the one the host serves, or the one ``--pool`` names once it serves several."""
    if only is not None:
        return plan.paths(only)
    if len(plan.ids) > 1:
        raise ReleaseError('rollback_ambiguous_pool', EXIT_REFUSED,
                           f'this environment declares {len(plan.ids)} pools ({", ".join(plan.ids)}); '
                           'name the one to roll back with --pool')
    return plan.owner_paths


def run_pools(releasers: list[Releaser]) -> int:
    """The pools upgrade in sequence, the owner's first: a pool that fails stops the remaining ones, and only it rolled
    back. A pool that already committed keeps the new release."""
    code = EXIT_OK
    for releaser in releasers:
        with Lock(releaser.file('lock')) as held:
            if not held:
                return releaser.finish(EXIT_OK, 'nothing to do: another run holds the lock')
            try:
                code = releaser.run()
            finally:
                releaser.release_hold()
                releaser.announce_unsettled()  # for a run that ended by an error, before main logs its RESULT line
        if code != EXIT_OK:
            return code
    return code


def lock_busy(releaser: Releaser, command: str) -> int:
    """Another run holds a lock: every command but the emergency restore, the rebuild and the settling of a copy has nothing to do.
    Those were asked for by name and must not look done, so they are refused."""
    if command in ('emergency-restore', 'rebuild', 'settle-copy'):
        raise ReleaseError('lock_held', EXIT_REFUSED, f'another run holds the lock: start the {command} when it has ended')
    return releaser.finish(EXIT_OK, 'nothing to do: another run holds the lock')


WEB_REHEARSAL_INPUT_BYTES = 65536
WEB_REHEARSAL_INPUT_SECONDS = 2
WEB_REHEARSAL_FIELDS = {'root', 'tenant', 'source', 'target', 'expected', 'target_pool', 'readiness'}
WEB_RETIRE_FIELDS = {'root', 'tenant', 'expected', 'generation'}


class RehearsalArgumentParser(argparse.ArgumentParser):
    """Never echo arbitrary option values, which may have been pasted with secrets."""
    def error(self, _message):
        self.exit(EXIT_REFUSED, 'RESULT: refused web_rehearsal_refused\n')


class QualificationArgumentParser(argparse.ArgumentParser):
    """The qualification wake-up never carries operational options or secrets."""
    def error(self, _message):
        self.exit(EXIT_REFUSED, 'RESULT: refused web_qualification_refused\n')


def reject_json_constant(_value):
    raise ValueError('non_json_constant')


def rehearsal_input() -> bytes:
    """Bound both bytes and EOF wait; a producer cannot hold the lab command open."""
    stream = getattr(sys.stdin, 'buffer', sys.stdin)
    try:
        descriptor = stream.fileno()
    except (AttributeError, io.UnsupportedOperation):
        # In-memory streams have no descriptor and cannot wait for an external writer.
        raw = stream.read(WEB_REHEARSAL_INPUT_BYTES + 1)
        raw = raw.encode('utf-8') if isinstance(raw, str) else raw
    else:
        deadline = time.monotonic() + WEB_REHEARSAL_INPUT_SECONDS
        raw = b''
        while len(raw) <= WEB_REHEARSAL_INPUT_BYTES:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([descriptor], [], [], remaining)[0]:
                raise ValueError('input_timed_out')
            chunk = os.read(descriptor, WEB_REHEARSAL_INPUT_BYTES + 1 - len(raw))
            if not chunk:
                break
            raw += chunk
    if len(raw) > WEB_REHEARSAL_INPUT_BYTES:
        raise ValueError('input_too_large')
    return raw


def rehearse_web_command(action: str) -> int:
    """No host config, credentials, operational runner or release journal is opened here."""
    from deploy.release import web_handover, web_readiness

    try:
        request = json.loads(rehearsal_input().decode('utf-8'), object_pairs_hook=web_readiness.unique_json_pairs,
                             parse_constant=reject_json_constant)
        fields = WEB_RETIRE_FIELDS if action == 'retire' else WEB_REHEARSAL_FIELDS
        if (not isinstance(request, dict) or set(request) != fields or not isinstance(request['root'], str)
                or any(not isinstance(request[key], dict) for key in fields - {'root', 'target_pool'})
                or (action != 'retire' and not isinstance(request['target_pool'], str))):
            raise ValueError('invalid_request')
        if action == 'retire':
            retired = web_handover.retire_web_generation(
                request['root'], tenant=request['tenant'], expected=request['expected'], generation=request['generation'])
            result = {'action': action, 'retired': retired}
        else:
            route = web_handover.rehearse_web_handover(
                request['root'], tenant=request['tenant'], source=request['source'], target=request['target'],
                expected=request['expected'], target_pool=request['target_pool'], readiness=request['readiness'],
                reverse=action == 'reverse', dry_run=action == 'preflight')
            result = {'action': action, 'route': route}
        output = json.dumps(result, allow_nan=False) + '\n'
    except (ReleaseError, OSError, ValueError, TypeError, RecursionError):
        sys.stderr.write('RESULT: refused web_rehearsal_refused\n')
        return EXIT_REFUSED
    except Exception:  # Keep unexpected defects distinct without echoing request or exception details.
        sys.stderr.write('RESULT: failed web_rehearsal_failed\n')
        return EXIT_FAILED
    sys.stdout.write(output)
    return EXIT_OK


def qualify_web_command(action: str) -> int:
    from deploy.release import web_admission, web_qualification

    try:
        request = web_admission.parse_lab_json(rehearsal_input(), require_canonical=False)
        result = web_qualification.qualify_web(request, action=action)
    except (ReleaseError, OSError, ValueError, TypeError, RecursionError):
        sys.stderr.write('RESULT: refused web_qualification_refused\n')
        return EXIT_REFUSED
    except Exception:
        sys.stderr.write('RESULT: failed web_qualification_failed\n')
        return EXIT_FAILED
    sys.stdout.write(json.dumps(result, allow_nan=False) + '\n')
    return EXIT_OK


def parse_args(argv):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == 'qualify-web':
        parser = QualificationArgumentParser(description='Signed private loopback lab', allow_abbrev=False)
        parser.add_argument('command', choices=('qualify-web',))
        parser.add_argument('--environment', required=True, choices=('lab',), action='append')
        parser.add_argument('--action', required=True, choices=('preflight', 'switch', 'reverse'), action='append')
        args = parser.parse_args(argv)
        if len(args.environment) != 1 or len(args.action) != 1:
            parser.error('repeated_option')
        args.environment, args.action = args.environment[0], args.action[0]
        return args
    if argv and argv[0] == 'rehearse-web':
        parser = RehearsalArgumentParser(description='Isolated loopback web rehearsal', allow_abbrev=False)
        parser.add_argument('command', choices=('rehearse-web',))
        parser.add_argument('--environment', required=True, choices=('lab',), action='append')
        parser.add_argument('--action', choices=('preflight', 'switch', 'reverse', 'retire'), action='append')
        args = parser.parse_args(argv)
        if len(args.environment) != 1 or len(args.action or []) > 1:
            parser.error('repeated_option')
        args.environment = args.environment[0]
        args.action = args.action[0] if args.action else 'preflight'
        return args
    parser = argparse.ArgumentParser(description=(__doc__ or '').split('\n', 1)[0])
    parser.add_argument('command', choices=('run', 'status', 'rollback', 'prune-snapshots', 'settle-copy', 'emergency-restore', 'rebuild'))
    parser.add_argument('--environment', required=True)
    parser.add_argument('--tag', action='append', help='production, and required by rebuild on every environment: the release/19.0.X.Y.Z tag to apply (once)')
    parser.add_argument('--pool', help='every command but run and rebuild: the pool to report, roll back, prune or restore')
    parser.add_argument('--release', help='emergency-restore only, and required there: the commit or tag whose snapshots are restored')
    parser.add_argument('--copy', help='settle-copy only, and required there: the id of the copy as the log and status print it')
    parser.add_argument('--note', help=f'settle-copy only, and required there: what was done with the copy, 1 to {MAX_NOTE_CHARACTERS} characters')
    parser.add_argument('--restore-plan', type=Path, help='rebuild only: private JSON plan with pinned restore approvals')
    parser.add_argument('--confirm-recovery-keys', action='store_true',
                        help='rebuild only: the independent recovery keys and provider credentials are restored and verified')
    parser.add_argument('--confirm-financial-reconciliation', action='store_true',
                        help='rebuild only: reconcile the verified control database before republishing the registry')
    parser.add_argument('--start-restored-services', action='store_true',
                        help='rebuild only: start services after verifying all restored targets; DNS remains manual')
    return parser.parse_args(argv)


def main(argv=None, paths: Paths | None = None, runner=None, log=None, environ: dict | None = None,
         machine: str | None = None) -> int:
    args = parse_args(argv)
    if args.command == 'rehearse-web':
        return rehearse_web_command(args.action)
    if args.command == 'qualify-web':
        return qualify_web_command(args.action)
    paths = paths or Paths()
    environ = dict(os.environ) if environ is None else environ
    log = log or make_log([environ.get(name, '') for name in (USER_VAR, TOKEN_VAR, GITHUB_TOKEN_VAR)])
    try:
        tags = args.tag or []
        if len(tags) > 1:
            raise ReleaseError('tag_repeated', EXIT_REFUSED, '--tag may be given once')
        tag = tags[0] if tags else None
        if args.command != 'rebuild' and (args.restore_plan is not None or args.confirm_recovery_keys
                                          or args.confirm_financial_reconciliation or args.start_restored_services):
            raise ReleaseError('rebuild_option_not_allowed', EXIT_REFUSED, 'restore plan and recovery approvals require rebuild')
        if tag is not None and args.command not in ('run', 'rebuild'):
            raise ReleaseError('tag_not_allowed', EXIT_REFUSED, '--tag belongs to the run and rebuild commands only')
        if args.pool is not None and args.command in ('run', 'rebuild'):
            raise ReleaseError('pool_not_allowed', EXIT_REFUSED,
                               '--pool belongs to every command but run and rebuild; they apply the host\'s pools in their order')
        if args.command == 'emergency-restore' and args.release is None:
            raise ReleaseError('release_required', EXIT_REFUSED, 'emergency-restore needs --release <commit|tag>: the release it restores from')
        if args.command != 'emergency-restore' and args.release is not None:
            raise ReleaseError('release_not_allowed', EXIT_REFUSED, '--release belongs to the emergency-restore command only')
        if args.command != 'settle-copy' and (args.copy is not None or args.note is not None):
            raise ReleaseError('copy_not_allowed', EXIT_REFUSED, '--copy and --note belong to the settle-copy command only')
        note = (args.note or '').strip()
        if args.command == 'settle-copy' and not args.copy:
            raise ReleaseError('copy_required', EXIT_REFUSED, 'settle-copy needs --copy <id>, as the log and status print it')
        if args.command == 'settle-copy' and not 1 <= len(note) <= MAX_NOTE_CHARACTERS:
            raise ReleaseError('note_required', EXIT_REFUSED, f'settle-copy needs --note, 1 to {MAX_NOTE_CHARACTERS} characters: what was done with the copy')
        config = load_config(paths, args.environment)
        log.secrets.extend(sensitive_values(config, read_env_file(Path(config['LIWAN_SHARED_ENV_FILE']))))
        plan = pools.plan(config, args.environment, paths.state_root)
        if args.command == 'status':
            report = status_report(args.environment, plan, args.pool)  # read-only: it must answer while a run holds the lock
            sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + '\n')
            return EXIT_HALTED if any(entry['halted'] for entry in report['pools'].values()) else EXIT_OK
        if args.command == 'run':
            selected = plan.ordered_paths()
        elif args.command == 'rebuild':
            selected = [plan.owner_paths]  # one host serves one pool: its rebuild is that pool's first release
        else:
            selected = [rollback_target(plan, args.pool)]
        releaser_runner = runner or Runner(log)
        releasers = [Releaser(args.environment, config, paths, releaser_runner, log, environ,
                              machine or platform.machine(), tag=tag, plan=plan, pool=pool) for pool in selected]
        # The worker and its permit are host-wide. Neither another environment nor pool can race these writers.
        sync_mkdir(paths.state_root)
        info = paths.state_root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ReleaseError('release_state_untrusted', EXIT_REFUSED)
        with Lock(paths.state_root / 'lock') as held:
            if not held:
                log('another run holds the lock')
                return lock_busy(releasers[0], args.command)
            paths.state_root.chmod(0o711)  # the worker can traverse to its permit but not list private state
            sync_path(paths.state_root)
            if args.command == 'run':
                return run_pools(releasers)
            releaser = releasers[0]
            operation = {'rollback': releaser.rollback, 'prune-snapshots': releaser.prune_snapshots,
                         'settle-copy': lambda: releaser.settle_copy(args.copy, note),
                         'rebuild': lambda: releaser.rebuild(restore_plan=args.restore_plan,
                                                             confirm_keys=args.confirm_recovery_keys,
                                                             confirm_financial=args.confirm_financial_reconciliation,
                                                             confirm_services=args.start_restored_services),
                         'emergency-restore': lambda: releaser.emergency_restore(args.release)}[args.command]
            with Lock(releaser.file('lock')) as pool_held:
                if not pool_held:
                    return lock_busy(releaser, args.command)
                try:
                    return operation()
                finally:
                    releaser.release_hold()
                    releaser.announce_unsettled()  # as in run_pools
    except ReleaseError as error:
        if error.detail:
            log(error.detail)
        kind = {EXIT_OK: 'nothing to do', EXIT_REFUSED: 'refused', EXIT_HALTED: 'halted'}.get(error.exit_code, 'failed')
        log(f'RESULT: {kind} {error.reason}')
        return error.exit_code
    except Exception as error:  # last resort: state stays resumable, the job still gets a RESULT line
        log(f'RESULT: failed unexpected_error {type(error).__name__}')
        return EXIT_FAILED


if __name__ == '__main__':
    raise SystemExit(main())
