"""First-slot operator runtime. Sensitive Compose models stay in memory only.

No hook data, remote Docker, implicit environment, shared-service operation,
volume deletion, image removal, project-wide cleanup or routing change.
"""
from __future__ import annotations

import copy
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import time
import uuid

from . import web_activate, web_delivery, web_slot, web_staging
from .common import ReleaseError
from .web_registry import Registry

REFUSED = 'web_slot_runtime_refused'
CLEANUP_INCOMPLETE = 'web_slot_cleanup_incomplete'
ATTEMPT = 'com.liwan.staging-web.attempt'
IMAGE = '{"id":{{json .Id}},"os":{{json .Os}},"architecture":{{json .Architecture}}}'
NETWORK = ('{"id":{{json .Id}},"name":{{json .Name}},"internal":{{json .Internal}},'
           '"labels":{{json .Labels}},"containers":{{json .Containers}},"ipam":{{json .IPAM}}}')
ROW = web_activate.TEMPLATE[:-1] + ',"attempt":{{json (index .Config.Labels "' + ATTEMPT + '")}}}'


def _require(value):
    if not value:
        raise ReleaseError(REFUSED, 2)


def _run(layout, arguments, *, stdin=None, deadline=None):
    """Bounded local Docker transport, including non-persistent sensitive stdin."""
    data = None if stdin is None else stdin.encode('ascii')
    _require(data is None or 0 < len(data) <= web_staging.MAX_FILE)
    end = min(time.monotonic() + 120, deadline or float('inf'))
    process = None
    try:
        _require(time.monotonic() < end)
        process = subprocess.Popen(['/usr/bin/docker', '--config', str(layout.docker_config),
            '--host', 'unix:///var/run/docker.sock', *arguments],
            stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
            env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'DOCKER_CONFIG': str(layout.docker_config),
                 'HOME': str(layout.docker_config)})
        output, offset = bytearray(), 0
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            if data is not None:
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE)
            while selector.get_map():
                remaining = end - time.monotonic()
                _require(remaining > 0)
                events = selector.select(remaining)
                _require(events)
                for key, _ in events:
                    if key.fileobj is process.stdin:
                        offset += os.write(process.stdin.fileno(), data[offset:offset + 65536])
                        if offset == len(data):
                            selector.unregister(process.stdin)
                            process.stdin.close()
                    else:
                        block = os.read(process.stdout.fileno(), 65536)
                        if not block:
                            selector.unregister(process.stdout)
                        else:
                            output.extend(block)
                            _require(len(output) <= web_staging.MAX_FILE)
            _require(process.wait(timeout=max(0.001, end - time.monotonic())) == 0)
        return output.decode('utf-8')
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        raise ReleaseError(REFUSED, 2) from None
    finally:
        if process is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            for stream in (process.stdin, process.stdout):
                if stream is not None:
                    stream.close()


def _strings(value, operation):
    if type(value) is str:
        return operation(value)
    if type(value) is list:
        return [_strings(item, operation) for item in value]
    if type(value) is dict:
        return {key: _strings(item, operation) for key, item in value.items()}
    return value


def _literal(value):
    # The deployed normalized Compose document is itself Compose input: $$ is
    # a literal dollar, while an unescaped variable would depend on ambient env.
    _require(re.search(r'(?<!\$)(?:\$\$)*\$(?:[A-Za-z_]|\{)', value) is None)
    return value.replace('$$', '$')


def load_baseline(layout, project):
    """Read fixed trusted baseline files without candidate admission or daemon I/O."""
    config_raw = layout.read(layout.path('/etc/liwan-release/staging.env'), mode=0o600)
    config = web_staging._env(config_raw)
    _require(config['LIWAN_RELEASE_PROJECT'] == project
             and config['LIWAN_RELEASE_PROJECT'] not in {web_slot.PROJECT, web_staging.CONTROL_PROJECT})
    shared_path = Path(config['LIWAN_SHARED_ENV_FILE'])
    shared_raw = layout.read(shared_path, forbidden=0o007)
    shared = web_staging._env(shared_raw)
    filename = shared.get('LIWAN_SHARED_COMPOSE_FILE')
    sources = [config_raw, shared_raw]
    if shared.get('LIWAN_CONTROL_CONFIG_DIR'):
        runtime_raw = layout.read(Path(shared['LIWAN_CONTROL_CONFIG_DIR']) / 'shared-runtime.json', forbidden=0o007)
        runtime = web_staging._json(runtime_raw)
        _require(type(runtime) is dict and runtime.get('schemaVersion') == 1
                 and runtime.get('projectName') == config['LIWAN_RELEASE_PROJECT']
                 and runtime.get('envFile') == str(shared_path) and type(runtime.get('composeFile')) is str)
        _require(filename is None or filename == runtime['composeFile'])
        filename = runtime['composeFile']
        sources.append(runtime_raw)
    _require(type(filename) is str and Path(filename).is_absolute())
    raw = layout.read(Path(filename), forbidden=0o007)
    sources.append(raw)
    baseline = _strings(web_staging._json(raw), _literal)
    _require(type(baseline) is dict and baseline.get('name') == config['LIWAN_RELEASE_PROJECT'])
    return sources, baseline



def verify_recovery_guard(run, baseline, project, expected_guard_image_id, *, configured_images=None):
    """Check incumbent-only recovery connectivity without candidate admission.

    ``run`` accepts Docker arguments without the executable. Inputs come from
    the trusted baseline and independently pinned daemon image identity.
    """
    edge = baseline['networks']['edge']
    trust = baseline['services']['proxy']['environment']['LIWAN_TRUSTED_PROXIES']
    network = web_staging._json(run(['network', 'inspect', '--format', NETWORK, edge['name']]))
    _require(network['name'] == edge['name'] and type(network['containers']) is dict
             and network['ipam'].get('Config') ==
             [{'Subnet': edge['ipam']['config'][0]['subnet'], 'Gateway': trust.removesuffix('/32')}])
    references = {baseline['services']['guard']['image']} if configured_images is None else set(configured_images)
    holders = []
    for identifier in network['containers']:
        _require(web_staging._hex(identifier))
        row = web_staging._json(run(['inspect', '--format', ROW, identifier]))
        if 'guard' in (row['networks'].get(edge['name'], {}).get('Aliases') or []):
            _require(row.get('id') == identifier and row.get('project') == project
                     and row.get('service') == 'guard' and row.get('state') == 'running'
                     and row.get('health') == 'healthy' and row.get('oneoff') in ('False', 'false', '')
                     and row.get('image') == expected_guard_image_id and row.get('configuredImage') in references)
            holders.append(identifier)
    _require(len(holders) == 1)


class SlotRuntime:
    def __init__(self, guard, delivery, root, *, deadline=None, cleanup_deadline=None):
        _require(isinstance(guard, web_staging.StagingGuard))
        self.guard, self.layout, self.root = guard, guard._layout, Path(root)
        now = time.monotonic()
        self.deadline = min(now + 900 if deadline is None else deadline, now + 900)
        self.cleanup_deadline = self.deadline if cleanup_deadline is None else cleanup_deadline
        _require(type(self.cleanup_deadline) in (int, float) and math.isfinite(self.cleanup_deadline))
        self._discard_until = None
        self.admission = copy.deepcopy(guard._snapshot)
        self.delivery = web_delivery._snapshot(delivery)
        web_delivery._payload(self.delivery)
        self.attempt = uuid.uuid4().hex
        self.sources = None
        self.baseline = None
        self.identities = None
        self.plan = None
        self.owned = {}
        self.private = {}
        self.creating = False
        self.finished = False
        self._check()
        os.close(self.layout.open(self.root, directory=True, mode=0o700))
        self.layout.absent(self.root / '.env')

    def _check(self):
        guard = self.guard
        _require(guard._held and guard._snapshot is not None and guard._snapshot == self.admission
                 and self.delivery == guard.delivery == guard._verified_delivery)
        now = guard._clock()
        _require(web_staging._integer(now, 1) and self.delivery['issuedAt'] <= now < self.delivery['expiresAt']
                 and now < guard._snapshot['permit']['expiresAt']
                 and time.monotonic() < self.deadline)

    def _fresh(self):
        """Reobserve locks, evidence and idle healthy services without sampling capacity.

        The outer admission, final signature verification and switch still own
        their full capacity gates; repeating them here exhausts the signed TTL.
        """
        self._check()
        snapshot = self.guard._snapshot
        _require(self.guard._observe() == snapshot)
        self.guard._probes.inventory(snapshot['project'], snapshot['serviceImages'], snapshot['bound'])
        _require(self.guard._observe() == snapshot)
        self._check()

    def _cleanup_check(self):
        if self._discard_until is None or time.monotonic() >= self._discard_until:
            raise ReleaseError(CLEANUP_INCOMPLETE, 2)

    def _docker(self, arguments, *, stdin=None, cleanup=False):
        disposing = cleanup and self._discard_until is not None
        if disposing:
            self._cleanup_check()
        else:
            self._check()
        try:
            return _run(self.layout, arguments, stdin=stdin,
                        deadline=self._discard_until if disposing else self.deadline)
        except ReleaseError:
            if disposing:
                raise ReleaseError(CLEANUP_INCOMPLETE, 2) from None
            raise

    def _load(self):
        sources, baseline = load_baseline(self.layout, self.guard._snapshot['project'])
        _require(self.sources is None or self.sources == sources)
        return sources, baseline

    def _vacant(self):
        _require(not self._docker(['ps', '-aq', '--no-trunc', '--filter',
                                  'label=com.docker.compose.project=' + web_slot.PROJECT]).strip())
        for name in web_slot.NAMES.values():
            for spelling in (name, web_slot.PROJECT + '-' + name + '-1', web_slot.PROJECT + '_' + name + '_1'):
                _require(not self._docker(['ps', '-aq', '--no-trunc', '--filter', 'name=^/' + spelling + '$']).strip())
        for name in ('ingress', 'ui'):
            _require(not self._docker(['network', 'ls', '-q', '--no-trunc', '--filter',
                                      'name=^' + web_slot.PROJECT + '_' + name + '$']).strip())

    def _image(self, reference):
        value = web_staging._json(self._docker(['image', 'inspect', '--format', IMAGE, reference]))
        _require(type(value) is dict and set(value) == {'id', 'os', 'architecture'}
                 and web_activate._digest(value['id']) and value['os'] == 'linux' and value['architecture'] == 'amd64')
        return value['id']

    def images(self):
        _require(self.identities is None and not self.finished)
        self._check()
        self._fresh()
        sources, baseline = self._load()
        self._vacant()
        identities = {}
        for role in ('proxy', 'guard', 'web'):
            pin = self.guard._snapshot['serviceImages'][role]
            _require(baseline['services'][role]['image'] in {pin['reference'], pin['digest']}
                     and re.fullmatch(r'ghcr\.io/tariiq222/liwan-(?:web|guard|caddy)@sha256:[a-f0-9]{64}', pin['digest']))
            identities[role] = self._image(pin['digest'])
            _require(self._image(baseline['services'][role]['image']) == identities[role])
            baseline['services'][role]['image'] = pin['digest']
        # Qualify all renderer safety invariants before even pulling an image.
        # These unused placeholders authorize neither a network nor a mount.
        web_slot.render_plan(baseline, verified_delivery=self.delivery, tenant_host=self.guard.tenant['host'],
            prepared={'host': self.guard.tenant['host'], 'subnet': '172.30.255.0/24', 'gateway': '172.30.255.1/32',
                      'caddyFile': str(self.root / 'Caddyfile'), 'retainedAssets': str(self.root / 'retained')})
        reference = self.delivery['images']['linux/amd64']
        remote = Registry(self.layout.docker_config).image_identity(reference)
        _require(type(remote) is dict and remote.get('platform') == 'linux/amd64' and web_activate._digest(remote.get('imageId')))
        self._docker(['pull', '--platform', 'linux/amd64', reference])
        candidate = self._image(reference)
        _require(candidate == remote['imageId'])
        self.sources, self.baseline = sources, baseline
        self.identities = {**identities, 'candidate': candidate}
        self._load()
        self._check()
        return identities['web'], candidate

    def _compose(self, plan, arguments):
        # Compose always interpolates its input when creating. Escape the literal
        # model exactly once; never place secrets in argv, env, or a disk file.
        payload = json.dumps(_strings(plan, lambda value: value.replace('$', '$$')), ensure_ascii=True)
        return self._docker(['compose', '--project-name', web_slot.PROJECT,
            '--project-directory', str(self.root), '--env-file', '/dev/null', '--file', '-', *arguments], stdin=payload)

    def _network_safety(self, plan):
        verify_recovery_guard(self._docker, self.baseline, self.admission['project'], self.identities['guard'],
            configured_images={self.admission['serviceImages']['guard']['reference'],
                               self.admission['serviceImages']['guard']['digest']})
        aliases = set(web_slot.NAMES.values())
        for name in web_slot.NAMES.values():
            aliases.update((web_slot.PROJECT + '-' + name + '-1', web_slot.PROJECT + '_' + name + '_1'))
        for model in plan['networks'].values():
            if model.get('external'):
                network = web_staging._json(self._docker(['network', 'inspect', '--format', NETWORK, model['name']]))
                _require(network['name'] == model['name'] and type(network['containers']) is dict)
                for identifier in network['containers']:
                    _require(web_staging._hex(identifier))
                    row = web_staging._json(self._docker(['inspect', '--format', ROW, identifier]))
                    for endpoint in row['networks'].values():
                        _require(not aliases.intersection(endpoint.get('Aliases') or []))
        subnet = ipaddress.IPv4Network(plan['networks']['ingress']['ipam']['config'][0]['subnet'])
        for identifier in self._docker(['network', 'ls', '-q', '--no-trunc']).splitlines():
            network = web_staging._json(self._docker(['network', 'inspect', '--format', NETWORK, identifier]))
            for entry in network['ipam'].get('Config') or []:
                if entry.get('Subnet') and ':' not in entry['Subnet']:
                    _require(not subnet.overlaps(ipaddress.IPv4Network(entry['Subnet'])))

    def _capture(self):
        # The unique, in-memory attempt label is required even after a partially
        # failed Compose create. Names/project alone never authorize removal.
        ids = self._docker(['ps', '-aq', '--no-trunc', '--filter',
            'label=com.docker.compose.project=' + web_slot.PROJECT], cleanup=True).splitlines()
        for identifier in ids:
            _require(web_staging._hex(identifier))
            row = web_staging._json(self._docker(['inspect', '--format', ROW, identifier], cleanup=True))
            if row.get('attempt') == self.attempt:
                _require(row['id'] == identifier and row['project'] == web_slot.PROJECT
                         and row['service'] in web_slot.NAMES.values() and row['oneoff'] in ('False', 'false', ''))
                self.owned[identifier] = row['service']
        for key in ('ingress', 'ui'):
            name = web_slot.PROJECT + '_' + key
            found = self._docker(['network', 'ls', '-q', '--no-trunc', '--filter', 'name=^' + name + '$'], cleanup=True).splitlines()
            for identifier in found:
                row = web_staging._json(self._docker(['network', 'inspect', '--format', NETWORK, identifier], cleanup=True))
                if (row.get('labels') or {}).get(ATTEMPT) == self.attempt:
                    _require(web_staging._hex(row['id']) and row['name'] == name and row['internal'] is True
                             and row['labels'].get('com.docker.compose.project') == web_slot.PROJECT
                             and row['labels'].get('com.docker.compose.network') == key)
                    self.private[row['id']] = name

    def start(self, prepared):
        _require(self.identities is not None and not self.creating and not self.finished)
        self._check()
        self._fresh()
        self._load()
        self._vacant()
        plan = web_slot.render_plan(copy.deepcopy(self.baseline), verified_delivery=self.delivery,
                                    tenant_host=self.guard.tenant['host'], prepared=copy.deepcopy(prepared))
        for service in plan['services'].values():
            service['labels'] = {ATTEMPT: self.attempt}
        for key in ('ingress', 'ui'):
            plan['networks'][key]['labels'] = {ATTEMPT: self.attempt}
        self._network_safety(plan)
        projection = web_activate.slot_projection(plan)
        # Ask the same pinned Compose implementation for its normalization and
        # expected hash independently of the eventual container labels.
        normalized = _strings(web_staging._json(self._compose(plan, ['config', '--no-interpolate', '--format', 'json'])), lambda value: value.replace('$$', '$'))
        _require(web_activate.slot_projection(normalized) == projection)
        for name, service in plan['services'].items():
            _require(normalized['services'][name]['environment'] == service['environment']
                     and normalized['services'][name].get('labels') == service['labels'])
        hashes = {}
        for line in self._compose(plan, ['config', '--hash', '*']).splitlines():
            name, digest = line.split()
            _require(name in web_slot.NAMES.values() and web_staging._hex(digest) and name not in hashes)
            hashes[name] = digest
        _require(set(hashes) == set(web_slot.NAMES.values()))
        self._check()
        self._load()
        self._vacant()
        self._fresh()
        self.plan, self.creating = plan, True
        self._compose(plan, ['create', '--no-build', '--pull', 'never', '--no-recreate'])
        self._capture()
        _require(len(self.owned) == len(web_slot.NAMES) and len(self.private) == 2)
        self._compose(plan, ['start', '--wait', '--wait-timeout', '90'])
        ids = {}
        for identifier, name in self.owned.items():
            role = next(role for role, service in web_slot.NAMES.items() if service == name)
            row = web_staging._json(self._docker(['inspect', '--format', ROW, identifier]))
            expected = self.identities['candidate' if role == 'web' else web_slot.BASE_ROLES[role]]
            _require(row['id'] == identifier and row['attempt'] == self.attempt and row['service'] == name
                     and row['project'] == web_slot.PROJECT and row['state'] == 'running' and row['health'] == 'healthy'
                     and row['oneoff'] in ('False', 'false', '') and row['image'] == expected
                     and row['configuredImage'] == plan['services'][name]['image'] and row['configHash'] == hashes[name]
                     and web_staging._integer(row['memory'], 1) and row['memory'] <= 16 * 1024 ** 3)
            published = {key: value for key, value in row['ports'].items() if value is not None}
            _require(published == ({'80/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '18182' if role == 'recovery' else '18181'}]} if role in ('proxy', 'recovery') else {}))
            web_activate.validate_networks(lambda argv: self._docker(argv[1:]), row, role, projection)
            ids[role] = identifier
        _require(set(ids) == set(web_slot.NAMES))
        self._load()
        self._check()
        return copy.deepcopy(plan), ids, {role: hashes[name] for role, name in web_slot.NAMES.items()}

    def discard(self):
        """Caller proves no selected/draining traffic; remove this attempt only."""
        if not self.creating or self.finished:
            return
        # One immutable window for this object's entire disposal, including
        # capture and retries. The caller's service deadline can only shorten it.
        if self._discard_until is None:
            self._discard_until = min(time.monotonic() + 60, self.cleanup_deadline)
        self._cleanup_check()
        _require(self.guard._held and len(self.guard._locks) == 2)
        for path, identity in self.guard._locks:
            self._cleanup_check()
            descriptor = self.layout.open(path, mode=0o600)
            try:
                info = os.fstat(descriptor)
                _require((info.st_dev, info.st_ino, info.st_nlink) == identity)
            finally:
                os.close(descriptor)
        self._capture()
        for identifier, service in list(self.owned.items()):
            row = web_staging._json(self._docker(['inspect', '--format', ROW, identifier], cleanup=True))
            _require(row['id'] == identifier and row['attempt'] == self.attempt and row['project'] == web_slot.PROJECT
                     and row['service'] == service and row['oneoff'] in ('False', 'false', ''))
            self._docker(['rm', '--force', identifier], cleanup=True)
            del self.owned[identifier]
        for identifier, name in list(self.private.items()):
            row = web_staging._json(self._docker(['network', 'inspect', '--format', NETWORK, identifier], cleanup=True))
            _require(row['id'] == identifier and row['name'] == name and row['internal'] is True
                     and row['labels'].get(ATTEMPT) == self.attempt and not row['containers'])
            self._docker(['network', 'rm', identifier], cleanup=True)
            del self.private[identifier]
        self._cleanup_check()
        self.finished = True
