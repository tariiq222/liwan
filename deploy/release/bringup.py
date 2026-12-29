#!/usr/bin/env python3
"""Host bring-up for a release host: checks, and with --apply creates, what docs/operations/environment-bringup.md asks for by hand.

  bringup.py --environment <name> [--apply] [--post-run]

One line per item: ``ok <item>`` (``ok <item>: <note>`` when the item has one to add), ``created <item>`` (only with
--apply), ``MISSING <item>: <what a human must do>`` or ``FAILED <item>: <reason>`` (a symlink or wrong file type where a
path must be what it should, or a command that failed).
The last line is ``RESULT: bringup ok`` (exit 0) or ``RESULT: bringup incomplete <n>`` (exit 1). Default is check-only;
``--apply`` needs root (exit 2 otherwise). A second ``--apply`` changes nothing. ``--post-run`` adds the checks of A6.1e and of
A8.2a to A8.8 (after the first release). The tool never prints a secret, a file content or a command output.

The items are a flat registry (``REGISTRY``); the runner knows none of them, so a new item is one more entry. Every host
access goes through ``Host``. The environment name only selects the release config; all differences come from that file, with
one exception: which environments may set a switch of a test installation (``TEST_ENVIRONMENTS``).
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import grp
import json
import os
import pwd
import re
import secrets
import shlex
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from deploy import alerts, odoo_sizing  # noqa: E402 - path set just above
from deploy.backup import cli  # noqa: E402 - path set above
from deploy.backup.bucket import BUCKET_REFERENCE_SEPARATOR  # noqa: E402 - path set above
from deploy.backup.cadence import cadence_problem  # noqa: E402 - path set above
from deploy.backup.dump import MAINTENANCE_DATABASE  # noqa: E402 - path set above
from deploy.backup.errors import BackupError  # noqa: E402 - path set above
from deploy.backup.manifest import require_tenant  # noqa: E402 - path set above
from deploy.backup.tenant_storage import CONFIG_ENV as BACKUP_STORAGE_KEY  # noqa: E402 - path set above
from deploy.backup.tenant_storage import STORAGE_CODE, tenant_storage  # noqa: E402 - path set above
from deploy.release import common, demo_state, pools, proof  # noqa: E402
from deploy.release.release import (  # noqa: E402
    CONFIG_KEYS, CONTROL_DB_PORT, PROOF_DIR_KEY, PROOF_KEY_FILE_KEY, PROOF_PUBLIC_KEY_KEY, PROOF_URL_KEY, RELEASE_FOLDER,
    SHARED_WORKER_UNIT, TENANT_DB_PORT, Paths)
from deploy.release.tenant_postgres import (  # noqa: E402
    IDENTIFIER, ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE, RUNTIME_ROLE_RULES, runtime_role_assertion_sql,
    session_role)
from deploy.release.source import (  # noqa: E402
    COMMIT as COMMIT_ID, CREDENTIAL_HELPER, ENVIRONMENT_NAME, GITHUB_TOKEN_VAR, REGISTRY as IMAGE_REGISTRY, REGISTRY_HOST,
    RELEASE_IMAGE, REPOSITORY_URL, TAG_POLICY_KEY, TOKEN_VAR, USER_VAR, highest_release_tag, parse_listing)
from tools.shared_saas_lifecycle.effect_gate import NETWORK_ONLY_ENV  # noqa: E402

EXIT_INCOMPLETE, EXIT_USAGE = 1, 2
ROOT_UID = 0
PRIVATE_FILE_MODE = 0o600
# A3.1: the two accounts the effect boundary needs (`liwan-shared-worker.service` runs as `liwan-worker` without docker,
# `liwan-effect@.service` runs the effects as `liwan-effect` with `SupplementaryGroups=docker`), the group that carries the
# docker access, and the Oracle image's default login that must leave it.
WORKER_USER = 'liwan-worker'
WORKER_HOME = '/var/lib/liwan-worker'
NOLOGIN_SHELL = '/usr/sbin/nologin'
EFFECT_USER = 'liwan-effect'
DOCKER_GROUP = 'docker'
COMMAND_TIMEOUT_SECONDS = 120
# A3.3: the fixed parents (the others come from the release config) and their modes.
ETC_LIWAN = Path('/etc/liwan')
PUBLIC_DIR_MODE, STATE_DIR_MODE, WORKER_DIR_MODE = 0o755, 0o700, 0o750
RELEASE_STATE_ROOT_MODE = 0o711  # the worker can traverse to its permit without listing the state root
# A4.7a: the release proof. Every environment signs what it serves with its own Ed25519 key; an environment that names the
# signing environment's proof URL and public key file refuses a release without a valid proof (deploy/release/proof.py).
PROOF_DIR_MODE, PROOF_KEY_MODE, PROOF_PUBLIC_KEY_MODE = 0o755, 0o600, 0o644
PROOF_PUBLIC_KEY_SUFFIX = '.pub'
# The payload the A4.7a openssl probe signs and verifies: the release's own signer takes a payload, not a bare message.
PROOF_PROBE_PAYLOAD = {'probe': 'liwan'}
# A commit no release can serve: its proof must answer 404 with the route's own marker header, proving the transport and
# the Caddy release-proof route instead of accepting any 404 from a wrong host or an older edge.
PROOF_PROBE_COMMIT = '0' * 40
PROOF_PROBE_SECONDS = '15'
PROOF_ROUTE_HEADER = 'X-Liwan-Release-Proof'
PROOF_ROUTE_HEADER_VALUE = '1'
# A3.2: what init-host.sh creates, by the env-file key that names the directory.
INIT_HOST_SCRIPT = ('deploy', 'control-plane', 'init-host.sh')
SHARED_RUNTIME_FILE = 'shared-runtime.json'
INIT_HOST_FILES = {
    'LIWAN_CONTROL_CONFIG_DIR': (SHARED_RUNTIME_FILE, 'inventory-v2.json'),
    'LIWAN_TENANT_REGISTRY_DIR': ('registry.json',),
    'LIWAN_CONTROL_PRIVATE_DIR': ('control-ca.key', 'control-ca.pem', 'control-tls.key', 'control-tls.crt',
                                  'effect-tls.key', 'effect-tls.crt', 'control-db-password', 'control-db-owner-password',
                                  'control-db-app-password'),
}
INIT_HOST_DIRS = ('LIWAN_AI_PLATFORM_DIR',)
# A3.2b: the two files the `tenant-storage` service mounts as secrets (never environment variables). Mode 0400 and owned by the
# container user (the `liwan-odoo` image's `odoo`). Bring-up generates the naming key once and never replaces it: changing it changes
# every tenant's resource names. It never creates the OCI API signing key; that file is required only once tenant storage is
# configured, either by the settings that name a tenancy (OCI_TENANCY_OCID) or by its flag.
TENANT_STORAGE_DIR_KEY = 'LIWAN_TENANT_STORAGE_FILES_DIR'
TENANT_STORAGE_DIR_MODE = 0o700
TENANT_STORAGE_FILE_MODE = 0o400
TENANT_STORAGE_FILE_UID = 10001
PROVISION_KEY_FILE, NAMING_KEY_FILE = 'oci_provision_key', 'oci_naming_key'
STORAGE_CONFIGURED_KEY = 'OCI_TENANCY_OCID'
NAMING_KEY_BYTES = 32
# A3.2b, A4.13 to A4.15: what tenant storage needs before its flag may be on. The four settings are the ones `oci_provision.Config`
# requires (the region and the policy mode have code defaults); the flag lives in the two env files the control plane reads, and the
# provisioner and its allowlist proxy are services of the stack template, never started by `up`.
TENANT_STORAGE_FLAG_KEY = 'LIWAN_TENANT_STORAGE_ENABLED'
CONTROL_ENV_KEY = 'LIWAN_CONTROL_ENV_FILE'
SHARED_COMPOSE_KEY = 'LIWAN_SHARED_COMPOSE_FILE'
SHARED_WORKER_ENV_FILE = Path('/etc/liwan/shared-worker.env')
OCI_SETTING_KEYS = ('OCI_TENANCY_OCID', 'OCI_USER_OCID', 'OCI_FINGERPRINT', 'OCI_COMPARTMENT_OCID')
STACK_COMPOSE = ('deploy', 'stack', 'compose.yml')
TENANT_STORAGE_PROFILE = 'tenant-storage'
TENANT_STORAGE_EGRESS = 'tenant-storage-egress'
SERVICE_NAME = re.compile(r'^  ([a-z][a-z0-9-]*):\s*$')
# A3.4a: command, minimum major version (0 = any), apt package that provides it. Node 22 comes from NodeSource.
PACKAGES = (('node', 22, 'nodejs (NodeSource node_22.x repository)'), ('npm', 0, 'nodejs (NodeSource node_22.x repository)'),
            ('pg_dump', 16, 'postgresql-client-16'), ('git', 0, 'git'), ('python3', 0, 'python3'))
# A3.5: disk alert (D22, 70%) on LIWAN_RELEASE_DISK_PATH, /var/lib/docker and the shared stack's directory. Memory and swap are
# checked against the box profile the shared env file names (`LIWAN_BOX_PROFILE`, `deploy/odoo_sizing.py`): the host must have
# the profile's memory less what the kernel keeps for itself, and its swap (none for a profile without swap).
DISK_ALERT_PERCENT = 70
DOCKER_DISK_PATH = '/var/lib/docker'
MEMORY_MARGIN_MIB = 1536
SWAP_MARGIN_MIB = 96
BYTES_PER_MIB = 1024 * 1024
# A4.16 to A4.23: the operator values a served stack uses, which an env template carries as a REPLACE_WITH placeholder.
# Empty is not a neutral default: secret storage raises at the first stored secret, the mail relay refuses every message,
# sign-in offers email only, web refuses every AI conversation request (503), and the restore and demo registries mount a
# directory inside the per-commit checkout. A value that still carries the placeholder counts as empty.
PLACEHOLDER_PREFIX = 'REPLACE_WITH'
ODOO_SECRET_KEYS, ODOO_SECRET_KEY_ID = 'LIWAN_SECRET_KEYS', 'LIWAN_SECRET_KEY_ID'
ODOO_SECRET_ID_PATTERN = re.compile(r'[a-z0-9_-]{1,32}')
ODOO_SECRET_MIN_BYTES = 32
REQUIRED_SHARED_KEYS = (
    ODOO_SECRET_KEYS, ODOO_SECRET_KEY_ID, 'ODOO_MAIL_SENDER', 'ODOO_MAIL_RESERVED_DOMAINS', 'ODOO_MAIL_UPSTREAM_HOST',
    'ODOO_MAIL_UPSTREAM_USER', 'ODOO_MAIL_UPSTREAM_PASSWORD', 'LIWAN_AUTHENTICA_API_KEY', 'LIWAN_AUTHENTICA_TEMPLATE_ID',
    'LIWAN_RESTORE_REGISTRY_DIR', 'LIWAN_DEMO_REGISTRY_DIR', 'AI_TOKEN_KEY',
)
# The values a shape decides: the sign-in gateway uses the SMS account only for an all-digit template id, and the
# restore and demo registries are the control plane's own directories under LIWAN_CONTROL_STATE_DIR.
AUTHENTICA_TEMPLATE_KEY = 'LIWAN_AUTHENTICA_TEMPLATE_ID'
TWILIO_VERIFY_FIELDS = {
    'LIWAN_TWILIO_VERIFY_SERVICE_SID': r'VA[0-9a-fA-F]{32}',
    'LIWAN_TWILIO_VERIFY_API_KEY_SID': r'SK[0-9a-fA-F]{32}',
    'LIWAN_TWILIO_VERIFY_API_KEY_SECRET': r'[!-~]+',
}
CONTROL_STATE_KEY = 'LIWAN_CONTROL_STATE_DIR'
CONTROL_REGISTRY_DIRS = {'LIWAN_RESTORE_REGISTRY_DIR': 'restore-registry', 'LIWAN_DEMO_REGISTRY_DIR': 'demo-registry'}
# Test installations only, and what each switch does there: with the first a link to a ZATCA test environment issues tax
# documents that ZATCA never receives, with the second a test card settles a real invoice. This is the one decision taken from
# the environment name: no value of the release config tells a test installation from a real one (``production-liwan`` follows
# the highest tag as staging does), and a wrong answer lets a real company issue void invoices or give its goods away.
# Every other name is refused.
TEST_ONLY_KEYS = {
    'LIWAN_ZATCA_TEST_DOCUMENTS': 'issues ZATCA test documents',
    'LIWAN_PAYMENTS_TEST_CHECKOUT': 'takes payments through a gateway in test mode',
}
TEST_ENVIRONMENTS = re.compile(r'staging(-.+)?')
# A3.6, A6.1: the units and where systemd reads them.
SYSTEMD_DIR = Path('/etc/systemd/system')
FIREWALL_UNIT = 'liwan-firewall.service'
FIREWALL_SCRIPT = 'liwan-firewall.sh'
# A6.8: the template units that expire the kept release snapshots; the instance is the environment name, so they need no env file.
SNAPSHOT_PRUNE_UNITS = ('liwan-snapshot-prune@.service', 'liwan-snapshot-prune@.timer')
UNIT_FILE_MODE = 0o644
# A3.6, A8.4: the shared worker's listener on the control bridge gateway.
WORKER_EFFECT_ADDRESS, WORKER_EFFECT_PORT = '172.29.40.1', '4188'
LOOPBACK = '127.0.0.1'
# A5.1: the read credential file next to the release configs; the probe ref is only ever used with `push --dry-run`.
CREDENTIAL_FILE = 'github-read'
CREDENTIAL_KEYS = (USER_VAR, TOKEN_VAR)
PROBE_REF = 'HEAD:refs/heads/liwan-bringup-probe'
# A5.2: the scope header of a classic token; the registry token must list this scope and no other.
SCOPES_URL = 'https://api.github.com/user'
SCOPES_HEADER = 'x-oauth-scopes'
READ_ONLY_SCOPES = {'read:packages'}
RELEASE_TAG_PATTERN = 'refs/tags/release/*'
# What git prints when the server refuses a write for lack of permission (the only refusal that proves a read-only token).
WRITE_REFUSED_MARKERS = ('The requested URL returned error: 403', 'Write access to repository not granted', 'remote: Permission to ')
# A8.4b: the only container allowed on the host network.
HOST_NETWORK_MARKER = 'openship'
TICK_MARKER = 'commercial_scheduler_tick'
HTTP_OK = re.compile(r'^[23]\d\d 0$')
STATUS_LINE = re.compile(r'^\s*HTTP/\d(?:\.\d)?\s+(\d{3})\b')
# The first column of a listening row: `LISTEN` from `ss -ltn`, the protocol from busybox `netstat -ltn` (A8.4a).
LISTENING_ROW = re.compile(r'^(?:LISTEN|tcp6?)$')
RESTORE_PROXY_PORT = '443'
FIRST_NUMBER = re.compile(r'\d+')
POSTGRES_VERSION = re.compile(r'(\d+)\.(\d+)')
MIN_POSTGRES = (16, 4)
# A4.10, A6.1d to A6.6: the readiness gates. The alert channel lives in the release config (the release passes that file to
# deploy/alerts.py). Every host runs the two backups and the host checks; the watcher of the OTHER host runs on both VMs (owner decision
# D1), so its timer is required too. `liwan-control-backup-check.timer` is not: the runbook installs it on a second host.
READINESS_TIMERS = ('liwan-control-backup.timer', 'liwan-control-backup-daily.timer', 'liwan-tenant-backup.timer',
                    'liwan-host-checks.timer', 'liwan-host-watch.timer')
EFFECT_ENV_FILE = ETC_LIWAN / 'effect.env'
EFFECT_NETWORK_ENV_FILE = ETC_LIWAN / 'effect-network.env'
# An instance of the template: systemd loads it (with its drop-ins) without starting it.
EFFECT_UNIT = 'liwan-effect@bringup.service'
EFFECT_NETWORK_SOCKET = 'liwan-effect-network.socket'
EFFECT_LOCAL_SCOPE_ARGS = ['--scope', 'local']
BRINGUP_INSTANCE = '@bringup'
EXEC_ARGV = re.compile(r'argv\[\]=([^;]*?)\s*;')
# A6.4, A6.5: the lock directory the backups and the release share (`/run/liwan-backup-locks`), kept across runs.
BACKUP_LOCK_RUNTIME = {'RuntimeDirectory': 'liwan-backup-locks', 'RuntimeDirectoryMode': '0700', 'RuntimeDirectoryPreserve': 'yes'}
TENANT_BACKUP_UNIT = 'liwan-tenant-backup.service'
TENANT_BACKUP_TIMER = 'liwan-tenant-backup.timer'
# The control timer that keeps the RPO, and the only one the cadence rule judges: `liwan-control-backup-daily.timer` feeds
# the 30-day copies, once a day, and neither fails the rule nor satisfies it.
CONTROL_BACKUP_TIMER = 'liwan-control-backup.timer'
# One `OnCalendar=` of a timer as `systemctl show --property=TimersCalendar` prints it (systemd 255), one line per entry.
TIMER_CALENDAR = re.compile(r'OnCalendar=(.*?) ; next_elapse=')
# A6.4b: the gate instance that captures one workspace on demand, with the settings and the locks of the scheduled backup.
TENANT_BACKUP_NOW_SOCKET = 'liwan-tenant-backup-now.socket'
TENANT_BACKUP_NOW_UNIT = 'liwan-tenant-backup-now@bringup.service'
BACKUP_SCOPE_ARGS = ['--scope', 'backup']
CONTROL_BACKUP_UNIT = 'liwan-control-backup@hourly.service'
CONTROL_BACKUP_ENV_FILE = ETC_LIWAN / 'control-backup.env'
CONTROL_BACKUP_STATE_ROOT = Path('/var/lib/liwan-control-backup')  # the unit's StateDirectory
CONTROL_BACKUP_STATE_KEY, CONTROL_BACKUP_WORK_KEY = 'LIWAN_CONTROL_BACKUP_STATE_DIR', 'LIWAN_CONTROL_BACKUP_WORK_ROOT'
CONTROL_BACKUP_STATE_SUFFIX = '.state'
TENANT_BACKUP_ENV_FILE = ETC_LIWAN / 'tenant-backup.env'
PGPASS_KEY = 'PGPASSFILE'
CONTROL_BACKUP_DB_KEY = 'LIWAN_CONTROL_BACKUP_DB_NAME'
# A4.4d: the hosted operator's retained backups stay in Riyadh. This is deliberately a bring-up policy,
# not a restriction on deploy.s3_client or the separate Jeddah live-attachment store.
BACKUP_REGION = 'me-riyadh-1'
BACKUP_ENDPOINT_HOST = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.compat\.objectstorage\.me-riyadh-1\.oraclecloud\.com')
BACKUP_BUCKET_NAME = re.compile(r'[A-Za-z0-9_.-]{1,256}')
BACKUP_ENDPOINT_KEY, BACKUP_REGION_KEY, BACKUP_BUCKET_KEY = (
    'LIWAN_BACKUP_S3_ENDPOINT', 'LIWAN_BACKUP_S3_REGION', 'LIWAN_BACKUP_S3_BUCKET')
BACKUP_DESTINATION_KEYS = (BACKUP_ENDPOINT_KEY, BACKUP_REGION_KEY, BACKUP_BUCKET_KEY)
OFFSITE_STORE_KEY = 'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT'
# The host, port and user the control backup connects with, each from the first that the env file sets: the variable
# `deploy/backup/schedule.py` passes as a flag, the libpq variable the clients inherit, the default of a unit that runs as root.
CONTROL_BACKUP_CONNECTION = (('LIWAN_CONTROL_BACKUP_PG_HOST', 'PGHOST', 'localhost'),
                             ('LIWAN_CONTROL_BACKUP_PG_PORT', 'PGPORT', '5432'),
                             ('LIWAN_CONTROL_BACKUP_PG_USER', 'PGUSER', 'root'))
PGPASS_FIELD = re.compile(r'((?:\\.|[^:\\])*):')
# What a tenant database holds when it keeps files on object storage (`deploy/backup/snapshot.py`, `tenant_storage.py`).
TENANT_SEARCH_PATH_SQL = 'SET search_path = pg_catalog; '
STORAGE_TABLE_SQL = "select to_regclass('public.fs_storage') is not null"
STORAGE_RECORD_SQL = f"select exists(select 1 from public.fs_storage where code='{STORAGE_CODE}')"
EXTERNAL_ATTACHMENT_SQL = (f"select exists(select 1 from public.ir_attachment "
                           f"where store_fname like '%{BUCKET_REFERENCE_SEPARATOR}%')")
# A6.1e: the record `deploy/recovery_bundle.py verify` writes (its `VERIFICATION_RECORD_PATH` and `RECORD_CONTRACT`; that module
# imports this one, so the values are repeated here and a test holds them equal).
RECOVERY_RECORD = Path('/var/lib/liwan-release/recovery-key-verification.json')
RECOVERY_RECORD_CONTRACT = 2
RECOVERY_ARTIFACT_SOURCES = ('control-plane', 'tenant')
RECOVERY_SALT = re.compile(r'[0-9a-f]+')
# This check collects with the default ring files only (`BACKUP_RING_ENV_FILES`), and the record keeps source names, not paths, so a
# key that only a file given with `--ring-env-file` names can never match: the ring belongs in one of the default files.
RECOVERY_RING_HINT = ('a backup key must be named by the release config or one of /etc/liwan/tenant-backup.env, effect.env, '
                      'shared-worker.env or control-backup.env, because this check reads no other file')
# A8.8: the database containers the kernel's out-of-memory killer must spare (`oom_score_adj` below zero).
COMPOSE_SERVICE_LABEL, COMPOSE_PROJECT_LABEL = 'com.docker.compose.service', 'com.docker.compose.project'
TENANT_DATABASE_SERVICE, CONTROL_DATABASE_SERVICE = 'db', 'control-db'


class ItemError(Exception):
    """An item cannot proceed: a symlink or wrong file type on a path it must touch, or a command that failed."""


REDIRECT_CODES = (301, 302, 303, 307, 308)


class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """No redirect is followed: urllib would forward the Authorization header to the target host."""

    def redirect_request(self, *args, **kwargs):
        return None


@dataclass(frozen=True)
class Status:
    ok: bool
    detail: str = ''


OK = Status(True)
NEEDS_CONFIG = Status(False, 'needs the release config (see release-config)')


def missing(detail: str) -> Status:
    return Status(False, detail)


@dataclass(frozen=True)
class Item:
    name: str
    check: Callable[['Context'], Status]
    missing: str
    apply: Callable[['Context'], None] | None = None
    post_run: bool = False


class Host:
    """Everything the tool does to the machine. Thin on purpose; tests replace it with a fake."""

    def __init__(self, timeout: float = COMMAND_TIMEOUT_SECONDS) -> None:
        self.timeout = timeout

    def euid(self) -> int:
        return os.geteuid()

    def lstat(self, path):
        try:
            return os.lstat(path)
        except FileNotFoundError:
            return None

    def readlink(self, path) -> str:
        return os.readlink(path)

    def listdir(self, path) -> list[str]:
        try:
            return os.listdir(path)
        except FileNotFoundError:
            return []

    def read_env(self, path) -> dict[str, str]:
        return common.parse_env_text(self.read_text(path))

    def read_bytes(self, path) -> bytes:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as handle:
            return handle.read()

    def realpath(self, path) -> str:
        return os.path.realpath(path)

    def read_text(self, path) -> str:
        data = self.read_bytes(path)
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError:
            raise ItemError(f'{path} is not valid UTF-8 text') from None

    def write_new(self, path, text: str, mode: int) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(text)

    def make_dir(self, path, mode: int, uid: int, gid: int) -> None:
        """Created relative to the opened parent, so a symlink as the parent or as the target is refused."""
        parent_fd = os.open(Path(path).parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.mkdir(Path(path).name, mode, dir_fd=parent_fd)
            try:
                fd = os.open(Path(path).name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
                try:
                    os.fchown(fd, uid, gid)
                    os.fchmod(fd, mode)
                finally:
                    os.close(fd)
            except BaseException:
                os.rmdir(Path(path).name, dir_fd=parent_fd)  # never leave the half-made directory with the wrong owner
                raise
        finally:
            os.close(parent_fd)

    def chown(self, path, uid: int, gid: int) -> None:
        os.chown(path, uid, gid, follow_symlinks=False)

    def chmod(self, path, mode: int) -> None:
        os.chmod(path, mode, follow_symlinks=False)

    def symlink(self, target: str, link) -> None:
        os.symlink(target, link)

    @contextlib.contextmanager
    def scratch_dir(self):
        """A private temporary directory, removed on exit."""
        with tempfile.TemporaryDirectory(prefix='liwan-bringup-') as path:
            yield path

    def run(self, argv: list[str], env: dict | None = None, cwd=None, stdin: str | None = None) -> tuple[int, str]:
        base = {'PATH': os.environ.get('PATH', '/usr/sbin:/usr/bin:/sbin:/bin'), 'HOME': os.environ.get('HOME', '/root'),
                'LC_ALL': 'C'}
        try:
            done = subprocess.run(argv, env={**base, **(env or {})}, cwd=cwd, text=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, check=False, timeout=self.timeout,
                                  **({'stdin': subprocess.DEVNULL} if stdin is None else {'input': stdin}))
        except FileNotFoundError:
            return 127, ''
        except subprocess.TimeoutExpired:
            raise ItemError(f'{argv[0]} timed out') from None
        return done.returncode, done.stdout

    def https_headers(self, url: str, token: str) -> tuple[int, dict[str, str]]:
        """Status and lower-cased headers of a HEAD request with the token in a header (never in an argument)."""
        request = urllib.request.Request(url, method='HEAD', headers={'Authorization': f'Bearer {token}', 'User-Agent': 'liwan-bringup'})
        host = urllib.parse.urlsplit(url).hostname
        try:
            with urllib.request.build_opener(RefuseRedirect).open(request, timeout=self.timeout) as response:
                return response.status, {key.lower(): value for key, value in response.headers.items()}
        except urllib.error.HTTPError as error:
            if error.code in REDIRECT_CODES:
                raise ItemError(f'{host} answered with a redirect') from None
            return error.code, {key.lower(): value for key, value in error.headers.items()}
        except (urllib.error.URLError, OSError):
            raise ItemError(f'{host} is unreachable') from None

    def user(self, name: str):
        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            return None
        return entry.pw_uid, entry.pw_gid

    def users_with_primary_groups(self):
        return [(entry.pw_name, entry.pw_gid) for entry in pwd.getpwall()]

    def all_groups(self):
        return [(entry.gr_gid, list(entry.gr_mem)) for entry in grp.getgrall()]

    def group(self, name: str):
        try:
            entry = grp.getgrnam(name)
        except KeyError:
            return None
        return entry.gr_gid, list(entry.gr_mem)

    def disk_usage(self, path):
        try:
            usage = os.statvfs(path)
        except FileNotFoundError:
            return None
        return usage.f_blocks * usage.f_frsize, usage.f_bavail * usage.f_frsize

    def recovery_fingerprints(self, config: dict, environment: str, salt: str) -> dict[str, str]:
        """The fingerprints of the recovery keys this host holds now. ``recovery_bundle`` imports this module, so it is
        imported here; its refusals name an item, never a value."""
        from deploy import recovery_bundle
        try:
            return recovery_bundle.fingerprints(recovery_bundle.collect(config, environment), salt)
        except BackupError as error:
            raise ItemError(str(error)) from None

    def meminfo(self) -> tuple[int, int]:
        values = {}
        with open('/proc/meminfo', encoding='ascii') as handle:
            for line in handle:
                key, _, rest = line.partition(':')
                values[key] = int(rest.split()[0]) * 1024
        return values['MemTotal'], values['SwapTotal']


class Context:
    def __init__(self, host, environment: str, paths: Paths, apply: bool, repo_dir: Path):
        self.host, self.environment, self.paths, self.apply, self.repo_dir = host, environment, paths, apply, repo_dir
        self._config: tuple[dict | None, str] | None = None

    def release_config(self) -> tuple[dict | None, str]:
        """The release config and, when it cannot be used, the reason. Cached: the file is the operator's."""
        if self._config is None:
            self._config = self._load_config()
        return self._config

    def config(self) -> dict | None:
        return self.release_config()[0]

    def _load_config(self) -> tuple[dict | None, str]:
        path = self.paths.config_root / f'{self.environment}.env'
        info = inspect(self.host, path, REGULAR_FILE)
        if info is None:
            return None, f'{path} does not exist'
        if stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE or info.st_uid != ROOT_UID:
            return None, f'{path} must be mode 0600 and owned by root'
        values = self.host.read_env(path)
        absent = [key for key in CONFIG_KEYS if not values.get(key)]
        return (None, f'{path} lacks {", ".join(absent)}') if absent else (values, '')

    def shared_env(self) -> dict | None:
        config = self.config()
        if config is None:
            return None
        path = Path(config['LIWAN_SHARED_ENV_FILE'])
        info = inspect(self.host, path, REGULAR_FILE)
        if info is None:
            return None
        problem = shared_file_problem(info, self.host.user(WORKER_USER), self.host.group(DOCKER_GROUP))
        if problem:
            raise ItemError(f'{path} {problem}')
        return self.host.read_env(path)

    def must(self, argv: list[str], env: dict | None = None, cwd=None) -> None:
        code, _ = self.host.run(argv, env=env, cwd=cwd)
        if code != 0:
            raise ItemError(f'{argv[0]} exited {code}; run it by hand to see the reason: {shlex.join(argv)}')


REGULAR_FILE, DIRECTORY = 'regular file', 'directory'
KIND_TESTS = {REGULAR_FILE: stat.S_ISREG, DIRECTORY: stat.S_ISDIR}


def inspect(host, path, kind: str):
    """lstat of a path that must be a ``kind`` and not a symlink; None when absent. Anything else refuses the item."""
    info = host.lstat(path)
    if info is None:
        return None
    if stat.S_ISLNK(info.st_mode):
        raise ItemError(f'{path} is a symlink; refusing to touch it')
    if not KIND_TESTS[kind](info.st_mode):
        raise ItemError(f'{path} is not a {kind}')
    return info


def shape(info) -> str:
    return f'{stat.S_IMODE(info.st_mode):04o} {info.st_uid}:{info.st_gid}'


def shared_file_problem(info, worker, docker) -> str:
    """Why the shared env file, or the composed file rendered from it, has a shape the host may not keep: empty when it may.

    One rule for both files (A4.1, A8.2a), because ``release.py`` renders the compose file with the env file's own owner,
    group and mode: root or the worker account owns it, group and other cannot write it, other cannot read it, and only
    the docker group may read it by group (``0640 root:docker``; ``0600`` owned by root or the worker is the narrower
    form). The effect account reads both files through that group.
    """
    owners = {ROOT_UID} | ({worker[0]} if worker else set())
    group_readers = {ROOT_UID} | ({docker[0]} if docker else set())
    if not common.unsafe_shared_file(info, owners, group_readers):
        return ''
    return (f'must be owned by root or {WORKER_USER}, writable by neither group nor other, and not readable by other or by a '
            f'group other than root or {DOCKER_GROUP} (0640 root:{DOCKER_GROUP}, or 0600 owned by root or {WORKER_USER}); '
            f'found {shape(info)}')


# --- the state of the owner pool (A3.2, A3.3, A8.3) -------------------------------------------------------------------
RECORDS = ('served.json', 'run.json', 'halted.json')


@dataclass(frozen=True)
class ReleaseState:
    """The directory the release records are read from, the pool's own state directory, and whether the first is a host
    that still predates pools (the first run of ``release.py`` moves it, ``pools.migrate``)."""

    path: Path
    pool: Path
    legacy: bool


def owner_release_state(ctx: Context, config: dict) -> ReleaseState:
    """Where the owner pool keeps its served, run and halted records, named by the same ``pools`` plan the release uses.

    The owner pool is the one ``current`` points at, so its ``state/`` is the directory this reads. A host that has not been
    migrated yet still holds its records in ``<state root>/<environment>`` beside the pool root, so the pre-pool ones are
    read only when they are all the host has: the item then says which file it read instead of reporting a served host as
    never released. When both locations hold the same entry (or both hold release records), ``legacy_state_ambiguous`` is
    raised with the same wording ``pools.migrate`` refuses with. A plan that refuses raises ``common.ReleaseError`` and the
    caller fails closed.
    """
    plan = pools.plan(config, ctx.environment, ctx.paths.state_root)
    pool = plan.owner_paths.state
    legacy = ctx.paths.state_root / ctx.environment
    legacy_entries = sorted(name for name in ctx.host.listdir(legacy) if name not in pools.RESERVED_STATE)
    clashes = [name for name in legacy_entries if ctx.host.lstat(pool / name) is not None]
    if clashes:
        raise pools.legacy_clash_error(legacy, pool, clashes)
    pool_holds = any(ctx.host.lstat(pool / name) is not None for name in RECORDS)
    legacy_holds = any(ctx.host.lstat(legacy / name) is not None for name in RECORDS)
    if legacy_holds and pool_holds:
        raise common.ReleaseError('legacy_state_ambiguous', common.EXIT_REFUSED,
                                  f'{legacy} and {pool} both hold release state: keep one set')
    if legacy_holds:
        return ReleaseState(legacy, pool, True)
    return ReleaseState(pool, pool, False)


# --- A3.1 worker account ---------------------------------------------------------------------------------------------
def docker_members(ctx: Context) -> list[str] | None:
    group = ctx.host.group(DOCKER_GROUP)
    return None if group is None else group[1]


def check_worker_user(ctx: Context) -> Status:
    """A3.1: `liwan-worker` runs the worker and is not in `docker`; `liwan-effect` runs the effects and is its only member.

    The worker drives the commercial scheduler and the socket, never the docker API, so docker access is the effect
    account's alone: a member of `docker` is root-equivalent through dockerd.
    """
    problems = []
    accounts = {account: ctx.host.user(account) for account in (WORKER_USER, EFFECT_USER)}
    for account, found in accounts.items():
        if found is None:
            problems.append(f'account {account} does not exist')
    worker_group = ctx.host.group(WORKER_USER)
    if worker_group is None:
        problems.append(f'group {WORKER_USER} does not exist')
    elif accounts[EFFECT_USER] is not None and accounts[EFFECT_USER][1] != worker_group[0]:
        problems.append(f'{EFFECT_USER} primary group is not {WORKER_USER}')
    members = docker_members(ctx)
    if members is None:
        problems.append(f'group {DOCKER_GROUP} does not exist: install Docker first')
        return missing('; '.join(problems))
    docker_gid = ctx.host.group(DOCKER_GROUP)[0]
    effective = set(members) | {name for name, gid in ctx.host.users_with_primary_groups() if gid == docker_gid}
    effective.update(name for gid, names in ctx.host.all_groups() if gid == docker_gid for name in names)
    if accounts[WORKER_USER] is not None and WORKER_USER in effective:
        problems.append(f'{WORKER_USER} is in group {DOCKER_GROUP}: only {EFFECT_USER} may be')
    if accounts[EFFECT_USER] is not None and EFFECT_USER not in effective:
        problems.append(f'{EFFECT_USER} is not in group {DOCKER_GROUP}')
    others = sorted(effective - {EFFECT_USER, WORKER_USER})
    if others:
        problems.append(f'{DOCKER_GROUP} also has members {", ".join(others)}')
    return missing('; '.join(problems)) if problems else OK


def apply_worker_user(ctx: Context) -> None:
    """Create the accounts and repair their memberships; foreign members remain for the operator to remove."""
    members = docker_members(ctx)
    if members is None:
        raise ItemError(f'group {DOCKER_GROUP} does not exist: install Docker first')
    docker_gid = ctx.host.group(DOCKER_GROUP)[0]
    if ctx.host.group(WORKER_USER) is None:
        ctx.must(['groupadd', '--system', WORKER_USER])
    worker_gid = ctx.host.group(WORKER_USER)[0]
    if ctx.host.user(WORKER_USER) is None:
        ctx.must(['useradd', '--system', '--create-home', '--home-dir', WORKER_HOME, '--shell', NOLOGIN_SHELL,
                  '--gid', WORKER_USER, WORKER_USER])
    elif ctx.host.user(WORKER_USER)[1] == docker_gid:
        ctx.must(['usermod', '-g', WORKER_USER, WORKER_USER])
    if ctx.host.user(EFFECT_USER) is None:
        ctx.must(['useradd', '--system', '--no-create-home', '--shell', NOLOGIN_SHELL, '--gid', WORKER_USER, EFFECT_USER])
    elif ctx.host.user(EFFECT_USER)[1] != worker_gid:
        ctx.must(['usermod', '-g', WORKER_USER, EFFECT_USER])
    if WORKER_USER in members:
        ctx.must(['gpasswd', '-d', WORKER_USER, DOCKER_GROUP])
    if EFFECT_USER not in members:
        ctx.must(['usermod', '-aG', DOCKER_GROUP, EFFECT_USER])


# --- the release config (A4.4, existence and mode only) --------------------------------------------------------------
def check_release_config(ctx: Context) -> Status:
    config, problem = ctx.release_config()
    return OK if config is not None else missing(problem)


# --- A3.2 init-host.sh -----------------------------------------------------------------------------------------------
def init_host_inputs(ctx: Context) -> tuple[dict | None, str]:
    """The shared env values init-host.sh reads, or why it cannot run yet."""
    shared = ctx.shared_env()
    if shared is None:
        return None, 'the shared env file (A4.1) does not exist yet'
    keys = [*INIT_HOST_FILES, *INIT_HOST_DIRS]
    absent = [key for key in keys if not shared.get(key)]
    if absent:
        return None, f'the shared env file lacks {", ".join(absent)}'
    return shared, ''


def init_host_outputs(shared: dict) -> list[tuple[Path, str]]:
    files = [(Path(shared[key]) / name, REGULAR_FILE) for key, names in INIT_HOST_FILES.items() for name in names]
    return files + [(Path(shared[key]), DIRECTORY) for key in INIT_HOST_DIRS]


def check_init_host(ctx: Context) -> Status:
    if ctx.config() is None:
        return NEEDS_CONFIG
    shared, problem = init_host_inputs(ctx)
    if shared is None:
        return missing(problem)
    absent = [str(path) for path, kind in init_host_outputs(shared) if inspect(ctx.host, path, kind) is None]
    if not absent:
        return OK
    detail = f'absent: {", ".join(absent)}'
    if not first_bring_up(ctx, shared):  # bring-up never runs the script here: a human decides
        detail += f'; run as root: {init_host_command(ctx, ctx.config())}'
    return missing(detail)


def init_host_script(ctx: Context) -> Path:
    return ctx.paths.current.joinpath(*INIT_HOST_SCRIPT)


def init_host_command(ctx: Context, config: dict) -> str:
    return shlex.join([str(init_host_script(ctx)), config['LIWAN_SHARED_ENV_FILE'], config['LIWAN_RELEASE_PROJECT']])


def first_bring_up(ctx: Context, shared: dict) -> bool:
    """The script runs as root from here only when no release was ever served and none of its outputs exist: after that the
    shared env file belongs to the worker account and root does not act on paths read from it. A state it cannot judge (no
    release config, or a pool plan that refuses) is never a first bring-up."""
    config = ctx.config()
    if config is None:
        return False
    try:
        state = owner_release_state(ctx, config)
    except common.ReleaseError:
        return False
    if ctx.host.lstat(state.path / 'served.json') is not None:
        return False
    return all(inspect(ctx.host, path, kind) is None for path, kind in init_host_outputs(shared))


def apply_init_host(ctx: Context) -> None:
    config = ctx.config()
    shared, _ = init_host_inputs(ctx)
    if config is None or shared is None or ctx.host.user(WORKER_USER) is None:
        return  # the recheck reports what is still missing
    script = init_host_script(ctx)
    if inspect(ctx.host, script, REGULAR_FILE) is None or not first_bring_up(ctx, shared):
        return
    ctx.must([str(script), config['LIWAN_SHARED_ENV_FILE'], config['LIWAN_RELEASE_PROJECT']])


def tenant_storage_flag(ctx: Context) -> tuple[bool, list[str]]:
    """Whether tenant storage is switched on, and the files that say so. Only the exact value ``true`` turns it on, as the
    control plane reads it; an absent flag or any other value leaves the feature off."""
    on_at = [str(path) for path in flag_sources(ctx)
             if inspect(ctx.host, path, REGULAR_FILE) is not None
             and ctx.host.read_env(path).get(TENANT_STORAGE_FLAG_KEY) == 'true']
    return bool(on_at), on_at


def flag_sources(ctx: Context) -> list[Path]:
    """The two files that carry the flag: the control env file the shared env file names, and the shared worker's own file."""
    shared = ctx.shared_env()
    control = Path(shared[CONTROL_ENV_KEY]) if shared and shared.get(CONTROL_ENV_KEY) else None
    return ([control] if control is not None else []) + [SHARED_WORKER_ENV_FILE]


def tenant_storage_files(ctx: Context, shared: dict) -> list[tuple[Path, bool]]:
    """Each secret file and whether it is required now: the naming key always, the signing key once tenant storage is configured
    or switched on. Bring-up never creates the signing key either way."""
    base = Path(shared[TENANT_STORAGE_DIR_KEY])
    configured = bool(shared.get(STORAGE_CONFIGURED_KEY)) or tenant_storage_flag(ctx)[0]
    return [(base / PROVISION_KEY_FILE, configured), (base / NAMING_KEY_FILE, True)]


def check_tenant_storage_files(ctx: Context) -> Status:
    values, status = shared_values(ctx, TENANT_STORAGE_DIR_KEY)
    if values is None:
        return status
    shared = ctx.shared_env()
    problems = []
    directory_path = Path(values[0])
    info = inspect(ctx.host, directory_path, DIRECTORY)
    if info is None:
        problems.append(f'{directory_path} absent')
    elif stat.S_IMODE(info.st_mode) != TENANT_STORAGE_DIR_MODE:
        problems.append(f'{directory_path} is {shape(info)}, expected {TENANT_STORAGE_DIR_MODE:04o}')
    for path, required in tenant_storage_files(ctx, shared):
        file_info = inspect(ctx.host, path, REGULAR_FILE)
        if file_info is None:
            if required:
                problems.append(f'{path} absent' + ('; put the OCI API signing key there, mode 0400' if path.name == PROVISION_KEY_FILE else ''))
        elif (stat.S_IMODE(file_info.st_mode), file_info.st_uid) != (TENANT_STORAGE_FILE_MODE, TENANT_STORAGE_FILE_UID):
            problems.append(f'{path} is {shape(file_info)}, expected {TENANT_STORAGE_FILE_MODE:04o} {TENANT_STORAGE_FILE_UID}')
    return missing('; '.join(problems)) if problems else OK


def apply_tenant_storage_files(ctx: Context) -> None:
    values, _ = shared_values(ctx, TENANT_STORAGE_DIR_KEY)
    if values is None:
        return
    directory_path = Path(values[0])
    if inspect(ctx.host, directory_path, DIRECTORY) is None:
        if inspect(ctx.host, directory_path.parent, DIRECTORY) is None:
            return  # the recheck reports it; init-host.sh makes the parent
        ctx.host.make_dir(directory_path, TENANT_STORAGE_DIR_MODE, ROOT_UID, ROOT_UID)
    naming_key = directory_path / NAMING_KEY_FILE
    if inspect(ctx.host, naming_key, REGULAR_FILE) is None:
        ctx.host.write_new(naming_key, secrets.token_hex(NAMING_KEY_BYTES), TENANT_STORAGE_FILE_MODE)
        ctx.host.chown(naming_key, TENANT_STORAGE_FILE_UID, TENANT_STORAGE_FILE_UID)


def resolved_compose_path(ctx: Context, shared: dict) -> Path | None:
    """The resolved compose file that `up`, the shared worker and its effects run: the key the release writes with
    ``write_shared_compose``, else the ``composeFile`` of the worker's runtime config."""
    if shared.get(SHARED_COMPOSE_KEY):
        return Path(shared[SHARED_COMPOSE_KEY])
    config_dir = shared.get('LIWAN_CONTROL_CONFIG_DIR')
    if not config_dir:
        return None
    runtime = Path(config_dir) / SHARED_RUNTIME_FILE
    if inspect(ctx.host, runtime, REGULAR_FILE) is None:
        return None
    try:
        record = json.loads(ctx.host.read_text(runtime))
    except json.JSONDecodeError:
        raise ItemError(f'{runtime} is not valid JSON') from None
    compose = record.get('composeFile') if isinstance(record, dict) else None
    return Path(compose) if isinstance(compose, str) and compose else None


def release_hint(ctx: Context) -> str:
    """How to render the resolved compose file again: the release job of A7.1, or its command with the read credential loaded."""
    command = shlex.join(['python3', '-B', str(ctx.paths.current / 'deploy' / 'release' / 'release.py'), 'run',
                          '--environment', ctx.environment])
    return (f'trigger the liwan-{ctx.environment}-release job (A7.1), or run the command with the github-read env loaded: '
            f'set -a; . {credential_path(ctx)}; set +a; {command}')


def resolved_storage_problems(ctx: Context, path: Path, shared: dict) -> list[str]:
    """A4.13: the settings are baked into the resolved compose file at release time, so a release that ran before they were
    filled in leaves the provisioner with empty ones while the shared env file already reads complete."""
    try:
        resolved = json.loads(ctx.host.read_text(path))
    except json.JSONDecodeError:
        raise ItemError(f'{path} is not valid JSON') from None
    services = resolved.get('services') if isinstance(resolved, dict) else None
    if not isinstance(services, dict):
        raise ItemError(f'{path} names no services')
    problems = [f'{path} has no service {name}' for name in (TENANT_STORAGE_PROFILE, TENANT_STORAGE_EGRESS)
                if name not in services]
    provisioner = services.get(TENANT_STORAGE_PROFILE)
    environment = provisioner.get('environment') if isinstance(provisioner, dict) else None
    environment = environment if isinstance(environment, dict) else {}
    for key in OCI_SETTING_KEYS:
        value = environment.get(key)
        if not value:
            problems.append(f'{path} carries no {key} for {TENANT_STORAGE_PROFILE}')
        elif value != shared.get(key):
            problems.append(f'{path} carries a different {key} than the shared env file')
    return problems


def check_tenant_storage_settings(ctx: Context) -> Status:
    """A4.13: the OCI settings the provisioner requires, in the shared env file and in the resolved compose file the release
    rendered. Both stay empty while tenant storage is off."""
    values, status = shared_values(ctx)
    if values is None:
        return status
    shared = ctx.shared_env()
    if not any(shared.get(key) for key in OCI_SETTING_KEYS) and not tenant_storage_flag(ctx)[0]:
        return OK  # off: the settings stay empty and the provisioner never runs
    absent = [key for key in OCI_SETTING_KEYS if not shared.get(key)]
    if absent:
        return missing(f'the shared env file lacks {", ".join(absent)} (the OCI provisioning user of '
                       'tools/shared_saas_lifecycle/README.md, "Tenant storage effect")')
    path = resolved_compose_path(ctx, shared)
    if path is None:
        return missing(f'the shared env file names no {SHARED_COMPOSE_KEY} and no {SHARED_RUNTIME_FILE} names a composeFile; '
                       f'{release_hint(ctx)}')
    if inspect(ctx.host, path, REGULAR_FILE) is None:
        return missing(f'{path} is absent; {release_hint(ctx)}')
    problems = resolved_storage_problems(ctx, path, shared)
    if problems:
        return missing('; '.join(problems) + '; release again so the rendered compose file carries the settings')
    return OK


def compose_services(text: str) -> dict[str, str]:
    """Service name to its block, from the top-level ``services:`` map of the stack template: a plain two-space scan, because a
    host brings up Python and no YAML parser."""
    services: dict[str, str] = {}
    current, lines, in_services = None, [], False
    for line in text.splitlines():
        if not in_services:
            in_services = line.rstrip() == 'services:'
            continue
        if line.strip() and not line.startswith(' ') and not line.lstrip().startswith('#'):
            break  # the next top-level key ends the map
        found = SERVICE_NAME.match(line)
        if found:
            if current is not None:
                services[current] = '\n'.join(lines)
            current, lines = found.group(1), []
        elif current is not None:
            lines.append(line)
    if current is not None:
        services[current] = '\n'.join(lines)
    return services


def storage_stack_problems(services: dict[str, str]) -> list[str]:
    """A4.14: the provisioner and its allowlist proxy, both profile-gated, and the provisioner routed through the proxy."""
    problems = []
    provisioner, egress = services.get(TENANT_STORAGE_PROFILE), services.get(TENANT_STORAGE_EGRESS)
    if provisioner is None:
        problems.append(f'service {TENANT_STORAGE_PROFILE} is absent')
    else:
        if f'profiles: [{TENANT_STORAGE_PROFILE}]' not in provisioner:
            problems.append(f'service {TENANT_STORAGE_PROFILE} is not in the {TENANT_STORAGE_PROFILE} profile')
        if f'{TENANT_STORAGE_EGRESS}:3128' not in provisioner:
            problems.append(f'service {TENANT_STORAGE_PROFILE} has no {TENANT_STORAGE_EGRESS} egress proxy')
    if egress is None:
        problems.append(f'service {TENANT_STORAGE_EGRESS} is absent')
    elif f'profiles: [{TENANT_STORAGE_PROFILE}]' not in egress:
        problems.append(f'service {TENANT_STORAGE_EGRESS} is not in the {TENANT_STORAGE_PROFILE} profile')
    return problems


def check_tenant_storage_stack(ctx: Context) -> Status:
    """A4.14: the stack definition of the served checkout carries the provisioner and its allowlist proxy."""
    if ctx.config() is None:
        return NEEDS_CONFIG
    if ctx.host.lstat(ctx.paths.current) is None:
        return missing(f'{ctx.paths.current} does not exist yet (A3.4)')
    path = ctx.paths.current.joinpath(*STACK_COMPOSE)
    if inspect(ctx.host, path, REGULAR_FILE) is None:
        return missing(f'{path} is absent: the served checkout has no stack definition')
    problems = storage_stack_problems(compose_services(ctx.host.read_text(path)))
    return missing('; '.join(problems)) if problems else OK


def check_tenant_storage_enabled(ctx: Context) -> Status:
    """A4.15: the flag stays false until its files, settings and the stack profile are all there; it never hides a gap."""
    if ctx.config() is None:
        return NEEDS_CONFIG
    on, at = tenant_storage_flag(ctx)
    if not on:
        return OK
    problems = [status.detail for status in (check_tenant_storage_files(ctx), check_tenant_storage_settings(ctx),
                                             check_tenant_storage_stack(ctx)) if not status.ok]
    if not problems:
        return OK
    return missing(f'{TENANT_STORAGE_FLAG_KEY}=true in {", ".join(at)} while ' + ' / '.join(problems)
                   + f'; set {TENANT_STORAGE_FLAG_KEY} to false until these pass')


# --- A3.3 directories ------------------------------------------------------------------------------------------------
def directory_specs(ctx: Context, config: dict) -> list[tuple[Path, int, str]]:
    """Path, mode and group of each directory, parents first; the owner is always root.

    The host-wide state root is traversable but not listable by the worker (0711 root). The pool root and the owner pool's
    own directory are 0755 root; the owner pool's ``state`` is 0700 like the environment directory because it holds release
    records and backup work files.
    """
    srv = Path(config['LIWAN_SHARED_ENV_FILE']).parent
    root_group = 'root'
    try:
        plan = pools.plan(config, ctx.environment, ctx.paths.state_root)
    except common.ReleaseError as error:
        raise ItemError(f'the pool plan cannot be read, so the pool directories cannot be named: {error.detail}') from None
    pool = plan.owner_paths
    return [(ctx.paths.releases.parent, PUBLIC_DIR_MODE, root_group), (ctx.paths.releases, PUBLIC_DIR_MODE, root_group),
            (ETC_LIWAN, PUBLIC_DIR_MODE, root_group), (srv, PUBLIC_DIR_MODE, root_group),
            (ctx.paths.state_root, RELEASE_STATE_ROOT_MODE, root_group),
            (ctx.paths.state_root / ctx.environment, STATE_DIR_MODE, root_group), (plan.root, PUBLIC_DIR_MODE, root_group),
            (pool.root, PUBLIC_DIR_MODE, root_group), (pool.state, STATE_DIR_MODE, root_group),
            (srv / 'config', WORKER_DIR_MODE, WORKER_USER), (srv / 'control', WORKER_DIR_MODE, WORKER_USER)]


def group_id(ctx: Context, name: str) -> int | None:
    group = ctx.host.group(name)
    return None if group is None else group[0]


def check_directories(ctx: Context) -> Status:
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    problems = []
    for path, mode, group in directory_specs(ctx, config):
        info = inspect(ctx.host, path, DIRECTORY)
        gid = group_id(ctx, group)
        # A host can still have the original bootstrap mode before release tightens this directory.
        allowed_modes = (mode, PUBLIC_DIR_MODE) if path == ctx.paths.state_root else (mode,)
        if info is None:
            problems.append(f'{path} absent')
        elif gid is None:
            problems.append(f'group {group} absent')
        elif stat.S_IMODE(info.st_mode) not in allowed_modes or (info.st_uid, info.st_gid) != (ROOT_UID, gid):
            expected = ' or '.join(f'{allowed:04o}' for allowed in allowed_modes)
            problems.append(f'{path} is {shape(info)}, expected {expected} {ROOT_UID}:{gid}')
    return missing('; '.join(problems)) if problems else OK


def apply_directories(ctx: Context) -> None:
    config = ctx.config()
    if config is None:
        return
    for path, mode, group in directory_specs(ctx, config):
        gid = group_id(ctx, group)
        if inspect(ctx.host, path, DIRECTORY) is None and gid is not None:
            ctx.host.make_dir(path, mode, ROOT_UID, gid)


# --- A3.4 bootstrap checkout -----------------------------------------------------------------------------------------
def checkout_candidates(ctx: Context) -> list[Path]:
    names = [name for name in ctx.host.listdir(ctx.paths.releases)
             if (found := RELEASE_FOLDER.match(name)) and found.group(2) is None]
    return [ctx.paths.releases / name for name in sorted(names)]


def check_checkout(ctx: Context) -> Status:
    info = ctx.host.lstat(ctx.paths.current)
    if info is None:
        return missing(f'{ctx.paths.current} does not exist')
    if not stat.S_ISLNK(info.st_mode):
        raise ItemError(f'{ctx.paths.current} is not a symlink (the release refuses current_not_symlink)')
    target = Path(os.path.join(ctx.paths.current.parent, ctx.host.readlink(ctx.paths.current)))
    if target.parent != ctx.paths.releases:
        return missing(f'{ctx.paths.current} points at {target}, outside {ctx.paths.releases}')
    if inspect(ctx.host, target, DIRECTORY) is None:
        return missing(f'{ctx.paths.current} points at {target}, which does not exist (current_dangling)')
    return OK


def apply_checkout(ctx: Context) -> None:
    if ctx.host.lstat(ctx.paths.current) is not None:
        return  # never replaced: a link that points elsewhere is the operator's to fix
    candidates = checkout_candidates(ctx)
    if len(candidates) == 1 and inspect(ctx.host, candidates[0], DIRECTORY) is not None:
        ctx.host.symlink(str(candidates[0]), ctx.paths.current)


# --- A3.4a packages --------------------------------------------------------------------------------------------------
def package_item(command: str, minimum: int, package: str) -> Item:
    def check(ctx: Context) -> Status:
        code, output = ctx.host.run([command, '--version'])
        if code != 0:
            return missing(f'{command} is not installed')
        found = FIRST_NUMBER.search(output)
        major = int(found.group()) if found else 0
        return missing(f'{command} is major version {major}, need {minimum}') if major < minimum else OK

    return Item(f'package-{command}', check, f'install apt package {package} (A3.4a, as root)')


# --- A3.5 disk, memory, swap -----------------------------------------------------------------------------------------
def check_disk(ctx: Context) -> Status:
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    problems = []
    for path in dict.fromkeys((config['LIWAN_RELEASE_DISK_PATH'], DOCKER_DISK_PATH, str(Path(config['LIWAN_SHARED_ENV_FILE']).parent))):
        usage = ctx.host.disk_usage(path)
        if usage is None:
            problems.append(f'{path} does not exist')
        elif (used := 100 - usage[1] * 100 // usage[0]) >= DISK_ALERT_PERCENT:
            problems.append(f'{path} is {used}% used, limit {DISK_ALERT_PERCENT}%')
    return missing('; '.join(problems)) if problems else OK


def profile_minimum_mib(profile: odoo_sizing.BoxProfile, index: int) -> int:
    """The memory (``0``) or swap (``1``) the box profile needs, less the margin the kernel and the swap file keep."""
    if index == 0:
        return profile.box.memory_gib * 1024 - MEMORY_MARGIN_MIB
    swap_mib = profile.assumptions.swap_gib * 1024
    return max(0, swap_mib - SWAP_MARGIN_MIB) if swap_mib else 0


def size_check(index: int, label: str) -> Callable[[Context], Status]:
    def check(ctx: Context) -> Status:
        config = ctx.config()
        if config is None:
            return NEEDS_CONFIG
        try:
            profile = odoo_sizing.profile_named((ctx.shared_env() or {}).get(odoo_sizing.BOX_PROFILE_KEY))
        except odoo_sizing.SizingError as error:
            raise ItemError(str(error)) from None
        minimum = profile_minimum_mib(profile, index)
        have = ctx.host.meminfo()[index] // BYTES_PER_MIB
        return missing(f'{label} is {have} MiB, the {profile.name} profile needs {minimum} MiB') if have < minimum else OK

    return check


# --- A3.6 firewall ---------------------------------------------------------------------------------------------------
def firewall_script(ctx: Context) -> str:
    return str(ctx.repo_dir / FIREWALL_SCRIPT)


def check_firewall_rules(ctx: Context) -> Status:
    code, _ = ctx.host.run(['sh', firewall_script(ctx), '--check'])
    return OK if code == 0 else missing('a rule of A3.6 is absent (run as root to check)')


def apply_firewall_rules(ctx: Context) -> None:
    ctx.must(['sh', firewall_script(ctx)])


def unit_differs(ctx: Context, path: Path, source: Path) -> bool:
    return ctx.host.read_text(path) != source.read_text(encoding='utf-8')


def enabled_unit(ctx: Context, unit: str) -> Status:
    code, output = ctx.host.run(['systemctl', 'is-enabled', unit])
    return OK if code == 0 and output.strip() == 'enabled' else missing(f'{unit} is not enabled')


def running_unit(ctx: Context, unit: str) -> Status:
    """Enabled and active: a unit enabled without ``--now``, or stopped by hand, runs nothing until the next reboot."""
    enabled = enabled_unit(ctx, unit)
    if not enabled.ok:
        return enabled
    code, output = ctx.host.run(['systemctl', 'is-active', unit])
    return OK if code == 0 and output.strip() == 'active' else missing(f'{unit} is not active')


def check_installed_unit(ctx: Context, sources: list[Path], unit: str) -> Status:
    """Every unit file of ``sources`` is installed as it is in the checkout, and ``unit`` is enabled and active. Every problem is named:
    one that ``--apply`` could mend is left when another one stops it."""
    problems = []
    for source in sources:
        path = SYSTEMD_DIR / source.name
        if inspect(ctx.host, path, REGULAR_FILE) is None:
            problems.append(f'{path} is not installed')
        elif unit_differs(ctx, path, source):
            problems.append(f'{path} differs from {source}; review it and replace it by hand')
    running = running_unit(ctx, unit)
    problems += [] if running.ok else [running.detail]
    return missing('; '.join(problems)) if problems else OK


def apply_installed_unit(ctx: Context, sources: list[Path], unit: str) -> None:
    """Write the missing unit files and start ``unit``; when an installed one differs, change nothing and leave it for the check to report."""
    absent = [source for source in sources if inspect(ctx.host, SYSTEMD_DIR / source.name, REGULAR_FILE) is None]
    if any(source not in absent and unit_differs(ctx, SYSTEMD_DIR / source.name, source) for source in sources):
        return
    for source in absent:
        ctx.host.write_new(SYSTEMD_DIR / source.name, source.read_text(encoding='utf-8'), UNIT_FILE_MODE)
    ctx.must(['systemctl', 'daemon-reload'])
    ctx.must(['systemctl', 'enable', '--now', unit])


def check_firewall_unit(ctx: Context) -> Status:
    return check_installed_unit(ctx, [ctx.repo_dir / FIREWALL_UNIT], FIREWALL_UNIT)


def apply_firewall_unit(ctx: Context) -> None:
    apply_installed_unit(ctx, [ctx.repo_dir / FIREWALL_UNIT], FIREWALL_UNIT)


# --- A4.7a the release proof -----------------------------------------------------------------------------------------
def release_config_path(ctx: Context) -> Path:
    return ctx.paths.config_root / f'{ctx.environment}.env'


def proof_setting(ctx: Context, key: str) -> str | None:
    config = ctx.config()
    return (config or {}).get(key) or None


def proof_dir_path(ctx: Context) -> Path | None:
    value = proof_setting(ctx, PROOF_DIR_KEY)
    return Path(value) if value else None


def proof_key_path(ctx: Context) -> Path | None:
    value = proof_setting(ctx, PROOF_KEY_FILE_KEY)
    return Path(value) if value else None


def proof_public_key_beside(key: Path) -> Path:
    return key.with_name(key.name + PROOF_PUBLIC_KEY_SUFFIX)


def proof_public_key_paths(ctx: Context) -> list[Path]:
    value = proof_setting(ctx, PROOF_PUBLIC_KEY_KEY) or ''
    return [Path(entry.strip()) for entry in value.split(',') if entry.strip()]


def proof_gate_required(ctx: Context) -> bool:
    """An environment whose tag policy is `explicit` (the production policy) releases only with a proof, so its pair is
    required; a `highest` environment may sign without verifying one."""
    policy = (ctx.shared_env() or {}).get(TAG_POLICY_KEY)
    return policy == 'explicit'


def proof_pair_missing(ctx: Context) -> str:
    return (f'set {PROOF_URL_KEY} and {PROOF_PUBLIC_KEY_KEY} in {release_config_path(ctx)}: an environment with '
            f'{TAG_POLICY_KEY}=explicit releases only with the proof its source environment served')


def proof_run(ctx: Context):
    """The command contract of the release's own ``Runner``: a non-zero exit raises ``CommandFailed`` unless ``check``.

    ``proof`` is handed this rather than ``ctx.host.run`` (which always returns the code) so the probe fails exactly
    where a release fails, and so the verifier can ask for the code of a failing key with ``check=False``.
    """
    def run(argv: list[str], env=None, cwd=None, stdin=None, check: bool = True) -> tuple[int, str]:
        code, output = ctx.host.run(argv, env=env, cwd=cwd, stdin=stdin)
        if check and code != 0:
            raise common.CommandFailed(argv, code)
        return code, output
    return run


def check_proof_openssl(ctx: Context) -> Status:
    """A4.7a: this host's openssl signs and verifies Ed25519 (LibreSSL, and an openssl without ``pkeyutl -rawin``, cannot).

    The probe generates a throwaway key and then runs the release's own signer and verifier (``deploy/release/proof.py``)
    on a payload, so it exercises the calls a release makes and a proof check re-runs, never a copy of them of its own
    making. ``pkeyutl -rawin`` signs a message *file*: handed the message on stdin it fails with "unable to determine file
    size for oneshot operation" on a host whose real signing works, which is what this item reported as MISSING.
    """
    run = proof_run(ctx)
    with ctx.host.scratch_dir() as work:
        key, public = (Path(work, name) for name in ('probe.key', 'probe-public.der'))
        try:
            run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(key)])
            key.chmod(PROOF_KEY_MODE)
            if proof.public_key_der(key, public, run=run, private=True) is None:
                return missing('openssl cannot read the probe key it just made: install OpenSSL 3 (A4.7a)')
            # The probe's own files must satisfy the modes the release applies, whatever the caller's umask is: the
            # pinned-public-key check refuses a key any other account could write.
            public.chmod(PROOF_PUBLIC_KEY_MODE)
            signature = json.loads(proof.sign(PROOF_PROBE_PAYLOAD, key, run=run))['signature']
            proof.verify(PROOF_PROBE_PAYLOAD, signature, [public], run=run)
        except proof.ProofError as error:
            # The reason code only: a proof error's detail can name the scratch file the caller must never see.
            return missing(f'openssl signed the probe but the proof check refused it ({error.reason}): '
                           'install OpenSSL 3 (A4.7a)')
        except (common.CommandFailed, ItemError, OSError, ValueError):
            return missing('openssl cannot sign and verify Ed25519: install OpenSSL 3 (A4.7a)')
    return OK


def check_proof_dir(ctx: Context) -> Status:
    """A4.7a: the directory the release publishes into is the one the proxy mounts, mode 0755 and owned by root."""
    if ctx.config() is None:
        return NEEDS_CONFIG
    directory = proof_dir_path(ctx)
    if directory is None:
        return missing(f'set {PROOF_DIR_KEY} in both {release_config_path(ctx)} and the shared env file (A4.7a): '
                       'the release writes the proof there and the proxy mounts it')
    shared = ctx.shared_env()
    if shared is None:
        return missing(f'the shared env file does not exist: set {PROOF_DIR_KEY} in both {release_config_path(ctx)} '
                       'and the shared env file (A4.7a)')
    named = shared.get(PROOF_DIR_KEY)
    if not named:
        return missing(f'{PROOF_DIR_KEY} is absent from the shared env file: set it to {directory} in both '
                       f'{release_config_path(ctx)} and the shared env file (the proxy mounts the shared one) (A4.7a)')
    if named != str(directory):
        return missing(f'the shared env file names {named} as {PROOF_DIR_KEY} and {release_config_path(ctx)} writes to '
                       f'{directory}: the proxy mounts the shared one, so both must name the same directory')
    info = inspect(ctx.host, directory, DIRECTORY)
    if info is None:
        return missing(f'{directory} absent')
    if (stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid) != (PROOF_DIR_MODE, ROOT_UID, ROOT_UID):
        return missing(f'{directory} is {shape(info)}, expected {PROOF_DIR_MODE:04o} {ROOT_UID}:{ROOT_UID}')
    return OK


def apply_proof_dir(ctx: Context) -> None:
    directory = proof_dir_path(ctx)
    shared = ctx.shared_env()
    if directory is None or shared is None or shared.get(PROOF_DIR_KEY) != str(directory):
        return  # the recheck reports what is still missing
    if inspect(ctx.host, directory.parent, DIRECTORY) is None:
        return  # the recheck reports what is still missing
    if inspect(ctx.host, directory, DIRECTORY) is None:
        ctx.host.make_dir(directory, PROOF_DIR_MODE, ROOT_UID, ROOT_UID)


def check_proof_key(ctx: Context) -> Status:
    """A4.7a: the signing key and the ``.pub`` beside it are present with their modes and hold one key.

    The two are compared as DER, which names the key and not the text it is stored in, so a ``.pub`` saved with another
    line ending or as DER is still the same key.
    """
    if ctx.config() is None:
        return NEEDS_CONFIG
    key = proof_key_path(ctx)
    if key is None:
        return missing(f'set {PROOF_KEY_FILE_KEY} in {release_config_path(ctx)} (A4.7a): every environment signs what it serves')
    public = proof_public_key_beside(key)
    problems = []
    for path, mode in ((key, PROOF_KEY_MODE), (public, PROOF_PUBLIC_KEY_MODE)):
        info = inspect(ctx.host, path, REGULAR_FILE)
        if info is None:
            problems.append(f'{path} absent')
        elif (stat.S_IMODE(info.st_mode), info.st_uid) != (mode, ROOT_UID):
            problems.append(f'{path} is {shape(info)}, expected {mode:04o} {ROOT_UID}')
    if problems:
        return missing('; '.join(problems))
    with ctx.host.scratch_dir() as work:
        read = ctx.host.read_bytes
        derived = proof.public_key_der(key, Path(work, 'derived.der'), run=ctx.host.run, private=True, read_bytes=read)
        if derived is None:
            return missing(f'{key} cannot be read as a private key by openssl')
        if derived != proof.public_key_der(public, Path(work, 'public.der'), run=ctx.host.run, read_bytes=read):
            return missing(f'{public} does not match {key}')
    return OK


def apply_proof_key(ctx: Context) -> None:
    """Generates what is missing and nothing else: an existing key (and its ``.pub``) is never replaced.

    If the private key is missing while a ``.pub`` already sits beside it, nothing is generated: minting a new key
    would silently mismatch the stale ``.pub`` that another environment may already pin.
    """
    key = proof_key_path(ctx)
    if key is None or inspect(ctx.host, key.parent, DIRECTORY) is None:
        return  # the recheck reports what is still missing
    public = proof_public_key_beside(key)
    key_info = inspect(ctx.host, key, REGULAR_FILE)
    public_info = inspect(ctx.host, public, REGULAR_FILE)
    if key_info is None and public_info is not None:
        return  # never generate a new private key beside an existing .pub; the recheck reports the missing key
    if key_info is None:
        ctx.must(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(key)])
        ctx.host.chmod(key, PROOF_KEY_MODE)
    if public_info is None:
        ctx.must(['openssl', 'pkey', '-in', str(key), '-pubout', '-out', str(public)])
        ctx.host.chmod(public, PROOF_PUBLIC_KEY_MODE)


def _is_own_public_key(ctx: Context, path: Path, own_pub: Path, own_der: bytes | None, path_info, work: Path) -> bool:
    """Whether ``path`` resolves to, shares an inode with, or holds the same key as this environment's own signing key.

    The cheap identity checks come first, before any openssl call. The key itself is then compared as DER derived from
    the private key, so an extra trailing newline, CRLF line endings or a DER file instead of PEM cannot pass for another
    environment's key, and the ``.pub`` beside the private key does not have to exist for the refusal to fire.
    """
    if ctx.host.realpath(path) == ctx.host.realpath(own_pub):
        return True
    if path_info is None:
        return False
    own_info = ctx.host.lstat(own_pub)
    if own_info is not None and stat.S_ISREG(own_info.st_mode):
        p_ino, o_ino = getattr(path_info, 'st_ino', 0), getattr(own_info, 'st_ino', 0)
        p_dev, o_dev = getattr(path_info, 'st_dev', 0), getattr(own_info, 'st_dev', 0)
        if p_ino and o_ino and (p_dev, p_ino) == (o_dev, o_ino):
            return True
    if own_der is None:
        return False
    pinned = proof.public_key_der(path, Path(work, 'pinned.der'), run=ctx.host.run, read_bytes=ctx.host.read_bytes)
    return pinned is not None and pinned == own_der


def check_proof_public_key(ctx: Context) -> Status:
    """A4.7a: the pinned key files of the environment whose proof this one requires exist and nothing may write them.
    An `explicit` environment has no ungated state, so a missing pair is MISSING here too."""
    if ctx.config() is None:
        return NEEDS_CONFIG
    entries = proof_public_key_paths(ctx)
    if bool(proof_setting(ctx, PROOF_URL_KEY)) != bool(entries):
        return missing(f'{PROOF_URL_KEY} and {PROOF_PUBLIC_KEY_KEY} are set together or not at all (A4.7a)')
    if not entries:
        return missing(f'{proof_pair_missing(ctx)} (A4.7a)') if proof_gate_required(ctx) else OK
    own_key = proof_key_path(ctx)
    own_pub = proof_public_key_beside(own_key) if own_key is not None else None
    problems = []
    with ctx.host.scratch_dir() as work:
        own_der = None
        if own_key is not None and inspect(ctx.host, own_key, REGULAR_FILE) is not None:
            own_der = proof.public_key_der(own_key, Path(work, 'own.der'), run=ctx.host.run, private=True,
                                           read_bytes=ctx.host.read_bytes)
            if own_der is None:
                problems.append(f'{own_key} cannot be read as a private key by openssl: no pinned key can be shown not '
                                f'to be this environment\'s own (A4.7a)')
        for path in entries:
            info = inspect(ctx.host, path, REGULAR_FILE)
            if own_pub is not None and _is_own_public_key(ctx, path, own_pub, own_der, info, work):
                problems.append(f'{path} is this environment\'s own signing public key ({own_key}): '
                                f'pin the source environment\'s {PROOF_PUBLIC_KEY_SUFFIX} instead')
            elif info is None:
                problems.append(f'{path} absent: copy the signing environment\'s {PROOF_PUBLIC_KEY_SUFFIX} there, '
                                f'mode {PROOF_PUBLIC_KEY_MODE:04o} {ROOT_UID}')
            elif info.st_uid != ROOT_UID or stat.S_IMODE(info.st_mode) & 0o022:
                problems.append(f'{path} is {shape(info)}, expected {PROOF_PUBLIC_KEY_MODE:04o} {ROOT_UID}')
    return missing('; '.join(problems)) if problems else OK


def parse_proof_probe(output: str) -> tuple[str | None, str | None]:
    """(HTTP status code, value of ``PROOF_ROUTE_HEADER``) from ``curl -D - -o /dev/null`` output."""
    status: str | None = None
    marker: str | None = None
    wanted = PROOF_ROUTE_HEADER.lower()
    for raw in output.splitlines():
        line = raw.rstrip('\r')
        if status is None:
            found = STATUS_LINE.match(line)
            if found:
                status = found.group(1)
            continue
        if not line:
            break
        name, sep, value = line.partition(':')
        if sep and name.strip().lower() == wanted:
            marker = value.strip()
    return status, marker


def check_proof_egress(ctx: Context) -> Status:
    """A8.2c: the proof URL answers 404 with ``PROOF_ROUTE_HEADER`` for a commit no release served, proving both the
    transport and the Caddy release-proof route. Messages name the config key and never the URL."""
    if ctx.config() is None:
        return NEEDS_CONFIG
    url = proof_setting(ctx, PROOF_URL_KEY)
    if url is None:
        return missing(f'{proof_pair_missing(ctx)} (A8.2c)') if proof_gate_required(ctx) else OK
    if not url.startswith('https://') or not url.endswith('/'):
        return missing(f'{PROOF_URL_KEY} must be an HTTPS URL ending in / (A4.7a)')
    probe = f'{url}{PROOF_PROBE_COMMIT}.json'
    # An absent proof is still a request to the edge: no proxy of this host may answer it, and only HTTPS may be spoken.
    code, output = ctx.host.run(['curl', '-sS', '--noproxy', '*', '--proto', '=https', '--max-time', PROOF_PROBE_SECONDS,
                                 '-D', '-', '-o', '/dev/null', probe])
    if code != 0:
        return missing(f'{PROOF_URL_KEY} is unreachable (DNS, TLS or the edge route): '
                       f'the absent proof must answer 404 with {PROOF_ROUTE_HEADER}: {PROOF_ROUTE_HEADER_VALUE} (A8.2c)')
    status, marker = parse_proof_probe(output)
    if status != '404':
        return missing(f'the absent proof at {PROOF_URL_KEY} answered {status or "nothing"}, '
                       f'not the 404 with {PROOF_ROUTE_HEADER}: {PROOF_ROUTE_HEADER_VALUE} it must get (A8.2c)')
    if marker != PROOF_ROUTE_HEADER_VALUE:
        return missing(f'the absent proof at {PROOF_URL_KEY} answered 404 without '
                       f'{PROOF_ROUTE_HEADER}: {PROOF_ROUTE_HEADER_VALUE} (missing release-proof route or wrong host) (A8.2c)')
    return OK


# --- A5 read credential ----------------------------------------------------------------------------------------------
def credential_path(ctx: Context) -> Path:
    return ctx.paths.config_root / CREDENTIAL_FILE


def credential_values(ctx: Context) -> tuple[dict | None, str]:
    path = credential_path(ctx)
    info = inspect(ctx.host, path, REGULAR_FILE)
    if info is None:
        return None, f'{path} does not exist'
    if stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE or info.st_uid != ROOT_UID:
        return None, f'{path} must be mode 0600 and owned by root'
    values = ctx.host.read_env(path)
    absent = [key for key in CREDENTIAL_KEYS if not values.get(key)]
    return (None, f'{path} lacks {", ".join(absent)}') if absent else (values, '')


def check_credential_file(ctx: Context) -> Status:
    values, problem = credential_values(ctx)
    return OK if values is not None else missing(problem)


def check_credential_access(ctx: Context) -> Status:
    values, problem = credential_values(ctx)
    if values is None:
        return missing(problem)
    problem = registry_scope_problem(ctx, values)
    if problem:
        return missing(problem)
    token = values.get(GITHUB_TOKEN_VAR)
    git = ['git', '-c', f'credential.helper={CREDENTIAL_HELPER}'] if token else ['git']
    env = {'GIT_TERMINAL_PROMPT': '0', **({GITHUB_TOKEN_VAR: token} if token else {})}
    code, output = ctx.host.run([*git, 'ls-remote', '--tags', REPOSITORY_URL, RELEASE_TAG_PATTERN], env=env)
    if code != 0:
        return missing('the credential cannot read the repository')
    refs = parse_listing(output)
    tag = highest_release_tag(refs)
    if tag is None:
        return missing('no release document exists yet: the first release must be published (A8.1) before the registry read can be checked')
    problem = registry_read_problem(ctx, values, tag, refs[f'refs/tags/{tag}'])
    if problem:
        return missing(problem)
    return git_write_problem(ctx, git, env) if token else OK


def git_write_problem(ctx: Context, git: list[str], env: dict) -> Status:
    """A5.2: the source token cannot push. Only a refusal for lack of permission proves it."""
    checkout = str(ctx.paths.current)
    code, output = ctx.host.run(['git', '-C', checkout, 'rev-parse', 'HEAD'])
    if code != 0 or not COMMIT_ID.match(output.strip()):
        return missing(f'{checkout} is not a git checkout yet, so the write probe cannot run')
    code, output = ctx.host.run([*git, 'push', '--dry-run', REPOSITORY_URL, PROBE_REF], env=env, cwd=checkout)
    if code == 0:
        return missing('the credential can write to the repository: replace it with a read-only token')
    if not any(marker in output for marker in WRITE_REFUSED_MARKERS):
        raise ItemError('write probe inconclusive')  # a network or git failure proves nothing about the token
    return OK


def registry_scope_problem(ctx: Context, values: dict) -> str:
    """A5.2: the registry token lists ``read:packages`` only (the scope header of a classic token, no write attempt)."""
    status, headers = ctx.host.https_headers(SCOPES_URL, values[TOKEN_VAR])
    if status != 200:
        return 'api.github.com does not accept the registry token'
    if SCOPES_HEADER not in headers:
        return f'api.github.com shows no {SCOPES_HEADER} for the registry token, so a missing write scope cannot be shown'
    scopes = {scope.strip() for scope in headers[SCOPES_HEADER].split(',') if scope.strip()}
    return '' if scopes == READ_ONLY_SCOPES else 'the registry token has scopes beyond read:packages: replace it with a read-only token'


def registry_read_problem(ctx: Context, values: dict, tag: str, commit: str) -> str:
    """A5.2: the token reads one release document of the private registry. It goes to docker on stdin, into a throwaway config."""
    image = f'{IMAGE_REGISTRY}/{RELEASE_IMAGE}:{commit}'
    with ctx.host.scratch_dir() as scratch:
        env = {'DOCKER_CONFIG': scratch}
        login = ['docker', 'login', REGISTRY_HOST, '--username', values[USER_VAR], '--password-stdin']
        if ctx.host.run(login, env=env, stdin=values[TOKEN_VAR] + '\n')[0] != 0:
            return f'the credential cannot log in to {REGISTRY_HOST}'
        if ctx.host.run(['docker', 'manifest', 'inspect', image], env=env)[0] != 0:
            return f'cannot read {image}: either the release document of {tag} is not published yet or the token cannot read the registry'
    return ''


# --- A6.1 shared worker unit -----------------------------------------------------------------------------------------
def worker_unit_source(ctx: Context) -> Path:
    return ctx.repo_dir.parent / 'control-plane' / SHARED_WORKER_UNIT


def worker_unit_fence_problem(run: Callable[[list[str]], tuple[int, str]], state_root: Path) -> str:
    """Check the manager's effective settings (including drop-ins), not the fragment on disk."""
    code, output = run(['systemctl', 'show', '--property=LoadState,NeedDaemonReload,RequiresMountsFor', SHARED_WORKER_UNIT])
    values = dict(line.split('=', 1) for line in output.splitlines() if '=' in line)
    if code or values.get('LoadState') != 'loaded':
        return f'systemd has not loaded {SHARED_WORKER_UNIT}'
    if values.get('NeedDaemonReload') != 'no':
        return f'{SHARED_WORKER_UNIT} needs systemctl daemon-reload after reviewing the unit and its drop-ins'
    # systemctl show does not expose the Conditions array. The manager's D-Bus property includes trigger and negation flags.
    manager = 'org.freedesktop.systemd1'
    unit_path = f'/org/freedesktop/systemd1/unit/{SHARED_WORKER_UNIT.replace("-", "_2d").replace(".", "_2e")}'
    code, output = run(['busctl', '--json=short', 'get-property', manager, unit_path, f'{manager}.Unit', 'Conditions'])
    try:
        conditions = json.loads(output) if code == 0 else None
    except json.JSONDecodeError:
        conditions = None
    permit = state_root / 'worker-permit'
    if not isinstance(conditions, dict) or conditions.get('type') != 'a(sbbsi)' or not isinstance(conditions.get('data'), list):
        return f'cannot read loaded Conditions for {SHARED_WORKER_UNIT} from systemd'
    if not any(isinstance(row, list) and len(row) == 5 and row[0] == 'ConditionPathExists'
               and row[1] is False and row[2] is False and row[3] == str(permit) for row in conditions['data']):
        return f'loaded {SHARED_WORKER_UNIT} lacks mandatory ConditionPathExists={permit}'
    if str(state_root) not in values.get('RequiresMountsFor', '').split():
        return f'loaded {SHARED_WORKER_UNIT} lacks RequiresMountsFor={state_root}'
    return ''


def check_worker_unit(ctx: Context) -> Status:
    path = SYSTEMD_DIR / SHARED_WORKER_UNIT
    if inspect(ctx.host, path, REGULAR_FILE) is None:
        return missing(f'{path} is not installed')
    problem = worker_unit_fence_problem(ctx.host.run, ctx.paths.state_root)
    if problem:
        return missing(f'{problem}; review the installed unit and its drop-ins by hand')
    return enabled_unit(ctx, SHARED_WORKER_UNIT)


def apply_worker_unit(ctx: Context) -> None:
    path = SYSTEMD_DIR / SHARED_WORKER_UNIT
    if inspect(ctx.host, path, REGULAR_FILE) is None:
        ctx.host.write_new(path, worker_unit_source(ctx).read_text(encoding='utf-8'), UNIT_FILE_MODE)
        ctx.must(['systemctl', 'daemon-reload'])
    if not worker_unit_fence_problem(ctx.host.run, ctx.paths.state_root):
        # Do not reload or start an existing unit. The release starts it after publishing the permit.
        ctx.must(['systemctl', 'enable', '--no-reload', SHARED_WORKER_UNIT])


# --- A4.10, A6.1d to A6.6 readiness gates: alert channel, timers, effect boundary, backup units ----------------------
def check_alert_channel(ctx: Context) -> Status:
    """A4.10: the release config holds one complete channel, by the rules of ``deploy/alerts.py`` (its refusals name keys only)."""
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    try:
        channels = alerts.AlertConfig.from_environment(config)
    except alerts.AlertError as error:
        return missing(str(error))
    if channels.email is None and channels.telegram is None:
        return missing('; '.join(f'{state.channel}: {state.reason}' for state in channels.states))
    return OK


def timer_item(unit: str) -> Item:
    return Item(f'timer-{unit.removeprefix("liwan-").removesuffix(".timer")}', lambda ctx: running_unit(ctx, unit),
                f'install {unit} from deploy/control-plane/ and enable it with systemctl enable --now (A6.4 to A6.6)')


def loaded_properties(ctx: Context, unit: str, *properties: str) -> dict[str, str] | None:
    """The manager's effective values (drop-ins included) of ``properties``, or None when it has not loaded the unit."""
    code, output = ctx.host.run(['systemctl', 'show', f'--property=LoadState,{",".join(properties)}', unit])
    values: dict[str, str] = {}
    for key, value in (line.split('=', 1) for line in output.splitlines() if '=' in line):
        # A list property (TimersCalendar) repeats its key, one line per entry.
        values[key] = f'{values[key]}\n{value}' if key in values else value
    return values if code == 0 and values.get('LoadState') == 'loaded' else None


def snapshot_prune_units(ctx: Context) -> tuple[list[Path], str]:
    """The two template files in the checkout, and the timer instance of this environment."""
    return ([ctx.repo_dir.parent / 'control-plane' / name for name in SNAPSHOT_PRUNE_UNITS],
            f'liwan-snapshot-prune@{ctx.environment}.timer')


def check_snapshot_prune(ctx: Context) -> Status:
    return NEEDS_CONFIG if ctx.config() is None else check_installed_unit(ctx, *snapshot_prune_units(ctx))


def apply_snapshot_prune(ctx: Context) -> None:
    """Not before the release config exists: the unit reads it, and the ``directories`` item must make the state directories first."""
    if ctx.config() is not None:
        apply_installed_unit(ctx, *snapshot_prune_units(ctx))


def gate_scope_problem(ctx: Context, unit: str, scope_args: list[str]) -> str:
    template = unit.replace(BRINGUP_INSTANCE, '@')
    values = loaded_properties(ctx, unit, 'ExecStart')
    if values is None:
        return f'systemd has not loaded {template}'
    commands = EXEC_ARGV.findall(values.get('ExecStart', ''))
    if len(commands) != 1 or commands[0].split()[-2:] != scope_args:
        return f'the loaded {template} does not run the gate with {" ".join(scope_args)}'
    return ''


def network_secret_problems(ctx: Context) -> list[str]:
    """The gate with docker and the control-plane worker never hold the secrets of the two network purges; those belong to
    ``effect-network.env`` alone (the gate itself refuses to run when it holds one)."""
    problems = []
    for path in (EFFECT_ENV_FILE, SHARED_WORKER_ENV_FILE):
        if inspect(ctx.host, path, REGULAR_FILE) is None:
            continue
        values = ctx.host.read_env(path)
        named = [key for key in NETWORK_ONLY_ENV if values.get(key)]
        if named:
            problems.append(f'{path} names {", ".join(named)}: only {EFFECT_NETWORK_ENV_FILE} may')
    return problems


def check_effect_gate_scope(ctx: Context) -> Status:
    """A6.1, A6.1d: the docker gate runs with ``--scope local`` and no env file it reads carries a network secret."""
    scope_problem = gate_scope_problem(ctx, EFFECT_UNIT, EFFECT_LOCAL_SCOPE_ARGS)
    problems = [problem for problem in (scope_problem,) if problem] + network_secret_problems(ctx)
    return missing('; '.join(problems)) if problems else OK


def check_effect_network_socket(ctx: Context) -> Status:
    return running_unit(ctx, EFFECT_NETWORK_SOCKET)


def runtime_directory_problem(ctx: Context, unit: str) -> str:
    values = loaded_properties(ctx, unit, *BACKUP_LOCK_RUNTIME)
    if values is None:
        return f'systemd has not loaded {unit}'
    wrong = [f'{key}={value}' for key, value in BACKUP_LOCK_RUNTIME.items() if values.get(key) != value]
    return f'loaded {unit} lacks {", ".join(wrong)}' if wrong else ''


def check_tenant_backup_unit(ctx: Context) -> Status:
    """A6.4: the loaded unit keeps the backup lock directory the release reads."""
    problem = runtime_directory_problem(ctx, TENANT_BACKUP_UNIT)
    return missing(problem) if problem else OK


def timer_cadence(ctx: Context, timer: str) -> Status:
    """The loaded calendar of a capture timer, drop-ins included, keeps the RPO (``deploy/backup/cadence.py``)."""
    values = loaded_properties(ctx, timer, 'TimersCalendar')
    if values is None:
        return missing(f'systemd has not loaded {timer}')
    # The property, not `systemctl cat`: a drop-in's reset is already applied to it.
    entries = values.get('TimersCalendar', '').splitlines()
    # An entry of another shape goes through whole, so the rule refuses it by name.
    problem = cadence_problem([found[1] if (found := TIMER_CALENDAR.search(entry)) else entry for entry in entries])
    return missing(f'loaded {timer}: {problem}') if problem else OK


def check_tenant_backup_now(ctx: Context) -> Status:
    """A6.4b: the socket listens, and its loaded unit runs the backup scope and locks in the directory of the scheduled backup."""
    problems = [problem for problem in (running_unit(ctx, TENANT_BACKUP_NOW_SOCKET).detail,
                                        gate_scope_problem(ctx, TENANT_BACKUP_NOW_UNIT, BACKUP_SCOPE_ARGS),
                                        runtime_directory_problem(ctx, TENANT_BACKUP_NOW_UNIT)) if problem]
    return missing('; '.join(problems)) if problems else OK


def control_backup_state_problem(ctx: Context) -> str:
    """The daily schedule state must survive a run: its directory (the setting, else the work root plus ``.state``, as
    ``python3 -B -m deploy.backup.schedule control`` reads them) lies inside the unit's StateDirectory, the private location for control-plane schedule state."""
    if inspect(ctx.host, CONTROL_BACKUP_ENV_FILE, REGULAR_FILE) is None:
        return f'{CONTROL_BACKUP_ENV_FILE} does not exist'
    values = ctx.host.read_env(CONTROL_BACKUP_ENV_FILE)
    work_root = values.get(CONTROL_BACKUP_WORK_KEY, '').rstrip('/')
    state = values.get(CONTROL_BACKUP_STATE_KEY) or (work_root + CONTROL_BACKUP_STATE_SUFFIX if work_root else '')
    if not state:
        return f'{CONTROL_BACKUP_ENV_FILE} names neither {CONTROL_BACKUP_STATE_KEY} nor {CONTROL_BACKUP_WORK_KEY}'
    if not Path(os.path.normpath(state)).is_relative_to(CONTROL_BACKUP_STATE_ROOT):
        return f'the daily-owed marker directory is outside {CONTROL_BACKUP_STATE_ROOT}, the StateDirectory of the unit'
    return ''


def check_control_backup_unit(ctx: Context) -> Status:
    """A6.5: the lock directory of the loaded unit and the state directory of its marker."""
    problems = [problem for problem in (runtime_directory_problem(ctx, CONTROL_BACKUP_UNIT), control_backup_state_problem(ctx))
                if problem]
    return missing('; '.join(problems)) if problems else OK


def backup_destination_problem(values: dict[str, str], store_key: str) -> str:
    """The configured hosted destination, never a live storage or recovery claim. Local drill stores do not read S3."""
    if root := values.get(store_key):
        if (not Path(root).is_absolute() or root.startswith('//') or '..' in Path(root).parts
                or '\\' in root or any(ord(character) < 32 for character in root)):
            return f'{store_key} must name an absolute local drill directory without traversal'
        return ''
    absent = [key for key in BACKUP_DESTINATION_KEYS if not values.get(key, '').strip()]
    if absent:
        return f'set {", ".join(absent)}'
    problems = []
    if values[BACKUP_REGION_KEY].strip() != BACKUP_REGION:
        problems.append(f'{BACKUP_REGION_KEY} must name the approved Riyadh region')
    endpoint = values[BACKUP_ENDPOINT_KEY].strip()
    try:
        parsed = urllib.parse.urlsplit(endpoint)
        host = parsed.hostname or ''
        canonical = (f'https://{host}', f'https://{host}/')
        valid_endpoint = BACKUP_ENDPOINT_HOST.fullmatch(host) is not None and endpoint in canonical
    except ValueError:
        valid_endpoint = False
    if not valid_endpoint:
        problems.append(f'{BACKUP_ENDPOINT_KEY} must be a canonical HTTPS OCI compatibility endpoint in Riyadh')
    bucket = values[BACKUP_BUCKET_KEY].strip()
    if BACKUP_BUCKET_NAME.fullmatch(bucket) is None or bucket in ('.', '..'):
        problems.append(f'{BACKUP_BUCKET_KEY} must be a bucket name')
    return '; '.join(problems)


def backup_destination_env(ctx: Context, path: Path, *, optional: bool = False) -> tuple[dict[str, str] | None, str]:
    """Use the existing no-follow env reader only after its root/private-file checks. Diagnostics carry no file values."""
    try:
        info = inspect(ctx.host, path, REGULAR_FILE)
        if info is None:
            return ({}, '') if optional else (None, 'configuration file is absent')
        if stat.S_IMODE(info.st_mode) != PRIVATE_FILE_MODE or info.st_uid != ROOT_UID:
            return None, 'configuration file must be mode 0600 and owned by root'
        return ctx.host.read_env(path), ''
    except (ItemError, OSError):
        return None, 'configuration file cannot be read as a private regular file'


def check_backup_destination(ctx: Context) -> Status:
    """Read-only A4.4d audit of the ordinary co-located hosted roles; no command, provider request or credential use.

    The on-demand backup uses tenant-backup.env too. The optional network purge inherits effect.env and then
    effect-network.env; audit that effective destination only when it is configured, without requiring that role.
    """
    try:
        if ctx.config() is None:
            return NEEDS_CONFIG
    except (ItemError, OSError):
        return missing('release backup: configuration file cannot be read as a private regular file')
    problems = []
    local_roles = []
    sources = ((release_config_path(ctx), 'release backup', 'LIWAN_RELEASE_BACKUP_STORE_ROOT'),
               (TENANT_BACKUP_ENV_FILE, 'scheduled tenant backup', 'LIWAN_TENANT_BACKUP_STORE_ROOT'),
               (CONTROL_BACKUP_ENV_FILE, 'scheduled control backup', 'LIWAN_CONTROL_BACKUP_STORE_ROOT'))
    for path, role, store_key in sources:
        values, problem = backup_destination_env(ctx, path)
        if values is not None:
            problem = backup_destination_problem(values, store_key)
        if problem:
            problems.append(f'{role}: {problem}')
        elif values.get(store_key):
            local_roles.append(role)
    purge = {}
    for path in (EFFECT_ENV_FILE, EFFECT_NETWORK_ENV_FILE):
        values, problem = backup_destination_env(ctx, path, optional=True)
        if problem:
            problems.append(f'off-site purge: {problem}')
        else:
            purge.update(values)
    if any(purge.get(key) for key in (*BACKUP_DESTINATION_KEYS, OFFSITE_STORE_KEY, 'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY',
                                     'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY')):
        if problem := backup_destination_problem(purge, OFFSITE_STORE_KEY):
            problems.append(f'off-site purge: {problem}')
        elif purge.get(OFFSITE_STORE_KEY):
            local_roles.append('off-site purge')
    if problems:
        return missing('; '.join(problems))
    local_note = f'; local drill store selected for {", ".join(local_roles)}; residency not checked' if local_roles else ''
    return Status(True, f'configuration only{local_note}; no upload or restore verified')


def registry_tenant_bindings(ctx: Context, registry: Path) -> list[tuple[str, str]]:
    """The id and database of every tenant the registry still binds, the list the scheduled backup walks."""
    code, output = ctx.host.run(['node', str(cli.REGISTRY_RESOLVER), '--list', str(registry)])
    unreadable = ItemError(f'cannot read the tenants of {registry}: the registry is unreadable or names an invalid tenant')
    if code != 0:
        raise unreadable
    try:
        bindings = [(require_tenant(row['tenantId']), row['database']) for row in json.loads(output)]
        # A tenant bound to the maintenance database would be opened with the admin role (`session_role`).
        if not all(IDENTIFIER.fullmatch(database) and database != MAINTENANCE_DATABASE for _, database in bindings):
            raise unreadable
    except (ValueError, KeyError, TypeError, BackupError):
        raise unreadable from None
    return bindings


def tenant_database_answer(ctx: Context, database: str, sql: str) -> bool:
    """One true-or-false question to a tenant database, asked as the role ``session_role`` gives it, never the admin."""
    project = ctx.config()['LIWAN_RELEASE_PROJECT']
    code, output = ctx.host.run(['docker', 'exec', f'{project}-db-1', 'psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1',
                                 '-U', session_role(database), '-d', database, '-tAc', TENANT_SEARCH_PATH_SQL + sql])
    if code != 0 or output.strip() not in ('t', 'f'):
        raise ItemError(f'cannot read the tenant database {database}')
    return output.strip() == 't'


def keeps_object_storage(ctx: Context, database: str) -> bool:
    """A provisioned storage record, or an attachment whose bytes are outside the filestore."""
    if tenant_database_answer(ctx, database, STORAGE_TABLE_SQL) and tenant_database_answer(ctx, database, STORAGE_RECORD_SQL):
        return True
    return tenant_database_answer(ctx, database, EXTERNAL_ATTACHMENT_SQL)


def storage_binding_problem(tenant: str, database: str, environ: dict[str, str]) -> str:
    """Why a capture or a restore would refuse this tenant with the environment of one env file: empty when neither would.
    The file is read by the backup's own loader, whose refusals can echo a name from it, so none is repeated."""
    if not environ.get(BACKUP_STORAGE_KEY):
        return f'{BACKUP_STORAGE_KEY} is not set'
    try:
        binding = tenant_storage(tenant, database, environ)
    except BackupError:
        return 'the storage config is unreadable or malformed'
    if binding is None:
        return 'no binding for the tenant'
    return '' if binding.original is not None else 'the binding has source but no original'


def storage_binding_problems(ctx: Context, tenants: list[tuple[str, str]]) -> list[str]:
    """Both places a capture reads the variable from: the release config and the env file of the scheduled tenant backup."""
    problems = []
    for path in (release_config_path(ctx), TENANT_BACKUP_ENV_FILE):
        if inspect(ctx.host, path, REGULAR_FILE) is None:
            problems.append(f'{path} does not exist')
            continue
        environ = ctx.host.read_env(path)
        for tenant, database in tenants:
            if problem := storage_binding_problem(tenant, database, environ):
                problems.append(f'tenant {tenant}, {path}: {problem}')
    return problems


def check_tenant_backup_storage(ctx: Context) -> Status:
    """A6.4: every tenant that keeps files on object storage has a binding its backup and its restore can use."""
    values, status = shared_values(ctx, 'LIWAN_TENANT_REGISTRY_DIR')
    if values is None:
        return status
    registry = Path(values[0]) / 'registry.json'
    bindings = [] if inspect(ctx.host, registry, REGULAR_FILE) is None else registry_tenant_bindings(ctx, registry)
    tenants = [(tenant, database) for tenant, database in bindings if keeps_object_storage(ctx, database)]
    if not tenants:
        return Status(True, 'no tenant keeps files on object storage')
    problems = storage_binding_problems(ctx, tenants)
    return missing('; '.join(problems)) if problems else OK


def pgpass_fields(line: str) -> list[str | None] | None:
    """Host, port, database and user of a pgpass line as libpq reads them (``\\`` escapes), never the password; a field is
    None when it is the unescaped ``*``. None for a comment or a line that has no password field."""
    if line.startswith('#'):
        return None
    fields, position = [], 0
    while len(fields) < 4:
        found = PGPASS_FIELD.match(line, position)
        if found is None:
            return None
        fields.append(None if found[1] == '*' else re.sub(r'\\(.)', r'\1', found[1]))
        position = found.end()
    return fields


def pgpass_covers(text: str, wanted: list[str]) -> bool:
    return any(fields is not None and all(field in (None, value) for field, value in zip(fields, wanted))
               for fields in map(pgpass_fields, text.splitlines()))


def check_control_backup_pgpass(ctx: Context) -> Status:
    """A6.5: the capture reads the database size in the maintenance database and then dumps the control database, so the
    pgpass file needs a line for each. libpq ignores a file that group or others may read."""
    if inspect(ctx.host, CONTROL_BACKUP_ENV_FILE, REGULAR_FILE) is None:
        return missing(f'{CONTROL_BACKUP_ENV_FILE} does not exist')
    values = ctx.host.read_env(CONTROL_BACKUP_ENV_FILE)
    absent = [key for key in (PGPASS_KEY, CONTROL_BACKUP_DB_KEY) if not values.get(key)]
    if absent:
        return missing(f'{CONTROL_BACKUP_ENV_FILE} names no {", ".join(absent)}')
    pgpass = values[PGPASS_KEY]
    info = inspect(ctx.host, Path(pgpass), REGULAR_FILE)
    if info is None:
        return missing(f'{pgpass} does not exist')
    if stat.S_IMODE(info.st_mode) & 0o077:
        return missing(f'{pgpass} permissions allow group or others')
    if info.st_uid != ROOT_UID:
        return missing(f'{pgpass} is not owned by root, the user of the unit')
    host, port, user = (values.get(key) or values.get(libpq) or default for key, libpq, default in CONTROL_BACKUP_CONNECTION)
    text = ctx.host.read_text(Path(pgpass))
    databases = (('maintenance', MAINTENANCE_DATABASE), ('control', values[CONTROL_BACKUP_DB_KEY]))
    uncovered = [f'the {role} database {name}' for role, name in databases
                 if not pgpass_covers(text, [host, port, name, user])]
    if not uncovered:
        return OK
    return missing(f'{pgpass} has no line for {" and ".join(uncovered)} with the host, port and user of '
                   f'{CONTROL_BACKUP_ENV_FILE}')


# --- A8.2a to A8.7, after the first release --------------------------------------------------------------------------
def shared_values(ctx: Context, *keys: str) -> tuple[list[str] | None, Status]:
    """The values of ``keys`` in the shared env file, or the status that says why they are not there."""
    config = ctx.config()
    if config is None:
        return None, NEEDS_CONFIG
    shared = ctx.shared_env()
    if shared is None:
        return None, missing('the shared env file does not exist')
    absent = [key for key in keys if not shared.get(key)]
    return (None, missing(f'the shared env file lacks {", ".join(absent)}')) if absent else ([shared[k] for k in keys], OK)


def check_shared_file_owners(ctx: Context) -> Status:
    """A8.2a: the shared env file, and the compose file the release rendered from it, keep the shape ``release.py`` gives
    the render (the env file's own owner, group and mode). Both are checked by the one rule of ``shared_file_problem``."""
    try:
        values, status = shared_values(ctx, 'LIWAN_SHARED_COMPOSE_FILE')
    except ItemError as error:  # the shared env file itself is in a shape the release refuses
        return missing(str(error))
    if values is None:
        return status
    worker = ctx.host.user(WORKER_USER)
    if worker is None:
        return missing(f'account {WORKER_USER} does not exist')
    docker = ctx.host.group(DOCKER_GROUP)
    problems = []
    for path in (values[0], ctx.config()['LIWAN_SHARED_ENV_FILE']):
        info = inspect(ctx.host, path, REGULAR_FILE)
        if info is None:
            problems.append(f'{path} does not exist')
        elif problem := shared_file_problem(info, worker, docker):
            problems.append(f'{path} {problem}')
    return missing('; '.join(problems)) if problems else OK


def check_ai_role(ctx: Context) -> Status:
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    project = config['LIWAN_RELEASE_PROJECT']
    query = "select count(*) from pg_roles where rolname='liwan_ai'"
    code, output = ctx.host.run(['docker', 'exec', f'{project}-db-1', 'psql', '-U', POSTGRES_ADMIN_ROLE, '-d', 'postgres', '-tAc', query])
    if code != 0 or output.strip() != '1':
        return missing('role liwan_ai does not exist in the tenant database')
    code, output = ctx.host.run(['docker', 'ps', '--filter', 'name=-ai-1', '--format', '{{.Status}}'])
    healthy = code == 0 and 'Up' in output and 'healthy' in output and 'unhealthy' not in output
    return OK if healthy else missing('the ai container is not up and healthy')


RUNTIME_ROLE_REASONS = tuple(reason for reason, _ in RUNTIME_ROLE_RULES)
PSQL_REFUSAL = re.compile(r'^(?:psql:.*)?ERROR:\s+(\S.*)$', re.MULTILINE)


def published_demos(shared: dict) -> list[str]:
    """The databases of the live 24-hour demos. A demo registry that cannot be trusted names none, so the row then reports them."""
    directory = shared.get('LIWAN_DEMO_REGISTRY_DIR')
    try:
        return demo_state.published_databases(Path(directory) / demo_state.REGISTRY_FILE) if directory else []
    except demo_state.DemoRegistryError:
        return []


def check_runtime_role(ctx: Context) -> Status:
    """A4.4a: ``odoo`` is a plain login role owning no database, with CONNECT on no database the tenant registry does not
    bind (the registry's list, retired tenants included, is read first) and no live 24-hour demo owns; runs as the admin in
    database ``postgres``."""
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    shared = ctx.shared_env()
    registry = Path(shared.get('LIWAN_TENANT_REGISTRY_DIR', '')) / 'registry.json' if shared else None
    if registry is None or not shared.get('LIWAN_TENANT_REGISTRY_DIR'):
        return missing('the shared env file has no LIWAN_TENANT_REGISTRY_DIR, so the bound databases cannot be listed')
    try:
        names = cli.registry_databases(registry, run=ctx.host.run)
    except BackupError:
        return missing(f'cannot read the bound databases of {registry}: the registry is unreadable or names an invalid database')
    sql = runtime_role_assertion_sql(ODOO_RUNTIME_ROLE, names + published_demos(shared)) + ';'
    code, output = ctx.host.run(['docker', 'exec', f'{config["LIWAN_RELEASE_PROJECT"]}-db-1', 'psql', '-U', POSTGRES_ADMIN_ROLE,
                                 '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-c', sql])
    if code == 0:
        return OK
    refusal = PSQL_REFUSAL.search(output)
    reason = f' ({refusal[1].strip()})' if refusal and refusal[1].startswith(RUNTIME_ROLE_REASONS) else ''
    return missing(f'the role {ODOO_RUNTIME_ROLE} is missing, privileged or granted an unbound database, or {POSTGRES_ADMIN_ROLE} cannot be reached{reason}: see A4.4a')


def version_at_least(output: str, floor: tuple[int, int]) -> bool:
    found = POSTGRES_VERSION.search(output)
    return found is not None and (int(found[1]), int(found[2])) >= floor


def check_postgres_floor(ctx: Context) -> Status:
    """A3.4b: the dump client and the pinned server are both 16.4 or later (CVE-2024-7348, the admin ``pg_dump``)."""
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    client = ctx.host.run([config['LIWAN_RELEASE_PG_DUMP'], '--version'])[1]
    code, server = ctx.host.run(['docker', 'exec', f'{config["LIWAN_RELEASE_PROJECT"]}-db-1', 'psql', '-U', POSTGRES_ADMIN_ROLE,
                                 '-d', 'postgres', '-tAc', 'show server_version'])
    if version_at_least(client, MIN_POSTGRES) and code == 0 and version_at_least(server, MIN_POSTGRES):
        return OK
    return missing('pg_dump or the db server is older than 16.4 (A3.4b); do not release')


def check_db_passwords(ctx: Context) -> Status:
    """A4.1: the runtime role and the admin role each have a password, and the two differ (values are never printed)."""
    values, status = shared_values(ctx, 'DB_PASSWORD', 'DB_ADMIN_PASSWORD')
    if values is None:
        return status
    return missing('DB_PASSWORD and DB_ADMIN_PASSWORD must differ') if values[0] == values[1] else OK


def check_ai_usage_key(ctx: Context) -> Status:
    """A4.8: LIWAN_AI_USAGE_KEY is 64 hex characters (the value is never printed)."""
    values, status = shared_values(ctx, 'LIWAN_AI_USAGE_KEY')
    if values is None:
        return status
    return OK if re.fullmatch(r'[0-9a-f]{64}', values[0]) else missing('LIWAN_AI_USAGE_KEY must be 64 hex characters')


def odoo_secret_ring_problem(shared: dict[str, str]) -> str:
    """Validate the keyring as Odoo does, without importing Odoo or revealing a value."""
    raw = shared.get(ODOO_SECRET_KEYS, '').strip()
    current = shared.get(ODOO_SECRET_KEY_ID, '').strip()
    if not raw or not current or raw.startswith(PLACEHOLDER_PREFIX) or current.startswith(PLACEHOLDER_PREFIX):
        return ''  # The required-values check names the empty or placeholder inputs.
    invalid_key = f'{ODOO_SECRET_KEYS} entries must hold URL-safe base64 keys of at least {ODOO_SECRET_MIN_BYTES} bytes'
    ids = set()
    for entry in raw.split(','):
        key_id, _, secret = entry.partition(':')
        key_id = key_id.strip()
        if not ODOO_SECRET_ID_PATTERN.fullmatch(key_id) or key_id in ids:
            return f'{ODOO_SECRET_KEYS} must list id:secret pairs with unique ids matching [a-z0-9_-]{{1,32}}'
        try:
            decoded = base64.b64decode(secret, altchars=b'-_', validate=True)
        except ValueError:
            return invalid_key
        if len(decoded) < ODOO_SECRET_MIN_BYTES or base64.urlsafe_b64encode(decoded).decode() != secret:
            return invalid_key
        ids.add(key_id)
    if current not in ids:
        return f'{ODOO_SECRET_KEY_ID} must name an id in {ODOO_SECRET_KEYS}'
    return ''


def required_value_problem(shared: dict[str, str]) -> str:
    """Every problem of the required values, by name only (a value is never printed)."""
    required = {key: shared.get(key, '').strip() for key in REQUIRED_SHARED_KEYS}
    absent = [key for key, value in required.items() if not value]
    unfilled = [key for key, value in required.items() if value.startswith(PLACEHOLDER_PREFIX)]
    problems = []
    if absent:
        problems.append(f'the shared env file lacks {", ".join(absent)}')
    if unfilled:
        problems.append(f'the shared env file still holds a {PLACEHOLDER_PREFIX} placeholder for {", ".join(unfilled)}')
    if problem := odoo_secret_ring_problem(shared):
        problems.append(problem)
    template = shared.get(AUTHENTICA_TEMPLATE_KEY, '').strip()
    if template and not (template.isascii() and template.isdigit()):
        problems.append(f'{AUTHENTICA_TEMPLATE_KEY} is not the all-digit id of an approved SMS template')
    # Optional as a group. Never print any of the values, even on malformed input.
    if any(shared.get(key, '').strip() for key in TWILIO_VERIFY_FIELDS):
        for key, pattern in TWILIO_VERIFY_FIELDS.items():
            value = shared.get(key, '')
            if value.upper().startswith(PLACEHOLDER_PREFIX) or not re.fullmatch(pattern, value):
                problems.append(f'{key} is missing or invalid for the Twilio Verify fallback')
    state = shared.get(CONTROL_STATE_KEY, '').strip().rstrip('/')
    for key, name in CONTROL_REGISTRY_DIRS.items():
        registry = shared.get(key, '').strip().rstrip('/')
        if state and registry and registry != f'{state}/{name}':
            problems.append(f'{key} is not {CONTROL_STATE_KEY}/{name}')
    return '; '.join(problems)


def check_required_values(ctx: Context) -> Status:
    """A4.16 to A4.25: every operator value of the served stack holds a real one, and the switches of a test installation are
    empty outside staging (the values are never printed)."""
    shared = ctx.shared_env()
    if shared is None:
        return missing('the shared env file does not exist')
    # Compose gives the release process environment and release configuration priority over the shared file.
    config = ctx.config() or {}
    overrides = {**os.environ, **config}
    keys = (ODOO_SECRET_KEYS, ODOO_SECRET_KEY_ID, *TWILIO_VERIFY_FIELDS)
    effective = {**shared, **{key: overrides[key] for key in keys if key in overrides}}
    problems = [required_value_problem(effective)]
    if not TEST_ENVIRONMENTS.fullmatch(ctx.environment):
        problems += [
            f'{key} is set, and only a staging environment {effect}' for key, effect in TEST_ONLY_KEYS.items()
            if any(source.get(key, '').strip() for source in (shared, config, os.environ))
        ]
    problem = '; '.join(filter(None, problems))
    return missing(problem) if problem else OK


def served_commit(ctx: Context, served: Path) -> str | None:
    try:
        record = json.loads(ctx.host.read_text(served))
    except json.JSONDecodeError:
        raise ItemError(f'{served} is not valid JSON') from None
    commit = record.get('commit') if isinstance(record, dict) else None
    return commit if isinstance(commit, str) else None


def current_commit(ctx: Context) -> str | None:
    """The commit named by the release folder that ``current`` links to."""
    info = ctx.host.lstat(ctx.paths.current)
    if info is None or not stat.S_ISLNK(info.st_mode):
        return None
    found = RELEASE_FOLDER.match(Path(ctx.host.readlink(ctx.paths.current)).name)
    return found.group(1) if found else None


def check_release_state(ctx: Context) -> Status:
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    try:
        state = owner_release_state(ctx, config)
    except common.ReleaseError as error:
        if error.reason == 'legacy_state_ambiguous':
            return missing(f'{error.reason}: {error.detail}')
        return missing(f'the pool plan cannot be read: {error.detail}')
    problems = []
    served = state.path / 'served.json'
    if inspect(ctx.host, served, REGULAR_FILE) is None:
        problems.append(f'{served} is absent: no release has been committed')
    elif served_commit(ctx, served) != current_commit(ctx):
        problems.append(f'the served commit in {served} is not the one {ctx.paths.current} points to')
    problems += [f'{state.path / name} exists' for name in ('run.json', 'halted.json')
                 if ctx.host.lstat(state.path / name) is not None]
    if problems:
        return missing('; '.join(problems))
    if state.legacy:
        return Status(True, f'read {served}, the state of this host before pools; the first run moves it into {state.pool}')
    return OK


def shared_port(shared: dict, setting: tuple[str, str]) -> str:
    """The port the release command uses: an absent or empty key means the default."""
    return shared.get(setting[0]) or setting[1]


def check_pg_dump(ctx: Context) -> Status:
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    pgpass = config.get('PGPASSFILE')
    if not pgpass:
        return missing('the release config has no PGPASSFILE')
    _, status = shared_values(ctx)
    if not status.ok:
        return status
    port = shared_port(ctx.shared_env(), TENANT_DB_PORT)
    argv = [config['LIWAN_RELEASE_PG_DUMP'], '-h', config['LIWAN_RELEASE_PG_HOST'], '-p', port, '-U', POSTGRES_ADMIN_ROLE,
            '--schema-only', '-d', 'postgres']
    code, _ = ctx.host.run(argv, env={'PGPASSFILE': pgpass})
    return OK if code == 0 else missing('pg_dump cannot reach the tenant database over loopback')


def listeners(output: str) -> list[tuple[str, str]]:
    """(address, port) of each listening TCP row of ``ss -ltn`` or of the proxy image's busybox ``netstat -ltn``.

    Both tools print the same two columns this reads: the local address fourth, as ``address:port``. They only differ in
    the first column, which ``ss`` fills with the state ``LISTEN`` and busybox ``netstat`` with the protocol ``tcp``, so
    the first column is the row test: the headings and any other family are skipped.
    """
    found = []
    for line in output.splitlines():
        fields = line.split()
        address, separator, port = fields[3].rpartition(':') if len(fields) >= 4 else ('', '', '')
        if separator and LISTENING_ROW.match(fields[0]):
            found.append((address, port))
    return found


def expected_binds(shared: dict) -> dict[str, str]:
    binds = {shared_port(shared, TENANT_DB_PORT): LOOPBACK, shared_port(shared, CONTROL_DB_PORT): LOOPBACK,
             WORKER_EFFECT_PORT: WORKER_EFFECT_ADDRESS}
    if shared.get('LIWAN_EDGE_BIND'):
        binds.update({shared[key]: shared['LIWAN_EDGE_BIND'] for key in ('LIWAN_EDGE_HTTP_PORT', 'LIWAN_EDGE_HTTPS_PORT')
                      if shared.get(key)})
    return binds


def check_listeners(ctx: Context) -> Status:
    _, status = shared_values(ctx)
    if not status.ok:
        return status
    code, output = ctx.host.run(['ss', '-ltn'])
    if code != 0:
        return missing('ss -ltn failed')
    binds = expected_binds(ctx.shared_env())
    wrong = [f'{address}:{port}' for address, port in listeners(output) if port in binds and address != binds[port]]
    return missing(f'listening beyond the expected address: {", ".join(wrong)}') if wrong else OK


def http_status(output: str) -> str | None:
    """The code of the first status line among the first three lines of ``wget --server-response``."""
    for line in output.splitlines()[:3]:
        found = STATUS_LINE.match(line)
        if found:
            return found.group(1)
    return None


def check_restore_route(ctx: Context) -> Status:
    values, status = shared_values(ctx, 'LIWAN_RESTORE_DOMAIN')
    if values is None:
        return status
    project = ctx.config()['LIWAN_RELEASE_PROJECT']
    proxy = f'{project}-proxy-1'
    argv = ['docker', 'exec', proxy, 'wget', '-qO-', '--server-response', '--header',
            f'Host: rabc.restore.{values[0]}', 'http://127.0.0.1:80/']
    _, output = ctx.host.run(argv)
    if http_status(output) != '404':
        return missing('the closed restore route did not answer 404')
    code, output = ctx.host.run(['docker', 'exec', proxy, 'netstat', '-ltn'])
    if code != 0:
        return missing('netstat -ltn failed inside the proxy container')
    return missing(f'the proxy container listens on :{RESTORE_PROXY_PORT}') \
        if any(port == RESTORE_PROXY_PORT for _, port in listeners(output)) else OK


def check_host_network(ctx: Context) -> Status:
    code, output = ctx.host.run(['docker', 'ps', '--filter', 'network=host', '--format', '{{.Names}}'])
    if code != 0:
        return missing('docker ps failed')
    others = [name for name in output.split() if HOST_NETWORK_MARKER not in name]
    return missing(f'containers on the host network: {", ".join(others)}') if others else OK


def check_edge_answer(ctx: Context) -> Status:
    values, status = shared_values(ctx, 'LIWAN_PROSPECT_HOST')
    if values is None:
        return status
    argv = ['curl', '-sS', '-o', '/dev/null', '-w', '%{http_code} %{ssl_verify_result}', f'https://{values[0]}/favicon.ico']
    code, output = ctx.host.run(argv)
    return OK if code == 0 and HTTP_OK.match(output.strip()) else missing(f'https://{values[0]} did not answer with valid TLS')


def check_worker_ticks(ctx: Context) -> Status:
    code, output = ctx.host.run(['systemctl', 'is-active', SHARED_WORKER_UNIT])
    if code != 0 or output.strip() != 'active':
        return missing(f'{SHARED_WORKER_UNIT} is not active')
    code, output = ctx.host.run(['journalctl', '-u', SHARED_WORKER_UNIT, '--since', '10 minutes ago'])
    return OK if code == 0 and TICK_MARKER in output else missing(f'no {TICK_MARKER} in the last 10 minutes')


def recovery_record_problem(record: object, environment: str) -> str:
    """Why the verification record is not one this host can compare with: empty when it is."""
    if not isinstance(record, dict) or record.get('contract') != RECOVERY_RECORD_CONTRACT:
        return f'{RECOVERY_RECORD} is not a contract {RECOVERY_RECORD_CONTRACT} record'
    if record.get('environment') != environment:
        return f'{RECOVERY_RECORD} was verified for another environment'
    salt, recorded = record.get('fingerprint_salt'), record.get('fingerprints')
    if not isinstance(salt, str) or not RECOVERY_SALT.fullmatch(salt) or not isinstance(recorded, dict):
        return f'{RECOVERY_RECORD} has no usable fingerprint salt and fingerprints'
    artifacts = record.get('artifacts')
    absent = [source for source in RECOVERY_ARTIFACT_SOURCES if not isinstance(artifacts, dict) or source not in artifacts]
    return f'{RECOVERY_RECORD} has no verified {" or ".join(absent)} artifact' if absent else ''


def check_recovery_record(ctx: Context) -> Status:
    """A6.1e: a verified bundle exists and still matches the keys on this host. Fingerprints are compared, never values; a
    key added or changed since the export changes its fingerprint (or adds one), so the bundle is then older than the key."""
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    if inspect(ctx.host, RECOVERY_RECORD, REGULAR_FILE) is None:
        return missing(f'{RECOVERY_RECORD} is absent')
    try:
        record = json.loads(ctx.host.read_text(RECOVERY_RECORD))
    except json.JSONDecodeError:
        return missing(f'{RECOVERY_RECORD} is not valid JSON')
    problem = recovery_record_problem(record, ctx.environment)
    if problem:
        return missing(problem)
    try:
        current = ctx.host.recovery_fingerprints(config, ctx.environment, record['fingerprint_salt'])
    except ItemError as error:
        return missing(f'the keys on this host cannot be collected: {error}')
    recorded = record['fingerprints']
    changed = sorted(name for name, value in current.items() if recorded.get(name) != value)
    unknown = len(set(recorded) - set(current))
    problems = ([f'changed since the verified export: {", ".join(changed)}'] if changed else []) + (
        [f'{unknown} recorded entries are no longer in use'] if unknown else [])
    if problems and any(name.startswith('backup-key:') for name in (*changed, *set(recorded) - set(current))):
        problems.append(RECOVERY_RING_HINT)
    return missing('; '.join(problems)) if problems else OK


def container_oom_problem(ctx: Context, service: str, project: str | None) -> str:
    """The applied value, read from the kernel: ``docker inspect`` shows the requested one, and rootless Docker cannot set a negative one."""
    filters = [f'label={COMPOSE_SERVICE_LABEL}={service}'] + ([f'label={COMPOSE_PROJECT_LABEL}={project}'] if project else [])
    code, output = ctx.host.run(['docker', 'ps', '--quiet', *[part for found in filters for part in ('--filter', found)]])
    containers = output.split() if code == 0 else []
    if not containers:
        return f'no running {service} container'
    for container in containers:
        code, output = ctx.host.run(['docker', 'inspect', '--format', '{{.State.Pid}}', container])
        pid = output.strip()
        if code != 0 or not pid.isdigit() or int(pid) == 0:
            return f'the {service} container has no process'
        score = ctx.host.read_text(f'/proc/{pid}/oom_score_adj').strip()
        if not score.lstrip('-').isdigit():
            return f'the {service} container has an unreadable oom_score_adj'
        if int(score) >= 0:
            return f'the {service} container runs with oom_score_adj {int(score)}, not below zero'
    return ''


def check_database_oom(ctx: Context) -> Status:
    """A8.8: both databases are protected from the out-of-memory killer (`deploy/odoo_sizing.py`, `docs/operations/odoo-sizing.md`)."""
    config = ctx.config()
    if config is None:
        return NEEDS_CONFIG
    problems = [problem for problem in (container_oom_problem(ctx, TENANT_DATABASE_SERVICE, config['LIWAN_RELEASE_PROJECT']),
                                        container_oom_problem(ctx, CONTROL_DATABASE_SERVICE, None)) if problem]
    return missing('; '.join(problems)) if problems else OK


REGISTRY: list[Item] = [
    Item('release-config', check_release_config,
         'write /etc/liwan-release/<environment>.env (A4.4) as root, mode 0600, with the keys of release/README.md "Config"'),
    Item('worker-user', check_worker_user,
         f'as root: create {WORKER_USER} (not in {DOCKER_GROUP}) and {EFFECT_USER} (in {DOCKER_GROUP} only), the effect '
         'boundary of A3.1', apply_worker_user),
    Item('directories', check_directories, 'create the directories of A3.3 with the stated modes and owners', apply_directories),
    Item('current-checkout', check_checkout,
         f'as root: git clone {REPOSITORY_URL} to {Paths().releases}/<commit> at the bootstrap commit of main '
         f'(release/README.md "Bootstrap"), then run --apply to link {Paths().current}', apply_checkout),
    Item('init-host', check_init_host,
         'write the shared env file (A4.1) and make the checkout (A3.4); then run init-host.sh (A3.2) with --apply',
         apply_init_host),
    Item('tenant-storage-files', check_tenant_storage_files,
         f'put {TENANT_STORAGE_DIR_KEY} in the shared env file; --apply makes the directory and the naming key, and the OCI API '
         f'signing key {PROVISION_KEY_FILE} (mode 0400) is yours once tenant storage is configured (A3.2b)',
         apply_tenant_storage_files),
    Item('tenant-storage-settings', check_tenant_storage_settings,
         'put OCI_TENANCY_OCID, OCI_USER_OCID, OCI_FINGERPRINT and OCI_COMPARTMENT_OCID in the shared env file from the dedicated '
         'OCI provisioning user, or leave every OCI setting empty while tenant storage is off (A4.13)'),
    Item('tenant-storage-stack', check_tenant_storage_stack,
         f'the served checkout must carry {"/".join(STACK_COMPOSE)} with the {TENANT_STORAGE_PROFILE} profile and its '
         f'{TENANT_STORAGE_EGRESS} proxy; release the checkout that has them (A4.14)'),
    Item('tenant-storage-enabled', check_tenant_storage_enabled,
         f'{TENANT_STORAGE_FLAG_KEY} may be true only when tenant-storage-files, tenant-storage-settings and tenant-storage-stack '
         'are ok; keep it false otherwise (A4.15)'),
    *[package_item(*package) for package in PACKAGES],
    Item('disk', check_disk, 'free disk space (A3.5)'),
    Item('memory', size_check(0, 'memory'), 'the host is too small (A3.5)'),
    Item('swap', size_check(1, 'swap'), 'add the swap file of A3.5 and list it in /etc/fstab (only a profile with swap needs one)'),
    Item('firewall-rules', check_firewall_rules, 'add the five firewall rules of A3.6 as root', apply_firewall_rules),
    Item('firewall-unit', check_firewall_unit, f'install and enable {FIREWALL_UNIT} (A3.6)', apply_firewall_unit),
    Item('release-proof-openssl', check_proof_openssl,
         'install OpenSSL 3: it must generate an Ed25519 key and sign and verify with it (A4.7a)'),
    Item('release-proof-dir', check_proof_dir,
         f'set {PROOF_DIR_KEY} to the same directory in both the release config and the shared env file (A4.7a); --apply creates it 0755 root',
         apply_proof_dir),
    Item('release-proof-key', check_proof_key,
         f'add {PROOF_KEY_FILE_KEY} to the release config (A4.7a); --apply generates the Ed25519 key and its matching .pub beside it, '
         'and never replaces one', apply_proof_key),
    Item('release-proof-public-key', check_proof_public_key,
         f'copy the signing environment\'s .pub (never this environment\'s own) to the path {PROOF_PUBLIC_KEY_KEY} names, mode 0644 root (A4.7a)'),
    Item('read-credential-file', check_credential_file,
         f'as root: create /etc/liwan-release/{CREDENTIAL_FILE} (A5.1), mode 0600, with the read-only tokens'),
    Item('read-credential-access', check_credential_access, 'the read credential must read the repository, pull a release document and must not write (A5.2)'),
    Item('shared-db-passwords', check_db_passwords, 'put DB_PASSWORD and a different DB_ADMIN_PASSWORD in the shared env file (A4.1)'),
    Item('shared-ai-usage-key', check_ai_usage_key, 'put LIWAN_AI_USAGE_KEY (64 hex) in the shared env file (A4.8)'),
    Item('shared-required-values', check_required_values,
         'replace every REPLACE_WITH placeholder in the shared env file with a real value: LIWAN_SECRET_KEYS and '
         'LIWAN_SECRET_KEY_ID (use the original master key as k1 on upgrade), the '
         '`odoo-mail` relay (sender, reserved domains, upstream host and credentials), the Authentica pair (the template '
         'id all digits), <LIWAN_CONTROL_STATE_DIR>/restore-registry and demo-registry, and AI_TOKEN_KEY (A4.16 to A4.23); '
         f'take {" and ".join(TEST_ONLY_KEYS)} out of the shared env file, the release config and the environment outside staging (A4.24, A4.25)'),
    Item('shared-worker-unit', check_worker_unit, f'install and enable {SHARED_WORKER_UNIT} without starting it (A6.1)',
         apply_worker_unit),
    Item('alert-channel', check_alert_channel,
         'put the keys of one complete LIWAN_ALERT_* channel, email or Telegram, in the release config (A4.10)'),
    Item('effect-gate-scope', check_effect_gate_scope,
         'the loaded liwan-effect@.service must run effect_gate with --scope local, and neither /etc/liwan/effect.env nor '
         f'{SHARED_WORKER_ENV_FILE} may name a prune key, LIWAN_TELEPHONY_ADMIN_TOKEN or LIWAN_TELEPHONY_AGENT_URL (A6.1, A6.1d)'),
    Item('effect-network-socket', check_effect_network_socket, f'install and enable {EFFECT_NETWORK_SOCKET} (A6.1d)'),
    *[timer_item(unit) for unit in READINESS_TIMERS],
    Item('snapshot-prune-timer', check_snapshot_prune,
         'install the two liwan-snapshot-prune@ units and enable the timer of this environment: without it the kept release '
         'snapshots outlive their period (A6.8)', apply_snapshot_prune),
    Item('tenant-backup-unit', check_tenant_backup_unit,
         f'install the current {TENANT_BACKUP_UNIT} (its three RuntimeDirectory lines) and run systemctl daemon-reload (A6.4)'),
    Item('tenant-backup-cadence', lambda ctx: timer_cadence(ctx, TENANT_BACKUP_TIMER),
         f'reinstall {TENANT_BACKUP_TIMER} from deploy/control-plane/ of the release, remove any drop-in that lengthens its '
         f'calendar, then systemctl daemon-reload, restart the timer and systemctl reset-failed {TENANT_BACKUP_UNIT} (A6.4)'),
    Item('tenant-backup-now', check_tenant_backup_now,
         f'install and enable {TENANT_BACKUP_NOW_SOCKET} with its service from deploy/control-plane/ (A6.4b)'),
    Item('control-backup-unit', check_control_backup_unit,
         f'install the current liwan-control-backup@.service, run systemctl daemon-reload and keep the marker directory of '
         f'{CONTROL_BACKUP_ENV_FILE} inside {CONTROL_BACKUP_STATE_ROOT} (A6.5)'),
    Item('control-backup-cadence', lambda ctx: timer_cadence(ctx, CONTROL_BACKUP_TIMER),
         f'reinstall {CONTROL_BACKUP_TIMER} from deploy/control-plane/ of the release, remove any drop-in that lengthens its '
         f'calendar, then systemctl daemon-reload, restart the timer and systemctl reset-failed {CONTROL_BACKUP_UNIT} (A6.5)'),
    Item('backup-destination', check_backup_destination,
         'configure retained hosted backup destinations for Riyadh OCI storage (A4.4d); the check reads configuration only'),
    Item('tenant-backup-storage', check_tenant_backup_storage,
         f'set {BACKUP_STORAGE_KEY} in the release config and {TENANT_BACKUP_ENV_FILE} to a private file with source and '
         'original for each named tenant; the release job\'s process environment is not read (deploy/OPERATIONS.md, '
         '"Registry-bound external attachments")'),
    Item('control-backup-pgpass', check_control_backup_pgpass,
         f'give the pgpass file of {CONTROL_BACKUP_ENV_FILE}, owned by root with mode 0600, a line for the control database and '
         f'one for {MAINTENANCE_DATABASE} (A6.5)'),
    Item('post-run-shared-files', check_shared_file_owners,
         f'shared.compose.json and shared.env must be 0640 root:{DOCKER_GROUP} (or 0600 root or {WORKER_USER}), '
         'writable by neither group nor other (A8.2a)', post_run=True),
    Item('post-run-ai-role', check_ai_role, 'the liwan_ai role and a healthy ai container (A8.2b)', post_run=True),
    Item('release-proof-egress', check_proof_egress,
         f'{PROOF_URL_KEY} must answer 404 with {PROOF_ROUTE_HEADER}: {PROOF_ROUTE_HEADER_VALUE} for a commit no release served (A8.2c)', post_run=True),
    Item('post-run-runtime-role', check_runtime_role, 'the odoo runtime role must be a plain login role (A4.4a)', post_run=True),
    Item('post-run-postgres-floor', check_postgres_floor, 'pg_dump and the db server must be 16.4 or later (A3.4b)', post_run=True),
    Item('post-run-release-state', check_release_state, 'a committed release that is the checkout current points to, with no run and no halt (A8.3)', post_run=True),
    Item('post-run-pg-dump', check_pg_dump, 'the host pg_dump over loopback (A8.3a)', post_run=True),
    Item('post-run-listeners', check_listeners, 'a port listens beyond its expected address (A8.4)', post_run=True),
    Item('post-run-restore-route', check_restore_route, 'the closed restore route must answer 404 and the proxy must not listen on :443 (A8.4a)', post_run=True),
    Item('post-run-host-network', check_host_network, 'only the Openship edge may use the host network (A8.4b)', post_run=True),
    Item('post-run-edge-answer', check_edge_answer, 'the prospect host must answer with valid TLS (A8.5)', post_run=True),
    Item('post-run-worker-ticks', check_worker_ticks, 'the shared worker must be active and ticking (A8.7)', post_run=True),
    Item('post-run-recovery-record', check_recovery_record,
         f'export the recovery bundle and verify it against a tenant and a control-plane artifact; the record {RECOVERY_RECORD} '
         'must match the keys now on the host (A6.1e)', post_run=True),
    Item('post-run-database-oom', check_database_oom,
         'the tenant and control databases must run with a negative oom_score_adj (A8.8)', post_run=True),
]


def evaluate(item: Item, ctx: Context) -> tuple[str, bool]:
    """The output line of one item and whether it counts as not done."""
    try:
        status = item.check(ctx)
        if status.ok:
            return (f'ok {item.name}: {status.detail}' if status.detail else f'ok {item.name}'), False
        if ctx.apply and item.apply is not None:
            item.apply(ctx)
            status = item.check(ctx)
            if status.ok:
                return f'created {item.name}', False
    except (ItemError, OSError) as error:
        return f'FAILED {item.name}: {error}', True
    except Exception as error:  # the class name only: its message could carry file content
        return f'FAILED {item.name}: unexpected {type(error).__name__}', True
    suffix = f' ({status.detail})' if status.detail else ''
    return f'MISSING {item.name}: {item.missing}{suffix}', True


def parse_args(argv):
    parser = argparse.ArgumentParser(description=(__doc__ or '').split('\n', 1)[0])
    parser.add_argument('--environment', required=True)
    parser.add_argument('--apply', action='store_true', help='create what is missing and may be created (needs root)')
    parser.add_argument('--post-run', action='store_true', help='also run the checks of A6.1e and A8.2a to A8.8')
    return parser.parse_args(argv)


def main(argv=None, out=sys.stdout, host=None, registry=None, paths=None, repo_dir=None) -> int:
    args = parse_args(argv)
    host = host or Host()
    if not ENVIRONMENT_NAME.fullmatch(args.environment):
        out.write('bringup: an environment name is lowercase letters, digits and hyphens\n')
        return EXIT_USAGE
    if args.apply and host.euid() != ROOT_UID:
        out.write('bringup: --apply needs root\n')
        return EXIT_USAGE
    ctx = Context(host, args.environment, paths or Paths(), args.apply, repo_dir or Path(__file__).resolve().parent)
    items = [item for item in (REGISTRY if registry is None else registry) if args.post_run or not item.post_run]
    incomplete = 0
    for item in items:
        line, bad = evaluate(item, ctx)
        out.write(line + '\n')
        out.flush()  # a later crash must not lose the lines already earned
        incomplete += bad
    out.write('RESULT: bringup ok\n' if not incomplete else f'RESULT: bringup incomplete {incomplete}\n')
    out.flush()
    return 0 if not incomplete else EXIT_INCOMPLETE


if __name__ == '__main__':
    raise SystemExit(main())
