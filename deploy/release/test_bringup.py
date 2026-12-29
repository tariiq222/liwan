from __future__ import annotations

import base64
import configparser
import contextlib
import io
import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from deploy.release import bringup
from deploy.release.release import Paths

HERE = Path(bringup.__file__).resolve().parent
REAL_STACK_COMPOSE = (HERE.parent / 'stack' / 'compose.yml').read_text(encoding='utf-8')
SECRET = 'SECRET-TOKEN-VALUE-0123456789'
BACKUP_DESTINATION_TEXT = ('LIWAN_BACKUP_S3_ENDPOINT=https://example-namespace.compat.objectstorage.me-riyadh-1.oraclecloud.com\n'
                           'LIWAN_BACKUP_S3_REGION=me-riyadh-1\nLIWAN_BACKUP_S3_BUCKET=example-recovery-bucket\n')
COMMIT = 'a' * 40
TAG_COMMIT = 'c' * 40
SRV = '/srv/liwan-staging'
CONFIG = '/etc/liwan-release/staging.env'
# A4.7a: the signing key and the directory the edge serves; the shared env file names the same directory.
PROOF_KEY = '/etc/liwan-release/staging-release-proof.key'
PROOF_DIR = f'{SRV}/release-proof'
PROOF_URL = 'https://app.staging.example.test/_liwan/release-proof/'
CONFIG_TEXT = (f'LIWAN_RELEASE_PROJECT=liwan-shared-staging\nLIWAN_SHARED_ENV_FILE={SRV}/shared.env\n'
               'LIWAN_RELEASE_PG_DUMP=/usr/bin/pg_dump\nLIWAN_RELEASE_PG_HOST=127.0.0.1\n'
               'LIWAN_RELEASE_CONTROL_PG_HOST=127.0.0.1\nLIWAN_RELEASE_ODOO_DATA_DIR=/var/lib/docker/volumes/x/_data\n'
               f'LIWAN_RELEASE_DISK_PATH=/var/lib/docker\nPGPASSFILE=/etc/liwan-release/pgpass\n'
               f'LIWAN_RELEASE_PROOF_KEY_FILE={PROOF_KEY}\nLIWAN_RELEASE_PROOF_DIR={PROOF_DIR}\n'
               'LIWAN_ALERT_SMTP_HOST=smtp.example.test\nLIWAN_ALERT_SMTP_FROM=alerts@example.test\n'
               'LIWAN_ALERT_SMTP_TO=ops@example.test\n' + BACKUP_DESTINATION_TEXT)
USAGE_KEY = 'ab' * 32
SECRET_RING = 'k1:' + 'A' * 43 + '='
# A4.16 to A4.23: the operator values the served stack uses, each one as the env template declares it.
REQUIRED_VALUES = (f'LIWAN_SECRET_KEYS={SECRET_RING}\nLIWAN_SECRET_KEY_ID=k1\nODOO_MAIL_SENDER=no-reply@example.test\n'
                   'ODOO_MAIL_RESERVED_DOMAINS=example.test\nODOO_MAIL_UPSTREAM_HOST=smtp.example.test\n'
                   f'ODOO_MAIL_UPSTREAM_USER=relay-user\nODOO_MAIL_UPSTREAM_PASSWORD={SECRET}relay\n'
                   f'LIWAN_AUTHENTICA_API_KEY={SECRET}sms\nLIWAN_AUTHENTICA_TEMPLATE_ID=501234\n'
                   f'LIWAN_RESTORE_REGISTRY_DIR={SRV}/control/state/restore-registry\n'
                   f'LIWAN_DEMO_REGISTRY_DIR={SRV}/control/state/demo-registry\nAI_TOKEN_KEY={SECRET}ai\n')
SHARED_TEXT = (f'LIWAN_CONTROL_CONFIG_DIR={SRV}/control/config\nLIWAN_CONTROL_PRIVATE_DIR={SRV}/control/private\n'
               f'LIWAN_CONTROL_STATE_DIR={SRV}/control/state\n'
               f'LIWAN_TENANT_REGISTRY_DIR={SRV}/state/registry\nLIWAN_AI_PLATFORM_DIR={SRV}/control/state/ai-platform\n'
               f'LIWAN_SHARED_COMPOSE_FILE={SRV}/shared.compose.json\nDB_PASSWORD=runtime-pass\nDB_ADMIN_PASSWORD=admin-pass\n'
               f'LIWAN_AI_USAGE_KEY={USAGE_KEY}\nLIWAN_TENANT_STORAGE_FILES_DIR={SRV}/control/tenant-storage\n'
               f'LIWAN_RELEASE_PROOF_DIR={PROOF_DIR}\nLIWAN_BOX_PROFILE=e5_6ocpu_48g\n' + REQUIRED_VALUES)
CREDENTIAL_TEXT = f'LIWAN_GHCR_READ_USER=reader\nLIWAN_GHCR_READ_TOKEN={SECRET}\nLIWAN_GITHUB_READ_TOKEN={SECRET}\n'
GIB = 1024 ** 3
SS_HEADER = 'State Recv-Q Send-Q Local Address:Port Peer Address:Port'
# The proxy image's busybox `netstat -ltn` (the stock Caddy image has no `ss`): the first column is the protocol.
NETSTAT_HEADER = ('Active Internet connections (only servers)\n'
                  'Proto Recv-Q Send-Q Local Address           Foreign Address         State')
NETSTAT_80 = 'tcp        0      0 0.0.0.0:80              0.0.0.0:*               LISTEN'
NETSTAT_443 = 'tcp        0      0 :::443                  :::*                    LISTEN'
SYSTEMD = '/etc/systemd/system'
STATE = '/var/lib/liwan-release/staging'
WORKER_UNIT = 'liwan-shared-worker.service'
WORKER_UNIT_PATH = f'{SYSTEMD}/{WORKER_UNIT}'
PERMIT = '/var/lib/liwan-release/worker-permit'
# The owner pool's directory under the pool root (`pools.PoolPaths`): the state files of the release live here.
POOL_ROOT, POOL_STATE = f'{STATE}/pools', f'{STATE}/pools/default/state'
# The loaded gate unit as `systemctl show --property=ExecStart` prints it, and the three lines the backup units carry.
EFFECT_EXEC = ('{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -E -s -B -m tools.shared_saas_lifecycle.effect_gate '
               '--scope local ; ignore_errors=no ; start_time=[n/a] }')
RECORD = str(bringup.RECOVERY_RECORD)
SOCKET_GATES = {bringup.EFFECT_NETWORK_SOCKET: 'effect-network-socket', bringup.TENANT_BACKUP_NOW_SOCKET: 'tenant-backup-now'}
READINESS_UNITS = {*bringup.READINESS_TIMERS, *SOCKET_GATES}
PRUNE_TIMER = 'liwan-snapshot-prune@staging.timer'
CONTROL_PLANE = HERE.parent / 'control-plane'
CADENCE_GATES = {bringup.TENANT_BACKUP_TIMER: 'tenant-backup-cadence', bringup.CONTROL_BACKUP_TIMER: 'control-backup-cadence'}
CONTROL_BACKUP_ENV = str(bringup.CONTROL_BACKUP_ENV_FILE)
PGPASS = '/etc/liwan/control-backup-pgpass'
PGPASS_PASSWORD = 'PGPASS-PASSWORD-VALUE-0123456789'
CONTROL_BACKUP_ENV_TEXT = ('LIWAN_CONTROL_BACKUP_WORK_ROOT=/var/lib/liwan-control-backup/work\n'
                           'LIWAN_CONTROL_BACKUP_DB_NAME=control_db\n'
                           'LIWAN_CONTROL_BACKUP_STATE_DIR=/var/lib/liwan-control-backup/work.state\n'
                           'LIWAN_CONTROL_BACKUP_PG_HOST=127.0.0.1\nLIWAN_CONTROL_BACKUP_PG_PORT=5432\n'
                           f'LIWAN_CONTROL_BACKUP_PG_USER=liwan_control_backup\nPGPASSFILE={PGPASS}\n' + BACKUP_DESTINATION_TEXT)
# The fingerprints the recovery check compares: what the fake host "holds now" and what the record of the last export says.
FINGERPRINTS = {'LIWAN_SECRET_KEYS': '0123456789abcdef', 'backup-key:k1': 'fedcba9876543210'}
RECORD_SALT = '0f1e2d3c4b5a69788796a5b4c3d2e1f0'
RECORD_TEXT = json.dumps({'contract': 2, 'environment': 'staging', 'fingerprint_salt': RECORD_SALT,
                          'artifacts': {'control-plane': {}, 'tenant': {}}, 'fingerprints': FINGERPRINTS})
# The five rules of A3.6, as the arguments after the chain name.
FIREWALL_RULES = [
    ['DOCKER-USER', '-i', 'liwan-dbhost', '-m', 'conntrack', '--ctstate', 'NEW', '-j', 'DROP'],
    ['INPUT', '-i', 'liwan-dbhost', '-m', 'conntrack', '--ctstate', 'NEW', '-j', 'DROP'],
    ['DOCKER-USER', '-i', 'liwan-cpdbhost', '-m', 'conntrack', '--ctstate', 'NEW', '-j', 'DROP'],
    ['INPUT', '-i', 'liwan-cpdbhost', '-m', 'conntrack', '--ctstate', 'NEW', '-j', 'DROP'],
    ['INPUT', '-s', '172.29.40.0/24', '-d', '172.29.40.1', '-p', 'tcp', '--dport', '4188', '-m', 'conntrack', '--ctstate',
     'NEW', '-j', 'ACCEPT'],
]


def entry(kind: int, mode: int, uid: int = 0, gid: int = 0, text: str = '', target: str = '') -> SimpleNamespace:
    return SimpleNamespace(st_mode=kind | mode, st_uid=uid, st_gid=gid, text=text, target=target)


def directory(mode: int = 0o755, uid: int = 0, gid: int = 0):
    return entry(stat.S_IFDIR, mode, uid, gid)


def regular(mode: int = 0o644, uid: int = 0, gid: int = 0, text: str = ''):
    return entry(stat.S_IFREG, mode, uid, gid, text)


def symlink_entry(target: str):
    return entry(stat.S_IFLNK, 0o777, target=target)


class FakeHost:
    """A machine in a dict. ``mutations`` lists every change made, so a test can prove a run changed nothing."""

    def __init__(self, euid: int = 0):
        self._euid = euid
        self.files: dict[str, SimpleNamespace] = {}
        self.users: dict[str, tuple[int, int]] = {}
        self.groups: dict[str, list] = {'root': [0, []]}
        self.enabled: set[str] = set()
        self.active: set[str] = set()
        self.worker_conditions: list[list] = []
        self.worker_mounts = ''
        self.tags = f'{TAG_COMMIT}\trefs/tags/release/19.0.1.0.0\n'
        self.scopes = (200, {'x-oauth-scopes': 'read:packages'})
        self.https: list[tuple[str, str]] = []
        self.versions: dict[str, str] = {}
        self.firewall = False
        self.mutations: list[str] = []
        self.calls: list[list[str]] = []
        self.envs: list[dict] = []
        self.stdins: list[str | None] = []
        self.overrides: list = []  # (predicate(argv), (code, output)) answered before everything else
        self.disk: dict[str, tuple[int, int]] = {}
        self.memory = (48 * GIB, 0)
        # The ids `groupadd`/`useradd` hand out, in the order they run: uid and gid are separate spaces.
        self.next_uid, self.next_gid = 990, 990
        self.scratches: list[str] = []  # the real directories a check was handed, in order
        # A host whose openssl can make and use an Ed25519 key; an empty host is the one that may lack it.
        self.openssl_ed25519 = False
        # The loaded units `systemctl show` answers for, by name: their properties.
        self.loaded_units: dict[str, dict[str, str]] = {}
        # The running database containers (`docker ps --quiet` by service label), their pid and the kernel's oom_score_adj.
        self.database_containers: dict[str, list[str]] = {}
        self.fingerprints: dict[str, str] = {}
        self.pids: dict[str, int] = {}

    # --- reads
    def euid(self):
        return self._euid

    def lstat(self, path):
        return self.files.get(str(path))

    def readlink(self, path):
        return self.files[str(path)].target

    def listdir(self, path):
        prefix = str(path).rstrip('/') + '/'
        return [key[len(prefix):] for key in self.files if key.startswith(prefix) and '/' not in key[len(prefix):]]

    def read_text(self, path):
        self.undecodable(path)
        return self.files[str(path)].text

    def read_bytes(self, path):
        if str(path) not in self.files:
            raise FileNotFoundError(str(path))
        return self.files[str(path)].text.encode('utf-8')

    def realpath(self, path):
        parts = Path(os.path.normpath(str(path))).parts
        current = Path(parts[0])
        for part in parts[1:]:
            current = current / part
            entry = self.files.get(str(current))
            if entry is not None and stat.S_ISLNK(entry.st_mode):
                target = Path(entry.target)
                current = target if target.is_absolute() else Path(os.path.normpath(str(current.parent / target)))
        return os.path.normpath(str(current))

    def undecodable(self, path):
        if getattr(self.files[str(path)], 'undecodable', False):
            raise bringup.ItemError(f'{path} is not valid UTF-8 text')

    def read_env(self, path):
        self.undecodable(path)
        pairs = (line.split('=', 1) for line in self.files[str(path)].text.splitlines() if '=' in line)
        return {key: value for key, value in pairs}

    def https_headers(self, url, token):
        self.https.append((url, token))
        return self.scopes

    def user(self, name):
        return self.users.get(name)

    def users_with_primary_groups(self):
        return [(name, user[1]) for name, user in self.users.items()]

    def all_groups(self):
        return [(group[0], list(group[1])) for group in self.groups.values()]

    def group(self, name):
        found = self.groups.get(name)
        return None if found is None else (found[0], list(found[1]))

    def disk_usage(self, path):
        return self.disk.get(str(path), (100, 50))

    def meminfo(self):
        return self.memory

    def recovery_fingerprints(self, config, environment, salt):
        return dict(self.fingerprints)

    def hand_out(self, space: str) -> int:
        handed = getattr(self, space)
        setattr(self, space, handed + 1)
        return handed

    @contextlib.contextmanager
    def scratch_dir(self):
        """A real private directory, as the host's is: the openssl probe writes a key there and the proof check reads it."""
        with tempfile.TemporaryDirectory(prefix='liwan-bringup-') as path:
            self.scratches.append(path)
            yield path

    # --- changes
    def make_dir(self, path, mode, uid, gid):
        self.mutations.append(f'make_dir {path}')
        self.files[str(path)] = directory(mode, uid, gid)

    def write_new(self, path, text, mode):
        self.mutations.append(f'write_new {path}')
        if str(path) in self.files:
            raise FileExistsError(str(path))
        self.files[str(path)] = regular(mode, text=text)

    def chown(self, path, uid, gid):
        self.mutations.append(f'chown {path}')
        self.files[str(path)].st_uid, self.files[str(path)].st_gid = uid, gid

    def chmod(self, path, mode):
        self.mutations.append(f'chmod {path}')
        self.files[str(path)].st_mode = stat.S_IFREG | mode

    def symlink(self, target, link):
        self.mutations.append(f'symlink {link}')
        self.files[str(link)] = symlink_entry(target)

    def run(self, argv, env=None, cwd=None, stdin=None):
        self.calls.append(list(argv))
        self.envs.append(dict(env or {}))
        self.stdins.append(stdin)
        for matches, result in self.overrides:
            if matches(argv):
                return result
        command = argv[0]
        if command == 'groupadd':
            self.mutations.append('groupadd')
            self.groups[argv[-1]] = [self.hand_out('next_gid'), []]
        elif command == 'useradd':
            self.mutations.append('useradd')
            if '--gid' in argv:
                primary = self.groups[argv[argv.index('--gid') + 1]][0]
            else:
                self.groups[argv[-1]] = [self.hand_out('next_gid'), []]
                primary = self.groups[argv[-1]][0]
            self.users[argv[-1]] = (self.hand_out('next_uid'), primary)
        elif command == 'usermod':
            self.mutations.append('usermod')
            if argv[1] == '-g':
                uid = self.users[argv[3]][0]
                self.users[argv[3]] = (uid, self.groups[argv[2]][0])
            else:
                self.groups[argv[2]][1].append(argv[3])
        elif command == 'gpasswd':
            self.mutations.append('gpasswd')
            self.groups[argv[3]][1].remove(argv[2])
        elif command == 'systemctl':
            return self.systemctl(argv)
        elif command == 'busctl' and argv[-1] == 'Conditions':
            return 0, json.dumps({'type': 'a(sbbsi)', 'data': self.worker_conditions})
        elif command == 'docker' and argv[1:3] == ['ps', '--quiet']:
            service = next(part for part in argv if part.startswith('label=com.docker.compose.service=')).split('=')[-1]
            return 0, ''.join(f'{container}\n' for container in self.database_containers.get(service, []))
        elif command == 'docker' and argv[1] == 'inspect' and argv[-1] in self.pids:
            return 0, f'{self.pids[argv[-1]]}\n'
        elif command == 'sh':
            return self.firewall_script(argv)
        elif command == 'node' and '--list' in argv:
            return 0, '[]'
        elif command.endswith('init-host.sh'):
            self.init_host(argv)
        elif command == 'openssl':
            return self.openssl(argv)
        elif argv[1:] == ['--version']:
            return (0, self.versions[command]) if command in self.versions else (127, '')
        elif command == 'git':
            return self.git(argv)
        return 0, ''

    def git(self, argv):
        if 'rev-parse' in argv:
            return 0, COMMIT + '\n'
        if 'ls-remote' in argv and '--tags' in argv:
            return 0, self.tags
        if 'push' in argv:
            if '--dry-run' not in argv:
                self.mutations.append('real push')
            return 1, f'remote: Permission to x denied to y.\nfatal: unable to access: The requested URL returned error: 403 {SECRET}'
        return 0, ''

    def systemctl(self, argv):
        if argv[1] == 'show' and argv[-1] == WORKER_UNIT:
            return 0, f'LoadState=loaded\nNeedDaemonReload=no\nRequiresMountsFor={self.worker_mounts}\n'
        if argv[1] == 'daemon-reload' and WORKER_UNIT_PATH in self.files:
            unit = configparser.ConfigParser(strict=False, interpolation=None)
            unit.read_string(self.files[WORKER_UNIT_PATH].text)
            condition = unit.get('Unit', 'ConditionPathExists', fallback='')
            self.worker_conditions = [['ConditionPathExists', False, False, condition, 0]] if condition else []
            self.worker_mounts = unit.get('Unit', 'RequiresMountsFor', fallback='')
        if argv[1] == 'show' and argv[-1] in self.loaded_units:
            wanted = argv[2].removeprefix('--property=').split(',')
            return 0, ''.join(f'{key}={self.loaded_units[argv[-1]].get(key, "")}\n' for key in wanted if key != 'LoadState') + 'LoadState=loaded\n'
        if argv[1] == 'show':
            return 0, 'LoadState=not-found\n'
        if argv[1] == 'is-enabled':
            return (0, 'enabled\n') if argv[2] in self.enabled else (1, 'disabled\n')
        if argv[1] == 'is-active':
            return (0, 'active\n') if argv[2] in self.active else (3, 'inactive\n')
        self.mutations.append(' '.join(argv))
        if argv[1] == 'enable':
            self.enabled.add(argv[-1])
            if '--now' in argv:
                self.active.add(argv[-1])
        return 0, ''

    def firewall_script(self, argv):
        if argv[-1] == '--check':
            return (0, '') if self.firewall else (1, '')
        self.mutations.append('firewall')
        self.firewall = True
        return 0, ''

    def init_host(self, argv):
        self.mutations.append('init-host')
        shared = self.read_env(argv[1])
        for key, names in bringup.INIT_HOST_FILES.items():
            for name in names:
                self.files[f'{shared[key]}/{name}'] = regular(0o640)
        for key in bringup.INIT_HOST_DIRS:
            self.files[shared[key]] = directory(0o2750)

    def openssl(self, argv):
        """Ed25519 support, and a `-out` path that holds a made thing; scratch files never record host mutations."""
        if not self.openssl_ed25519:
            return 1, 'Algorithm ED25519 not found\n'
        out = argv[argv.index('-out') + 1] if '-out' in argv else ''
        source = argv[argv.index('-in') + 1] if '-in' in argv else ''
        entry = self.files.get(source) if source else None
        if 'genpkey' in argv:
            content = 'openssl-made'
        elif 'pkey' in argv and '-outform' in argv:
            # DER names the key, not the text it is stored in: a private key's public half is the `pub:` body its .pub holds
            if entry is None:
                return 1, 'Unable to load key\n'
            body = entry.text.replace('\r\n', '\n').strip()
            content = 'der:' + (body if body.startswith('pub:') else 'pub:' + body)
        elif 'pkey' in argv and '-pubout' in argv:
            if entry is None:
                return 1, 'Unable to load key\n'
            content = f'pub:{entry.text}'
        else:
            # The release reads a signature back as base64 (`proof.verify`), so the made one is base64 too.
            content = 'b3BlbnNzbC1zaWc='
        if out:
            self.record_output(out, content)
        return 0, ''

    def record_output(self, path, text):
        """An openssl `-out` file: known to the fake, and written for real when its directory exists.

        The scratch directory is a real one, as on the host, and `proof` keeps its own temporary directories: a check that
        re-reads what openssl wrote finds the bytes there. A path the fake alone knows never reaches the disk.
        """
        self.files[path] = regular(0o644, text=text)
        if Path(path).parent.is_dir():
            Path(path).write_text(text, encoding='utf-8')


# `systemctl show --property=TimersCalendar` lines captured verbatim on the staging host (systemd 255).
CAPTURED_TENANT = 'TimersCalendar={ OnCalendar=*-*-* *:15:00 UTC ; next_elapse=Thu 2026-12-24 10:15:00 UTC }'
CAPTURED_CONTROL = 'TimersCalendar={ OnCalendar=*-*-* *:00,30:00 ; next_elapse=Thu 2026-12-24 10:00:00 UTC }'
CAPTURED_DAILY = 'TimersCalendar={ OnCalendar=*-*-* 02:15:00 UTC ; next_elapse=Fri 2026-12-25 02:15:00 UTC }'
# The same host under the stopgap drop-in `30min.conf`: the reset leaves one line.
CAPTURED_TENANT_DROP_IN = 'TimersCalendar={ OnCalendar=*-*-* *:15,45:00 UTC ; next_elapse=Thu 2026-12-24 12:15:00 UTC }'
DAILY_TIMER = 'liwan-control-backup-daily.timer'


def captured(line: str) -> dict[str, str]:
    return {'TimersCalendar': line.removeprefix('TimersCalendar=')}


def timer_properties(*calendars: str) -> dict[str, str]:
    """``TimersCalendar`` as `systemctl show` prints it: one line per entry, the key repeated."""
    entries = [f'{{ OnCalendar={calendar} ; next_elapse=Thu 2026-12-24 10:15:00 UTC }}' for calendar in calendars]
    return {'TimersCalendar': '\nTimersCalendar='.join(entries)}


def shipped_timer(unit: str) -> dict[str, str]:
    text = (CONTROL_PLANE / unit).read_text(encoding='utf-8')
    return timer_properties(*re.findall(r'(?m)^OnCalendar=(.+)$', text))


def seeded_host(euid: int = 0) -> FakeHost:
    """A host that a human prepared up to the hand-written files; everything the tool may create is still missing."""
    host = FakeHost(euid)
    host.groups['docker'] = [999, []]
    host.files['/etc/liwan-release'] = directory(0o700)
    host.files[CONFIG] = regular(0o600, text=CONFIG_TEXT)
    host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT)
    host.files['/etc/liwan-release/github-read'] = regular(0o600, text=CREDENTIAL_TEXT)
    host.files[f'/opt/liwan/releases/{COMMIT}'] = directory()
    host.files['/opt/liwan/current/deploy/control-plane/init-host.sh'] = regular(0o755)  # as seen through the link
    host.files['/opt/liwan/current/deploy/stack/compose.yml'] = regular(0o644, text=REAL_STACK_COMPOSE)
    host.versions = {'node': 'v22.3.0', 'npm': '10.8.1', 'pg_dump': 'pg_dump (PostgreSQL) 16.4', 'git': 'git version 2.43.0',
                     'python3': 'Python 3.12.3'}
    host.openssl_ed25519 = True
    host.enabled |= {*READINESS_UNITS}
    host.active |= READINESS_UNITS  # enabled with --now: the gates want these running
    host.loaded_units = {bringup.EFFECT_UNIT: {'ExecStart': EFFECT_EXEC},
                         bringup.TENANT_BACKUP_UNIT: dict(bringup.BACKUP_LOCK_RUNTIME),
                         bringup.TENANT_BACKUP_NOW_UNIT: {**bringup.BACKUP_LOCK_RUNTIME,
                                                          'ExecStart': EFFECT_EXEC.replace('--scope local', '--scope backup')},
                         bringup.CONTROL_BACKUP_UNIT: dict(bringup.BACKUP_LOCK_RUNTIME),
                         **{timer: shipped_timer(timer) for timer in CADENCE_GATES}}
    host.files[CONTROL_BACKUP_ENV] = regular(0o600, text=CONTROL_BACKUP_ENV_TEXT)
    host.files[str(bringup.TENANT_BACKUP_ENV_FILE)] = regular(0o600, text=BACKUP_DESTINATION_TEXT)
    host.files[PGPASS] = regular(0o600, text=f'127.0.0.1:5432:*:liwan_control_backup:{PGPASS_PASSWORD}\n')
    host.files[RECORD] = regular(0o600, text=RECORD_TEXT)
    host.fingerprints = dict(FINGERPRINTS)
    host.database_containers = {'db': ['dbid'], 'control-db': ['cpid']}
    host.pids = {'dbid': 4001, 'cpid': 4002}
    host.files.update({'/proc/4001/oom_score_adj': regular(text='-900\n'), '/proc/4002/oom_score_adj': regular(text='-900\n')})
    return host


def run(host, *argv, registry=None):
    out = io.StringIO()
    code = bringup.main(['--environment', 'staging', *argv], out=out, host=host, registry=registry)
    return code, out.getvalue().splitlines()


def statuses(lines):
    return {line.split()[1].rstrip(':'): line.split()[0] for line in lines if not line.startswith('RESULT')}


class BringupTest(unittest.TestCase):
    def test_check_only_on_empty_host_lists_every_item_missing(self):
        host = FakeHost()
        code, lines = run(host)
        names = [item.name for item in bringup.REGISTRY if not item.post_run]
        self.assertEqual(1, code)
        self.assertEqual({'MISSING'}, set(statuses(lines).values()))
        self.assertEqual(names, list(statuses(lines)))
        self.assertEqual(f'RESULT: bringup incomplete {len(names)}', lines[-1])
        self.assertEqual([], host.mutations)

    def test_apply_on_empty_host_creates_what_it_may_and_reports_the_rest(self):
        host = FakeHost()
        host.groups['docker'] = [999, []]
        code, lines = run(host, '--apply')
        found = statuses(lines)
        self.assertEqual(1, code)
        for name in ('worker-user', 'firewall-rules', 'firewall-unit', 'shared-worker-unit'):
            self.assertEqual('created', found[name], name)
        for name in ('release-config', 'directories', 'current-checkout', 'read-credential-file'):
            self.assertEqual('MISSING', found[name], name)
        self.assertEqual(['liwan-effect'], host.groups['docker'][1])

    def test_second_apply_changes_nothing(self):
        host = seeded_host()
        code, first = run(host, '--apply')
        self.assertEqual((0, 'RESULT: bringup ok'), (code, first[-1]))
        created = {name for name, status in statuses(first).items() if status == 'created'}
        self.assertTrue({'worker-user', 'directories', 'current-checkout', 'init-host', 'firewall-rules', 'firewall-unit',
                         'shared-worker-unit'} <= created)
        self.assertEqual(f'/opt/liwan/releases/{COMMIT}', host.files['/opt/liwan/current'].target)
        host.mutations.clear()
        code, second = run(host, '--apply')
        self.assertEqual(0, code)
        self.assertEqual({'ok'}, set(statuses(second).values()))
        self.assertEqual([], host.mutations)

    def test_check_only_never_mutates(self):
        host = seeded_host()
        run(host)
        self.assertEqual([], host.mutations)

    def test_directories_get_the_modes_of_a3_3(self):
        host = seeded_host()
        run(host, '--apply')
        root = host.files['/var/lib/liwan-release']
        self.assertEqual((0o711, 0, 0), (stat.S_IMODE(root.st_mode), root.st_uid, root.st_gid))
        self.assertEqual(0o700, stat.S_IMODE(host.files['/var/lib/liwan-release/staging'].st_mode))
        control = host.files[f'{SRV}/control']
        self.assertEqual((0o750, 0, 990), (stat.S_IMODE(control.st_mode), control.st_uid, control.st_gid))

    def test_release_state_root_accepts_bootstrap_and_post_release_modes(self):
        host = seeded_host()
        run(host, '--apply')
        state_root = '/var/lib/liwan-release'
        for mode in (0o755, 0o711):
            with self.subTest(mode=oct(mode)):
                host.files[state_root] = directory(mode)
                host.mutations.clear()
                code, lines = run(host, '--apply')
                self.assertEqual(0, code)
                self.assertEqual('ok directories', line_of(lines, 'directories'))
                self.assertEqual([], host.mutations)

    def test_release_state_root_rejects_other_modes_and_owners_without_repair(self):
        host = seeded_host()
        run(host, '--apply')
        state_root = '/var/lib/liwan-release'
        for info, actual in ((directory(0o700), '0700 0:0'), (directory(0o711, uid=990), '0711 990:0')):
            with self.subTest(actual=actual):
                host.files[state_root] = info
                host.mutations.clear()
                code, lines = run(host, '--apply')
                self.assertEqual(1, code)
                line = line_of(lines, 'directories')
                self.assertTrue(line.startswith('MISSING directories: '), line)
                self.assertIn(f'({state_root} is {actual}, expected 0711 or 0755 0:0)', line)
                self.assertEqual([], host.mutations)

    def test_the_pool_root_and_the_owner_pool_state_get_the_state_modes(self):
        host = seeded_host()
        run(host, '--apply')
        root = host.files[POOL_ROOT]
        self.assertEqual((0o755, 0, 0), (stat.S_IMODE(root.st_mode), root.st_uid, root.st_gid))
        state = host.files[POOL_STATE]
        self.assertEqual((0o700, 0, 0), (stat.S_IMODE(state.st_mode), state.st_uid, state.st_gid))

    def test_the_host_wide_maintenance_directory_is_not_created(self):
        """The marker lives in the pool's state (``pools.PoolPaths.maintenance``), so nothing writes or mounts the old one."""
        host = seeded_host()
        run(host, '--apply')
        self.assertNotIn('/var/lib/liwan-release/maintenance', host.files)

    def test_a_pool_that_has_served_never_lets_root_run_init_host(self):
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, []]
        host.files[f'{POOL_STATE}/served.json'] = regular(0o600, text=json.dumps({'commit': COMMIT}))
        _, lines = run(host, '--apply')
        self.assertEqual('MISSING', statuses(lines)['init-host'])
        self.assertFalse([call for call in host.calls if call[0].endswith('init-host.sh')])

    def test_symlink_at_a_directory_path_fails_without_touching_anything(self):
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, []]
        host.files[f'{SRV}/config'] = symlink_entry('/etc')
        code, lines = run(host, '--apply')
        self.assertEqual('FAILED', statuses(lines)['directories'])
        self.assertIn(f'{SRV}/config is a symlink', ' '.join(lines))
        self.assertEqual([], [m for m in host.mutations if m.startswith('make_dir')])
        self.assertEqual(symlink_entry('/etc').target, host.files[f'{SRV}/config'].target)

    def test_symlink_at_the_credential_path_fails(self):
        host = seeded_host()
        host.files['/etc/liwan-release/github-read'] = symlink_entry('/etc/shadow')
        _, lines = run(host, '--apply')
        found = statuses(lines)
        self.assertEqual('FAILED', found['read-credential-file'])
        self.assertEqual('FAILED', found['read-credential-access'])
        self.assertFalse([m for m in host.mutations if 'github-read' in m])
        self.assertFalse([call for call in host.calls if 'ls-remote' in call])

    def test_wrong_mode_of_an_existing_directory_is_reported_not_changed(self):
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, []]
        host.files['/opt/liwan/releases'] = directory(0o711)
        _, lines = run(host, '--apply')
        self.assertEqual('MISSING', statuses(lines)['directories'])
        self.assertIn('/opt/liwan/releases is 0711 0:0, expected 0755 0:0', line_of(lines, 'directories'))
        self.assertEqual(0o711, stat.S_IMODE(host.files['/opt/liwan/releases'].st_mode))

    def test_a_current_link_pointing_elsewhere_is_reported_not_replaced(self):
        host = seeded_host()
        host.files['/opt/liwan/current'] = symlink_entry('/somewhere/else')
        _, lines = run(host, '--apply')
        self.assertEqual('MISSING', statuses(lines)['current-checkout'])
        self.assertEqual('/somewhere/else', host.files['/opt/liwan/current'].target)

    def test_a_real_directory_at_current_fails(self):
        host = seeded_host()
        host.files['/opt/liwan/current'] = directory()
        _, lines = run(host, '--apply')
        self.assertEqual('FAILED', statuses(lines)['current-checkout'])

    def test_two_bootstrap_checkouts_are_not_guessed(self):
        host = seeded_host()
        host.files[f'/opt/liwan/releases/{"b" * 40}'] = directory()
        run(host, '--apply')
        self.assertNotIn('/opt/liwan/current', host.files)

    def test_a_current_link_to_an_existing_directory_outside_releases_is_reported_as_outside(self):
        host = seeded_host()
        host.files['/elsewhere'] = directory()
        host.files['/opt/liwan/current'] = symlink_entry('/elsewhere')
        _, lines = run(host)
        self.assertTrue(line_of(lines, 'current-checkout').startswith('MISSING'))
        self.assertIn('outside /opt/liwan/releases', line_of(lines, 'current-checkout'))

    def test_a_single_candidate_that_is_not_a_real_directory_is_not_linked(self):
        for name, candidate in {'file': regular(), 'symlink': symlink_entry('/etc')}.items():
            with self.subTest(name):
                host = seeded_host()
                host.files[f'/opt/liwan/releases/{COMMIT}'] = candidate
                _, lines = run(host, '--apply')
                self.assertEqual('FAILED', statuses(lines)['current-checkout'])
                self.assertNotIn('/opt/liwan/current', host.files)
                self.assertNotIn('symlink /opt/liwan/current', host.mutations)

    def test_credential_that_can_write_is_refused(self):
        host = seeded_host()
        host.overrides.append((lambda argv: 'push' in argv, (0, '')))
        _, lines = run(host)
        self.assertEqual('MISSING', statuses(lines)['read-credential-access'])

    def test_apply_without_root_exits_2(self):
        host = seeded_host(euid=1000)
        code, lines = run(host, '--apply')
        self.assertEqual((2, ['bringup: --apply needs root']), (code, lines))
        self.assertEqual([], host.calls)

    def test_a_malformed_environment_name_is_refused(self):
        out = io.StringIO()
        code = bringup.main(['--environment', '../development'], out=out, host=FakeHost())
        self.assertEqual(2, code)
        self.assertEqual(1, len(out.getvalue().splitlines()))

    def test_no_output_line_carries_a_secret(self):
        host = seeded_host()
        _, first = run(host, '--apply', '--post-run')
        _, second = run(host, '--post-run')
        for line in first + second:
            self.assertNotIn(SECRET, line)
            self.assertNotIn('shared.env:', line)

    def test_post_run_items_only_with_the_flag(self):
        host = seeded_host()
        _, without = run(host)
        _, with_flag = run(host, '--post-run')
        post = [item.name for item in bringup.REGISTRY if item.post_run]
        self.assertFalse(set(post) & set(statuses(without)))
        self.assertTrue(set(post) <= set(statuses(with_flag)))

    def test_post_run_listener_check_flags_a_wildcard_bind(self):
        host = seeded_host()
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + 'LIWAN_EDGE_BIND=127.0.0.1\n'
                                                  'LIWAN_EDGE_HTTP_PORT=18080\n')
        host.overrides.append((lambda argv: argv[0] == 'ss', (0, f'{SS_HEADER}\nLISTEN 0 4096 0.0.0.0:18080 0.0.0.0:*\n')))
        _, lines = run(host, '--post-run')
        line = next(line for line in lines if 'post-run-listeners' in line)
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn('0.0.0.0:18080', line)

    def test_the_runner_is_registry_driven(self):
        calls = []

        def check(ctx):
            calls.append(ctx.environment)
            return bringup.OK

        extra = bringup.Item('custom-item', check, 'never shown')
        code, lines = run(FakeHost(), registry=[extra])
        self.assertEqual((0, ['ok custom-item', 'RESULT: bringup ok']), (code, lines))
        self.assertEqual(['staging'], calls)

    def test_an_item_that_needs_apply_is_applied_once(self):
        def make(state):
            return bringup.Item('late', lambda ctx: bringup.OK if state['done'] else bringup.missing('x'), 'm',
                                lambda ctx: state.update(done=True))

        self.assertEqual(['created late', 'RESULT: bringup ok'], run(FakeHost(), '--apply', registry=[make({'done': False})])[1])
        self.assertEqual(['MISSING late: m (x)', 'RESULT: bringup incomplete 1'],
                         run(FakeHost(), registry=[make({'done': False})])[1])

    def test_no_branching_on_the_environment_name(self):
        source = (HERE / 'bringup.py').read_text(encoding='utf-8')
        self.assertIsNone(re.search(r"(==|!=|\bin\b)\s*\(?['\"](staging|production)['\"]", source))
        self.assertIsNone(re.search(r"environment\s*(==|!=)", source))
        # The one exception, stated beside its constant: a test installation is known by its name alone.
        self.assertEqual(['TEST_ENVIRONMENTS'], re.findall(r'(\w+)\.\w*match\(ctx\.environment\)', source))

    def test_paths_default_to_the_release_command_paths(self):
        paths = Paths()
        self.assertEqual('/opt/liwan/current', str(paths.current))


class FirewallFilesTest(unittest.TestCase):
    def test_script_ensures_the_five_rules_of_a3_6_and_checks_before_inserting(self):
        text = (HERE / 'liwan-firewall.sh').read_text(encoding='utf-8')
        found = [line.split()[1:] for line in text.splitlines() if line.startswith('ensure ')]
        self.assertEqual(FIREWALL_RULES, found)
        self.assertLess(text.index('iptables -w 5 -C'), text.index('iptables -w 5 -I'))
        self.assertNotIn('iptables -A', text)
        calls = [line for line in text.splitlines() if re.search(r'\biptables -', line) and not line.startswith('#')]
        self.assertTrue(calls)
        self.assertTrue(all('iptables -w 5 ' in line for line in calls), calls)
        self.assertNotRegex(text, r'(?m)^set -[a-z]*e')

    def run_script(self, *args, fail_chain='', present=False):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / 'iptables'
            stub.write_text('#!/bin/sh\necho "$*" >> "$STUB_LOG"\n'
                            'case "$*" in *"$STUB_FAIL_CHAIN"*) [ -n "$STUB_FAIL_CHAIN" ] && exit 1 ;; esac\n'
                            'case "$*" in *" -C "*) [ "$STUB_PRESENT" = 1 ] && exit 0; exit 1 ;; esac\nexit 0\n', encoding='utf-8')
            stub.chmod(0o755)
            log = Path(tmp) / 'log'
            env = {'PATH': f'{tmp}:/usr/bin:/bin', 'STUB_LOG': str(log), 'STUB_FAIL_CHAIN': fail_chain,
                   'STUB_PRESENT': '1' if present else '0'}
            done = subprocess.run(['sh', str(HERE / 'liwan-firewall.sh'), *args], env=env, capture_output=True, text=True,
                                  check=False)
            return done, log.read_text(encoding='utf-8').splitlines() if log.exists() else []

    def test_every_rule_is_attempted_and_a_failure_is_reported_at_the_end(self):
        done, log = self.run_script(fail_chain='DOCKER-USER')
        inserts = [line for line in log if ' -I ' in line]
        self.assertEqual(
            ['-w 5 -I DOCKER-USER', '-w 5 -I INPUT', '-w 5 -I DOCKER-USER', '-w 5 -I INPUT', '-w 5 -I INPUT'],
            [' '.join(line.split()[:4]) for line in inserts],
        )
        self.assertEqual(1, done.returncode)
        self.assertIn('failed: DOCKER-USER', done.stderr)
        self.assertTrue(all(line.startswith('-w 5 ') for line in log))

    def test_script_exits_zero_when_every_rule_is_present_and_adds_nothing(self):
        done, log = self.run_script(present=True)
        self.assertEqual(0, done.returncode)
        self.assertEqual([], [line for line in log if ' -I ' in line])

    def test_check_mode_lists_absent_rules_and_inserts_nothing(self):
        done, log = self.run_script('--check')
        self.assertEqual(1, done.returncode)
        self.assertEqual(5, done.stdout.count('absent:'))
        self.assertEqual([], [line for line in log if ' -I ' in line])

    def test_unit_is_a_oneshot_after_and_part_of_docker(self):
        unit = configparser.ConfigParser(strict=False, interpolation=None)
        unit.read(HERE / 'liwan-firewall.service', encoding='utf-8')
        self.assertEqual('oneshot', unit['Service']['Type'])
        self.assertEqual('/bin/sh /opt/liwan/current/deploy/release/liwan-firewall.sh', unit['Service']['ExecStart'])
        self.assertEqual('docker.service', unit['Unit']['After'])
        self.assertEqual('docker.service', unit['Unit']['PartOf'])
        self.assertNotIn('Wants', unit['Unit'])
        self.assertEqual('multi-user.target', unit['Install']['WantedBy'])

    def test_unit_script_path_is_this_directory(self):
        self.assertTrue((HERE / 'liwan-firewall.sh').is_file())
        self.assertEqual('deploy/release', HERE.relative_to(bringup.ROOT).as_posix())


def line_of(lines, name):
    return next(line for line in lines if line.split()[1].rstrip(':') == name)


def with_config(host, extra='', **replace):
    text = CONFIG_TEXT
    for old, new in replace.items():
        text = text.replace(old, new)
    host.files[CONFIG] = regular(0o600, text=text + extra)


class Recorder:
    """An output stream that remembers which lines were flushed when."""

    def __init__(self):
        self.pending, self.flushed = [], []

    def write(self, text):
        self.pending.append(text)

    def flush(self):
        self.flushed, self.pending = self.flushed + self.pending, []


class ReportingTest(unittest.TestCase):
    def test_undecodable_config_fails_the_item_and_the_run_continues(self):
        host = seeded_host()
        host.files[CONFIG].undecodable = True
        code, lines = run(host)
        self.assertEqual('FAILED', statuses(lines)['release-config'])
        self.assertIn(f'{CONFIG} is not valid UTF-8 text', line_of(lines, 'release-config'))
        self.assertEqual('ok', statuses(lines)['package-git'])
        self.assertEqual((1, True), (code, lines[-1].startswith('RESULT: bringup incomplete')))

    def test_undecodable_shared_env_fails_the_item_that_needs_it(self):
        host = seeded_host()
        host.files[f'{SRV}/shared.env'].undecodable = True
        _, lines = run(host)
        self.assertEqual('FAILED', statuses(lines)['init-host'])
        self.assertIn('is not valid UTF-8 text', line_of(lines, 'init-host'))

    def test_an_unknown_box_profile_fails_the_size_items_without_echoing_the_value(self):
        host = seeded_host()
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + 'LIWAN_BOX_PROFILE=hunter2-bogus\n')
        _, lines = run(host)
        found = statuses(lines)
        self.assertEqual(('FAILED', 'FAILED'), (found['memory'], found['swap']))
        self.assertIn('LIWAN_BOX_PROFILE must be one of', line_of(lines, 'memory'))
        self.assertNotIn('hunter2-bogus', ' '.join(lines))

    def test_each_line_is_flushed_when_its_item_finishes_and_a_crash_costs_one_item(self):
        out, seen = Recorder(), []

        def crash(ctx):
            seen.append(list(out.flushed))
            raise RuntimeError(SECRET)

        items = [bringup.Item('first', lambda ctx: bringup.OK, 'm'), bringup.Item('crash', crash, 'm'),
                 bringup.Item('last', lambda ctx: bringup.OK, 'm')]
        code = bringup.main(['--environment', 'staging'], out=out, host=FakeHost(), registry=items)
        self.assertEqual(['ok first\n'], seen[0])
        self.assertEqual(['ok first\n', 'FAILED crash: unexpected RuntimeError\n', 'ok last\n', 'RESULT: bringup incomplete 1\n'],
                         out.flushed)
        self.assertEqual(1, code)
        self.assertNotIn(SECRET, ''.join(out.flushed))

    def test_failed_command_names_the_command_but_never_its_output(self):
        host = seeded_host()
        host.overrides.append((lambda argv: argv[0] == 'useradd', (1, SECRET)))
        _, lines = run(host, '--apply', '--post-run')
        line = line_of(lines, 'worker-user')
        self.assertTrue(line.startswith('FAILED worker-user: useradd exited 1; run it by hand to see the reason: useradd --system'))
        self.assertNotIn(SECRET, '\n'.join(lines))

    def test_secret_in_command_output_or_exception_text_never_reaches_stdout(self):
        host = seeded_host()
        host.overrides = [(lambda argv: 'ls-remote' in argv, (1, SECRET)), (lambda argv: argv[0] == 'ss', (1, SECRET)),
                          (lambda argv: argv[0] == 'docker' and 'ps' in argv, (1, SECRET))]
        _, lines = run(host, '--apply', '--post-run')
        crash = bringup.Item('crash', lambda ctx: (_ for _ in ()).throw(ValueError(SECRET)), 'm')
        _, more = run(host, registry=[crash])
        self.assertNotIn(SECRET, '\n'.join(lines + more))
        self.assertEqual('FAILED crash: unexpected ValueError', more[0])


class SafetyTest(unittest.TestCase):
    def test_a_differing_firewall_unit_is_left_alone_and_reported_once(self):
        host = seeded_host()
        host.files[f'{SYSTEMD}/liwan-firewall.service'] = regular(0o644, text='old')
        _, lines = run(host, '--apply')
        self.assertEqual(1, sum(1 for line in lines if ' firewall-unit' in line))
        self.assertIn(f'{SYSTEMD}/liwan-firewall.service differs from', line_of(lines, 'firewall-unit'))
        self.assertTrue(line_of(lines, 'firewall-unit').startswith('MISSING'))
        self.assertNotIn('systemctl enable liwan-firewall.service', host.mutations)
        self.assertNotIn(f'write_new {SYSTEMD}/liwan-firewall.service', host.mutations)
        self.assertEqual(2, host.mutations.count('systemctl daemon-reload'))  # the worker unit's and the snapshot prune's own
        self.assertEqual('old', host.files[f'{SYSTEMD}/liwan-firewall.service'].text)

    def worker_check(self, host, *args):
        item = next(item for item in bringup.REGISTRY if item.name == 'shared-worker-unit')
        return run(host, *args, registry=[item])

    def test_loaded_fenced_worker_unit_can_be_enabled_without_rewriting_it(self):
        host = seeded_host()
        adjusted = (f'[Unit]\nConditionPathExists={PERMIT}\nRequiresMountsFor={Path(PERMIT).parent}\n'
                    '[Service]\nWorkingDirectory=/opt/adjusted/current\n')
        host.files[WORKER_UNIT_PATH] = regular(text=adjusted)
        host.run(['systemctl', 'daemon-reload'])
        host.mutations.clear()
        code, lines = self.worker_check(host, '--apply')
        self.assertEqual(0, code)
        self.assertEqual('created', statuses(lines)['shared-worker-unit'])
        self.assertEqual([f'systemctl enable --no-reload {WORKER_UNIT}'], host.mutations)
        self.assertEqual(adjusted, host.files[WORKER_UNIT_PATH].text)

    def test_loaded_old_or_overridden_unit_refuses_even_with_a_fenced_file_on_disk(self):
        right = [['ConditionPathExists', False, False, PERMIT, 0]]
        for conditions, mounts, reason in (
            ([], str(Path(PERMIT).parent), 'ConditionPathExists'),
            ([['ConditionPathExists', False, False, '/run/worker-permit', 0]], str(Path(PERMIT).parent), 'ConditionPathExists'),
            ([['ConditionPathExists', True, False, PERMIT, 0]], str(Path(PERMIT).parent), 'ConditionPathExists'),
            ([['ConditionPathExists', False, True, PERMIT, 0]], str(Path(PERMIT).parent), 'ConditionPathExists'),
            (right, '/run/liwan-release', 'RequiresMountsFor'),
        ):
            with self.subTest(conditions=conditions, mounts=mounts):
                host = seeded_host()
                disk_unit = (f'[Unit]\nConditionPathExists={PERMIT}\nRequiresMountsFor={Path(PERMIT).parent}\n')
                host.files[WORKER_UNIT_PATH] = regular(text=disk_unit)
                host.enabled.add(WORKER_UNIT)
                host.worker_conditions, host.worker_mounts = conditions, mounts
                for args in ((), ('--apply',)):
                    code, lines = self.worker_check(host, *args)
                    self.assertEqual(1, code)
                    self.assertIn(reason, line_of(lines, 'shared-worker-unit'))
                self.assertEqual([], host.mutations)
                self.assertEqual(disk_unit, host.files[WORKER_UNIT_PATH].text)

    def test_a_loaded_worker_requiring_daemon_reload_is_left_for_the_operator(self):
        host = seeded_host()
        host.files[WORKER_UNIT_PATH] = regular(text=f'[Unit]\nConditionPathExists={PERMIT}\n')
        host.overrides.append((lambda argv: argv[:2] == ['systemctl', 'show'],
                               (0, f'LoadState=loaded\nNeedDaemonReload=yes\nRequiresMountsFor={Path(PERMIT).parent}\n')))
        code, lines = self.worker_check(host, '--apply')
        self.assertEqual(1, code)
        self.assertIn('needs systemctl daemon-reload', line_of(lines, 'shared-worker-unit'))
        self.assertEqual([], host.mutations)

    def test_installed_old_worker_unit_is_not_replaced(self):
        host = seeded_host()
        old = '[Service]\nWorkingDirectory=/opt/adjusted/current\n'
        host.files[WORKER_UNIT_PATH] = regular(text=old)
        code, lines = self.worker_check(host, '--apply')
        self.assertEqual(1, code)
        self.assertIn('ConditionPathExists', line_of(lines, 'shared-worker-unit'))
        self.assertEqual([], host.mutations)
        self.assertEqual(old, host.files[WORKER_UNIT_PATH].text)

    def test_only_the_firewall_unit_and_the_snapshot_prune_timer_are_started_on_apply(self):
        host = seeded_host()
        run(host, '--apply')
        self.assertIn('systemctl enable --now liwan-firewall.service', host.mutations)
        self.assertIn('systemctl enable --no-reload liwan-shared-worker.service', host.mutations)
        self.assertNotIn('systemctl enable --now liwan-shared-worker.service', host.mutations)
        self.assertEqual({'liwan-firewall.service', PRUNE_TIMER}, host.active - READINESS_UNITS)  # the seeded host already runs the readiness units

    def test_an_enabled_but_inactive_firewall_unit_is_missing_then_started_by_apply(self):
        host = seeded_host()
        run(host, '--apply')
        host.active.clear()
        host.mutations.clear()
        _, lines = run(host)
        self.assertTrue(line_of(lines, 'firewall-unit').startswith('MISSING'))
        self.assertIn('is not active', line_of(lines, 'firewall-unit'))
        self.assertEqual('ok', statuses(lines)['shared-worker-unit'])  # never required to be active
        self.assertEqual([], host.mutations)
        _, lines = run(host, '--apply')
        self.assertEqual('created', statuses(lines)['firewall-unit'])
        self.assertIn('liwan-firewall.service', host.active)

    def test_units_are_written_with_mode_0644(self):
        host = seeded_host()
        run(host, '--apply')
        for unit in ('liwan-firewall.service', 'liwan-shared-worker.service'):
            self.assertEqual(0o644, stat.S_IMODE(host.files[f'{SYSTEMD}/{unit}'].st_mode), unit)

    def init_outputs(self, host, only=None):
        for key, names in bringup.INIT_HOST_FILES.items():
            for name in names:
                if only is None or name in only:
                    host.files[f'{SRV}/{ {"LIWAN_CONTROL_CONFIG_DIR": "control/config", "LIWAN_CONTROL_PRIVATE_DIR": "control/private", "LIWAN_TENANT_REGISTRY_DIR": "state/registry"}[key] }/{name}'] = regular(0o640)

    def test_init_host_does_not_run_once_a_release_was_served(self):
        host = seeded_host()
        host.files[f'{STATE}/served.json'] = regular(0o600, text='{}')
        _, lines = run(host, '--apply')
        self.assertNotIn('init-host', host.mutations)
        line = line_of(lines, 'init-host')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn('shared-runtime.json', line)
        self.assertIn(f'run as root: /opt/liwan/current/deploy/control-plane/init-host.sh {SRV}/shared.env liwan-shared-staging', line)

    def test_init_host_does_not_run_when_only_some_outputs_exist(self):
        host = seeded_host()
        self.init_outputs(host, only={'shared-runtime.json'})
        _, lines = run(host, '--apply')
        line = line_of(lines, 'init-host')
        self.assertNotIn('init-host', host.mutations)
        self.assertIn('registry.json', line)
        self.assertNotIn(f'{SRV}/control/config/shared-runtime.json,', line)
        self.assertIn('run as root:', line)

    def test_shared_env_must_be_a_regular_file_and_not_a_symlink(self):
        host = seeded_host()
        host.files[f'{SRV}/shared.env'] = symlink_entry('/etc/passwd')
        _, lines = run(host, '--apply')
        self.assertEqual('FAILED', statuses(lines)['init-host'])
        self.assertNotIn('init-host', host.mutations)

    def test_a_0640_root_docker_or_a_0600_root_shared_env_is_accepted(self):
        """A4.1: 640 root:docker is the documented state, because the effect account reads it through the docker group."""
        cases = {'0640 root:docker': regular(0o640, gid=999, text=SHARED_TEXT),
                 '0600 root:root': regular(0o600, text=SHARED_TEXT)}
        for name, entry_ in cases.items():
            with self.subTest(name):
                host = seeded_host()
                host.files[f'{SRV}/shared.env'] = entry_
                run(host, '--apply')
                _, lines = run(host)
                self.assertEqual('ok', statuses(lines)['init-host'])
                self.assertEqual('ok', statuses(lines)['shared-db-passwords'])
                self.assertEqual('ok', statuses(lines)['shared-ai-usage-key'])

    def test_a_shared_env_group_readable_by_a_group_that_does_not_need_it_is_refused(self):
        host = seeded_host()
        host.files[f'{SRV}/shared.env'] = regular(0o640, gid=1000, text=SHARED_TEXT)
        _, lines = run(host)
        self.assertEqual('FAILED', statuses(lines)['init-host'])
        self.assertIn('a group other than root or docker', line_of(lines, 'init-host'))

    def test_a_shared_env_writable_by_group_or_other_owned_by_a_stranger_or_readable_by_other_is_refused(self):
        cases = {'0660 group writable': regular(0o660, gid=999, text=SHARED_TEXT),
                 '0664 group and other writable': regular(0o664, gid=999, text=SHARED_TEXT),
                 '0602 other writable': regular(0o602, text=SHARED_TEXT),
                 '0644 readable by other': regular(0o644, text=SHARED_TEXT),
                 'foreign owner': regular(0o600, uid=1000, text=SHARED_TEXT)}
        for name, entry_ in cases.items():
            with self.subTest(name):
                host = seeded_host()
                host.files[f'{SRV}/shared.env'] = entry_
                _, lines = run(host, '--apply')
                found = statuses(lines)
                self.assertEqual('FAILED', found['init-host'])
                self.assertEqual('FAILED', found['shared-ai-usage-key'])
                self.assertIn(f'{SRV}/shared.env must be owned by root or {bringup.WORKER_USER}', line_of(lines, 'init-host'))
                self.assertNotIn('init-host', host.mutations)

    def test_a_worker_owned_private_shared_env_is_accepted(self):
        host = seeded_host()
        run(host, '--apply')
        host.files[f'{SRV}/shared.env'] = regular(0o600, uid=990, gid=990, text=SHARED_TEXT)
        _, lines = run(host)
        self.assertEqual('ok', statuses(lines)['init-host'])

    def test_release_config_must_be_0600_and_root_owned(self):
        for name, entry_ in {'mode': regular(0o644, text=CONFIG_TEXT), 'owner': regular(0o600, uid=1000, text=CONFIG_TEXT)}.items():
            with self.subTest(name):
                host = seeded_host()
                host.files[CONFIG] = entry_
                _, lines = run(host)
                self.assertTrue(line_of(lines, 'release-config').startswith('MISSING'))
                self.assertIn('mode 0600 and owned by root', line_of(lines, 'release-config'))

    def test_credential_file_must_be_0600_and_root_owned_before_anything_reads_it(self):
        for name, entry_ in {'mode': regular(0o644, text=CREDENTIAL_TEXT), 'owner': regular(0o600, uid=1000, text=CREDENTIAL_TEXT)}.items():
            with self.subTest(name):
                host = seeded_host()
                host.files['/etc/liwan-release/github-read'] = entry_
                _, lines = run(host)
                found = statuses(lines)
                self.assertEqual(('MISSING', 'MISSING'), (found['read-credential-file'], found['read-credential-access']))
                self.assertFalse([call for call in host.calls if 'ls-remote' in call or 'login' in call])

    def test_the_worker_must_leave_docker_and_the_effect_account_is_its_only_member(self):
        """A3.1: the worker runs without docker, `liwan-effect` runs the effects with it, and no other account joins."""
        host = seeded_host()
        host.users['liwan-worker'] = (990, 990)
        host.users['liwan-effect'] = (991, 990)
        host.groups['docker'] = [999, ['liwan-worker', 'ubuntu', 'bob']]
        _, lines = run(host)
        line = line_of(lines, 'worker-user')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('liwan-worker is in group docker', line)
        self.assertIn('liwan-effect is not in group docker', line)
        self.assertIn('also has members bob, ubuntu', line)
        _, lines = run(host, '--apply')
        line = line_of(lines, 'worker-user')
        self.assertIn('also has members bob, ubuntu', line)  # foreign members are the operator's to remove
        self.assertNotIn('liwan-worker is in group docker', line)
        self.assertNotIn('liwan-effect is not in group docker', line)
        self.assertEqual(['ubuntu', 'bob', 'liwan-effect'], host.groups['docker'][1])
        self.assertEqual({(990, 990), (991, 990)}, set(host.users.values()))  # no account was deleted
        self.assertNotIn('userdel', [call[0] for call in host.calls])

    def test_duplicate_docker_gid_group_members_are_reported(self):
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, []]
        host.users['liwan-effect'] = (991, 990)
        host.users['ci-runner'] = (992, 992)
        host.groups['docker'] = [999, ['liwan-effect']]
        host.groups['docker-alias'] = [999, ['ci-runner', 'liwan-worker']]
        for args in ((), ('--apply',)):
            line = line_of(run(host, *args)[1], 'worker-user')
            self.assertTrue(line.startswith('MISSING'), line)
            self.assertIn('ci-runner', line)
            self.assertIn('liwan-worker is in group docker', line)
        self.assertEqual(['ci-runner', 'liwan-worker'], host.groups['docker-alias'][1])
        self.assertFalse([call for call in host.calls if 'ci-runner' in call])

    def test_foreign_primary_docker_members_are_reported_and_never_modified(self):
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, []]
        host.users['liwan-effect'] = (991, 990)
        host.users['ci-runner'] = (992, 999)
        host.users['daemon'] = (993, 999)
        host.groups['docker'] = [999, ['liwan-effect', 'listed']]
        for args in ((), ('--apply',)):
            line = line_of(run(host, *args)[1], 'worker-user')
            self.assertTrue(line.startswith('MISSING'), line)
            for name in ('ci-runner', 'daemon', 'listed'):
                self.assertIn(name, line)
        self.assertEqual((992, 999), host.users['ci-runner'])
        self.assertFalse([call for call in host.calls if call[0] in ('usermod', 'userdel', 'gpasswd')
                          and any(name in call for name in ('ci-runner', 'daemon', 'listed'))])

    def test_the_effect_account_primary_group_must_be_the_worker_group(self):
        """A3.1: an existing `liwan-effect` whose primary group is its own cannot read the 0640 root:liwan-worker config."""
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, []]
        host.users['liwan-effect'] = (991, 991)  # a primary group of its own, not liwan-worker
        host.groups['docker'] = [999, ['liwan-effect']]
        line = line_of(run(host)[1], 'worker-user')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('liwan-effect primary group is not liwan-worker', line)
        code, lines = run(host, '--apply')
        self.assertEqual(0, code, lines)
        self.assertIn(['usermod', '-g', 'liwan-worker', 'liwan-effect'], host.calls)
        self.assertEqual((991, 990), host.users['liwan-effect'])
        self.assertEqual('created', statuses(lines)['worker-user'])
        # A second apply has nothing left to correct.
        host.mutations.clear()
        code, lines = run(host, '--apply')
        self.assertEqual(0, code, lines)
        self.assertEqual('ok', statuses(lines)['worker-user'])
        self.assertEqual([], host.mutations)

    def test_the_pre_cutover_state_of_one_docker_member_is_no_longer_accepted(self):
        """The state A3.1 asks for until 2026-11-25 (`liwan-worker` the only `docker` member) was the wrong way round."""
        host = seeded_host()
        host.users['liwan-worker'] = (990, 990)
        host.groups['docker'] = [999, ['liwan-worker']]
        line = line_of(run(host)[1], 'worker-user')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('liwan-effect does not exist', line)
        self.assertIn('liwan-worker is in group docker', line)

    def test_the_worker_primary_group_docker_is_reported_even_when_unlisted(self):
        """A3.1: a `docker` primary gid grants docker access as much as a member-list entry, and `--apply` moves it."""
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 999), [990, []]  # 999 is docker's gid
        host.users['liwan-effect'] = (991, 990)
        host.groups['docker'] = [999, ['liwan-effect']]
        line = line_of(run(host)[1], 'worker-user')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('liwan-worker is in group docker', line)
        _, lines = run(host, '--apply')
        self.assertEqual('created', statuses(lines)['worker-user'])
        self.assertIn(['usermod', '-g', 'liwan-worker', 'liwan-worker'], host.calls)
        self.assertEqual((990, 990), host.users['liwan-worker'])
        # A second apply has nothing left to correct.
        host.mutations.clear()
        code, lines = run(host, '--apply')
        self.assertEqual((0, 'ok', []), (code, statuses(lines)['worker-user'], host.mutations))

    def test_a_missing_worker_group_fails_closed_and_apply_creates_it(self):
        """A3.1: the `liwan-worker` group is what the effect account's primary gid and the host's gid must name."""
        host = seeded_host()
        host.users['liwan-worker'] = (990, 999)  # primary gid is docker's; no `liwan-worker` group exists
        host.users['liwan-effect'] = (991, 999)
        host.groups['docker'] = [999, ['liwan-effect']]
        line = line_of(run(host)[1], 'worker-user')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('group liwan-worker does not exist', line)
        self.assertIn('liwan-worker is in group docker', line)
        _, lines = run(host, '--apply')
        self.assertEqual('created', statuses(lines)['worker-user'])
        self.assertIn(['groupadd', '--system', 'liwan-worker'], host.calls)
        worker_gid = host.groups['liwan-worker'][0]
        self.assertEqual((worker_gid, worker_gid), (host.users['liwan-worker'][1], host.users['liwan-effect'][1]))
        host.mutations.clear()
        code, lines = run(host, '--apply')
        self.assertEqual((0, 'ok', []), (code, statuses(lines)['worker-user'], host.mutations))

    def test_the_effect_primary_group_docker_is_reported_as_the_primary_group(self):
        """A3.1: a `docker` primary gid is membership (`id -Gn`), and `--apply` gives the effect its worker group."""
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, []]
        host.users['liwan-effect'] = (991, 999)  # docker as the primary group, absent from the member list
        host.groups['docker'] = [999, []]
        line = line_of(run(host)[1], 'worker-user')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('liwan-effect primary group is not liwan-worker', line)
        self.assertNotIn('liwan-effect is not in group docker', line)
        _, lines = run(host, '--apply')
        self.assertEqual('created', statuses(lines)['worker-user'])
        self.assertIn(['usermod', '-g', 'liwan-worker', 'liwan-effect'], host.calls)
        self.assertIn(['usermod', '-aG', 'docker', 'liwan-effect'], host.calls)
        self.assertEqual((991, 990), host.users['liwan-effect'])
        self.assertEqual(['liwan-effect'], host.groups['docker'][1])
        host.mutations.clear()
        code, lines = run(host, '--apply')
        self.assertEqual((0, 'ok', []), (code, statuses(lines)['worker-user'], host.mutations))

    def test_the_correct_a3_1_state_passes(self):
        """A3.1: the worker without docker, the effect with `liwan-worker` as its primary group and docker only."""
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 990), [990, ['liwan-effect']]
        host.users['liwan-effect'] = (991, 990)
        host.groups['docker'] = [999, ['liwan-effect']]
        self.assertEqual('ok', statuses(run(host)[1])['worker-user'])

    def test_apply_never_deletes_an_account_or_a_group(self):
        """A3.1: correcting the boundary leaves every account and group on the host, foreign ones included."""
        host = seeded_host()
        host.users['liwan-worker'], host.groups['liwan-worker'] = (990, 999), [990, []]
        host.users['liwan-effect'], host.users['bob'] = (991, 999), (1000, 1000)
        host.groups['bob'] = [1000, []]
        host.groups['docker'] = [999, []]
        _, lines = run(host, '--apply')
        self.assertEqual('created', statuses(lines)['worker-user'])
        self.assertEqual({'bob', 'liwan-effect', 'liwan-worker'}, set(host.users))
        self.assertTrue({'root', 'docker', 'liwan-worker', 'bob'} <= set(host.groups))
        self.assertEqual([], [call for call in host.calls if call[0] in ('userdel', 'groupdel')])

    def test_apply_creates_the_effect_boundary_on_a_bare_host(self):
        host = FakeHost()
        host.groups['docker'] = [999, ['ubuntu']]
        run(host, '--apply')
        self.assertIn(['groupadd', '--system', 'liwan-worker'], host.calls)
        self.assertIn(['useradd', '--system', '--create-home', '--home-dir', '/var/lib/liwan-worker', '--shell',
                       '/usr/sbin/nologin', '--gid', 'liwan-worker', 'liwan-worker'], host.calls)
        self.assertIn(['useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin', '--gid', 'liwan-worker',
                       'liwan-effect'], host.calls)
        self.assertNotIn(['gpasswd', '-d', 'ubuntu', 'docker'], host.calls)
        self.assertIn(['usermod', '-aG', 'docker', 'liwan-effect'], host.calls)
        self.assertEqual(['ubuntu', 'liwan-effect'], host.groups['docker'][1])


class ThresholdTest(unittest.TestCase):
    def status(self, host, name):
        return statuses(run(host)[1])[name]

    def test_disk_alert_is_70_percent_on_each_path_including_var_lib_docker(self):
        host = seeded_host()
        with_config(host, **{'LIWAN_RELEASE_DISK_PATH=/var/lib/docker': 'LIWAN_RELEASE_DISK_PATH=/data'})
        self.assertEqual('ok', self.status(host, 'disk'))
        host.disk['/var/lib/docker'] = (100, 31)
        self.assertEqual('ok', self.status(host, 'disk'))
        host.disk['/var/lib/docker'] = (100, 30)
        self.assertEqual('MISSING', self.status(host, 'disk'))
        host.disk = {'/data': (100, 30)}
        self.assertEqual('MISSING', self.status(host, 'disk'))
        host.disk = {SRV: (100, 5)}
        self.assertEqual('MISSING', self.status(host, 'disk'))

    def test_memory_and_swap_minimums_come_from_the_box_profile_of_the_shared_env_file(self):
        host = seeded_host()  # e5_6ocpu_48g: 48 GiB and no swap
        host.memory = (47 * GIB, 0)
        self.assertEqual(('ok', 'ok'), (self.status(host, 'memory'), self.status(host, 'swap')))
        host.memory = (12 * GIB, 4 * GIB)  # a 12 GiB host naming the 48 GiB profile is refused
        self.assertEqual(('MISSING', 'ok'), (self.status(host, 'memory'), self.status(host, 'swap')))
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT.replace('e5_6ocpu_48g', 'staging_12g'))
        host.memory = (11 * GIB + 512, 4 * GIB)
        self.assertEqual(('ok', 'ok'), (self.status(host, 'memory'), self.status(host, 'swap')))
        host.memory = (12 * GIB, 3 * GIB)
        self.assertEqual(('ok', 'MISSING'), (self.status(host, 'memory'), self.status(host, 'swap')))
        host.memory = (12 * GIB, 0)
        self.assertEqual('MISSING', self.status(host, 'swap'))


class CredentialProbeTest(unittest.TestCase):
    def test_the_probe_only_ever_dry_runs_and_no_token_is_in_an_argument(self):
        host = seeded_host()
        run(host, '--apply')
        pushes = [call for call in host.calls if 'push' in call]
        self.assertTrue(pushes)
        self.assertTrue(all('--dry-run' in call for call in pushes))
        self.assertNotIn('real push', host.mutations)
        self.assertEqual([], [call for call in host.calls if SECRET in ' '.join(call)])
        self.assertIn(SECRET + '\n', host.stdins)
        self.assertTrue(any(env.get('LIWAN_GITHUB_READ_TOKEN') == SECRET for env in host.envs))

    def test_the_read_token_inspects_one_release_document_without_pulling_or_removing(self):
        host = seeded_host()
        run(host)
        image = f'ghcr.io/tariiq222/liwan-release:{TAG_COMMIT}'
        inspect = host.calls.index(['docker', 'manifest', 'inspect', image])
        self.assertEqual(host.scratches[-1], host.envs[inspect]['DOCKER_CONFIG'])
        self.assertEqual([], [call for call in host.calls if 'pull' in call or 'rmi' in call])
        self.assertEqual([], [call for call in host.calls if SECRET in ' '.join(call)])
        login = host.calls.index(['docker', 'login', 'ghcr.io', '--username', 'reader', '--password-stdin'])
        self.assertEqual(SECRET + '\n', host.stdins[login])
        self.assertEqual(host.scratches[-1], host.envs[login]['DOCKER_CONFIG'])

    def test_a_registry_refusal_is_reported(self):
        for command, text in (('login', 'cannot log in'), ('manifest', 'either the release document of')):
            with self.subTest(command):
                host = seeded_host()
                host.overrides.append((lambda argv, command=command: argv[:2] == ['docker', command], (1, SECRET)))
                _, lines = run(host)
                self.assertTrue(line_of(lines, 'read-credential-access').startswith('MISSING'))
                self.assertIn(text, line_of(lines, 'read-credential-access'))

    def test_only_an_authorization_refusal_proves_the_token_cannot_write(self):
        host = seeded_host()
        self.assertEqual('ok', statuses(run(host)[1])['read-credential-access'])
        host.overrides.append((lambda argv: 'push' in argv, (1, f'fatal: Could not resolve host: github.com {SECRET}')))
        _, lines = run(host)
        self.assertEqual('FAILED read-credential-access: write probe inconclusive', line_of(lines, 'read-credential-access'))
        self.assertNotIn(SECRET, '\n'.join(lines))
        host.overrides[0] = (lambda argv: 'push' in argv, (0, ''))
        self.assertEqual('MISSING', statuses(run(host)[1])['read-credential-access'])


class ReadCredentialAccessTest(unittest.TestCase):
    def access(self, host):
        return statuses(run(host)[1])['read-credential-access']

    def ghcr_only(self, host):
        text = f'LIWAN_GHCR_READ_USER=reader\nLIWAN_GHCR_READ_TOKEN={SECRET}\n'
        host.files['/etc/liwan-release/github-read'] = regular(0o600, text=text)

    def test_a_file_with_the_ghcr_keys_only_and_read_only_scopes_is_ok_without_a_git_probe(self):
        host = seeded_host()
        self.ghcr_only(host)
        self.assertEqual('ok', self.access(host))
        self.assertEqual([], [call for call in host.calls if 'push' in call])
        self.assertFalse([env for env in host.envs if 'LIWAN_GITHUB_READ_TOKEN' in env])
        self.assertEqual([('https://api.github.com/user', SECRET)], host.https)

    def test_a_write_scope_on_the_registry_token_is_refused(self):
        for header in ('read:packages, write:packages', 'repo', ''):
            with self.subTest(header):
                host = seeded_host()
                self.ghcr_only(host)
                host.scopes = (200, {'x-oauth-scopes': header})
                self.assertEqual('MISSING', self.access(host))

    def test_a_missing_scope_header_or_a_refused_token_is_not_ok(self):
        for response in ((200, {}), (401, {'x-oauth-scopes': 'read:packages'})):
            with self.subTest(response):
                host = seeded_host()
                host.scopes = response
                self.assertEqual('MISSING', self.access(host))

    def test_with_the_git_token_a_refused_write_is_ok_and_an_accepted_one_is_not(self):
        host = seeded_host()
        self.assertEqual('ok', self.access(host))
        self.assertTrue([call for call in host.calls if 'push' in call])
        host.overrides.append((lambda argv: 'push' in argv, (0, '')))
        self.assertEqual('MISSING', self.access(host))

    def test_no_token_is_in_any_argument(self):
        host = seeded_host()
        self.access(host)
        self.assertEqual([], [call for call in host.calls if SECRET in ' '.join(call)])

    def test_the_image_of_the_release_tag_commit_is_inspected(self):
        host = seeded_host()
        self.access(host)
        self.assertIn(['docker', 'manifest', 'inspect', f'ghcr.io/tariiq222/liwan-release:{TAG_COMMIT}'], host.calls)
        self.assertNotIn(['docker', 'manifest', 'inspect', f'ghcr.io/tariiq222/liwan-release:{COMMIT}'], host.calls)

    def test_the_highest_tag_wins_by_number_and_a_peeled_line_names_the_commit(self):
        host = seeded_host()
        host.tags = (f'{"1" * 40}\trefs/tags/release/19.0.1.9.0\n{"2" * 40}\trefs/tags/release/19.0.1.10.0\n'
                     f'{"3" * 40}\trefs/tags/release/19.0.1.10.0^{{}}\n{"4" * 40}\trefs/tags/other\n')
        self.access(host)
        self.assertIn(['docker', 'manifest', 'inspect', f'ghcr.io/tariiq222/liwan-release:{"3" * 40}'], host.calls)

    def test_no_release_tag_yet_is_reported_as_a_missing_release_document(self):
        host = seeded_host()
        host.tags = ''
        _, lines = run(host)
        line = line_of(lines, 'read-credential-access')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn('no release document exists yet', line)
        self.assertNotIn('cannot', line)
        self.assertEqual([], [call for call in host.calls if call[:2] == ['docker', 'manifest']])


class PostRunTest(unittest.TestCase):
    def setUp(self):
        real_exists = Path.exists  # the fake host has no disk: the registry file the checks name counts as published
        patcher = mock.patch.object(Path, 'exists', autospec=True,
                                    side_effect=lambda path: path.name == 'registry.json' or real_exists(path))
        patcher.start()
        self.addCleanup(patcher.stop)

    def post_host(self, extra=''):
        host = seeded_host()
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + extra)
        return host

    def restore(self, host, wget, netstat=(0, f'{NETSTAT_HEADER}\n{NETSTAT_80}\n')):
        host.overrides = [(lambda argv: 'wget' in argv, wget), (lambda argv: 'netstat' in argv, netstat)]
        return statuses(run(host, '--post-run')[1])['post-run-restore-route']

    def test_restore_route_needs_a_404_status_line_and_no_443_listener(self):
        """A8.4a: the proxy image has no `ss`, so the listener list comes from busybox `netstat -ltn`."""
        host = self.post_host('LIWAN_RESTORE_DOMAIN=staging.liwanos.com\n')
        self.assertEqual('ok', self.restore(host, (8, '  HTTP/1.1 404 Not Found\n  Content-Length: 12\n')))
        self.assertEqual('MISSING', self.restore(host, (0, '  HTTP/1.1 200 OK\n  Content-Length: 1404\n  X: y\n')))
        self.assertEqual('MISSING', self.restore(host, (0, 'Content-Length: 1404\n')))
        ok_status = (8, '  HTTP/1.1 404 Not Found\n')
        self.assertEqual('MISSING', self.restore(host, ok_status, (0, f'{NETSTAT_HEADER}\n{NETSTAT_443}\n')))
        self.assertEqual('MISSING', self.restore(host, ok_status, (1, '')))
        self.assertIn(['docker', 'exec', 'liwan-shared-staging-proxy-1', 'netstat', '-ltn'], host.calls)
        self.assertEqual([], [call for call in host.calls if call[:2] == ['docker', 'exec'] and 'ss' in call])

    def test_listeners_reads_the_busybox_netstat_rows_and_the_ss_ones(self):
        busybox = [('0.0.0.0', '80'), ('::', '443'), ('127.0.0.1', '18080')]  # busybox prints `:::443`
        output = (f'{NETSTAT_HEADER}\n{NETSTAT_80}\n{NETSTAT_443}\n'
                  'tcp        0      0 127.0.0.1:18080         0.0.0.0:*               LISTEN\n'
                  'udp        0      0 0.0.0.0:53              0.0.0.0:*\n')
        self.assertEqual(busybox, bringup.listeners(output))
        self.assertEqual(busybox[2:], bringup.listeners(f'{SS_HEADER}\nLISTEN 0 4096 127.0.0.1:18080 0.0.0.0:*\n'))

    def served(self, host, **record):
        host.files[f'{STATE}/served.json'] = regular(0o600, text=json.dumps({'commit': COMMIT, **record}))

    def release_state(self, host):
        return statuses(run(host, '--post-run')[1])['post-run-release-state']

    def test_served_commit_must_match_the_commit_current_points_to(self):
        host = self.post_host()
        run(host, '--apply')
        self.assertEqual('MISSING', self.release_state(host))  # nothing served yet
        self.served(host)
        self.assertEqual('ok', self.release_state(host))
        self.served(host, commit='b' * 40)
        self.assertEqual('MISSING', self.release_state(host))
        host.files[f'{STATE}/served.json'] = regular(0o600, text='[]')
        self.assertEqual('MISSING', self.release_state(host))
        host.files[f'{STATE}/served.json'] = regular(0o600, text='not json')
        self.assertEqual('FAILED', self.release_state(host))
        self.served(host)
        host.files[f'{STATE}/run.json'] = regular(0o600)
        self.assertEqual('MISSING', self.release_state(host))
        del host.files[f'{STATE}/run.json']
        host.files[f'{STATE}/halted.json'] = regular(0o600)
        self.assertEqual('MISSING', self.release_state(host))

    def pool_served(self, host, **record):
        host.files[f'{POOL_STATE}/served.json'] = regular(0o600, text=json.dumps({'commit': COMMIT, **record}))

    def release_state_line(self, host):
        return line_of(run(host, '--post-run')[1], 'post-run-release-state')

    def test_the_records_of_the_owner_pool_are_the_ones_judged(self):
        """The release keeps one state directory per pool (``pools.PoolPaths``): reading the environment directory would
        report a host that serves the release as one that never committed it."""
        host = self.post_host()
        run(host, '--apply')
        self.pool_served(host)
        self.assertEqual('ok', self.release_state(host))
        self.pool_served(host, commit='b' * 40)
        self.assertEqual('MISSING', self.release_state(host))
        self.pool_served(host)
        host.files[f'{POOL_STATE}/run.json'] = regular(0o600)
        self.assertEqual('MISSING', self.release_state(host))
        del host.files[f'{POOL_STATE}/run.json']
        host.files[f'{POOL_STATE}/halted.json'] = regular(0o600)
        self.assertEqual('MISSING', self.release_state(host))

    def test_a_host_that_has_not_been_migrated_is_judged_by_its_pre_pool_file(self):
        """The first ``run`` migrates it, but an operator may run this item before that: the legacy file is judged, and the
        line says which file it read and where the migration puts it."""
        host = self.post_host()
        run(host, '--apply')  # A3.3 makes the pool directories, empty: that alone is not a served release
        self.served(host)
        line = self.release_state_line(host)
        self.assertTrue(line.startswith('ok'), line)
        self.assertIn(f'{STATE}/served.json', line)
        self.assertIn('before pools', line)
        self.assertIn(POOL_STATE, line)

    def test_no_state_in_either_place_is_missing_and_names_the_file(self):
        host = self.post_host()
        run(host, '--apply')
        line = self.release_state_line(host)
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn(f'{POOL_STATE}/served.json is absent: no release has been committed', line)

    def test_a_pool_plan_that_refuses_is_missing_even_when_a_release_is_served(self):
        host = self.post_host()
        with_config(host, 'LIWAN_RELEASE_OWNER_POOL=other\n')
        self.pool_served(host)
        line = self.release_state_line(host)
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('the pool plan cannot be read', line)

    def test_served_in_both_legacy_and_pool_state_is_missing_with_the_refusal_wording(self):
        host = self.post_host()
        run(host, '--apply')
        self.served(host)
        self.pool_served(host)
        line = self.release_state_line(host)
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('legacy_state_ambiguous', line)
        self.assertIn(f'{STATE} and {POOL_STATE} both hold served.json: keep one set', line)

    def test_records_split_across_legacy_and_pool_state_are_missing(self):
        host = self.post_host()
        run(host, '--apply')
        self.pool_served(host)
        host.files[f'{STATE}/run.json'] = regular(0o600)
        line = self.release_state_line(host)
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('legacy_state_ambiguous', line)
        self.assertIn(f'{STATE} and {POOL_STATE} both hold release state: keep one set', line)

    def post(self, host, name):
        return statuses(run(host, '--post-run')[1])[name]

    def only(self, host, prefix, answer):
        host.overrides = [(lambda argv: argv[:len(prefix)] == prefix, answer)]

    def test_shared_files_take_the_shape_of_the_shared_env_file(self):
        """A8.2a: the render takes the shared env file's own owner, group and mode (A4.1: 0640 root:docker), so both files
        carry one shape; 0600 owned by root or the worker is the narrower form the release also produces and reads."""
        def prepared(compose, env):
            host = self.post_host()
            host.users['liwan-worker'] = (990, 990)
            host.files[f'{SRV}/shared.compose.json'] = compose
            host.files[f'{SRV}/shared.env'] = env
            return host

        owned = regular(0o600, 990, 990, text=SHARED_TEXT)
        accepted = {'0600 liwan-worker': (regular(0o600, 990, 990), owned),
                    '0640 root:docker': (regular(0o640, 0, 999), regular(0o640, 0, 999, text=SHARED_TEXT)),
                    '0600 root:root': (regular(0o600, 0, 0), regular(0o600, 0, 0, text=SHARED_TEXT))}
        for name, (compose, env) in accepted.items():
            with self.subTest(name):
                self.assertEqual('ok', self.post(prepared(compose, env), 'post-run-shared-files'))
        refused = {'other readable': (regular(0o644, 990, 990), owned),
                   '0664': (regular(0o664, 990, 990), owned),
                   '0660': (regular(0o660, 990, 990), owned),
                   'other writable': (regular(0o602, 990, 990), owned),
                   'unrelated owner': (regular(0o600, 1000, 1000), owned),
                   'group that does not need it': (regular(0o640, 0, 1000), owned),
                   'env 0664': (regular(0o600, 990, 990), regular(0o664, 0, 999, text=SHARED_TEXT)),
                   'env unrelated owner': (regular(0o600, 990, 990), regular(0o600, 1000, 1000, text=SHARED_TEXT)),
                   'absent': (None, owned)}
        for name, (compose, env) in refused.items():
            with self.subTest(name):
                host = prepared(compose or regular(), env)
                if compose is None:
                    del host.files[f'{SRV}/shared.compose.json']
                self.assertEqual('MISSING', self.post(host, 'post-run-shared-files'))
        host = prepared(regular(0o664, 990, 990), owned)
        line = line_of(run(host, '--post-run')[1], 'post-run-shared-files')
        self.assertIn(f'{SRV}/shared.compose.json must be owned by root or {bringup.WORKER_USER}', line)
        self.assertIn('0640 root:docker', line)
        self.assertIn('found 0664 990:990', line)

    def test_ai_role_and_container_must_both_be_there(self):
        def host_with(role, containers):
            host = self.post_host()
            host.overrides = [(lambda argv: argv[:2] == ['docker', 'exec'], role), (lambda argv: argv[:2] == ['docker', 'ps'], containers)]
            return host

        self.assertEqual('ok', self.post(host_with((0, '1\n'), (0, 'Up 2 hours (healthy)\n')), 'post-run-ai-role'))
        for name, role, containers in (('no role', (0, '0\n'), (0, 'Up 2 hours (healthy)\n')),
                                       ('role query failed', (1, '1\n'), (0, 'Up 2 hours (healthy)\n')),
                                       ('unhealthy', (0, '1\n'), (0, 'Up 2 hours (unhealthy)\n')),
                                       ('no health state', (0, '1\n'), (0, 'Up 2 hours\n')),
                                       ('not up', (0, '1\n'), (0, 'Exited (1) 2 hours ago\n')),
                                       ('docker ps failed', (0, '1\n'), (1, 'Up (healthy)\n'))):
            with self.subTest(name):
                self.assertEqual('MISSING', self.post(host_with(role, containers), 'post-run-ai-role'))

    def test_pg_dump_runs_with_the_pgpass_file_on_the_tenant_port_and_its_failure_is_reported(self):
        host = self.post_host()
        self.assertEqual('ok', self.post(host, 'post-run-pg-dump'))
        call = next(call for call in host.calls if call[:2] == ['/usr/bin/pg_dump', '-h'])
        self.assertEqual(['-h', '127.0.0.1', '-p', '15433', '-U', 'postgres'], call[1:7])
        self.assertEqual('/etc/liwan-release/pgpass', host.envs[host.calls.index(call)]['PGPASSFILE'])
        self.only(host, ['/usr/bin/pg_dump'], (1, SECRET))
        self.assertEqual('MISSING', self.post(host, 'post-run-pg-dump'))
        no_pgpass = self.post_host()
        with_config(no_pgpass, **{'PGPASSFILE=/etc/liwan-release/pgpass\n': ''})
        self.assertEqual('MISSING', self.post(no_pgpass, 'post-run-pg-dump'))

    def test_runtime_role_is_asserted_as_the_admin_in_database_postgres(self):
        host = self.post_host()
        self.assertEqual('ok', self.post(host, 'post-run-runtime-role'))
        call = next(call for call in host.calls if call[:2] == ['docker', 'exec'] and '-c' in call)
        self.assertEqual(['-U', 'postgres', '-d', 'postgres'], call[4:8])
        self.only(host, ['docker', 'exec'], (1, SECRET))
        self.assertEqual('MISSING', self.post(host, 'post-run-runtime-role'))

    def test_runtime_role_assertion_gets_the_databases_the_registry_binds(self):
        host = self.post_host()
        host.overrides = [(lambda argv: argv[0] == 'node', (0, 'tenant_a\ntenant_b\n'))]
        self.assertEqual('ok', self.post(host, 'post-run-runtime-role'))
        node = next(call for call in host.calls if call[0] == 'node' and '--databases' in call)
        self.assertEqual(['--databases', f'{SRV}/state/registry/registry.json'], node[2:])
        sql = next(call for call in host.calls if call[:2] == ['docker', 'exec'] and '-c' in call)[-1]
        self.assertIn("ARRAY['tenant_a', 'tenant_b']", sql)

    def test_runtime_role_counts_a_published_demo_as_bound_and_an_untrusted_demo_registry_as_none(self):
        with tempfile.TemporaryDirectory() as raw:
            registry = Path(raw) / 'registry.json'

            def bound() -> str:
                host = self.post_host()
                host.files[f'{SRV}/shared.env'].text = host.files[f'{SRV}/shared.env'].text.replace(
                    f'LIWAN_DEMO_REGISTRY_DIR={SRV}/control/state/demo-registry', f'LIWAN_DEMO_REGISTRY_DIR={raw}')
                host.overrides = [(lambda argv: argv[0] == 'node', (0, 'tenant_a\n'))]
                self.assertEqual('ok', self.post(host, 'post-run-runtime-role'))
                sql = next(call for call in host.calls if call[:2] == ['docker', 'exec'] and '-c' in call)[-1]
                return re.search(r'ARRAY\[(.*?)\]', sql).group(1)

            self.assertEqual("'tenant_a'", bound())  # nothing was ever published
            target = {'host': 'demo-0123456789ab.example.test', 'tenantId': 'demo_0123456789ab', 'database': 'liwan_demo_0123456789ab',
                      'filestore': 'liwan_demo_0123456789ab', 'enabled': True, 'registryRevision': 1}
            registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [target]}))
            self.assertEqual("'tenant_a', 'liwan_demo_0123456789ab'", bound())
            registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [{**target, 'database': 'stray_db'}]}))
            self.assertEqual("'tenant_a'", bound())

    def test_runtime_role_row_names_an_unbound_granted_database(self):
        host = self.post_host()
        host.overrides = [(lambda argv: argv[0] == 'node', (0, 'tenant_a\n')),
                          (lambda argv: argv[:2] == ['docker', 'exec'], (3, 'ERROR:  unbound_database_granted: stray_db\n'))]
        line = line_of(run(host, '--post-run')[1], 'post-run-runtime-role')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn('unbound_database_granted: stray_db', line)

    def test_runtime_role_row_is_never_ok_when_the_registry_cannot_be_read(self):
        for name, answer in (('node failed', (1, SECRET)), ('invalid name', (0, 'Bad-Name\n'))):
            with self.subTest(name):
                host = self.post_host()
                host.overrides = [(lambda argv: argv[0] == 'node', answer)]
                line = line_of(run(host, '--post-run')[1], 'post-run-runtime-role')
                self.assertTrue(line.startswith('MISSING'))
                self.assertIn('cannot read the bound databases', line)
                self.assertNotIn(SECRET, line)
                self.assertFalse(any(call[:2] == ['docker', 'exec'] and '-c' in call for call in host.calls))

    def test_postgres_client_and_server_must_be_16_4_or_later(self):
        for client, server, expected in (('pg_dump (PostgreSQL) 16.4', '16.4\n', 'ok'), ('pg_dump (PostgreSQL) 16.3', '16.4\n', 'MISSING'),
                                         ('pg_dump (PostgreSQL) 16.4', '16.3 (Debian)\n', 'MISSING'), ('pg_dump (PostgreSQL) 17.0', '17.0\n', 'ok')):
            with self.subTest(client, server=server):
                host = self.post_host()
                host.versions['/usr/bin/pg_dump'] = client
                self.only(host, ['docker', 'exec'], (0, server))
                self.assertEqual(expected, self.post(host, 'post-run-postgres-floor'))

    def test_db_passwords_must_both_be_set_and_differ(self):
        for name, text, expected in (('both', SHARED_TEXT, 'ok'), ('same', SHARED_TEXT.replace('admin-pass', 'runtime-pass'), 'MISSING'),
                                     ('no admin', SHARED_TEXT.replace('DB_ADMIN_PASSWORD=admin-pass\n', ''), 'MISSING')):
            with self.subTest(name):
                host = seeded_host()
                host.files[f'{SRV}/shared.env'] = regular(0o600, text=text)
                self.assertEqual(expected, statuses(run(host)[1])['shared-db-passwords'])

    def test_optional_twilio_verify_values_are_checked_together_without_exposing_them(self):
        settings = {'LIWAN_TWILIO_VERIFY_SERVICE_SID': 'VA' + 'a' * 32,
                    'LIWAN_TWILIO_VERIFY_API_KEY_SID': 'SK' + 'b' * 32,
                    'LIWAN_TWILIO_VERIFY_API_KEY_SECRET': 'c' * 32}
        for field, value in ((None, ''), *[(key, '') for key in settings],
                             ('LIWAN_TWILIO_VERIFY_API_KEY_SECRET', 'REPLACE_WITH_SECRET'),
                             ('LIWAN_TWILIO_VERIFY_API_KEY_SECRET', 'مثال'),
                             ('LIWAN_TWILIO_VERIFY_API_KEY_SECRET', 'replace_with_secret'),
                             ('LIWAN_TWILIO_VERIFY_SERVICE_SID', 'VA/other'),
                             ('LIWAN_TWILIO_VERIFY_API_KEY_SID', 'AC' + 'e' * 32)):
            with self.subTest(field=field, valid=field is None):
                values = settings if field is None else {**settings, field: value}
                host = seeded_host()
                text = SHARED_TEXT + ''.join(f'{key}={val}\n' for key, val in values.items())
                host.files[f'{SRV}/shared.env'] = regular(0o600, text=text)
                _, lines = run(host)
                self.assertEqual(statuses(lines)['shared-required-values'], 'MISSING' if field else 'ok')
                if field:
                    self.assertIn(field, ' '.join(lines))
                self.assertNotIn('c' * 32, ' '.join(lines))

    def test_required_operator_values_must_be_filled_in(self):
        for name, key, text, expected in (
                ('all set', None, SHARED_TEXT, 'ok'),
                ('absent secret ring', 'LIWAN_SECRET_KEYS', SHARED_TEXT.replace(f'LIWAN_SECRET_KEYS={SECRET_RING}\n', ''), 'MISSING'),
                ('absent current id', 'LIWAN_SECRET_KEY_ID', SHARED_TEXT.replace('LIWAN_SECRET_KEY_ID=k1\n', ''), 'MISSING'),
                ('placeholder secret ring', 'LIWAN_SECRET_KEYS',
                 SHARED_TEXT.replace(SECRET_RING, 'REPLACE_WITH_GENERATED_SECRET_KEYRING'), 'MISSING'),
                ('placeholder current id', 'LIWAN_SECRET_KEY_ID',
                 SHARED_TEXT.replace('LIWAN_SECRET_KEY_ID=k1', 'LIWAN_SECRET_KEY_ID=REPLACE_WITH_CURRENT_KEY_ID'), 'MISSING'),
                ('empty mail', 'ODOO_MAIL_UPSTREAM_PASSWORD', SHARED_TEXT.replace(f'ODOO_MAIL_UPSTREAM_PASSWORD={SECRET}relay',
                                                                                 'ODOO_MAIL_UPSTREAM_PASSWORD='), 'MISSING'),
                ('placeholder', 'AI_TOKEN_KEY', SHARED_TEXT.replace(f'AI_TOKEN_KEY={SECRET}ai', 'AI_TOKEN_KEY=REPLACE_WITH_GENERATED_AI_TOKEN_KEY'),
                 'MISSING'),
                ('placeholder restored dir', 'LIWAN_RESTORE_REGISTRY_DIR',
                 SHARED_TEXT.replace(f'LIWAN_RESTORE_REGISTRY_DIR={SRV}/control/state/restore-registry',
                                     'LIWAN_RESTORE_REGISTRY_DIR=REPLACE_WITH_RESTORE_REGISTRY_DIR'), 'MISSING'),
                ('non-digit template id', 'LIWAN_AUTHENTICA_TEMPLATE_ID',
                 SHARED_TEXT.replace('LIWAN_AUTHENTICA_TEMPLATE_ID=501234', 'LIWAN_AUTHENTICA_TEMPLATE_ID=template-1'),
                 'MISSING'),
                ('restore registry outside the state dir', 'LIWAN_RESTORE_REGISTRY_DIR',
                 SHARED_TEXT.replace(f'LIWAN_RESTORE_REGISTRY_DIR={SRV}/control/state/restore-registry',
                                     f'LIWAN_RESTORE_REGISTRY_DIR={SRV}/data/restore-registry'), 'MISSING'),
                ('absent demo registry', 'LIWAN_DEMO_REGISTRY_DIR',
                 SHARED_TEXT.replace(f'LIWAN_DEMO_REGISTRY_DIR={SRV}/control/state/demo-registry\n', ''), 'MISSING'),
                ('demo registry is the restore registry', 'LIWAN_DEMO_REGISTRY_DIR',
                 SHARED_TEXT.replace(f'LIWAN_DEMO_REGISTRY_DIR={SRV}/control/state/demo-registry',
                                     f'LIWAN_DEMO_REGISTRY_DIR={SRV}/control/state/restore-registry'), 'MISSING')):
            with self.subTest(name):
                host = seeded_host()
                host.files[f'{SRV}/shared.env'] = regular(0o600, text=text)
                code, lines = run(host)
                self.assertEqual(expected, statuses(lines)['shared-required-values'])
                if key is not None:
                    self.assertIn(key, ' '.join(lines))
                    self.assertNotIn(SECRET, ' '.join(lines))
                    self.assertNotIn(SECRET_RING, ' '.join(lines))

    def test_odoo_ring_requires_valid_unique_ids_canonical_keys_and_a_current_id(self):
        extended = base64.urlsafe_b64encode(b'\x01' * 48).decode()
        for name, old, new, expected in (
                ('valid two keys', SECRET_RING, f'{SECRET_RING},k2:{extended}', 'ok'),
                ('bad id', SECRET_RING, SECRET_RING.replace('k1:', 'Upper:'), 'MISSING'),
                ('duplicate id', SECRET_RING, f'{SECRET_RING},k1:{extended}', 'MISSING'),
                ('short key', SECRET_RING, f'{SECRET_RING},k2:eA==', 'MISSING'),
                ('malformed encoding', SECRET_RING, f'{SECRET_RING}!', 'MISSING'),
                ('unknown current', 'LIWAN_SECRET_KEY_ID=k1', 'LIWAN_SECRET_KEY_ID=k2', 'MISSING')):
            with self.subTest(name):
                host = seeded_host()
                host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT.replace(old, new))
                _, lines = run(host)
                self.assertEqual(expected, statuses(lines)['shared-required-values'])
                self.assertNotIn(SECRET_RING, ' '.join(lines))
                self.assertNotIn(extended, ' '.join(lines))

    def test_the_zatca_test_documents_switch_is_refused_outside_staging_wherever_it_is_set(self):
        self.assert_refused_outside_staging('LIWAN_ZATCA_TEST_DOCUMENTS')

    def test_the_test_checkout_switch_is_refused_outside_staging_wherever_it_is_set(self):
        self.assert_refused_outside_staging('LIWAN_PAYMENTS_TEST_CHECKOUT')

    def assert_refused_outside_staging(self, key):
        line = f'{key}=1\n'
        for name, environment, policy, shared, config, process, expected in (
                ('production, empty', 'production', 'explicit', f'{key}=\n', '', {}, 'ok'),
                ('production, shared file', 'production', 'explicit', line, '', {}, 'MISSING'),
                ('production, another value', 'production', 'explicit', f'{key}=0\n', '', {}, 'MISSING'),
                ('production, release config', 'production', 'explicit', '', line, {}, 'MISSING'),
                ('production, process environment', 'production', 'explicit', '', '', {key: '1'}, 'MISSING'),
                ('production, shared file with empty overrides', 'production', 'explicit', line, f'{key}=\n', {key: ''}, 'MISSING'),
                ('production, release config with empty process value', 'production', 'explicit', '', line, {key: ''}, 'MISSING'),
                ('production, process value with empty release config', 'production', 'explicit', '', f'{key}=\n', {key: '1'}, 'MISSING'),
                ('production that follows the highest tag', 'production', 'highest', line, '', {}, 'MISSING'),
                ('the host of the vendor workspace', 'production-liwan', 'highest', line, '', {}, 'MISSING'),
                ('a name that only looks like staging', 'stagingold', 'highest', line, '', {}, 'MISSING'),
                ('staging, shared file', 'staging', 'highest', line, '', {}, 'ok'),
                ('staging, process environment', 'staging', 'highest', '', '', {key: '1'}, 'ok'),
                ('another staging, whatever its tag policy', 'staging-x86', 'explicit', line, '', {}, 'ok')):
            with self.subTest(name), mock.patch.dict(os.environ, process):
                host = seeded_host()
                host.files[f'/etc/liwan-release/{environment}.env'] = regular(0o600, text=CONFIG_TEXT + config)
                host.files[f'{SRV}/shared.env'] = regular(
                    0o600, text=f'{SHARED_TEXT}LIWAN_RELEASE_TAG_POLICY={policy}\n{shared}')
                out = io.StringIO()
                bringup.main(['--environment', environment], out=out, host=host)
                self.assertEqual(expected, statuses(out.getvalue().splitlines())['shared-required-values'])
                self.assertEqual(expected == 'MISSING', f'{key} is set' in out.getvalue())

    def test_process_ring_overrides_are_included_in_preflight(self):
        host = seeded_host()
        with mock.patch.dict(os.environ, {'LIWAN_SECRET_KEY_ID': 'unlisted'}):
            _, lines = run(host)
        self.assertEqual('MISSING', statuses(lines)['shared-required-values'])
        self.assertNotIn('unlisted', ' '.join(lines))

    def test_ai_usage_key_must_be_64_hex(self):
        for name, text, expected in (('good', SHARED_TEXT, 'ok'), ('absent', SHARED_TEXT.replace(f'LIWAN_AI_USAGE_KEY={USAGE_KEY}\n', ''), 'MISSING'),
                                     ('placeholder', SHARED_TEXT.replace(USAGE_KEY, 'REPLACE_WITH_GENERATED_AI_USAGE_ROOT_SECRET'), 'MISSING')):
            with self.subTest(name):
                host = seeded_host()
                host.files[f'{SRV}/shared.env'] = regular(0o600, text=text)
                self.assertEqual(expected, statuses(run(host)[1])['shared-ai-usage-key'])

    # --- A3.2b tenant storage files
    STORAGE = f'{SRV}/control/tenant-storage'

    def storage_host(self, shared_extra=''):
        host = seeded_host()
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + shared_extra)
        host.files[f'{SRV}/control'] = directory(0o750)
        return host

    def test_apply_makes_the_directory_and_a_random_naming_key_owned_by_the_container_user(self):
        host = self.storage_host()
        run(host, '--apply')
        folder, key = host.files[self.STORAGE], host.files[f'{self.STORAGE}/oci_naming_key']
        self.assertEqual((0o700, 0, 0), (stat.S_IMODE(folder.st_mode), folder.st_uid, folder.st_gid))
        self.assertEqual((0o400, 10001, 10001), (stat.S_IMODE(key.st_mode), key.st_uid, key.st_gid))
        self.assertRegex(key.text, r'^[0-9a-f]{64}$')
        self.assertNotIn(f'{self.STORAGE}/oci_provision_key', host.files)  # bring-up never creates the OCI signing key

    def test_the_naming_key_is_never_replaced_and_never_printed(self):
        host = self.storage_host()
        run(host, '--apply')
        first = host.files[f'{self.STORAGE}/oci_naming_key'].text
        host.mutations.clear()
        _, lines = run(host, '--apply')
        self.assertEqual(first, host.files[f'{self.STORAGE}/oci_naming_key'].text)
        self.assertEqual([], [m for m in host.mutations if self.STORAGE in m])
        self.assertNotIn(first, '\n'.join(lines))

    def test_the_signing_key_is_required_only_once_tenant_storage_is_configured(self):
        host = self.storage_host()
        run(host, '--apply')
        self.assertEqual('ok', statuses(run(host)[1])['tenant-storage-files'])
        configured = self.storage_host('OCI_TENANCY_OCID=ocid1.tenancy.oc1..x\n')
        run(configured, '--apply')
        lines = run(configured)[1]
        self.assertEqual('MISSING', statuses(lines)['tenant-storage-files'])
        self.assertIn('oci_provision_key absent', '\n'.join(lines))
        configured.files[f'{self.STORAGE}/oci_provision_key'] = regular(0o400, 10001, 10001, text='synthetic signing key body')
        self.assertEqual('ok', statuses(run(configured)[1])['tenant-storage-files'])
        self.assertNotIn('synthetic signing key body', '\n'.join(run(configured)[1]))

    def test_wrong_modes_or_owners_of_the_storage_files_are_reported(self):
        for name, path, entry_ in (('naming key readable by group', f'{self.STORAGE}/oci_naming_key', regular(0o440, 10001, 10001, text='k')),
                                   ('naming key owned by root', f'{self.STORAGE}/oci_naming_key', regular(0o400, 0, 0, text='k')),
                                   ('directory open to others', self.STORAGE, directory(0o755))):
            with self.subTest(name):
                host = self.storage_host()
                run(host, '--apply')
                host.files[path] = entry_
                self.assertEqual('MISSING', statuses(run(host)[1])['tenant-storage-files'])

    def test_a_shared_env_without_the_directory_key_is_reported_and_nothing_is_created(self):
        host = self.storage_host()
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT.replace(f'LIWAN_TENANT_STORAGE_FILES_DIR={SRV}/control/tenant-storage\n', ''))
        _, lines = run(host, '--apply')
        self.assertEqual('MISSING', statuses(lines)['tenant-storage-files'])
        self.assertEqual([], [m for m in host.mutations if 'tenant-storage' in m])

    def test_empty_database_port_keys_mean_the_release_defaults(self):
        host = self.post_host('LIWAN_DB_HOST_PORT=\nLIWAN_CONTROL_DB_HOST_PORT=\n')
        self.post(host, 'post-run-pg-dump')
        self.assertEqual('15433', next(call for call in host.calls if call[:2] == ['/usr/bin/pg_dump', '-h'])[4])
        self.only(host, ['ss'], (0, f'{SS_HEADER}\nLISTEN 0 4096 0.0.0.0:15433 0.0.0.0:*\n'))
        self.assertEqual('MISSING', self.post(host, 'post-run-listeners'))
        self.only(host, ['ss'], (0, f'{SS_HEADER}\nLISTEN 0 4096 0.0.0.0:15432 0.0.0.0:*\n'))
        self.assertEqual('MISSING', self.post(host, 'post-run-listeners'))
        self.only(host, ['ss'], (0, f'{SS_HEADER}\nLISTEN 0 4096 127.0.0.1:15433 0.0.0.0:*\nLISTEN 0 4096 127.0.0.1:15432 0.0.0.0:*\n'))
        self.assertEqual('ok', self.post(host, 'post-run-listeners'))

    def test_only_the_openship_container_may_use_the_host_network(self):
        host = self.post_host()
        for output, expected in (('', 'ok'), ('openship-edge\n', 'ok'), ('openship-edge\nliwan-proxy-1\n', 'MISSING')):
            with self.subTest(output):
                self.only(host, ['docker', 'ps'], (0, output))
                self.assertEqual(expected, self.post(host, 'post-run-host-network'))
        self.only(host, ['docker', 'ps'], (1, ''))
        self.assertEqual('MISSING', self.post(host, 'post-run-host-network'))

    def test_the_edge_must_answer_with_a_good_status_and_valid_tls(self):
        host = self.post_host('LIWAN_PROSPECT_HOST=prospect.example.com\n')
        for answer, expected in (((0, '200 0'), 'ok'), ((0, '301 0'), 'ok'), ((0, '200 19'), 'MISSING'), ((0, '404 0'), 'MISSING'),
                                 ((60, '000 20'), 'MISSING'), ((0, ''), 'MISSING')):
            with self.subTest(answer):
                self.only(host, ['curl'], answer)
                self.assertEqual(expected, self.post(host, 'post-run-edge-answer'))
        self.assertIn('https://prospect.example.com/favicon.ico', next(call for call in host.calls if call[0] == 'curl'))
        self.assertEqual('MISSING', self.post(self.post_host(), 'post-run-edge-answer'))

    def test_the_worker_must_be_active_and_log_a_tick(self):
        host = self.post_host()
        unit_active, ticking = (lambda argv: argv[:2] == ['systemctl', 'is-active']), (lambda argv: argv[0] == 'journalctl')
        for name, active, journal, expected in (
                ('ticking', (0, 'active\n'), (0, 'x commercial_scheduler_tick done\n'), 'ok'),
                ('inactive', (3, 'inactive\n'), (0, 'commercial_scheduler_tick\n'), 'MISSING'),
                ('no tick', (0, 'active\n'), (0, 'started\n'), 'MISSING'),
                ('journal failed', (0, 'active\n'), (1, 'commercial_scheduler_tick\n'), 'MISSING')):
            with self.subTest(name):
                host.overrides = [(unit_active, active), (ticking, journal)]
                self.assertEqual(expected, self.post(host, 'post-run-worker-ticks'))


class ReleaseProofTest(unittest.TestCase):
    """A4.7a/A8.2c: the signing key and its directory, the pinned public key, and the proof transport."""

    def item(self, host, name):
        return statuses(run(host)[1])[name]

    def test_openssl_must_generate_sign_and_verify_ed25519(self):
        host = seeded_host()
        host.openssl_ed25519 = False
        line = line_of(run(host)[1], 'release-proof-openssl')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn('OpenSSL 3', line)
        host.openssl_ed25519 = True
        _, lines = run(host)
        self.assertEqual('ok', statuses(lines)['release-proof-openssl'])
        probe = [call for call in host.calls if call[:2] == ['openssl', 'genpkey']][0]
        probe_out = probe[probe.index('-out') + 1]
        self.assertTrue(any(probe_out.startswith(f'{path}/') for path in host.scratches), probe_out)
        self.assertTrue(any(call[:2] == ['openssl', 'pkeyutl'] for call in host.calls))
        # The probe leaves nothing behind and never prints a path it used.
        self.assertEqual([], [path for path in host.scratches if os.path.exists(path)])
        self.assertNotIn(probe_out, '\n'.join(lines))

    def test_the_openssl_probe_passes_whatever_the_caller_umask_is(self):
        """A4.7a: the probe key files get the mode the proof check accepts, so a host umask of 0002 cannot make it MISSING."""
        for umask in (0o002, 0o022):
            with self.subTest(umask=oct(umask)):
                previous = os.umask(umask)
                try:
                    host = seeded_host()
                    _, lines = run(host)
                finally:
                    os.umask(previous)
                self.assertEqual('ok', statuses(lines)['release-proof-openssl'])
                scratch = host.scratches[-1]
                self.assertEqual([], [line for line in lines if scratch in line])

    def test_the_openssl_probe_signs_a_message_file_exactly_as_the_release_does(self):
        """A4.7a: `pkeyutl -rawin` cannot size a pipe, so a probe that fed the message on stdin was MISSING on a host
        whose real signing worked; the probe now makes the release's own calls through proof.py."""
        host = seeded_host()
        run(host)
        pkeyutl = [call for call in host.calls if call[:2] == ['openssl', 'pkeyutl']]
        self.assertEqual(2, len(pkeyutl), pkeyutl)
        for call in pkeyutl:
            self.assertIn('-rawin', call)
            self.assertIn('-in', call)  # a seekable file: `-rawin` reads the message from it
            self.assertIsNone(host.stdins[host.calls.index(call)])

    def test_apply_makes_the_directory_and_the_key_pair_once(self):
        host = seeded_host()
        self.assertEqual('MISSING', self.item(host, 'release-proof-dir'))
        code, lines = run(host, '--apply')
        self.assertEqual(0, code, lines)
        self.assertEqual({'created'}, {statuses(lines)['release-proof-dir'], statuses(lines)['release-proof-key']})
        folder, key, public = host.files[PROOF_DIR], host.files[PROOF_KEY], host.files[PROOF_KEY + '.pub']
        self.assertEqual((0o755, 0, 0), (stat.S_IMODE(folder.st_mode), folder.st_uid, folder.st_gid))
        self.assertEqual((0o600, 0), (stat.S_IMODE(key.st_mode), key.st_uid))
        self.assertEqual((0o644, 0), (stat.S_IMODE(public.st_mode), public.st_uid))
        key.text, public.text = 'existing key', 'pub:existing key'
        host.mutations.clear()
        code, second = run(host, '--apply')
        self.assertEqual(0, code)
        self.assertEqual({'ok'}, set(statuses(second).values()))
        self.assertEqual(('existing key', 'pub:existing key'),
                         (host.files[PROOF_KEY].text, host.files[PROOF_KEY + '.pub'].text))
        self.assertEqual([], [m for m in host.mutations if PROOF_KEY in m or PROOF_DIR in m])

    def test_a_stale_or_mismatched_public_key_is_reported_and_apply_never_mints_a_mismatch(self):
        host = seeded_host()
        run(host, '--apply')
        host.files[PROOF_KEY].text = 'SECRET-PRIVATE-KEY-BODY'
        host.files[PROOF_KEY + '.pub'].text = 'STALE-PUBLIC-KEY-BODY'
        line = line_of(run(host)[1], 'release-proof-key')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('does not match', line)
        self.assertNotIn('SECRET-PRIVATE-KEY-BODY', line)
        self.assertNotIn('STALE-PUBLIC-KEY-BODY', line)
        # If the private key is lost while the old .pub remains, --apply must NOT mint a new mismatched key.
        del host.files[PROOF_KEY]
        host.mutations.clear()
        _, applied = run(host, '--apply')
        self.assertEqual('MISSING', statuses(applied)['release-proof-key'])
        self.assertNotIn(PROOF_KEY, host.files)
        self.assertEqual('STALE-PUBLIC-KEY-BODY', host.files[PROOF_KEY + '.pub'].text)
        self.assertEqual([], [m for m in host.mutations if PROOF_KEY in m])

    def test_a_wrong_mode_or_a_directory_the_shared_env_file_disagrees_with_is_reported(self):
        host = seeded_host()
        run(host, '--apply')
        host.files[PROOF_KEY] = regular(0o644, text='k')
        self.assertIn('expected 0600 0', line_of(run(host)[1], 'release-proof-key'))
        host.files[PROOF_DIR] = directory(0o750)
        self.assertIn('expected 0755 0:0', line_of(run(host)[1], 'release-proof-dir'))
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT.replace(
            f'LIWAN_RELEASE_PROOF_DIR={PROOF_DIR}\n', 'LIWAN_RELEASE_PROOF_DIR=/srv/elsewhere/proof\n'))
        self.assertIn('/srv/elsewhere/proof', line_of(run(host)[1], 'release-proof-dir'))

    def test_proof_dir_missing_from_the_shared_env_file_is_reported_as_missing(self):
        host = seeded_host()
        host.files[PROOF_DIR] = directory(0o755)
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT.replace(
            f'LIWAN_RELEASE_PROOF_DIR={PROOF_DIR}\n', ''))
        line = line_of(run(host)[1], 'release-proof-dir')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('absent from the shared env file', line)
        self.assertIn('both', line)
        self.assertIn(CONFIG, line)
        # --apply also refuses to create the directory until shared.env names it too.
        del host.files[PROOF_DIR]
        host.mutations.clear()
        _, applied = run(host, '--apply')
        self.assertEqual('MISSING', statuses(applied)['release-proof-dir'])
        self.assertNotIn(PROOF_DIR, host.files)

    def test_the_pinned_public_key_is_required_only_where_a_proof_is_required(self):
        self.assertEqual('ok', self.item(seeded_host(), 'release-proof-public-key'))
        pinned = '/etc/liwan-release/staging-release-proof.pub'
        host = seeded_host()
        with_config(host, f'{bringup.PROOF_URL_KEY}={PROOF_URL}\n{bringup.PROOF_PUBLIC_KEY_KEY}={pinned}\n')
        line = line_of(run(host)[1], 'release-proof-public-key')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn(f'{pinned} absent', line)
        self.assertIn('copy the signing environment', line)
        host.files[pinned] = regular(0o644, text='public key')
        self.assertEqual('ok', self.item(host, 'release-proof-public-key'))
        for name, found in (('writable by others', regular(0o666, text='public key')),
                            ('owned by another user', regular(0o644, 501, 0, text='public key'))):
            with self.subTest(name):
                host.files[pinned] = found
                self.assertEqual('MISSING', self.item(host, 'release-proof-public-key'))
        url_only = seeded_host()
        with_config(url_only, f'{bringup.PROOF_URL_KEY}={PROOF_URL}\n')
        self.assertIn('set together or not at all', line_of(run(url_only)[1], 'release-proof-public-key'))

    def test_pinning_the_environments_own_public_key_is_refused(self):
        own_pub = PROOF_KEY + '.pub'
        copied = '/etc/liwan-release/copied-own.pub'

        def copied_key(text):
            return lambda h: h.files.__setitem__(copied, regular(0o644, text=text))

        def copied_without_pub(text):
            def setup(h):
                del h.files[PROOF_KEY + '.pub']  # a deleted .pub must not disable the refusal
                h.files[copied] = regular(0o644, text=text)
            return setup

        for name, pinned_path, setup in (
                ('direct path', own_pub, lambda h: None),
                ('parent traversal', '/etc/liwan-release/../liwan-release/staging-release-proof.key.pub', lambda h: None),
                ('symlinked parent dir', '/etc/liwan-link/staging-release-proof.key.pub',
                 lambda h: h.files.__setitem__('/etc/liwan-link', symlink_entry('/etc/liwan-release'))),
                ('copied own key bytes', copied, copied_key('pub:openssl-made')),
                ('copied own key with an extra newline', copied, copied_key('pub:openssl-made\n')),
                ('copied own key with crlf line endings', copied, copied_key('pub:openssl-made\r\n')),
                ('copied own key without the .pub beside it', copied, copied_without_pub('pub:openssl-made'))):
            with self.subTest(name):
                host = seeded_host()
                run(host, '--apply')
                setup(host)
                with_config(host, f'{bringup.PROOF_URL_KEY}={PROOF_URL}\n{bringup.PROOF_PUBLIC_KEY_KEY}={pinned_path}\n')
                line = line_of(run(host)[1], 'release-proof-public-key')
                self.assertTrue(line.startswith('MISSING'), line)
                self.assertIn('own signing public key', line)
                self.assertNotIn('pub:openssl-made', line)
                self.assertNotIn('openssl-made', line)

    def test_a_signing_key_openssl_cannot_read_blocks_a_pinned_key(self):
        """No derived key means no pinned key can be shown not to be this environment's own, so the item is MISSING."""
        host = seeded_host()
        run(host, '--apply')
        host.openssl_ed25519 = False  # openssl reads no key on this host at all
        pinned = '/etc/liwan-release/source-release-proof.pub'
        host.files[pinned] = regular(0o644, text='pub:someone-else')
        with_config(host, f'{bringup.PROOF_URL_KEY}={PROOF_URL}\n{bringup.PROOF_PUBLIC_KEY_KEY}={pinned}\n')
        line = line_of(run(host)[1], 'release-proof-public-key')
        self.assertTrue(line.startswith('MISSING'), line)
        self.assertIn('cannot be read as a private key', line)
        self.assertNotIn('openssl-made', line)

    def test_the_proof_egress_requires_404_with_the_route_marker_header(self):
        pinned = '/etc/liwan-release/source-release-proof.pub'
        host = seeded_host()
        with_config(host, f'{bringup.PROOF_URL_KEY}={PROOF_URL}\n{bringup.PROOF_PUBLIC_KEY_KEY}={pinned}\n')
        cases = (
            ((0, 'HTTP/2 404 \r\nx-liwan-release-proof: 1\r\n\r\n'), 'ok'),
            ((0, 'HTTP/1.1 404 Not Found\r\nX-Liwan-Release-Proof: 1\r\n\r\n'), 'ok'),
            # A bare 404 from a wrong host or an older edge without the release-proof route must be MISSING.
            ((0, 'HTTP/2 404 \r\nserver: Caddy\r\n\r\n'), 'MISSING'),
            ((0, 'HTTP/2 404 \r\nx-liwan-release-proof: 0\r\n\r\n'), 'MISSING'),
            ((0, 'HTTP/2 200 \r\nx-liwan-release-proof: 1\r\n\r\n'), 'MISSING'),
            ((0, 'HTTP/2 502 \r\n\r\n'), 'MISSING'),
            ((6, ''), 'MISSING'),
            ((0, ''), 'MISSING'),
        )
        for answer, expected in cases:
            with self.subTest(answer=answer):
                host.overrides = [(lambda argv: argv[0] == 'curl', answer)]
                self.assertEqual(expected, statuses(run(host, '--post-run')[1])['release-proof-egress'])
        probe = [call for call in host.calls if call[0] == 'curl' and call[-1].startswith(PROOF_URL)][0]
        self.assertEqual(f'{PROOF_URL}{bringup.PROOF_PROBE_COMMIT}.json', probe[-1])
        self.assertIn('--max-time', probe)
        self.assertIn('-D', probe)
        # The probe speaks HTTPS to the edge itself: no proxy of the host may answer it, and no other scheme is tried.
        self.assertEqual('*', probe[probe.index('--noproxy') + 1])
        self.assertEqual('=https', probe[probe.index('--proto') + 1])
        # Nothing configured: the environment requires no proof, so the item checks no transport.
        self.assertEqual('ok', statuses(run(seeded_host(), '--post-run')[1])['release-proof-egress'])

    def test_a_message_names_the_key_and_never_the_proof_url(self):
        """The URL is the transport of a private signature; the release path does not print it either."""
        pinned = '/etc/liwan-release/source-release-proof.pub'
        host = seeded_host()
        with_config(host, f'{bringup.PROOF_URL_KEY}={PROOF_URL}\n{bringup.PROOF_PUBLIC_KEY_KEY}={pinned}\n')
        for answer, expected in (((0, 'HTTP/2 200 \r\n\r\n'), 'MISSING'),
                                 ((0, 'HTTP/2 404 \r\n\r\n'), 'MISSING'),
                                 ((6, ''), 'MISSING'),
                                 ((0, ''), 'MISSING')):
            with self.subTest(answer=answer):
                host.overrides = [(lambda argv: argv[0] == 'curl', answer)]
                line = line_of(run(host, '--post-run')[1], 'release-proof-egress')
                self.assertTrue(line.startswith(expected), line)
                self.assertIn(bringup.PROOF_URL_KEY, line)
                self.assertNotIn(PROOF_URL, line)
                self.assertNotIn(bringup.PROOF_PROBE_COMMIT, line)

    def test_an_explicit_environment_must_name_the_proof_pair(self):
        """Production's policy is `explicit`: an unset pair is a missing item, never a green gate that is off."""
        host = seeded_host()
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + 'LIWAN_RELEASE_TAG_POLICY=explicit\n')
        for item in ('release-proof-public-key', 'release-proof-egress'):
            with self.subTest(item):
                line = line_of(run(host, '--post-run')[1], item)
                self.assertTrue(line.startswith('MISSING'), line)
                self.assertIn('LIWAN_RELEASE_TAG_POLICY=explicit', line)
                self.assertIn(bringup.PROOF_URL_KEY, line)
                self.assertIn(bringup.PROOF_PUBLIC_KEY_KEY, line)
        # With the pair, the same host is checked as before.
        with_config(host, f'{bringup.PROOF_URL_KEY}={PROOF_URL}\n{bringup.PROOF_PUBLIC_KEY_KEY}=/etc/liwan-release/s.pub\n')
        host.files['/etc/liwan-release/s.pub'] = regular(0o644, text='public key')
        self.assertEqual('ok', self.item(host, 'release-proof-public-key'))
        host.overrides = [(lambda argv: argv[0] == 'curl', (0, 'HTTP/2 404 \r\nx-liwan-release-proof: 1\r\n\r\n'))]
        self.assertEqual('ok', statuses(run(host, '--post-run')[1])['release-proof-egress'])

    def test_a_proof_url_that_is_not_https_or_has_no_trailing_slash_is_reported(self):
        pinned = '/etc/liwan-release/source-release-proof.pub'
        for url in ('http://app.staging.example.test/_liwan/release-proof/',
                    'https://app.staging.example.test/_liwan/release-proof'):
            with self.subTest(url=url):
                host = seeded_host()
                with_config(host, f'{bringup.PROOF_URL_KEY}={url}\n{bringup.PROOF_PUBLIC_KEY_KEY}={pinned}\n')
                line = line_of(run(host, '--post-run')[1], 'release-proof-egress')
                self.assertTrue(line.startswith('MISSING'))
                self.assertIn('ending in /', line)


class TenantStorageItemsTest(unittest.TestCase):
    """A3.2b, A4.13 to A4.15: the settings, stack and flag items of tenant storage."""
    STORAGE = f'{SRV}/control/tenant-storage'
    SETTINGS = (('OCI_TENANCY_OCID', 'ocid1.tenancy.oc1..example'), ('OCI_USER_OCID', 'ocid1.user.oc1..example'),
                ('OCI_FINGERPRINT', 'aa:bb:cc'), ('OCI_COMPARTMENT_OCID', 'ocid1.compartment.oc1..example'))
    STACK_TEMPLATE = ('services:\n'
                      '  tenant-storage:\n'
                      '    profiles: [tenant-storage]\n'
                      '    environment:\n'
                      '      HTTPS_PROXY: http://tenant-storage-egress:3128\n'
                      '  tenant-storage-egress:\n'
                      '    profiles: [tenant-storage]\n'
                      'networks:\n'
                      '  tenant_storage: { internal: true }\n')

    def resolved(self, **overrides):
        """The resolved compose file the release writes: both services, the four settings in the provisioner's environment."""
        environment = dict(self.SETTINGS)
        environment.update(overrides)
        return {'services': {bringup.TENANT_STORAGE_PROFILE: {'environment': environment},
                             bringup.TENANT_STORAGE_EGRESS: {'environment': {}}}}

    def prepared(self, flag=None, settings=True, files=True, stack=True):
        host = seeded_host()
        extra = ''.join(f'{key}={value}\n' for key, value in self.SETTINGS if settings)
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + extra)
        host.files[f'{SRV}/shared.compose.json'] = regular(0o600, text=json.dumps(self.resolved()))
        if files:
            host.files[self.STORAGE] = directory(0o700)
            host.files[f'{self.STORAGE}/oci_naming_key'] = regular(0o400, 10001, 10001, text='ab' * 32)
            host.files[f'{self.STORAGE}/oci_provision_key'] = regular(0o400, 10001, 10001, text='synthetic signing key body')
        if not stack:
            del host.files['/opt/liwan/current/deploy/stack/compose.yml']
        host.files['/opt/liwan/current'] = symlink_entry(f'/opt/liwan/releases/{COMMIT}')
        if flag is not None:
            host.files[str(bringup.SHARED_WORKER_ENV_FILE)] = regular(0o600, text=f'{bringup.TENANT_STORAGE_FLAG_KEY}={flag}\n')
        return host

    def found(self, host, *argv):
        return statuses(run(host, *argv)[1])

    def test_the_oci_settings_are_empty_while_tenant_storage_is_off_and_all_required_once_started(self):
        self.assertEqual('ok', self.found(self.prepared(settings=False))['tenant-storage-settings'])
        self.assertEqual('ok', self.found(self.prepared())['tenant-storage-settings'])
        partial = self.prepared(settings=False)
        partial.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + 'OCI_TENANCY_OCID=ocid1.tenancy.oc1..example\n')
        line = line_of(run(partial)[1], 'tenant-storage-settings')
        self.assertTrue(line.startswith('MISSING'))
        for key in ('OCI_USER_OCID', 'OCI_FINGERPRINT', 'OCI_COMPARTMENT_OCID'):
            self.assertIn(key, line)
        flagged = self.prepared(flag='true', settings=False)
        self.assertTrue(line_of(run(flagged)[1], 'tenant-storage-settings').startswith('MISSING'))

    def test_a_stale_resolved_compose_file_is_named_with_the_release_to_run(self):
        host = self.prepared()
        host.files[f'{SRV}/shared.compose.json'] = regular(0o600, text=json.dumps(self.resolved(OCI_TENANCY_OCID='')))
        line = line_of(run(host)[1], 'tenant-storage-settings')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn('carries no OCI_TENANCY_OCID', line)
        self.assertIn('release again so the rendered compose file carries the settings', line)
        host.files[f'{SRV}/shared.compose.json'] = regular(
            0o600, text=json.dumps(self.resolved(OCI_USER_OCID='ocid1.user.oc1..other')))
        line = line_of(run(host)[1], 'tenant-storage-settings')
        self.assertIn('carries a different OCI_USER_OCID than the shared env file', line)

    def test_the_resolved_compose_file_keeps_both_services(self):
        host = self.prepared()
        self.assertEqual('ok', self.found(host)['tenant-storage-settings'])
        resolved = self.resolved()
        del resolved['services'][bringup.TENANT_STORAGE_EGRESS]
        host.files[f'{SRV}/shared.compose.json'] = regular(0o600, text=json.dumps(resolved))
        self.assertIn(f'has no service {bringup.TENANT_STORAGE_EGRESS}', line_of(run(host)[1], 'tenant-storage-settings'))

    def test_a_missing_resolved_compose_file_names_the_release_hint(self):
        host = self.prepared()
        del host.files[f'{SRV}/shared.compose.json']
        line = line_of(run(host)[1], 'tenant-storage-settings')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn(f'{SRV}/shared.compose.json is absent', line)
        self.assertIn('trigger the liwan-staging-release job (A7.1)', line)
        self.assertIn('. /etc/liwan-release/github-read', line)
        self.assertIn('/opt/liwan/current/deploy/release/release.py run --environment staging', line)

    def test_the_runtime_config_compose_file_is_used_when_the_shared_env_names_none(self):
        host = self.prepared()
        host.files[f'{SRV}/shared.env'] = regular(
            0o600, text=SHARED_TEXT.replace(f'{bringup.SHARED_COMPOSE_KEY}={SRV}/shared.compose.json\n', '')
            + ''.join(f'{key}={value}\n' for key, value in self.SETTINGS))
        host.files[f'{SRV}/control/config'] = directory(0o750)
        host.files[f'{SRV}/control/config/shared-runtime.json'] = regular(
            0o600, text=json.dumps({'composeFile': f'{SRV}/shared.compose.json'}))
        self.assertEqual('ok', self.found(host)['tenant-storage-settings'])
        del host.files[f'{SRV}/control/config/shared-runtime.json']
        line = line_of(run(host)[1], 'tenant-storage-settings')
        self.assertIn(f'names no {bringup.SHARED_COMPOSE_KEY}', line)
        self.assertIn('trigger the liwan-staging-release job (A7.1)', line)

    def test_the_flag_guard_sees_a_stale_resolved_compose_file(self):
        host = self.prepared(flag='true')
        host.files[f'{SRV}/shared.compose.json'] = regular(0o600, text=json.dumps(self.resolved(OCI_COMPARTMENT_OCID='')))
        line = line_of(run(host)[1], 'tenant-storage-enabled')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn('carries no OCI_COMPARTMENT_OCID', line)

    def test_the_stack_item_needs_the_provisioner_and_its_egress_proxy_in_the_served_checkout(self):
        self.assertEqual([], bringup.storage_stack_problems(bringup.compose_services(REAL_STACK_COMPOSE)))
        host = self.prepared()
        self.assertEqual('ok', self.found(host)['tenant-storage-stack'])
        cases = {'no provisioner': self.STACK_TEMPLATE.replace('  tenant-storage:\n', '  another-service:\n'),
                 'no egress proxy': self.STACK_TEMPLATE.replace('  tenant-storage-egress:\n', '  another-proxy:\n'),
                 'no profile': self.STACK_TEMPLATE.replace('profiles: [tenant-storage]', 'profiles: [other]', 1),
                 'no proxy route': self.STACK_TEMPLATE.replace('http://tenant-storage-egress:3128', 'http://another-proxy:3128')}
        for name, text in cases.items():
            with self.subTest(name):
                host.files['/opt/liwan/current/deploy/stack/compose.yml'] = regular(0o644, text=text)
                self.assertTrue(line_of(run(host)[1], 'tenant-storage-stack').startswith('MISSING'))
        del host.files['/opt/liwan/current/deploy/stack/compose.yml']
        self.assertIn('is absent', line_of(run(host)[1], 'tenant-storage-stack'))

    def test_any_value_but_exactly_true_keeps_the_flag_off(self):
        for flag in (None, 'false', '1', 'True', 'yes'):
            with self.subTest(flag):
                self.assertEqual('ok', self.found(self.prepared(flag=flag, settings=False, files=False))['tenant-storage-enabled'])

    def test_the_flag_is_ok_only_when_the_files_settings_and_stack_are_all_there(self):
        self.assertEqual('ok', self.found(self.prepared(flag='true'))['tenant-storage-enabled'])
        for name, host in (('settings', self.prepared(flag='true', settings=False)),
                           ('files', self.prepared(flag='true', files=False)),
                           ('stack', self.prepared(flag='true', stack=False))):
            with self.subTest(name):
                line = line_of(run(host)[1], 'tenant-storage-enabled')
                self.assertTrue(line.startswith('MISSING'))
                self.assertIn(f'{bringup.TENANT_STORAGE_FLAG_KEY}=true in {bringup.SHARED_WORKER_ENV_FILE}', line)
                self.assertIn(f'set {bringup.TENANT_STORAGE_FLAG_KEY} to false', line)

    def test_the_signing_key_is_required_once_the_flag_turns_storage_on(self):
        host = self.prepared(flag='true', settings=False, files=False)
        line = line_of(run(host)[1], 'tenant-storage-files')
        self.assertIn(f'{self.STORAGE}/oci_provision_key absent', line)
        self.assertIn('OCI API signing key', line)

    def test_the_control_env_file_the_shared_env_names_carries_the_flag_too(self):
        host = self.prepared()
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + ''.join(f'{k}={v}\n' for k, v in self.SETTINGS)
                                                   + f'{bringup.CONTROL_ENV_KEY}={SRV}/control/control.env\n')
        host.files[f'{SRV}/control/control.env'] = regular(0o600, text=f'{bringup.TENANT_STORAGE_FLAG_KEY}=true\n')
        self.assertEqual('ok', self.found(host)['tenant-storage-enabled'])
        host.files[f'{SRV}/shared.env'] = regular(0o600, text=SHARED_TEXT + f'{bringup.CONTROL_ENV_KEY}={SRV}/control/control.env\n')
        line = line_of(run(host)[1], 'tenant-storage-enabled')
        self.assertTrue(line.startswith('MISSING'))
        self.assertIn(f'{SRV}/control/control.env', line)

    def test_apply_never_generates_the_signing_key_and_a_second_apply_changes_nothing(self):
        host = self.prepared(flag='true', files=False)
        found = self.found(host, '--apply')
        self.assertEqual(('MISSING', 'MISSING', 'ok', 'ok'),
                         (found['tenant-storage-files'], found['tenant-storage-enabled'],
                          found['tenant-storage-settings'], found['tenant-storage-stack']))
        self.assertNotIn(f'{self.STORAGE}/oci_provision_key', host.files)
        self.assertEqual((0o700, 0o400), (stat.S_IMODE(host.files[self.STORAGE].st_mode),
                                          stat.S_IMODE(host.files[f'{self.STORAGE}/oci_naming_key'].st_mode)))
        host.files[f'{self.STORAGE}/oci_provision_key'] = regular(0o400, 10001, 10001, text='synthetic signing key body')
        host.mutations.clear()
        _, second = run(host, '--apply')
        self.assertEqual({'ok'}, set(statuses(second).values()))
        self.assertEqual([], host.mutations)


class ReadinessGatesTest(unittest.TestCase):
    """The gates of package 10: alert channel, timers, effect boundary, backup units, recovery record, database OOM score."""

    def line(self, host, name, *args):
        return line_of(run(host, *args)[1], name)

    def post(self, host, name):
        return self.line(host, name, '--post-run')

    def config(self, host, text):
        host.files[CONFIG] = regular(0o600, text=text)

    def test_every_gate_is_in_the_registry_and_passes_on_the_prepared_host(self):
        gates = ['alert-channel', 'effect-gate-scope', 'effect-network-socket', 'timer-control-backup',
                 'timer-control-backup-daily', 'timer-tenant-backup', 'timer-host-checks', 'timer-host-watch',
                 'tenant-backup-unit', 'tenant-backup-now', 'control-backup-unit', *CADENCE_GATES.values()]
        post = ['post-run-recovery-record', 'post-run-database-oom']
        by_name = {item.name: item for item in bringup.REGISTRY}
        self.assertTrue(all(not by_name[name].post_run for name in gates))
        self.assertTrue(all(by_name[name].post_run for name in post))
        host = seeded_host()
        found = statuses(run(host, '--post-run')[1])
        self.assertEqual({'ok'}, {found[name] for name in gates + post})

    def test_alert_channel_passes_with_email_or_telegram_alone(self):
        host = seeded_host()
        self.config(host, CONFIG_TEXT.replace('LIWAN_ALERT_SMTP_', 'X_'))
        self.assertTrue(self.line(host, 'alert-channel').startswith('MISSING'))
        self.config(host, CONFIG_TEXT.replace('LIWAN_ALERT_SMTP_', 'X_') + 'LIWAN_ALERT_TELEGRAM_BOT_TOKEN=t\nLIWAN_ALERT_TELEGRAM_CHAT_ID=1\n')
        self.assertEqual('ok alert-channel', self.line(host, 'alert-channel'))

    def test_alert_channel_is_missing_when_none_is_set_or_one_is_partial_and_never_prints_a_value(self):
        for name, text in (('none', CONFIG_TEXT.replace('LIWAN_ALERT_SMTP_', 'X_')),
                           ('email without a recipient', CONFIG_TEXT.replace('LIWAN_ALERT_SMTP_TO=ops@example.test\n', '')),
                           ('telegram without a chat', CONFIG_TEXT.replace('LIWAN_ALERT_SMTP_', 'X_') + f'LIWAN_ALERT_TELEGRAM_BOT_TOKEN={SECRET}\n'),
                           ('user without a password', CONFIG_TEXT + f'LIWAN_ALERT_SMTP_PASSWORD={SECRET}\n')):
            with self.subTest(name):
                host = seeded_host()
                self.config(host, text)
                line = self.line(host, 'alert-channel')
                self.assertTrue(line.startswith('MISSING alert-channel:'), line)
                self.assertNotIn(SECRET, line)
        host = seeded_host()
        self.config(host, CONFIG_TEXT.replace('LIWAN_ALERT_SMTP_TO=ops@example.test\n', ''))
        self.assertIn('LIWAN_ALERT_SMTP_TO', self.line(host, 'alert-channel'))

    def test_each_timer_must_be_enabled(self):
        for unit in bringup.READINESS_TIMERS:
            with self.subTest(unit):
                host = seeded_host()
                name = f'timer-{unit.removeprefix("liwan-").removesuffix(".timer")}'
                self.assertEqual(f'ok {name}', self.line(host, name))
                host.enabled.discard(unit)
                self.assertIn(f'{unit} is not enabled', self.line(host, name))
        self.assertNotIn('liwan-control-backup-check.timer', bringup.READINESS_TIMERS)

    def prune_item(self, host, *args, environment='staging'):
        """The one line of the snapshot prune item, run alone."""
        out = io.StringIO()
        item = next(item for item in bringup.REGISTRY if item.name == 'snapshot-prune-timer')
        bringup.main(['--environment', environment, *args], out=out, host=host, registry=[item])
        return out.getvalue().splitlines()[0]

    def installed_prune_host(self):
        host = seeded_host()
        self.assertEqual('created snapshot-prune-timer', self.prune_item(host, '--apply'))
        return host

    def test_the_snapshot_prune_timer_is_required(self):
        self.assertFalse(next(item for item in bringup.REGISTRY if item.name == 'snapshot-prune-timer').post_run)
        host = seeded_host()
        line = self.prune_item(host)
        self.assertTrue(line.startswith('MISSING snapshot-prune-timer:'), line)
        self.assertIn(f'{SYSTEMD}/liwan-snapshot-prune@.service is not installed', line)
        self.assertEqual([], host.mutations)
        host = self.installed_prune_host()
        self.assertEqual([*(f'write_new {SYSTEMD}/{name}' for name in bringup.SNAPSHOT_PRUNE_UNITS),
                          'systemctl daemon-reload', f'systemctl enable --now {PRUNE_TIMER}'], host.mutations)
        for name in bringup.SNAPSHOT_PRUNE_UNITS:
            installed = host.files[f'{SYSTEMD}/{name}']
            self.assertEqual((CONTROL_PLANE / name).read_text(encoding='utf-8'), installed.text)
            self.assertEqual(0o644, stat.S_IMODE(installed.st_mode))
        self.assertEqual('ok snapshot-prune-timer', self.prune_item(host))
        for units, problem in ((host.enabled, 'is not enabled'), (host.active, 'is not active')):
            units.discard(PRUNE_TIMER)
            self.assertIn(f'{PRUNE_TIMER} {problem}', self.prune_item(host))
            self.assertEqual('created snapshot-prune-timer', self.prune_item(host, '--apply'))

    def test_a_missing_prune_unit_file_is_written_beside_the_installed_one(self):
        for name in bringup.SNAPSHOT_PRUNE_UNITS:
            with self.subTest(name):
                host = self.installed_prune_host()
                del host.files[f'{SYSTEMD}/{name}']
                host.mutations.clear()
                self.assertIn(f'{SYSTEMD}/{name} is not installed', self.prune_item(host))
                self.assertEqual('created snapshot-prune-timer', self.prune_item(host, '--apply'))
                self.assertEqual([f'write_new {SYSTEMD}/{name}', 'systemctl daemon-reload', f'systemctl enable --now {PRUNE_TIMER}'],
                                 host.mutations)

    def test_a_differing_prune_unit_file_is_left_for_the_operator(self):
        for name in bringup.SNAPSHOT_PRUNE_UNITS:
            with self.subTest(name):
                host = seeded_host()
                host.files[f'{SYSTEMD}/{name}'] = regular(0o644, text='old')
                line = self.prune_item(host, '--apply')
                self.assertTrue(line.startswith('MISSING snapshot-prune-timer:'), line)
                self.assertEqual('old', host.files[f'{SYSTEMD}/{name}'].text)
                self.assertEqual([], host.mutations)  # nor is the other file written, or the timer enabled
        host = self.installed_prune_host()
        host.files[f'{SYSTEMD}/{name}'].text += '# edited\n'
        self.assertIn(f'{SYSTEMD}/{name} differs from {CONTROL_PLANE / name}', self.prune_item(host))

    def test_every_problem_of_the_prune_units_is_named_at_once(self):
        service, timer = (f'{SYSTEMD}/{name}' for name in bringup.SNAPSHOT_PRUNE_UNITS)
        host = self.installed_prune_host()
        del host.files[service]
        host.files[timer].text += '# edited\n'
        host.active.discard(PRUNE_TIMER)
        host.mutations.clear()
        for args in ((), ('--apply',)):
            line = self.prune_item(host, *args)
            for problem in (f'{service} is not installed', f'{timer} differs from ', f'{PRUNE_TIMER} is not active'):
                self.assertIn(problem, line)
            self.assertEqual([], host.mutations)

    def test_the_prune_timer_of_another_environment_does_not_count(self):
        host = self.installed_prune_host()
        host.files['/etc/liwan-release/production.env'] = regular(0o600, text=CONFIG_TEXT)
        self.assertIn('liwan-snapshot-prune@production.timer is not enabled', self.prune_item(host, environment='production'))

    def test_the_prune_timer_waits_for_the_release_config(self):
        host = seeded_host()
        del host.files[CONFIG]
        self.assertIn(bringup.NEEDS_CONFIG.detail, self.prune_item(host, '--apply'))
        self.assertEqual([], host.mutations)

    def test_the_directories_of_the_state_are_made_before_the_prune_timer_starts(self):
        """The command makes missing state directories itself, 0700, which the ``directories`` item would then refuse."""
        host = seeded_host()
        run(host, '--apply')
        self.assertLess(host.mutations.index(f'make_dir {POOL_STATE}'), host.mutations.index(f'systemctl enable --now {PRUNE_TIMER}'))

    def test_the_gate_with_docker_must_run_with_the_local_scope(self):
        for name, exec_start in (('network scope', EFFECT_EXEC.replace('--scope local', '--scope network')),
                                 ('no scope', EFFECT_EXEC.replace(' --scope local', '')),
                                 ('scope not last', EFFECT_EXEC.replace('--scope local', '--scope local --extra')),
                                 ('a second command', f'{EFFECT_EXEC}\nExecStart={EFFECT_EXEC}'),
                                 ('no argv', '{ path=/usr/bin/python3 }'), ('nothing', '')):
            with self.subTest(name):
                host = seeded_host()
                host.loaded_units[bringup.EFFECT_UNIT]['ExecStart'] = exec_start
                line = self.line(host, 'effect-gate-scope')
                self.assertTrue(line.startswith('MISSING effect-gate-scope:'), line)
                self.assertIn('--scope local', line)
        host = seeded_host()
        del host.loaded_units[bringup.EFFECT_UNIT]
        self.assertIn('has not loaded liwan-effect@.service', self.line(host, 'effect-gate-scope'))

    def test_effect_and_worker_env_files_never_name_a_network_secret(self):
        for path in ('/etc/liwan/effect.env', '/etc/liwan/shared-worker.env'):
            for key in bringup.NETWORK_ONLY_ENV:
                with self.subTest(path=path, key=key):
                    host = seeded_host()
                    host.files[path] = regular(0o600, text=f'LIWAN_BACKUP_KEY_ID=k1\n{key}={SECRET}\n')
                    line = self.line(host, 'effect-gate-scope')
                    self.assertTrue(line.startswith('MISSING effect-gate-scope:'), line)
                    self.assertIn(f'{path} names {key}', line)
                    self.assertNotIn(SECRET, line)

    def test_empty_values_and_the_network_env_file_are_not_a_problem(self):
        host = seeded_host()
        host.files['/etc/liwan/effect.env'] = regular(0o600, text='LIWAN_BACKUP_KEY_ID=k1\nLIWAN_BACKUP_S3_PRUNE_ACCESS_KEY=\n')
        host.files['/etc/liwan/shared-worker.env'] = regular(0o600, text='LIWAN_TENANT_DELETION_ENABLED=true\n')
        host.files['/etc/liwan/effect-network.env'] = regular(0o600, text=f'LIWAN_TELEPHONY_ADMIN_TOKEN={SECRET}\n')
        self.assertEqual('ok effect-gate-scope', self.line(host, 'effect-gate-scope'))

    def test_the_network_gate_socket_must_be_enabled(self):
        host = seeded_host()
        self.assertEqual('ok effect-network-socket', self.line(host, 'effect-network-socket'))
        host.enabled.discard('liwan-effect-network.socket')
        self.assertIn('liwan-effect-network.socket is not enabled', self.line(host, 'effect-network-socket'))

    def test_the_loaded_backup_units_carry_the_three_runtime_directory_lines(self):
        for item, unit in (('tenant-backup-unit', bringup.TENANT_BACKUP_UNIT), ('tenant-backup-now', bringup.TENANT_BACKUP_NOW_UNIT),
                           ('control-backup-unit', bringup.CONTROL_BACKUP_UNIT)):
            for key, wrong in (('RuntimeDirectory', ''), ('RuntimeDirectoryMode', '0755'), ('RuntimeDirectoryPreserve', 'no')):
                with self.subTest(unit=unit, key=key):
                    host = seeded_host()
                    host.loaded_units[unit][key] = wrong
                    line = self.line(host, item)
                    self.assertTrue(line.startswith(f'MISSING {item}:'), line)
                    self.assertIn(f'loaded {unit} lacks {key}={bringup.BACKUP_LOCK_RUNTIME[key]}', line)
            with self.subTest(unit=unit, loaded=False):
                host = seeded_host()
                del host.loaded_units[unit]
                self.assertIn(f'systemd has not loaded {unit}', self.line(host, item))

    def cadence_line(self, timer, *calendars):
        host = seeded_host()
        host.loaded_units[timer] = timer_properties(*calendars)
        return self.line(host, CADENCE_GATES[timer])

    def test_the_shipped_tenant_cadence_passes(self):
        self.assertEqual('ok tenant-backup-cadence', self.line(seeded_host(), 'tenant-backup-cadence'))

    def test_the_shipped_control_cadence_passes(self):
        self.assertEqual('ok control-backup-cadence', self.line(seeded_host(), 'control-backup-cadence'))

    def assert_hourly_drop_in_reported(self, timer):
        name = CADENCE_GATES[timer]
        line = self.cadence_line(timer, '*-*-* *:15:00 UTC')
        self.assertTrue(line.startswith(f'MISSING {name}:'), line)
        self.assertIn(f'loaded {timer}: 3600 s pass between two starts', line)
        self.assertIn('the RPO of 3600 s', line)
        self.assertIn('drop-in', line)

    def test_an_hourly_drop_in_is_reported_against_the_rpo(self):
        self.assert_hourly_drop_in_reported(bringup.TENANT_BACKUP_TIMER)

    def test_an_hourly_control_drop_in_is_reported_against_the_rpo(self):
        self.assert_hourly_drop_in_reported(bringup.CONTROL_BACKUP_TIMER)

    def test_the_captured_hourly_tenant_timer_is_reported_with_what_to_do(self):
        host = seeded_host()
        host.loaded_units[bringup.TENANT_BACKUP_TIMER] = captured(CAPTURED_TENANT)
        line = self.line(host, 'tenant-backup-cadence')
        self.assertTrue(line.startswith('MISSING tenant-backup-cadence:'), line)
        for part in ('reinstall liwan-tenant-backup.timer from deploy/control-plane/', 'daemon-reload', 'restart the timer',
                     'reset-failed liwan-tenant-backup.service', '3600 s pass between two starts'):
            self.assertIn(part, line)

    def test_the_captured_tenant_timer_with_the_stopgap_drop_in_passes(self):
        host = seeded_host()
        host.loaded_units[bringup.TENANT_BACKUP_TIMER] = captured(CAPTURED_TENANT_DROP_IN)
        self.assertEqual('ok tenant-backup-cadence', self.line(host, 'tenant-backup-cadence'))

    def test_the_captured_control_timer_without_a_zone_passes(self):
        host = seeded_host()
        host.loaded_units[bringup.CONTROL_BACKUP_TIMER] = captured(CAPTURED_CONTROL)
        host.loaded_units[DAILY_TIMER] = captured(CAPTURED_DAILY)
        self.assertEqual('ok control-backup-cadence', self.line(host, 'control-backup-cadence'))

    def test_the_daily_control_timer_alone_does_not_keep_the_rpo(self):
        host = seeded_host()
        del host.loaded_units[bringup.CONTROL_BACKUP_TIMER]
        host.loaded_units[DAILY_TIMER] = captured(CAPTURED_DAILY)
        line = self.line(host, 'control-backup-cadence')
        self.assertTrue(line.startswith('MISSING control-backup-cadence:'), line)
        self.assertIn('systemd has not loaded liwan-control-backup.timer', line)

    def test_each_cadence_item_shows_one_shipped_timer_per_call(self):
        # Several units in one call print blocks split by an empty line; one call each keeps them apart.
        host = seeded_host()
        run(host)
        shows = [call for call in host.calls if call[:2] == ['systemctl', 'show'] and 'TimersCalendar' in call[2]]
        self.assertEqual([[timer] for timer in CADENCE_GATES], [call[3:] for call in shows])
        for timer in CADENCE_GATES:
            self.assertTrue((CONTROL_PLANE / timer).is_file(), timer)

    def test_every_calendar_entry_of_a_timer_counts(self):
        # Built from systemd's documented form (one line per entry); no captured host has a timer with two entries.
        line = self.cadence_line(bringup.TENANT_BACKUP_TIMER, '*-*-* *:15:00 UTC', '*-*-* *:45:00 UTC')
        self.assertEqual('ok tenant-backup-cadence', line)

    def test_an_unreadable_calendar_is_reported(self):
        for timer, name in CADENCE_GATES.items():
            with self.subTest(timer):
                line = self.cadence_line(timer, '*-*-* *:00/30:00', '*-*-* *:15,45:00 UTC')
                self.assertTrue(line.startswith(f'MISSING {name}:'), line)
                self.assertIn('cannot read the calendar *-*-* *:00/30:00', line)
                self.assertIn('*-*-* *:15,45:00 UTC', line)
                self.assertIn('no OnCalendar= entry', self.cadence_line(timer))

    def test_a_timer_that_is_not_loaded_is_missing(self):
        for timer, name in CADENCE_GATES.items():
            with self.subTest(timer):
                host = seeded_host()
                del host.loaded_units[timer]
                line = self.line(host, name)
                self.assertTrue(line.startswith(f'MISSING {name}:'), line)
                self.assertIn(f'systemd has not loaded {timer}', line)

    def test_the_on_demand_backup_needs_its_socket_and_the_backup_scope(self):
        host = seeded_host()
        self.assertEqual('ok tenant-backup-now', self.line(host, 'tenant-backup-now'))
        host.enabled.discard(bringup.TENANT_BACKUP_NOW_SOCKET)
        self.assertIn('liwan-tenant-backup-now.socket is not enabled', self.line(host, 'tenant-backup-now'))
        host = seeded_host()
        host.loaded_units[bringup.TENANT_BACKUP_NOW_UNIT]['ExecStart'] = EFFECT_EXEC
        self.assertIn('the loaded liwan-tenant-backup-now@.service does not run the gate with --scope backup',
                      self.line(host, 'tenant-backup-now'))

    def test_the_control_backup_marker_directory_stays_inside_the_unit_state_directory(self):
        work = 'LIWAN_CONTROL_BACKUP_WORK_ROOT=/var/lib/liwan-control-backup/work\n'
        for name, text, ok in (
                ('set inside', work + 'LIWAN_CONTROL_BACKUP_STATE_DIR=/var/lib/liwan-control-backup/work.state\n', True),
                ('default from the work root', work, True),
                ('set outside', work + 'LIWAN_CONTROL_BACKUP_STATE_DIR=/var/tmp/marker\n', False),
                ('set by a path that climbs out', work + 'LIWAN_CONTROL_BACKUP_STATE_DIR=/var/lib/liwan-control-backup/../x\n', False),
                ('default outside', 'LIWAN_CONTROL_BACKUP_WORK_ROOT=/var/tmp/work\n', False),
                ('neither set', 'LIWAN_BACKUP_KEY_ID=k1\n', False)):
            with self.subTest(name):
                host = seeded_host()
                host.files[CONTROL_BACKUP_ENV] = regular(0o600, text=text)
                line = self.line(host, 'control-backup-unit')
                self.assertEqual(ok, line == 'ok control-backup-unit', line)
                self.assertNotIn('/var/tmp', line)
        host = seeded_host()
        del host.files[CONTROL_BACKUP_ENV]
        self.assertIn(f'{CONTROL_BACKUP_ENV} does not exist', self.line(host, 'control-backup-unit'))

    def test_a_timer_or_socket_enabled_but_not_running_is_missing(self):
        for unit in sorted(READINESS_UNITS):
            with self.subTest(unit):
                host = seeded_host()
                host.active.discard(unit)
                found = statuses(run(host)[1])
                name = SOCKET_GATES.get(unit, f'timer-{unit.removeprefix("liwan-").removesuffix(".timer")}')
                self.assertEqual('MISSING', found[name])
                self.assertIn(f'{unit} is not active', self.line(host, name))

    def test_a_ring_named_only_by_a_ring_env_file_is_explained(self):
        host = seeded_host()
        host.fingerprints = {**FINGERPRINTS}
        record = json.loads(RECORD_TEXT)
        record['fingerprints']['backup-key:k9'] = 'aaaaaaaaaaaaaaaa'
        host.files[RECORD] = regular(0o600, text=json.dumps(record))
        line = self.post(host, 'post-run-recovery-record')
        self.assertIn('1 recorded entries are no longer in use', line)
        self.assertIn('control-backup.env', line)

    def test_constants_match_the_real_unit_files_and_the_compose_service_names(self):
        unit_parser = configparser.ConfigParser(interpolation=None, strict=False)
        unit_parser.optionxform = str
        for timer in bringup.READINESS_TIMERS:
            unit_parser.read_string((CONTROL_PLANE / timer).read_text(encoding='utf-8'))
            self.assertIn('timers.target', unit_parser['Install']['WantedBy'])
            unit_parser = configparser.ConfigParser(interpolation=None, strict=False)
            unit_parser.optionxform = str

        def service(name):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            parser.optionxform = str
            parser.read_string((CONTROL_PLANE / name).read_text(encoding='utf-8'))
            return parser['Service']

        for unit, file in ((bringup.TENANT_BACKUP_UNIT, 'liwan-tenant-backup.service'),
                           (bringup.TENANT_BACKUP_NOW_UNIT, 'liwan-tenant-backup-now@.service'),
                           (bringup.CONTROL_BACKUP_UNIT, 'liwan-control-backup@.service')):
            self.assertEqual(file, unit.replace('@hourly', '@').replace(bringup.BRINGUP_INSTANCE, '@'))
            self.assertEqual(bringup.BACKUP_LOCK_RUNTIME, {key: service(file)[key] for key in bringup.BACKUP_LOCK_RUNTIME})
        self.assertEqual(bringup.CONTROL_BACKUP_STATE_ROOT, Path('/var/lib') / service('liwan-control-backup@.service')['StateDirectory'])
        self.assertTrue(bringup.EFFECT_UNIT.startswith('liwan-effect@'))
        self.assertTrue(service('liwan-effect@.service')['ExecStart'].endswith(' '.join(bringup.EFFECT_LOCAL_SCOPE_ARGS)))
        self.assertTrue(service('liwan-tenant-backup-now@.service')['ExecStart'].endswith(' '.join(bringup.BACKUP_SCOPE_ARGS)))
        for socket in SOCKET_GATES:
            self.assertTrue((CONTROL_PLANE / socket).is_file())
        self.assertIn(f'  {bringup.TENANT_DATABASE_SERVICE}:\n', REAL_STACK_COMPOSE)
        control = (CONTROL_PLANE / 'compose.production.yml').read_text(encoding='utf-8')
        self.assertIn(f'  {bringup.CONTROL_DATABASE_SERVICE}:\n', control)

    def test_recovery_record_constants_match_the_bundle_tool(self):
        from deploy import recovery_bundle
        self.assertEqual((recovery_bundle.VERIFICATION_RECORD_PATH, recovery_bundle.RECORD_CONTRACT),
                         (bringup.RECOVERY_RECORD, bringup.RECOVERY_RECORD_CONTRACT))
        self.assertEqual({recovery_bundle.CONTROL_PLANE_SOURCE, recovery_bundle.TENANT_SOURCE}, set(bringup.RECOVERY_ARTIFACT_SOURCES))

    def test_recovery_record_must_exist_be_readable_and_describe_this_host(self):
        def record(**change):
            return json.dumps({**json.loads(RECORD_TEXT), **change})

        for name, text in (('not json', '{'), ('a list', '[]'), ('old contract', record(contract=1)),
                           ('other environment', record(environment='production')),
                           ('no salt', record(fingerprint_salt=None)), ('salt that is not hex', record(fingerprint_salt='zz')),
                           ('no fingerprints', record(fingerprints=[])),
                           ('no control-plane artifact', record(artifacts={'tenant': {}})),
                           ('no artifacts', record(artifacts=[]))):
            with self.subTest(name):
                host = seeded_host()
                host.files[RECORD] = regular(0o600, text=text)
                self.assertTrue(self.post(host, 'post-run-recovery-record').startswith('MISSING post-run-recovery-record:'))
        host = seeded_host()
        del host.files[RECORD]
        self.assertIn(f'{RECORD} is absent', self.post(host, 'post-run-recovery-record'))

    def test_a_key_changed_after_the_export_is_named_without_its_value(self):
        host = seeded_host()
        host.fingerprints = {**FINGERPRINTS, 'backup-key:k1': SECRET, 'backup-key:k2': 'aaaaaaaaaaaaaaaa'}
        line = self.post(host, 'post-run-recovery-record')
        self.assertIn('(changed since the verified export: backup-key:k1, backup-key:k2;', line)
        self.assertNotIn(SECRET, line)
        host.fingerprints = {'LIWAN_SECRET_KEYS': FINGERPRINTS['LIWAN_SECRET_KEYS']}
        self.assertIn('1 recorded entries are no longer in use', self.post(host, 'post-run-recovery-record'))

    def test_a_host_whose_keys_cannot_be_collected_is_missing_not_ok(self):
        host = seeded_host()

        def refuse(config, environment, salt):
            raise bringup.ItemError('AI_TOKEN_KEY is missing, blank or a placeholder')
        host.recovery_fingerprints = refuse
        line = self.post(host, 'post-run-recovery-record')
        self.assertTrue(line.startswith('MISSING post-run-recovery-record:'), line)
        self.assertIn('(the keys on this host cannot be collected: AI_TOKEN_KEY', line)

    def test_the_real_host_turns_a_refused_collection_into_an_item_error(self):
        with self.assertRaises(bringup.ItemError):
            bringup.Host().recovery_fingerprints({'LIWAN_SHARED_ENV_FILE': '/nonexistent/shared.env'}, 'staging', 'ab')

    def test_both_databases_must_run_with_a_negative_oom_score(self):
        for name, change in (('control db unprotected', {'/proc/4002/oom_score_adj': '0\n'}),
                             ('tenant db positive', {'/proc/4001/oom_score_adj': '500\n'}),
                             ('not a number', {'/proc/4001/oom_score_adj': 'SECRET-x\n'})):
            with self.subTest(name):
                host = seeded_host()
                for path, text in change.items():
                    host.files[path] = regular(text=text)
                line = self.post(host, 'post-run-database-oom')
                self.assertTrue(line.startswith('MISSING post-run-database-oom:'), line)
                self.assertIn('oom_score_adj', line)
                self.assertNotIn('SECRET', line)
        for name, change in (('no tenant db', {'db': []}), ('no control db', {'control-db': []})):
            with self.subTest(name):
                host = seeded_host()
                host.database_containers.update(change)
                self.assertIn('no running', self.post(host, 'post-run-database-oom'))
        host = seeded_host()
        host.pids['dbid'] = 0
        self.assertIn('has no process', self.post(host, 'post-run-database-oom'))

    def test_the_tenant_database_is_looked_up_in_the_release_project_and_the_kernel_value_is_read(self):
        host = seeded_host()
        run(host, '--post-run')
        ps = [call for call in host.calls if call[:3] == ['docker', 'ps', '--quiet']]
        self.assertIn(['docker', 'ps', '--quiet', '--filter', 'label=com.docker.compose.service=db', '--filter',
                       'label=com.docker.compose.project=liwan-shared-staging'], ps)
        self.assertIn(['docker', 'ps', '--quiet', '--filter', 'label=com.docker.compose.service=control-db'], ps)
        self.assertIn(['docker', 'inspect', '--format', '{{.State.Pid}}', 'dbid'], host.calls)


class BackupDestinationTest(unittest.TestCase):
    """Hosted bring-up refuses unsafe backup destinations without contacting storage or exposing its settings."""
    ENDPOINT = 'https://example-namespace.compat.objectstorage.me-riyadh-1.oraclecloud.com'
    BUCKET = 'example-recovery-bucket'
    KEYS = ('LIWAN_BACKUP_S3_ENDPOINT', 'LIWAN_BACKUP_S3_REGION', 'LIWAN_BACKUP_S3_BUCKET')
    SOURCES = ((CONFIG, 'release backup', 'LIWAN_RELEASE_BACKUP_STORE_ROOT'),
               (str(bringup.TENANT_BACKUP_ENV_FILE), 'scheduled tenant backup', 'LIWAN_TENANT_BACKUP_STORE_ROOT'),
               (CONTROL_BACKUP_ENV, 'scheduled control backup', 'LIWAN_CONTROL_BACKUP_STORE_ROOT'))

    def host(self):
        host = seeded_host()
        for path, _, _ in self.SOURCES:
            host.files.setdefault(path, regular(0o600))
            host.files[path].text += self.destination()
        return host

    def destination(self, **changes):
        values = dict(zip(self.KEYS, (self.ENDPOINT, 'me-riyadh-1', self.BUCKET)))
        values.update(changes)
        return ''.join(f'{key}={value}\n' for key, value in values.items())

    def line(self, host, *args):
        registry = [item for item in bringup.REGISTRY if item.name == 'backup-destination']
        code, lines = run(host, *args, registry=registry)
        self.assertEqual([], host.calls, 'the destination audit must be file-only')
        self.assertEqual([], host.mutations)
        self.assertEqual([], host.https)
        text = '\n'.join(lines)
        for value in (self.ENDPOINT, self.BUCKET, SECRET):
            self.assertNotIn(value, text)
        self.assertEqual(1, len(registry), 'bring-up must include the backup destination gate')
        return code, lines[0]

    def test_riyadh_configuration_passes_repeatedly_without_claiming_a_live_backup(self):
        host = self.host()
        for args in ((), ('--apply',), ('--apply',)):
            code, line = self.line(host, *args)
            self.assertEqual(0, code)
            self.assertIn('configuration only', line)

    def test_each_capture_role_requires_all_destination_settings(self):
        for path, role, _ in self.SOURCES:
            for key in self.KEYS:
                with self.subTest(role=role, key=key):
                    host = self.host()
                    host.files[path].text += f'{key}=\n'
                    code, line = self.line(host)
                    self.assertEqual(1, code)
                    self.assertIn(role, line)
                    self.assertIn(key, line)

    def test_wrong_endpoint_region_cannot_be_hidden_by_the_correct_signing_region(self):
        host = self.host()
        host.files[CONFIG].text += 'LIWAN_BACKUP_S3_ENDPOINT=https://example-namespace.compat.objectstorage.me-jeddah-1.oraclecloud.com\n'
        code, line = self.line(host)
        self.assertEqual(1, code)
        self.assertIn('release backup', line)
        self.assertIn('LIWAN_BACKUP_S3_ENDPOINT', line)
        self.assertNotIn('me-jeddah-1.oraclecloud.com', line)

    def test_the_signing_region_must_also_be_riyadh(self):
        host = self.host()
        host.files[CONTROL_BACKUP_ENV].text += 'LIWAN_BACKUP_S3_REGION=me-jeddah-1\n'
        code, line = self.line(host)
        self.assertEqual(1, code)
        self.assertIn('scheduled control backup', line)
        self.assertIn('LIWAN_BACKUP_S3_REGION', line)

    def test_noncanonical_or_disguised_endpoints_are_refused(self):
        hostname = self.ENDPOINT.removeprefix('https://')
        endpoints = ('http://' + hostname, self.ENDPOINT + '.evil.test', 'https://nested.' + hostname,
                     'https://user:' + SECRET + '@' + hostname, self.ENDPOINT + ':443', self.ENDPOINT + '/bucket',
                     self.ENDPOINT + '/..', self.ENDPOINT + '/%2f', self.ENDPOINT + '?', self.ENDPOINT + '?key=' + SECRET,
                     self.ENDPOINT + '#', self.ENDPOINT + '#fragment', 'https://' + hostname + '.',
                     'https://evil.test/' + hostname, 'https://' + hostname + '\\@evil.test', 'https://[bad',
                     'https://example-namespace%2ecompat.objectstorage.me-riyadh-1.oraclecloud.com')
        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint):
                host = self.host()
                host.files[CONFIG].text += f'LIWAN_BACKUP_S3_ENDPOINT={endpoint}\n'
                code, line = self.line(host)
                self.assertEqual(1, code)
                self.assertIn('LIWAN_BACKUP_S3_ENDPOINT', line)
                self.assertNotIn(endpoint, line)

    def test_a_root_slash_is_a_safe_endpoint(self):
        host = self.host()
        host.files[CONFIG].text += f'LIWAN_BACKUP_S3_ENDPOINT={self.ENDPOINT}/\n'
        self.assertEqual(0, self.line(host)[0])

    def test_invalid_bucket_values_are_not_repeated_in_diagnostics(self):
        for bucket in ('https://bucket.example/' + SECRET, '../' + SECRET, 'bucket with spaces', '.', '..', 'x' * 257):
            with self.subTest(bucket=bucket):
                host = self.host()
                host.files[CONFIG].text += f'LIWAN_BACKUP_S3_BUCKET={bucket}\n'
                code, line = self.line(host)
                self.assertEqual(1, code)
                self.assertIn('LIWAN_BACKUP_S3_BUCKET', line)
                if len(bucket) > 2:
                    self.assertNotIn(bucket, line)

    def test_missing_or_nonprivate_schedule_files_are_refused_before_reading(self):
        path, role, _ = self.SOURCES[1]
        for info in (None, regular(0o644, text=SECRET), regular(0o600, uid=99, text=SECRET),
                     symlink_entry('/private/' + SECRET), directory()):
            with self.subTest(info=info):
                host = self.host()
                if info is None:
                    del host.files[path]
                else:
                    host.files[path] = info
                code, line = self.line(host)
                self.assertEqual(1, code)
                self.assertIn(role, line)

    def test_file_read_errors_do_not_escape_the_role_diagnostic(self):
        for source, role, _ in self.SOURCES:
            with self.subTest(role=role):
                host = self.host()
                read = host.read_env

                def fail(path):
                    if str(path) == source:
                        raise OSError(SECRET)
                    return read(path)

                host.read_env = fail
                code, line = self.line(host)
                self.assertEqual(1, code)
                self.assertIn(role, line)

    def test_absent_destination_settings_are_not_treated_as_an_optional_hosted_role(self):
        host = self.host()
        for path, _, _ in self.SOURCES:
            host.files[path].text += self.destination(**dict.fromkeys(self.KEYS, ''))
        code, line = self.line(host)
        self.assertEqual(1, code)
        for _, role, _ in self.SOURCES:
            self.assertIn(role, line)

    def test_offline_store_overrides_skip_unused_s3_settings_for_each_capture_role(self):
        host = self.host()
        for path, _, key in self.SOURCES:
            host.files[path].text += f'{key}=/scratch/offline-store\n' + self.destination(**dict.fromkeys(self.KEYS, ''))
        code, line = self.line(host)
        self.assertEqual(0, code)
        self.assertIn('local drill store', line)
        self.assertIn('residency not checked', line)
        self.assertIn('no upload or restore verified', line)
        self.assertNotIn('/scratch/offline-store', line)
        for _, role, _ in self.SOURCES:
            self.assertIn(role, line)

    def test_malformed_store_roots_do_not_bypass_the_hosted_destination_audit(self):
        for root in ('relative/store', 's3://bucket/store', '//remote/store', '/scratch/../store', '/scratch/\x00store'):
            with self.subTest(root=root):
                host = self.host()
                host.files[CONFIG].text += f'LIWAN_RELEASE_BACKUP_STORE_ROOT={root}\n'
                code, line = self.line(host)
                self.assertEqual(1, code)
                self.assertIn('LIWAN_RELEASE_BACKUP_STORE_ROOT', line)
                self.assertNotIn(root, line)

    def test_a_local_override_covers_only_its_own_role(self):
        host = self.host()
        host.files[CONFIG].text += 'LIWAN_RELEASE_BACKUP_STORE_ROOT=/scratch/offline-store\n'
        host.files[CONTROL_BACKUP_ENV].text += 'LIWAN_BACKUP_S3_BUCKET=\n'
        code, line = self.line(host)
        self.assertEqual(1, code)
        self.assertIn('scheduled control backup', line)

    def test_network_purge_destination_uses_the_effect_file_override_order(self):
        host = self.host()
        host.files[str(bringup.EFFECT_ENV_FILE)] = regular(0o600, text=self.destination())
        host.files[str(bringup.EFFECT_NETWORK_ENV_FILE)] = regular(0o600, text='LIWAN_BACKUP_S3_REGION=me-jeddah-1\n')
        code, line = self.line(host)
        self.assertEqual(1, code)
        self.assertIn('off-site purge', line)
        host.files[str(bringup.EFFECT_NETWORK_ENV_FILE)].text = 'LIWAN_BACKUP_S3_REGION=me-riyadh-1\n'
        self.assertEqual(0, self.line(host)[0])

    def test_an_unconfigured_or_offline_network_purge_is_not_a_new_requirement(self):
        host = self.host()
        host.files[str(bringup.EFFECT_ENV_FILE)] = regular(0o600, text='OTHER_SETTING=example\n')
        self.assertEqual(0, self.line(host)[0])
        host.files[str(bringup.EFFECT_NETWORK_ENV_FILE)] = regular(
            0o600, text='LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT=/scratch/purge-store\n' + self.destination(
                LIWAN_BACKUP_S3_REGION='me-jeddah-1'))
        self.assertEqual(0, self.line(host)[0])


class TenantBackupStorageTest(unittest.TestCase):
    """A tenant that keeps files on object storage needs a binding in both places a capture reads it from."""
    REGISTRY = f'{SRV}/state/registry/registry.json'
    TENANT_ENV = str(bringup.TENANT_BACKUP_ENV_FILE)
    KEY = 'BUCKET-SECRET-KEY-VALUE-0123456789'

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name).resolve()

    def location(self, bucket):
        return {'endpoint': 'https://ns.compat.objectstorage.me-jeddah-1.oraclecloud.com', 'bucket': bucket,
                'access_key': self.KEY, 'secret_key': self.KEY}

    def config_file(self, tenants) -> str:
        path = self.directory / 'storage.json'
        path.write_text(json.dumps({'schema_version': 1, 'tenants': tenants}), encoding='utf-8')
        path.chmod(0o600)
        return str(path)

    def complete(self) -> str:
        return self.config_file({'acme': {'database': 'tenant_acme', 'source': self.location('acme-live'),
                                          'original': self.location('acme-original')}})

    def host(self, release=None, scheduled=None, record='f', external='t', table='t', database='tenant_acme'):
        """One tenant; ``release`` and ``scheduled`` are the storage file each env file names, None for unset."""
        host = seeded_host()
        line = 'LIWAN_TENANT_BACKUP_STORAGE_CONFIG={}\n'
        host.files[CONFIG] = regular(0o600, text=CONFIG_TEXT + (line.format(release) if release else ''))
        host.files[self.TENANT_ENV] = regular(0o600, text=line.format(scheduled) if scheduled else '')
        host.files[self.REGISTRY] = regular(0o640)
        answers = {bringup.STORAGE_TABLE_SQL: table, bringup.STORAGE_RECORD_SQL: record,
                   bringup.EXTERNAL_ATTACHMENT_SQL: external}
        tenants = json.dumps([{'tenantId': 'acme', 'database': database}])
        host.overrides = [(lambda argv: argv[0] == 'node', (0, tenants))] + [
            (lambda argv, sql=sql: argv[-1].endswith(sql) and 'tenant_acme' in argv, (0, f'{answer}\n'))
            for sql, answer in answers.items()]
        return host

    def line(self, host):
        lines = run(host)[1]
        self.assertNotIn(self.KEY, '\n'.join(lines))
        self.assertEqual([], host.mutations)
        return line_of(lines, 'tenant-backup-storage')

    def assert_missing(self, line, reason):
        self.assertTrue(line.startswith('MISSING tenant-backup-storage: '), line)
        self.assertIn('tenant acme', line)
        self.assertIn(reason, line)

    def test_an_unset_variable_is_reported_for_each_env_file_that_lacks_it(self):
        line = self.line(self.host())
        for path in (CONFIG, self.TENANT_ENV):
            self.assert_missing(line, f'{path}: LIWAN_TENANT_BACKUP_STORAGE_CONFIG is not set')
        complete = self.complete()
        line = self.line(self.host(release=complete))
        self.assert_missing(line, f'{self.TENANT_ENV}: LIWAN_TENANT_BACKUP_STORAGE_CONFIG is not set')
        self.assertNotIn(f'{CONFIG}: ', line)

    def test_an_unreadable_file_is_reported(self):
        absent = str(self.directory / 'absent.json')
        self.assert_missing(self.line(self.host(release=absent, scheduled=absent)), 'unreadable or malformed')

    def test_nothing_read_from_a_malformed_storage_file_is_printed(self):
        marker = 'Planted KEY TEXT'
        path = self.config_file({marker: {'database': 'tenant_acme', 'source': self.location('acme-live')}})
        line = self.line(self.host(release=path, scheduled=path))
        self.assert_missing(line, 'the storage config is unreadable or malformed')
        self.assertNotIn(marker, line)

    def test_an_absent_scheduled_backup_env_file_is_reported(self):
        path = self.complete()
        host = self.host(release=path, scheduled=path)
        del host.files[self.TENANT_ENV]
        self.assertIn(f'{self.TENANT_ENV} does not exist', self.line(host))

    def test_without_the_storage_table_only_the_attachments_decide(self):
        host = self.host(table='f', record='t', external='f')
        self.assertIn('no tenant keeps files', self.line(host))
        self.assertNotIn(bringup.STORAGE_RECORD_SQL, ' '.join(argv[-1] for argv in host.calls))
        self.assert_missing(self.line(self.host(table='f', external='t')), 'is not set')

    def test_a_database_name_the_tenant_may_not_have_fails_the_item(self):
        for database in ('Tenant-Acme', 'postgres'):
            with self.subTest(database):
                host = self.host(database=database)
                line = self.line(host)
                self.assertTrue(line.startswith('FAILED tenant-backup-storage: cannot read the tenants of '), line)
                self.assertEqual([], [argv for argv in host.calls if database in argv])

    def test_a_file_without_a_binding_for_the_tenant_is_reported(self):
        path = self.config_file({})
        self.assert_missing(self.line(self.host(release=path, scheduled=path)), 'no binding for the tenant')

    def test_source_without_original_is_reported(self):
        path = self.config_file({'acme': {'database': 'tenant_acme', 'source': self.location('acme-live')}})
        self.assert_missing(self.line(self.host(release=path, scheduled=path)), 'source but no original')

    def test_a_complete_binding_passes_for_a_storage_record_or_an_external_attachment(self):
        path = self.complete()
        for record, external in (('t', 'f'), ('f', 't')):
            with self.subTest(record=record, external=external):
                host = self.host(release=path, scheduled=path, record=record, external=external)
                self.assertEqual('ok tenant-backup-storage', self.line(host))

    def test_a_tenant_without_external_storage_needs_no_binding(self):
        self.assertEqual('ok tenant-backup-storage: no tenant keeps files on object storage',
                         self.line(self.host(external='f')))

    def test_a_tenant_database_is_read_as_the_runtime_role_with_qualified_statements(self):
        host = self.host(record='f')
        self.line(host)
        calls = [argv for argv in host.calls if 'tenant_acme' in argv]
        for argv in calls:
            self.assertEqual('odoo', argv[argv.index('-U') + 1])
            self.assertIn('-X', argv)
        self.assertEqual(["SET search_path = pg_catalog; select to_regclass('public.fs_storage') is not null",
                          "SET search_path = pg_catalog; select exists(select 1 from public.fs_storage where code='tenant_files')",
                          "SET search_path = pg_catalog; select exists(select 1 from public.ir_attachment "
                          "where store_fname like '%://%')"], [argv[-1] for argv in calls])

    def test_a_database_or_registry_that_cannot_be_read_is_not_ok(self):
        host = self.host()
        host.overrides = [(lambda argv: argv[0] == 'node', host.overrides[0][1]),
                          (lambda argv: 'tenant_acme' in argv, (2, f'psql: error {SECRET}'))]
        line = self.line(host)
        self.assertEqual('FAILED tenant-backup-storage: cannot read the tenant database tenant_acme', line)
        host.overrides = [(lambda argv: argv[0] == 'node', (2, SECRET))]
        line = self.line(host)
        self.assertTrue(line.startswith('FAILED tenant-backup-storage: cannot read the tenants of '), line)
        self.assertNotIn(SECRET, line)


class ControlBackupPgpassTest(unittest.TestCase):
    """The private pgpass file of the control backup has a line for the maintenance and for the control database."""
    MAINTENANCE = f'127.0.0.1:5432:postgres:liwan_control_backup:{PGPASS_PASSWORD}\n'
    CONTROL = f'127.0.0.1:5432:control_db:liwan_control_backup:{PGPASS_PASSWORD}\n'

    def line(self, pgpass, env=CONTROL_BACKUP_ENV_TEXT, mode=0o600, uid=0):
        host = seeded_host()
        host.files[CONTROL_BACKUP_ENV] = regular(0o600, text=env)
        if pgpass is None:
            del host.files[PGPASS]
        else:
            host.files[PGPASS] = regular(mode, uid, text=pgpass)
        lines = run(host)[1]
        self.assertNotIn(PGPASS_PASSWORD, '\n'.join(lines))
        self.assertEqual([], host.mutations)
        return line_of(lines, 'control-backup-pgpass')

    def assert_missing(self, line, reason):
        self.assertTrue(line.startswith('MISSING control-backup-pgpass: '), line)
        self.assertIn(reason, line)

    def test_a_line_for_each_database_passes(self):
        for name, text in (('one each', self.MAINTENANCE + self.CONTROL),
                           ('any database', f'127.0.0.1:5432:*:liwan_control_backup:{PGPASS_PASSWORD}\n'),
                           ('all wildcards', f'# comment\n*:*:*:*:{PGPASS_PASSWORD}\n')):
            with self.subTest(name):
                self.assertEqual('ok control-backup-pgpass', self.line(text))

    def test_the_database_without_a_line_is_named(self):
        maintenance, control = 'the maintenance database postgres', 'the control database control_db'
        line = self.line(self.MAINTENANCE)
        self.assert_missing(line, f'no line for {control} with')
        self.assertNotIn(maintenance, line)
        line = self.line(self.CONTROL)
        self.assert_missing(line, f'no line for {maintenance} with')
        self.assertNotIn(control, line)
        self.assert_missing(self.line(''), f'no line for {maintenance} and {control} with')

    def test_a_line_that_does_not_match_the_connection_does_not_count(self):
        for name, text in (('another port', self.MAINTENANCE.replace(':5432:', ':15433:')),
                           ('another user', self.MAINTENANCE.replace('liwan_control_backup', 'postgres')),
                           ('commented out', f'#{self.MAINTENANCE}'),
                           ('no password field', '127.0.0.1:5432:postgres:liwan_control_backup\n')):
            with self.subTest(name):
                self.assert_missing(self.line(text + self.CONTROL), 'the maintenance database postgres')

    def test_fields_are_unescaped_and_only_a_raw_star_is_a_wildcard(self):
        line = '{}:5432:{}:liwan_control_backup:' + PGPASS_PASSWORD + '\n'
        for name, field, host in (('escaped colon', r'h\:x', 'h:x'), ('escaped backslash', r'a\\b', r'a\b')):
            with self.subTest(name):
                env = CONTROL_BACKUP_ENV_TEXT.replace('PG_HOST=127.0.0.1', f'PG_HOST={host}')
                self.assertEqual('ok control-backup-pgpass', self.line(line.format(field, '*'), env))
        with self.subTest('escaped star'):
            self.assert_missing(self.line(line.format('127.0.0.1', r'\*')), 'no line for the maintenance database postgres and')
        with self.subTest('CRLF'):
            self.assertEqual('ok control-backup-pgpass', self.line((self.MAINTENANCE + self.CONTROL).replace('\n', '\r\n')))

    def test_the_connection_is_read_in_the_order_the_clients_use(self):
        libpq = 'PGHOST=db.internal\nPGPORT=6000\nPGUSER=backup\n'
        line = '{}:{}:*:{}:' + PGPASS_PASSWORD + '\n'
        base = f'PGPASSFILE={PGPASS}\nLIWAN_CONTROL_BACKUP_DB_NAME=control_db\n'
        self.assertEqual('ok control-backup-pgpass', self.line(line.format('db.internal', 6000, 'backup'), base + libpq))
        self.assertEqual('ok control-backup-pgpass', self.line(line.format('127.0.0.1', 5432, 'liwan_control_backup'),
                                                               CONTROL_BACKUP_ENV_TEXT + libpq))
        self.assert_missing(self.line(line.format('db.internal', 6000, 'backup'), CONTROL_BACKUP_ENV_TEXT + libpq), 'no line for')

    def test_a_file_libpq_or_the_unit_would_not_trust_is_missing(self):
        text = self.MAINTENANCE + self.CONTROL
        for mode in (0o640, 0o604):
            with self.subTest(mode=oct(mode)):
                self.assert_missing(self.line(text, mode=mode), 'permissions allow group or others')
        self.assert_missing(self.line(text, uid=1000), 'is not owned by root')

    def test_unset_connection_values_are_the_libpq_defaults_of_the_unit(self):
        env = f'PGPASSFILE={PGPASS}\nLIWAN_CONTROL_BACKUP_DB_NAME=control_db\n'
        self.assertEqual('ok control-backup-pgpass', self.line(f'localhost:5432:*:root:{PGPASS_PASSWORD}\n', env))

    def test_an_absent_file_or_setting_is_missing(self):
        self.assert_missing(self.line(None), f'{PGPASS} does not exist')
        for key in ('PGPASSFILE', 'LIWAN_CONTROL_BACKUP_DB_NAME'):
            with self.subTest(key):
                self.assert_missing(self.line('', CONTROL_BACKUP_ENV_TEXT.replace(f'{key}=', 'X=')), f'names no {key}')


class RealHostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.host = bringup.Host()

    def https_with(self, outcome):
        class Opener:
            requests = []

            def open(self, request, timeout=None):
                self.requests.append(request)
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome

        with mock.patch.object(urllib.request, 'build_opener', return_value=Opener()) as build:
            return Opener, build, self.host.https_headers('https://api.github.com/user', SECRET)

    def test_https_headers_sends_the_token_in_a_header_and_reads_status_and_headers(self):
        response = mock.MagicMock()
        response.__enter__.return_value = SimpleNamespace(status=200, headers={'X-OAuth-Scopes': 'read:packages'})
        opener, build, result = self.https_with(response)
        self.assertEqual((200, {'x-oauth-scopes': 'read:packages'}), result)
        self.assertIs(bringup.RefuseRedirect, build.call_args.args[0])
        self.assertEqual(f'Bearer {SECRET}', opener.requests[0].get_header('Authorization'))

    def test_https_headers_refuses_a_redirect_without_leaking_the_token(self):
        self.assertIsNone(bringup.RefuseRedirect().redirect_request(None, None, 302, 'Found', {}, 'https://evil.example/'))
        error = urllib.error.HTTPError('https://api.github.com/user', 302, 'Found', {}, None)
        with self.assertRaises(bringup.ItemError) as caught:
            self.https_with(error)
        self.assertEqual('api.github.com answered with a redirect', str(caught.exception))

    def test_https_headers_turns_a_network_error_into_unreachable_without_the_token(self):
        with self.assertRaises(bringup.ItemError) as caught:
            self.https_with(urllib.error.URLError(f'boom {SECRET}'))
        self.assertEqual('api.github.com is unreachable', str(caught.exception))

    def test_write_new_refuses_an_existing_path_and_a_symlink(self):
        existing = self.root / 'a'
        existing.write_text('keep', encoding='utf-8')
        with self.assertRaises(FileExistsError):
            self.host.write_new(existing, 'x', 0o644)
        self.assertEqual('keep', existing.read_text(encoding='utf-8'))
        (self.root / 'link').symlink_to(self.root / 'target')
        with self.assertRaises(OSError):
            self.host.write_new(self.root / 'link', 'x', 0o644)
        self.assertFalse((self.root / 'target').exists())

    def test_write_new_sets_the_mode_whatever_the_umask(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.host.write_new(self.root / 'unit', 'text', 0o644)
        self.assertEqual((0o644, 'text'), (stat.S_IMODE((self.root / 'unit').stat().st_mode), (self.root / 'unit').read_text(encoding='utf-8')))

    def test_reads_refuse_a_symlink(self):
        (self.root / 'real').write_text('A=1\n', encoding='utf-8')
        (self.root / 'link').symlink_to(self.root / 'real')
        self.assertEqual({'A': '1'}, self.host.read_env(self.root / 'real'))
        for read in (self.host.read_text, self.host.read_env):
            with self.assertRaises(OSError):
                read(self.root / 'link')

    def test_undecodable_text_is_an_item_error_naming_the_path(self):
        (self.root / 'bad').write_bytes(b'A=\xff\xfe\n')
        for read in (self.host.read_text, self.host.read_env):
            with self.assertRaises(bringup.ItemError) as caught:
                read(self.root / 'bad')
            self.assertEqual(f'{self.root / "bad"} is not valid UTF-8 text', str(caught.exception))

    def test_make_dir_creates_with_the_mode_and_refuses_a_symlink_target_or_parent(self):
        self.host.make_dir(self.root / 'new', 0o750, os.getuid(), os.getgid())
        self.assertEqual(0o750, stat.S_IMODE((self.root / 'new').stat().st_mode))
        (self.root / 'real').mkdir()
        (self.root / 'linkdir').symlink_to(self.root / 'real')
        (self.root / 'dangling').symlink_to(self.root / 'nowhere')
        for target in ('linkdir', 'dangling', 'new'):
            with self.assertRaises(FileExistsError):
                self.host.make_dir(self.root / target, 0o750, os.getuid(), os.getgid())
        with self.assertRaises(OSError):
            self.host.make_dir(self.root / 'linkdir' / 'child', 0o750, os.getuid(), os.getgid())
        self.assertFalse((self.root / 'real' / 'child').exists())
        self.assertFalse((self.root / 'nowhere').exists())

    def test_a_hung_command_is_an_item_error_naming_only_the_program(self):
        with self.assertRaises(bringup.ItemError) as caught:
            bringup.Host(timeout=0.2).run(['sleep', '5'])
        self.assertEqual('sleep timed out', str(caught.exception))
        self.assertEqual(120, bringup.COMMAND_TIMEOUT_SECONDS)
        self.assertEqual(bringup.COMMAND_TIMEOUT_SECONDS, bringup.Host().timeout)

    @unittest.skipIf(os.geteuid() == 0, 'root may chown to any uid')
    def test_make_dir_removes_the_directory_it_made_when_the_chown_fails(self):
        with self.assertRaises(PermissionError):
            self.host.make_dir(self.root / 'half', 0o750, 0, 0)
        self.assertFalse((self.root / 'half').exists())

    def test_scratch_dir_is_private_and_removed_on_exit_and_on_error(self):
        with self.host.scratch_dir() as path:
            self.assertEqual(0o700, stat.S_IMODE(os.stat(path).st_mode))
        self.assertFalse(os.path.exists(path))
        with self.assertRaises(RuntimeError):
            with self.host.scratch_dir() as failed:
                self.assertTrue(os.path.isdir(failed))
                raise RuntimeError('boom')
        self.assertFalse(os.path.exists(failed))

    def test_every_open_on_a_write_or_read_path_uses_o_nofollow(self):
        flags = []
        real_open = os.open

        def spy(path, flag, *args, **kwargs):
            flags.append(flag)
            return real_open(path, flag, *args, **kwargs)

        (self.root / 'f').write_text('A=1\n', encoding='utf-8')
        with mock.patch('os.open', spy):
            self.host.write_new(self.root / 'w', 'x', 0o600)
            self.host.read_text(self.root / 'f')
            self.host.read_env(self.root / 'f')
            self.host.make_dir(self.root / 'd', 0o750, os.getuid(), os.getgid())
        self.assertEqual(5, len(flags))
        self.assertTrue(all(flag & os.O_NOFOLLOW for flag in flags), flags)


if __name__ == '__main__':
    unittest.main()
