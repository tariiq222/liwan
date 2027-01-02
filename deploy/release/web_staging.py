#!/usr/bin/env python3
"""Operator-pinned, read-only staging admission. This module never activates web.

Run the installed immutable controller with python3 -I -B .../web_staging.py
preflight (local observations only) or verify (also obtain a signed delivery).
No job body, token, path or command is accepted on the command line.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import selectors
import shutil
import socket
import stat
import subprocess
import sys
import time
import tempfile
from dataclasses import dataclass

ROOT = Path(__file__).absolute().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from deploy import image_pins as image_catalog  # noqa: E402 - isolated script entry point
from deploy.release import demo_state, proof, web_delivery  # noqa: E402 - isolated script entry point
from deploy.release.common import ReleaseError, parse_env_text, zoned_time  # noqa: E402 - isolated script entry point
from deploy.release.source import release_version  # noqa: E402 - isolated script entry point
from deploy.release.web_registry import Registry  # noqa: E402 - isolated script entry point
from deploy.ci.lib.web_checkout import load_source  # noqa: E402 - isolated script entry point

REFUSED = 'web_staging_refused'
PERMIT_FIELDS = {'environment', 'target', 'audience', 'expectedEvidence', 'tenant',
                 'registrySha256', 'servedProofSha256', 'expiresAt'}
TENANT_FIELDS = {'host', 'tenantId', 'database', 'filestore', 'enabled', 'registryRevision'}
DISK_RESERVE = 15 * 1024 ** 3
MAX_FILE = 1024 * 1024
# This is the existing fixed host control project, not an operator/job command.
CONTROL_PROJECT = 'liwan-control'
MAIN_REQUIRED = frozenset({'proxy', 'guard', 'web', 'odoo', 'db', 'odoo-mail', 'odoo-egress', 'web-egress'})
MAIN_OPTIONAL = frozenset({'ai', 'ai-egress', 'tenant-storage-egress', 'pgbouncer', 'tiktok-relay'})
CONTROL_REQUIRED = frozenset({'control-db', 'control-api', 'vendor-console'})
TERMINAL_HELPERS = frozenset({'control-migrate', 'control-admin', 'control-worker'})
NO_HEALTH = frozenset({'ai-egress', 'odoo-egress', 'tenant-storage-egress', 'web-egress'})
# Docker omits Health when no healthcheck exists. Keep malformed present values
# distinct from absence: a null/empty Status projects false and admission refuses it.
HEALTH_FIELD = ('"health":{{if eq (index .State "Health") nil}}null{{else}}'
                '{{json (or (index .State "Health").Status false)}}{{end}}')
INVENTORY_SQL = """BEGIN READ ONLY;
SET LOCAL statement_timeout = '5000ms';
SET LOCAL lock_timeout = '1000ms';
SELECT (SELECT count(*) FROM demo_sessions WHERE dropped_at IS NULL OR state IN ('active','provisioning') OR registry_published),
       (SELECT count(*) FROM demo_requests WHERE intake_state='pending' OR (reference_state='pending' AND purged_at IS NULL)),
       (SELECT count(*) FROM commercial_outbox WHERE kind IN ('demo.intake','demo.quote') AND status='pending'),
       (SELECT count(*) FROM demo_codes WHERE expires_at>now()),
       (SELECT count(*) FROM demo_handoffs WHERE state IN ('pending','ready','sealed') AND status_expires_at>now()),
       (SELECT count(*) FROM shared_jobs WHERE state IN ('queued','running','needs_intervention')),
       (SELECT count(*) FROM operations WHERE status IN ('queued','running','needs_intervention'));
ROLLBACK;
"""
RESTORE_INVENTORY_SQL = """BEGIN READ ONLY;
SET LOCAL statement_timeout = '5000ms';
SET LOCAL lock_timeout = '1000ms';
SELECT (SELECT count(*) FROM shared_restore_publications),
       (SELECT count(*) FROM shared_odoo_restore_targets);
ROLLBACK;
"""
DATABASES_SQL = """BEGIN READ ONLY;
SET LOCAL statement_timeout = '5000ms';
SELECT count(*) FROM pg_database WHERE datname ~ '^liwan_demo_[a-f0-9]{12}$'
 OR (datname ~ '^liwan_scratch_[a-f0-9]{32}$' AND NOT datname=ANY(ARRAY[__BOUND__]::text[]));
ROLLBACK;
"""


MAX_REGISTERED_DATABASES = 1024
MAX_DATABASE_NAME_BYTES = 63
# Each name adds two quotes and a comma; the last name has no trailing comma.
MAX_DATABASE_SQL_BYTES = (len(DATABASES_SQL.replace('__BOUND__', '').encode('ascii'))
                          + MAX_REGISTERED_DATABASES * (MAX_DATABASE_NAME_BYTES + 3) - 1)
SMALL_STDIN_BYTES = 4096


def _database_inventory_sql(bound):
    _require(type(bound) is list and len(bound) <= MAX_REGISTERED_DATABASES and len(set(bound)) == len(bound)
             and all(type(name) is str and re.fullmatch('[a-z][a-z0-9_]{0,' + str(MAX_DATABASE_NAME_BYTES - 1) + '}', name) for name in bound))
    return DATABASES_SQL.replace('__BOUND__', ','.join("'" + name + "'" for name in sorted(bound)))


def _public_key_identity(key, run):
    with tempfile.TemporaryDirectory(prefix='liwan-staging-key-') as folder:
        der = proof.public_key_der(key, Path(folder) / 'public.der', run=run)
    _require(type(der) is bytes and len(der) == 44
             and der.startswith(bytes.fromhex('302a300506032b6570032100')))
    return der


def _service_images(catalog_raw, texts, base, pins):
    try:
        manifest = image_catalog.parse_manifest(_json(catalog_raw))
        _require(not image_catalog.check(texts, manifest).findings)
    except image_catalog.ManifestError:
        raise ReleaseError(REFUSED, 2) from None
    result = {}
    for entry in manifest.entries:
        reference = entry.reference + ('@' + entry.digest if entry.published else ':' + base)
        _require(entry.published or reference in pins)
        result[entry.service] = {'reference': reference, 'digest': reference if entry.published else pins[reference]}
    return result


def _require(value):
    if not value:
        raise ReleaseError(REFUSED, 2)


def _hex(value, length=64):
    return type(value) is str and re.fullmatch('[a-f0-9]{' + str(length) + '}', value) is not None


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2 ** 53 - 1


def _tenant_shape(value):
    """Admit the registry's optional default-false retirement field without rewriting it."""
    return (type(value) is dict and set(value) in (TENANT_FIELDS, TENANT_FIELDS | {'retired'})
            and value.get('retired', False) is False and type(value['enabled']) is bool
            and _integer(value['registryRevision'], 1))


def _json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            _require(key not in result)
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: _require(False))


def _env(raw):
    text = raw.decode('utf-8')
    keys = [line.strip().split('=', 1)[0].strip() for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith('#')]
    _require(all(re.fullmatch('[A-Z][A-Z0-9_]*', key) for key in keys) and len(set(keys)) == len(keys))
    return parse_env_text(text)


@dataclass(frozen=True)
class _Layout:
    """The public entry uses / only; synthetic roots are an internal unit-test seam."""
    root: Path = Path('/')
    controller: Path = Path(__file__).absolute()
    owner: int = 0

    def path(self, path):
        return self.root / path.lstrip('/')

    @property
    def state(self):
        return self.path('/var/lib/liwan-release/staging/pools/default/state')

    @property
    def operator(self):
        return self.path('/etc/liwan-release/staging-web')

    @property
    def docker_config(self):
        return self.path('/run/liwan-release/staging-web/docker-config')

    def open(self, path, *, directory=False, mode=None, delegated=None):
        """Bound every component to no-follow descriptors; never create a path."""
        path = Path(path)
        _require(path.is_absolute() and path == Path(os.path.normpath(path)) and path.is_relative_to(self.root))
        delegated = delegated or {}
        traversed = self.root
        descriptor = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            root_info = os.fstat(descriptor)
            _require(root_info.st_uid == self.owner and not root_info.st_mode & 0o022)
            parts = path.relative_to(self.root).parts
            for offset, part in enumerate(parts):
                last = offset == len(parts) - 1
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
                if not last or directory:
                    flags |= os.O_DIRECTORY
                child = os.open(part, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
                info = os.fstat(descriptor)
                traversed = traversed / part
                if traversed in delegated:
                    owner, group, writable = delegated[traversed]
                    owners = owner if isinstance(owner, frozenset) else {owner}
                    root_demo = isinstance(owner, frozenset) and info.st_uid == self.owner
                    _require(info.st_uid in owners and (root_demo or info.st_gid == group) and not info.st_mode & 0o002
                             and (writable or not info.st_mode & 0o020))
                    if writable and info.st_uid == self.owner and info.st_mode & 0o020:
                        _require(info.st_mode & stat.S_ISVTX)  # root's worker-writable state is sticky
                else:
                    _require(info.st_uid == self.owner and not info.st_mode & 0o022)
                _require(stat.S_ISDIR(info.st_mode) if not last or directory else stat.S_ISREG(info.st_mode))
                if last and mode is not None:
                    _require(stat.S_IMODE(info.st_mode) == mode)
            result, descriptor = descriptor, None
            return result
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def read(self, path, *, mode=None, maximum=MAX_FILE, delegated=None, forbidden=0):
        descriptor = self.open(path, mode=mode, delegated=delegated)
        with os.fdopen(descriptor, 'rb') as handle:
            before = os.fstat(handle.fileno())
            _require(0 < before.st_size <= maximum and before.st_nlink == 1 and not before.st_mode & forbidden)
            raw = handle.read(maximum + 1)
            after = os.fstat(handle.fileno())
            _require(len(raw) == before.st_size and (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                     == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns))
            return raw

    def empty_directory(self, path, *, mode, delegated=None):
        """Pin a trusted empty directory, including a fresh path-based descriptor."""
        def identity(descriptor):
            info = os.fstat(descriptor)
            return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode,
                    info.st_nlink, info.st_mtime_ns, info.st_ctime_ns)
        descriptor = self.open(path, directory=True, mode=mode, delegated=delegated)
        try:
            before = identity(descriptor)
            _require(not os.listdir(descriptor) and identity(descriptor) == before)
            current = self.open(path, directory=True, mode=mode, delegated=delegated)
            try:
                _require(identity(current) == before and not os.listdir(current)
                         and identity(current) == before and identity(descriptor) == before)
            finally:
                os.close(current)
            return before
        finally:
            os.close(descriptor)

    def absent(self, path, *, delegated=None):
        descriptor = self.open(path.parent, directory=True, delegated=delegated)
        try:
            try:
                os.stat(path.name, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                return
            _require(False)
        finally:
            os.close(descriptor)

    def current(self, path, expected):
        descriptor = self.open(path.parent, directory=True)
        try:
            info = os.stat(path.name, dir_fd=descriptor, follow_symlinks=False)
            _require(stat.S_ISLNK(info.st_mode) and info.st_uid == self.owner)
            target = Path(os.readlink(path.name, dir_fd=descriptor))
            _require(target == expected)
            child = self.open(expected, directory=True)
            os.close(child)
        finally:
            os.close(descriptor)


def _command(argv, *, stdin=None, docker_config=None):
    """Fixed local tools only; no inherited credentials, executable search or output."""
    _require(argv[0] in {'/usr/bin/docker', '/usr/bin/systemctl', '/usr/bin/openssl'})
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'OPENSSL_CONF': '/dev/null'}
    if docker_config is not None:
        env['DOCKER_CONFIG'] = str(docker_config)
    encoded = None if stdin is None else stdin.encode('ascii')
    if encoded is not None and len(encoded) > SMALL_STDIN_BYTES:
        _require(len(encoded) <= MAX_DATABASE_SQL_BYTES)
        prefix, _, suffix = DATABASES_SQL.partition('__BOUND__')
        _require(stdin.startswith(prefix) and stdin.endswith(suffix))
        quoted = stdin[len(prefix):-len(suffix)].split(',')
        _require(all(len(name) >= 3 and name[0] == name[-1] == "'" for name in quoted))
        _require(stdin == _database_inventory_sql([name[1:-1] for name in quoted]))
    deadline = time.monotonic() + 15
    with contextlib.ExitStack() as inputs:
        child_stdin = subprocess.DEVNULL
        if encoded is not None:
            child_stdin = inputs.enter_context(tempfile.TemporaryFile(mode='w+b'))
            child_stdin.write(encoded)
            child_stdin.seek(0)
        _require(time.monotonic() < deadline)
        process = subprocess.Popen(argv, stdin=child_stdin,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        result = bytearray()
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    _require(remaining > 0)
                    if not selector.select(min(remaining, 0.5)):
                        continue
                    block = os.read(process.stdout.fileno(), min(65536, MAX_FILE + 1 - len(result)))
                    if not block:
                        break
                    result.extend(block)
                    _require(len(result) <= MAX_FILE)
            _require(process.wait(timeout=max(0.001, deadline - time.monotonic())) == 0)
            return result.decode('utf-8')
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            process.stdout.close()



def _proof_run(argv, **_):
    _require(argv[0] == 'openssl')
    return 0, _command(['/usr/bin/openssl', *argv[1:]])


class _HostProbes:
    def __init__(self, layout):
        self.layout = layout

    def run(self, argv, *, stdin=None):
        if argv[0] == '/usr/bin/docker':
            argv = [argv[0], '--config', str(self.layout.docker_config),
                    '--host', 'unix:///var/run/docker.sock', *argv[1:]]
        return _command(argv, stdin=stdin, docker_config=self.layout.docker_config)

    def identity(self):
        _require(os.geteuid() == 0 and socket.gethostname() == 'liwanos-staging-x86'
                 and platform.system() == 'Linux' and platform.machine() == 'x86_64')

    def writer_ids(self, shared):
        user = self.run(['/usr/bin/systemctl', 'show', '--property=User', '--value',
                         'liwan-shared-worker.service']).strip()
        _require(user == 'liwan-worker')
        worker, effect = pwd.getpwnam(user), pwd.getpwnam('liwan-effect')
        _require(shared['LIWAN_CONTROL_UID'] == str(worker.pw_uid)
                 and shared['LIWAN_CONTROL_GID'] == str(worker.pw_gid)
                 and worker.pw_uid > 0 and effect.pw_uid > 0 and worker.pw_uid != effect.pw_uid)
        return worker.pw_uid, worker.pw_gid, effect.pw_uid

    def key_identity(self, key):
        return _public_key_identity(key, _proof_run)

    def inventory(self, project, service_images, bound):
        _require(self.run(['/usr/bin/systemctl', 'is-active', 'liwan-shared-worker.service']).strip() == 'active')
        services = {}
        # Ask only selected non-secret fields; never capture Docker environment.
        template = ('{"id":{{json .Id}},"state":{{json .State.Status}},'
                    + HEALTH_FIELD + ','
                    '"exitCode":{{json .State.ExitCode}},'
                    '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
                    '"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
                    '"oneoff":{{json (index .Config.Labels "com.docker.compose.oneoff")}},'
                    '"memory":{{json .HostConfig.Memory}},"image":{{json .Image}},"configuredImage":{{json .Config.Image}}}')
        for wanted in (project, CONTROL_PROJECT):
            ids = self.run(['/usr/bin/docker', 'ps', '-aq', '--no-trunc', '--filter',
                            'label=com.docker.compose.project=' + wanted]).splitlines()
            _require(0 < len(ids) <= 64 and len(set(ids)) == len(ids)
                     and all(_hex(item, 64) for item in ids))
            for identifier in ids:
                item = _json(self.run(['/usr/bin/docker', 'inspect', '--format', template, identifier]))
                _require(item['id'] == identifier and item['project'] == wanted
                         and type(item['service']) is str and item['service'] not in services)
                service = item['service']
                _require(service in service_images)
                expected = service_images[service]
                _require(item['configuredImage'] == expected['reference']
                         and type(item['image']) is str and re.fullmatch('sha256:[a-f0-9]{64}', item['image']))
                pinned_id = _json(self.run(['/usr/bin/docker', 'image', 'inspect', '--format',
                                            '{{json .Id}}', expected['digest']]))
                _require(type(pinned_id) is str and _hex(pinned_id.removeprefix('sha256:'), 64)
                         and pinned_id == item['image'])
                if wanted == CONTROL_PROJECT and service in TERMINAL_HELPERS:
                    _require(item['state'] == 'exited' and type(item['exitCode']) is int and item['exitCode'] == 0
                             and item['health'] in (None, 'healthy'))
                    continue
                allowed = CONTROL_REQUIRED if wanted == CONTROL_PROJECT else MAIN_REQUIRED | MAIN_OPTIONAL
                _require(service in allowed and item['state'] == 'running'
                         and (item['health'] == 'healthy' or (service in NO_HEALTH and item['health'] is None))
                         and item['oneoff'] in ('False', 'false', ''))
                services[item['service']] = item
        _require(MAIN_REQUIRED | CONTROL_REQUIRED <= set(services))
        # Storage provisioning uses run --rm; only its idle egress may remain.
        # A provisioner is never an admitted steady-state service.
        ai = {'ai', 'ai-egress'}
        _require(not (ai & set(services)) or ai <= set(services))
        web = services['web']
        _require(_integer(web['memory'], 1))
        image_size = _json(self.run(['/usr/bin/docker', 'image', 'inspect', '--format', '{{json .Size}}', web['image']]))
        _require(_integer(image_size, 1))
        for service, database, user, sql, fields in (
                ('control-db', 'liwan_control', 'liwan_control', INVENTORY_SQL, 7),
                ('db', 'postgres', 'postgres', _database_inventory_sql(bound), 1)):
            raw = self.run(['/usr/bin/docker', 'exec', '-i', services[service]['id'], 'psql', '-X',
                            '-U', user, '-d', database, '-v', 'ON_ERROR_STOP=1', '-qAt', '-f', '-'], stdin=sql)
            _require(re.fullmatch(r'[0-9]{1,19}(?:\|[0-9]{1,19}){' + str(fields - 1) + r'}\n?', raw)
                     and not any(int(value) for value in raw.strip().split('|')))
        return {'services': services, 'memoryBytes': web['memory'], 'imageBytes': image_size}

    def verify_disabled_restore(self, project, source):
        """Prove the served stack has never published its explicitly disabled restore site."""
        containers = {}
        for service in ('proxy', 'guard', 'web', 'control-db'):
            wanted = CONTROL_PROJECT if service == 'control-db' else project
            ids = self.run(['/usr/bin/docker', 'ps', '-aq', '--no-trunc', '--filter',
                            'label=com.docker.compose.project=' + wanted, '--filter',
                            'label=com.docker.compose.service=' + service]).splitlines()
            _require(len(ids) == 1 and _hex(ids[0], 64))
            containers[service] = ids[0]
        # Emit only classification, never an environment value or other variable.
        allow_template = ('{{range .Config.Env}}{{if eq (index (split . "=") 0) "LIWAN_RESTORE_ALLOW"}}'
                          '{{if eq . "LIWAN_RESTORE_ALLOW="}}empty{{else}}nonempty{{end}}{{end}}{{end}}')
        allow = self.run(['/usr/bin/docker', 'inspect', '--format', allow_template, containers['proxy']])
        _require(allow in ('empty', 'empty\n'))
        mounts = {}
        mount_template = ('{{range .Mounts}}{{if eq .Destination "/etc/liwan-restore"}}'
                          '{"id":{{json $.Id}},"type":{{json .Type}},"source":{{json .Source}},'
                          '"destination":{{json .Destination}},"rw":{{json .RW}}}{{end}}{{end}}')
        for service in ('guard', 'web'):
            row = _json(self.run(['/usr/bin/docker', 'inspect', '--format', mount_template, containers[service]]))
            _require(type(row) is dict and set(row) == {'id', 'type', 'source', 'destination', 'rw'}
                     and row['id'] == containers[service] and row['type'] == 'bind'
                     and row['source'] == str(source) and row['destination'] == '/etc/liwan-restore'
                     and row['rw'] is False)
            mounts[service] = row
        counts = self.run(['/usr/bin/docker', 'exec', '-i', containers['control-db'], 'psql', '-X',
                           '-U', 'liwan_control', '-d', 'liwan_control', '-v', 'ON_ERROR_STOP=1', '-qAt', '-f', '-'],
                          stdin=RESTORE_INVENTORY_SQL)
        _require(counts in ('0|0', '0|0\n'))
        return {'containers': containers, 'mounts': mounts}

    def capacity(self, disk):
        """Measure the host CPU over 120 seconds; refreshed resource values, no sample file."""
        def cpu():
            values = Path('/proc/stat').read_text().splitlines()[0].split()
            _require(values[0] == 'cpu' and len(values) >= 9 and all(value.isdigit() for value in values[1:]))
            values = [int(value) for value in values[1:9]]  # exclude guest time already included in user/nice
            return sum(values), values[3] + values[4]
        started = time.monotonic()
        total, idle = cpu()
        while time.monotonic() - started < 120:
            time.sleep(min(1, 120 - (time.monotonic() - started)))
        end_total, end_idle = cpu()
        elapsed = time.monotonic() - started
        _require(end_total > total and end_idle >= idle)
        memory = {}
        for line in Path('/proc/meminfo').read_text().splitlines():
            field, value = line.split(':', 1)
            if field in {'MemTotal', 'MemAvailable'}:
                _require(re.fullmatch(r'\s*[0-9]+ kB', value))
                memory[field] = int(value.split()[0]) * 1024
        return {'windowSeconds': elapsed, 'cpuPercent': 100 * (1 - (end_idle - idle) / (end_total - total)),
                'totalBytes': memory['MemTotal'], 'availableBytes': memory['MemAvailable'],
                'diskBytes': shutil.disk_usage(disk).free}

    def verify_proof(self, raw, payload, key):
        return proof.require(raw, tag=payload['tag'], commit=payload['commit'],
            digest=payload['releaseDocumentDigest'], public_key_files=key, run=_proof_run)



def _served_baseline(paths):
    """Trusted served-30 identity/image inputs, independent of activation permit."""
    base = load_source()['baseCommit']
    served_raw = paths.read(paths.state / 'served.json')
    served = _json(served_raw)
    _require(type(served) is dict and set(served) == {'commit', 'ref', 'version', 'odooCommit', 'at'}
             and served['commit'] == base and served['ref'] == 'refs/tags/release/19.0.1.0.30'
             and type(served['version']) is list and all(type(part) is int for part in served['version'])
             and served['version'] == list(release_version('release/19.0.1.0.30')) and _hex(served['odooCommit'], 40) and zoned_time(served['at']))
    expected_current = paths.path('/opt/liwan/releases') / base
    paths.current(paths.path('/opt/liwan/current'), expected_current)
    paths.current(paths.state.parent / 'current', expected_current)
    release_env_raw = paths.read(paths.state / 'release.env')
    release_env = _env(release_env_raw)
    _require(release_env == {'LIWAN_IMAGE_TAG': base, 'ODOO_COMMIT': served['odooCommit']})
    release_record_raw = paths.read(paths.state / 'releases' / (base + '.json'))
    release_record = _json(release_record_raw)
    _require(type(release_record) is dict and set(release_record) == {'images'}
             and type(release_record['images']) is list and 0 < len(release_record['images']) <= 64
             and len(release_record['images']) % 2 == 0)
    image_pins = {}
    for digest, tag in zip(release_record['images'][::2], release_record['images'][1::2]):
        _require(type(digest) is str and re.fullmatch(r'ghcr\.io/tariiq222/liwan-[a-z-]+@sha256:[a-f0-9]{64}', digest)
                 and type(tag) is str and re.fullmatch(r'liwan-[a-z-]+:' + base, tag)
                 and tag not in image_pins)
        image_pins[tag] = digest
    catalog_raw = paths.read(expected_current / 'deploy/production-images.json')
    compose_raw = [paths.read(expected_current / name) for name in
                   ('deploy/stack/compose.yml', 'deploy/control-plane/compose.production.yml')]
    service_images = _service_images(catalog_raw, {str(index): raw.decode('utf-8') for index, raw in enumerate(compose_raw)}, base, image_pins)
    return {'base': base, 'served': served, 'servedRaw': served_raw, 'releaseEnvRaw': release_env_raw,
            'current': expected_current, 'serviceImages': service_images,
            'releaseRecordRaw': release_record_raw, 'catalogRaw': catalog_raw, 'composeRaw': compose_raw}


def _served_proof(paths, baseline, probes):
    """Validate the original release signature without an activation permit."""
    base, served = baseline['base'], baseline['served']
    proof_raw = paths.read(paths.state / 'proof' / (base + '.json'), maximum=32768)
    _require(paths.read(paths.path('/srv/liwan-staging/release-proof') / (base + '.json'), maximum=32768) == proof_raw)
    signed = _json(proof_raw)
    _require(type(signed) is dict and set(signed) == {'contract', 'payload', 'signature'})
    payload = signed['payload']
    _require(type(payload) is dict and set(payload) == {'tag', 'commit', 'releaseDocumentDigest', 'environment', 'at'}
             and payload['tag'] == served['ref'].removeprefix('refs/tags/') and payload['commit'] == base
             and payload['environment'] == 'staging' and _hex(payload['releaseDocumentDigest']) and zoned_time(payload['at']))
    key = paths.path('/etc/liwan-release/release-proof-signing.pem.pub')
    key_raw = paths.read(key, maximum=4096)
    probes.verify_proof(proof_raw, payload, key)
    return proof_raw, key_raw, key


class StagingGuard:
    """A held local admission snapshot; verify alone grants no activation authority.

    The activation owner must call recheck immediately before changing routing,
    retain both locks, and manage its own journal/consumption atomically. No state
    write, service startup, maintenance transition or HTTP request occurs here.
    """
    def __init__(self, layout, probes, clock):
        self._layout, self._probes, self._clock = layout, probes, clock
        self._snapshot = None
        self._held = False
        self._locks = []
        self.readiness = None
        self.delivery = None
        self._verified_delivery = None

    @property
    def tenant(self):
        """Detached operator-authorized identity for the activation owner, never CLI output."""
        _require(self._held and self._snapshot is not None)
        return dict(self._snapshot['permit']['tenant'])

    @property
    def last_run_id(self):
        _require(self._held and self._snapshot is not None)
        return self._snapshot['replay']['lastRunId']

    def _observe(self):
        paths = self._layout
        self._probes.identity()
        for path, identity in self._locks:
            fd = paths.open(path, mode=0o600)
            try:
                info = os.fstat(fd)
                _require((info.st_dev, info.st_ino, info.st_nlink) == identity)
            finally:
                os.close(fd)
        controller = paths.controller
        relative = controller.relative_to(paths.path('/opt/liwan/release-engine'))
        _require(len(relative.parts) == 4 and _hex(relative.parts[0], 40)
                 and relative.parts[1:] == ('deploy', 'release', 'web_staging.py'))
        controller_raw = paths.read(controller)
        config = _env(paths.read(paths.path('/etc/liwan-release/staging.env'), mode=0o600))
        _require(config.get('LIWAN_RELEASE_POOLS', 'default') == 'default'
                 and config.get('LIWAN_RELEASE_OWNER_POOL', 'default') == 'default'
                 and config.get('LIWAN_RELEASE_POOL_ROOT', str(paths.state.parent.parent)) == str(paths.state.parent.parent))
        project = config['LIWAN_RELEASE_PROJECT']
        _require(re.fullmatch('[a-z][a-z0-9_-]{0,62}', project) is not None and project != CONTROL_PROJECT)
        shared_path = Path(config['LIWAN_SHARED_ENV_FILE'])
        shared = _env(paths.read(shared_path, forbidden=0o007))
        registry_path = Path(shared['LIWAN_TENANT_REGISTRY_DIR']) / 'registry.json'
        control_state = Path(shared['LIWAN_CONTROL_STATE_DIR'])
        worker, group, effect = self._probes.writer_ids(shared)
        delegated = {registry_path.parent: (worker, group, False), registry_path: (worker, group, False),
                     control_state: (paths.owner, group, True)}
        for name in (demo_state.REGISTRY_DIRECTORY, 'restore-registry'):
            directory = control_state / name
            delegated[directory] = (effect, group, True)
            delegated[directory / 'registry.json'] = (worker, group, False)
        paths.absent(control_state / 'runtime-gate', delegated=delegated)
        paths.absent(registry_path.with_name('registry.json.pending'), delegated=delegated)
        registry_raw = paths.read(registry_path, delegated=delegated)
        registry = _json(registry_raw)
        _require(type(registry) is dict and set(registry) == {'schemaVersion', 'snapshotRevision', 'targets'}
                 and type(registry['schemaVersion']) is int and registry['schemaVersion'] == 1
                 and _integer(registry['snapshotRevision'], 1) and type(registry['targets']) is list
                 and 0 < len(registry['targets']) <= MAX_REGISTERED_DATABASES)
        unique = {field: set() for field in ('host', 'tenantId', 'database', 'filestore')}
        for row in registry['targets']:
            _require(_tenant_shape(row))
            for field in unique:
                value = row[field]
                pattern = (r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+'
                           if field == 'host' else r'[a-z][a-z0-9_\-]{0,62}' if field == 'tenantId' else r'[a-z][a-z0-9_]{0,62}')
                _require(type(value) is str and re.fullmatch(pattern, value) and value not in unique[field])
                unique[field].add(value)
            _require(row['database'] == row['filestore'])
        permit = _json(paths.read(paths.operator / 'permit.json', mode=0o600, maximum=32768))
        _require(type(permit) is dict and set(permit) == PERMIT_FIELDS
                 and permit['environment'] == 'staging' and permit['target'] == 'internal-canary'
                 and _hex(permit['audience']) and permit['audience'] != '0' * 64
                 and _hex(permit['registrySha256']) and _hex(permit['servedProofSha256'])
                 and _integer(permit['expiresAt'], 1) and self._clock() < permit['expiresAt']
                 and hashlib.sha256(registry_raw).hexdigest() == permit['registrySha256'])
        web_delivery._evidence(permit['expectedEvidence'], web_delivery.MAX_SAFE)
        selected = [row for row in registry['targets'] if row['tenantId'] == config['LIWAN_RELEASE_CANARY_TENANT']]
        _require(len(selected) == 1 and selected[0] == permit['tenant'] and selected[0]['enabled'] is True)
        tenant = selected[0]
        labels = tenant['host'].split('.')
        _require(len(labels) >= 3 and labels[1:] == ['stg', 'liwanos', 'com']
                 and labels[0] not in {'app', 'admin', 'restore', 'demo'} and not labels[0].startswith(('demo-', 'r-'))
                 and sum(row['enabled'] and row['host'].split('.')[1:] == labels[1:]
                         and row['tenantId'] == tenant['tenantId'] for row in registry['targets']) == 1)
        for name in ('run.json', 'halted.json', 'failed.json', 'web-activation.json'):
            paths.absent(paths.state / name)
        paths.absent(paths.state / 'maintenance' / 'active')
        replay = _json(paths.read(paths.state / 'web-staging.json', mode=0o600))
        _require(type(replay) is dict and set(replay) == {'lastRunId'} and _integer(replay['lastRunId']))
        baseline = _served_baseline(paths)
        base, served = baseline['base'], baseline['served']
        served_raw, release_env_raw = baseline['servedRaw'], baseline['releaseEnvRaw']
        worker_raw = paths.read(paths.path('/var/lib/liwan-release/worker-permit'))
        worker_permit = _json(worker_raw)
        _require(type(worker_permit) is dict and set(worker_permit) == {'commit', 'state', 'at'}
                 and worker_permit['commit'] == base and worker_permit['state'] == 'committed' and zoned_time(worker_permit['at']))
        proof_raw, key_raw, key = _served_proof(paths, baseline, self._probes)
        _require(hashlib.sha256(proof_raw).hexdigest() == permit['servedProofSha256'])
        public_raw = paths.read(paths.operator / 'public.pem', maximum=4096)
        _require(self._probes.key_identity(key) != self._probes.key_identity(paths.operator / 'public.pem'))
        demo_dir = control_state / demo_state.REGISTRY_DIRECTORY
        # Validate trust before the existing descriptor-based read; pending/missing snapshots fail closed.
        demo_file = demo_dir / demo_state.REGISTRY_FILE
        delegated[demo_file] = (frozenset({worker, paths.owner}), group, False)
        demo_raw = paths.read(demo_file, delegated=delegated)
        descriptor = paths.open(demo_file, delegated=delegated)
        try:
            info = os.fstat(descriptor)
            if info.st_uid == paths.owner:
                _require(stat.S_IMODE(info.st_mode) == 0o644 and demo_raw == demo_state.EMPTY_SNAPSHOT.encode('ascii'))
        finally:
            os.close(descriptor)
        _require(not demo_state.staging_databases(demo_dir))
        os.close(paths.open(paths.docker_config, directory=True, mode=0o700))
        docker_raw = paths.read(paths.docker_config / 'config.json', mode=0o600, maximum=16384)
        Registry(paths.docker_config)  # constructor validates auth-only configuration; no Docker/registry operation
        restore_path = control_state / 'restore-registry/registry.json'
        paths.absent(restore_path.with_name('registry.json.pending'), delegated=delegated)
        try:
            restore_raw = paths.read(restore_path, delegated=delegated)
        except FileNotFoundError:
            _require(shared.get('LIWAN_RESTORE_ALLOW') == '' and 'LIWAN_RESTORE_REGISTRY_DIR' not in shared)
            mounted_restore = baseline['current'] / 'deploy/data/restore-registry'
            restore_raw = {'disabledDirectories': [
                paths.empty_directory(restore_path.parent, mode=0o775, delegated=delegated),
                paths.empty_directory(mounted_restore, mode=0o755)],
                'live': self._probes.verify_disabled_restore(project, mounted_restore)}
        else:
            restores = _json(restore_raw)
            _require(type(restores) is dict and set(restores) == {'schemaVersion', 'snapshotRevision', 'targets'}
                     and type(restores['schemaVersion']) is int and restores['schemaVersion'] == 1
                     and _integer(restores['snapshotRevision']) and restores['targets'] == [])
        service_images = baseline['serviceImages']
        release_record_raw, catalog_raw, compose_raw = baseline['releaseRecordRaw'], baseline['catalogRaw'], baseline['composeRaw']
        disk = Path(config['LIWAN_RELEASE_DISK_PATH'])
        os.close(paths.open(disk, directory=True))
        return {'permit': permit, 'replay': replay, 'project': project, 'disk': str(disk), 'serviceImages': service_images, 'bound': sorted(unique['database']),
                'identities': [controller_raw, paths.read(paths.path('/etc/liwan-release/staging.env'), mode=0o600),
                               paths.read(shared_path), registry_raw, served_raw, release_env_raw, worker_raw,
                               proof_raw, key_raw, public_raw, docker_raw, demo_raw, restore_raw, release_record_raw, catalog_raw, *compose_raw]}

    def recheck(self):
        _require(self._held)
        before = self._observe()
        _require(self._snapshot is None or before == self._snapshot)
        inventory = self._probes.inventory(before['project'], before['serviceImages'], before['bound'])
        capacity = self._probes.capacity(Path(before['disk']))
        sampled_at = time.monotonic()
        _require(type(capacity) is dict and 120 <= capacity['windowSeconds'] <= 600
                 and 0 <= capacity['cpuPercent'] <= 80 and _integer(capacity['totalBytes'], 1)
                 and _integer(capacity['availableBytes']) and capacity['availableBytes'] <= capacity['totalBytes']
                 and capacity['availableBytes'] * 4 >= capacity['totalBytes']
                 and capacity['availableBytes'] >= inventory['memoryBytes']
                 and _integer(capacity['diskBytes'])
                 and capacity['diskBytes'] >= max(DISK_RESERVE, 2 * inventory['imageBytes']))
        _require(self._probes.inventory(before['project'], before['serviceImages'], before['bound']) == inventory and self._observe() == before
                 and 0 <= time.monotonic() - sampled_at <= 15)
        self._snapshot = before
        self.readiness = {'environment': 'staging', 'target': 'internal-canary', 'baseCommit': load_source()['baseCommit']}
        return self.readiness

    def verify(self):
        _require(self._held and self._snapshot is not None)
        from deploy.release.web_receiver import receive_delivery
        permit = self._snapshot['permit']
        delivery = receive_delivery(expected_evidence=permit['expectedEvidence'], audience=permit['audience'],
            public_key=self._layout.operator / 'public.pem', docker_config=self._layout.docker_config,
            now=self._clock, last_run_id=self._snapshot['replay']['lastRunId'])
        self.recheck()
        _require(delivery['runId'] > self._snapshot['replay']['lastRunId']
                 and delivery['evidence'] == permit['expectedEvidence'] and delivery['audience'] == permit['audience']
                 and self._clock() < delivery['expiresAt'])
        self._verified_delivery = web_delivery._snapshot(delivery)
        self.delivery = delivery
        return delivery


@contextlib.contextmanager
def _release_locks(layout, probes):
    """Hold the same fixed locks for admission and permit-independent recovery."""
    probes.identity()
    locks = []
    with contextlib.ExitStack() as stack:
        for path in (layout.path('/var/lib/liwan-release/lock'), layout.state / 'lock'):
            descriptor = layout.open(path, mode=0o600)
            stack.callback(os.close, descriptor)
            info = os.fstat(descriptor)
            _require(info.st_nlink == 1)
            locks.append((path, (info.st_dev, info.st_ino, info.st_nlink)))
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ReleaseError(REFUSED, 2) from None
        yield locks


@contextlib.contextmanager
def _guard(layout, probes, clock):
    guard = StagingGuard(layout, probes, clock)
    with _release_locks(layout, probes) as locks:
        guard._locks = locks
        guard._held = True
        try:
            guard.recheck()
            yield guard
        finally:
            guard._held = False


@contextlib.contextmanager
def staging_locks():
    """Privileged staging-host-only recovery; no permit/candidate admission."""
    layout = _Layout()
    with _release_locks(layout, _HostProbes(layout)):
        yield layout


@contextlib.contextmanager
def staging_guard():
    """Hold the existing release locks; fail closed before yielding any readiness."""
    layout = _Layout()
    try:
        with _guard(layout, _HostProbes(layout), lambda: int(time.time())) as guard:
            yield guard
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError,
            ImportError, subprocess.SubprocessError, ReleaseError, demo_state.DemoRegistryError):
        raise ReleaseError(REFUSED, 2) from None


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args not in (['preflight'], ['verify']):
        sys.stderr.write('web_staging: refused\n')
        return 2
    try:
        with staging_guard() as guard:
            result = guard.verify() if args == ['verify'] else guard.readiness
        suffix = f' {result["runId"]}' if args == ['verify'] else ''
        sys.stdout.write('web_staging: verified' + suffix + '\n')
        return 0
    except ReleaseError:
        sys.stderr.write('web_staging: refused\n')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
