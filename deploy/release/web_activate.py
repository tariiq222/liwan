#!/usr/bin/env python3
"""Fixed privileged signed staging preparation/activation/recovery; no hook data.

The mode-0600 prepared/<runId> bundle binds measured image inventories to
independent operator origin-policy.json. Its approved scoped policy and route
artifacts grant authority; candidate input cannot grant it. The complete retained
union is pinned to its exact report bytes; RouteProbe samples live traffic
without a bulk fetch on the edge.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).absolute().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from deploy.release import web_delivery, web_slot, web_staging, web_switch  # noqa: E402 - isolated entry
from deploy.release.common import ReleaseError  # noqa: E402 - isolated entry
from deploy.release.web_registry import MANIFEST_TYPES, Registry  # noqa: E402 - isolated entry
from deploy.release.web_route_probe import RouteProbe, proof_directory  # noqa: E402 - isolated entry
from deploy.shared.assets import _asset_kind  # noqa: E402 - isolated entry

REFUSED = 'web_activation_refused'
PROJECT = web_slot.PROJECT
SERVICES = web_slot.NAMES
PROOF_ENVIRONMENT = {'proxy': {'DOMAIN', 'LIWAN_TRUSTED_PROXIES'},
                     'guard': {'LIWAN_GUARD_WEB_URL'}, 'web': {'NUXT_ODOO_URL'},
                     'recovery': {'DOMAIN', 'LIWAN_TRUSTED_PROXIES'}}
# Selected fields only: never inspect environments, credentials or logs.
TEMPLATE = ('{"id":{{json .Id}},"state":{{json .State.Status}},'
            + web_staging.HEALTH_FIELD + ','
            '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
            '"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
            '"oneoff":{{json (index .Config.Labels "com.docker.compose.oneoff")}},'
            '"configHash":{{json (index .Config.Labels "com.docker.compose.config-hash")}},'
            '"memory":{{json .HostConfig.Memory}},"image":{{json .Image}},'
            '"configuredImage":{{json .Config.Image}},"ports":{{json .NetworkSettings.Ports}},'
            '"networkMode":{{json .HostConfig.NetworkMode}},'
            '"networks":{{json .NetworkSettings.Networks}}}')

IMAGE_TEMPLATE = ('{"id":{{json .Id}},"os":{{json .Os}},"architecture":{{json .Architecture}},'
                  '"descriptor":{{json (index . "Descriptor")}}}')


def _require(condition):
    if not condition:
        raise ReleaseError(REFUSED, 2)


def _digest(value):
    return type(value) is str and re.fullmatch('sha256:[a-f0-9]{64}', value) is not None


def local_image_identity(run, reference, *, immutable=None, identity=None):
    """Bind a local Docker image to its exact independently pinned manifest.

    Classic Docker IDs are config digests; the containerd image store exposes
    manifest IDs and a Descriptor. Never fall back to a config match when a
    Descriptor is present but mismatches. Candidate config digests come only
    from independently validated registry metadata, never the proof bundle.
    """
    immutable = reference if immutable is None else immutable
    _require(type(immutable) is str and re.fullmatch(
        r'ghcr\.io/tariiq222/liwan-(?:web|guard|caddy)@sha256:[a-f0-9]{64}', immutable))
    if identity is not None:
        _require(type(identity) is dict and set(identity) == {'platform', 'imageId'}
                 and identity['platform'] == 'linux/amd64' and _digest(identity['imageId']))
    value = web_staging._json(run(['/usr/bin/docker', 'image', 'inspect', '--format', IMAGE_TEMPLATE, reference]))
    _require(type(value) is dict and set(value) == {'id', 'os', 'architecture', 'descriptor'}
             and _digest(value['id']) and value['os'] == 'linux' and value['architecture'] == 'amd64')
    descriptor = value['descriptor']
    if descriptor is None:
        _require(identity is None or value['id'] == identity['imageId'])
    else:
        manifest = immutable.split('@')[1]
        _require(type(descriptor) is dict and type(descriptor.get('mediaType')) is str
                 and descriptor['mediaType'] in MANIFEST_TYPES
                 and descriptor.get('digest') == manifest and value['id'] == manifest)
    return value['id']


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def slot_projection(plan):
    """Select non-secret proof fields from an approved in-memory renderer result.

    Never persist ``render_plan`` itself. This pure projection grants no approval
    and writes nothing. Image/config/runtime and independently measured coverage
    must still be bound by the root operator's activation attestation.
    """
    _require(type(plan) is dict and plan.get('name') == PROJECT and type(plan.get('services')) is dict
             and set(plan['services']) == set(SERVICES.values()) and type(plan.get('networks')) is dict)
    result = {'schemaVersion': 1, 'name': PROJECT, 'services': {}, 'networks': {}}
    for role, name in SERVICES.items():
        source = plan['services'][name]
        _require(type(source) is dict and type(source.get('environment')) is dict
                 and type(source.get('networks')) is dict and type(source.get('image')) is str
                 and re.fullmatch(r'ghcr\.io/tariiq222/liwan-(?:web|guard|caddy)@sha256:[a-f0-9]{64}', source['image']))
        environment = {key: source['environment'][key] for key in sorted(PROOF_ENVIRONMENT[role])}
        _require(all(type(value) is str for value in environment.values()))
        if role in {'proxy', 'recovery'}:
            _require(re.fullmatch(r'http://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.stg\.liwanos\.com', environment['DOMAIN']))
            peer = ipaddress.IPv4Interface(environment['LIWAN_TRUSTED_PROXIES'])
            _require(peer.network.prefixlen == 32 and str(peer) == environment['LIWAN_TRUSTED_PROXIES'])
        else:
            key, url = ('LIWAN_GUARD_WEB_URL', 'http://internal-web-ui:3000') if role == 'guard' else ('NUXT_ODOO_URL', 'http://internal-web-guard:8080')
            _require(environment[key] == url)
        attachments = {}
        for key, attachment in source['networks'].items():
            _require(key in {'ingress', 'ui', 'edge', 'guard_odoo', 'commercial_control', 'web_egress', 'guard_web'}
                     and type(attachment) is dict)
            aliases = attachment.get('aliases')
            _require(aliases is None or (type(aliases) is list and all(value in {'guard', 'web'} for value in aliases)))
            attachments[key] = {} if aliases is None else {'aliases': list(aliases)}
        result['services'][name] = {'image': source['image'], 'networks': attachments, 'environment': environment}
    ai_url = plan['services'][SERVICES['web']]['environment'].get('NUXT_AI_SERVICE_URL', '')
    _require(type(ai_url) is str)
    result['aiEnabled'] = bool(ai_url)
    for key, network in plan['networks'].items():
        _require(type(network) is dict)
        if key == 'ingress':
            entries = network['ipam']['config']
            _require(type(entries) is list and len(entries) == 1)
            subnet = str(ipaddress.IPv4Network(entries[0]['subnet'], strict=True))
            gateway = str(ipaddress.IPv4Address(entries[0]['gateway']))
            _require(network['internal'] is True)
            result['networks'][key] = {'internal': True, 'ipam': {'config': [{'subnet': subnet, 'gateway': gateway}]}}
        elif key == 'ui':
            _require(network['internal'] is True)
            result['networks'][key] = {'internal': True}
        else:
            _require(key in {'edge', 'guard_odoo', 'commercial_control', 'web_egress', 'guard_web'}
                     and network.get('external') is True and type(network.get('name')) is str
                     and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', network['name']))
            result['networks'][key] = {'external': True, 'name': network['name']}
    return result


def validate_networks(run, row, service, plan):
    attachments = plan['services'][SERVICES[service]]['networks']
    expected = {}
    for key, config in attachments.items():
        name = plan['networks'][key]['name'] if key not in {'ingress', 'ui'} else PROJECT + '_' + key
        expected[name] = config.get('aliases', [])
    _require(type(row['networks']) is dict and set(row['networks']) == set(expected)
             and row['networkMode'] in expected)
    for name, aliases in expected.items():
        endpoint = row['networks'][name]
        _require(type(endpoint) is dict and type(endpoint.get('Aliases')) is list)
        actual = endpoint['Aliases']
        allowed = {SERVICES[service], row['id'], row['id'][:12],
                   PROJECT + '-' + SERVICES[service] + '-1', PROJECT + '_' + SERVICES[service] + '_1', *aliases}
        _require(SERVICES[service] in actual and set(aliases) <= set(actual) and set(actual) <= allowed)
    if service == 'recovery':
        network_name = plan['networks']['edge']['name']
        trust = plan['services'][SERVICES['recovery']]['environment']['LIWAN_TRUSTED_PROXIES']
        gateway = str(ipaddress.IPv4Interface(trust).ip)
        raw = run(['/usr/bin/docker', 'network', 'inspect', '--format',
                   '{"name":{{json .Name}},"internal":{{json .Internal}},"ipam":{{json .IPAM}}}', network_name])
        network = web_staging._json(raw)
        entries = network['ipam']['Config']
        _require(network['name'] == network_name and type(entries) is list and len(entries) == 1
                 and entries[0]['Gateway'] == gateway
                 and ipaddress.IPv4Address(gateway) in ipaddress.IPv4Network(entries[0]['Subnet'], strict=True))
    else:
        raw = run(['/usr/bin/docker', 'network', 'inspect', '--format',
                   '{"name":{{json .Name}},"internal":{{json .Internal}},"ipam":{{json .IPAM}}}', PROJECT + '_ingress'])
        network = web_staging._json(raw)
        pin = plan['networks']['ingress']['ipam']['config'][0]
        _require(network['name'] == PROJECT + '_ingress' and network['internal'] is True
                 and network['ipam']['Config'] == [{'Subnet': pin['subnet'], 'Gateway': pin['gateway']}])


def _recovery_baseline(layout, project):
    from deploy.release.web_slot_runtime import load_baseline
    return load_baseline(layout, project)[1]


class Authority:
    """Bind a held verified delivery to independently prepared live containers.

    Injectable operations are offline test seams, never command line options.
    Restore intentionally never constructs this candidate-dependent authority.
    """
    def __init__(self, guard, *, registry_identity=None, run=None):
        _require(isinstance(guard, web_staging.StagingGuard) and guard._held
                 and guard.delivery is not None and guard._verified_delivery == guard.delivery)
        self.guard, self.layout = guard, guard._layout
        self.tenant = guard.tenant
        self.baseline = guard._snapshot['serviceImages']
        self.project = guard._snapshot['project']
        self.delivery = web_delivery._snapshot(guard.delivery)
        web_delivery._payload(self.delivery)
        reference = self.delivery['images']['linux/amd64']
        identity = (registry_identity or Registry(self.layout.docker_config).image_identity)(reference)
        _require(type(identity) is dict and set(identity) == {'platform', 'imageId'}
                 and identity['platform'] == 'linux/amd64' and _digest(identity['imageId']))
        self.identity = identity
        self.run = run or web_staging._HostProbes(self.layout).run
        self.image_id = local_image_identity(self.run, reference, identity=identity)
        self.snapshot = None

    def _read(self):
        from deploy.release.web_prepare import _policy
        layout = self.layout
        policy_raw, policy = _policy(layout, self.tenant['host'])
        proofs = proof_directory(layout, self.delivery['runId'])
        raw = layout.read(proofs / 'activation-proof.json', mode=0o600, maximum=32768)
        route = layout.read(proofs / 'route-proof.json', mode=0o600, maximum=32768)
        assets = layout.read(proofs / 'assets-proof.json', mode=0o600)
        plan_raw = layout.read(proofs / 'slot-plan.json', mode=0o600)
        plan = web_staging._json(plan_raw)
        attestation = web_staging._json(raw)
        report = web_staging._json(assets)
        _require(type(attestation) is dict and set(attestation) == {'schemaVersion', 'runId', 'host', 'image',
                 'imageId', 'containers', 'routeProofSha256', 'assetsProofSha256', 'slotPlanSha256', 'configHashes'}
                 and type(attestation['schemaVersion']) is int and attestation['schemaVersion'] == 1
                 and type(attestation['runId']) is int and attestation['runId'] == self.delivery['runId']
                 and attestation['host'] == self.tenant['host']
                 and attestation['image'] == self.delivery['images']['linux/amd64']
                 and _digest(attestation['imageId'])
                 and (self.identity is None or attestation['imageId'] == self.image_id)
                 and attestation['routeProofSha256'] == _sha(route)
                 and attestation['assetsProofSha256'] == _sha(assets)
                 and attestation['slotPlanSha256'] == _sha(plan_raw)
                 and type(attestation['configHashes']) is dict and set(attestation['configHashes']) == set(SERVICES)
                 and all(web_staging._hex(value) for value in attestation['configHashes'].values()))
        ids = attestation['containers']
        _require(type(ids) is dict and set(ids) == set(SERVICES) and len(set(ids.values())) == len(SERVICES)
                 and all(web_staging._hex(value) for value in ids.values()))
        _require(type(report) is dict and set(report) == {'schemaVersion', 'originalImageId', 'candidateImage', 'original', 'candidate', 'available'}
                 and type(report['schemaVersion']) is int and report['schemaVersion'] == 1
                 and _digest(report['originalImageId']) and report['candidateImage'] == attestation['image'])
        union = {}
        for name in ('original', 'candidate'):
            entries = report[name]
            _require(type(entries) is dict and 0 < len(entries) <= 4096)
            for path, digest in entries.items():
                _require(type(path) is str and path.startswith('/') and len(path) <= 512
                         and path == '/' + Path(path[1:]).as_posix()
                         and _asset_kind(Path(path[1:])) is True and web_staging._hex(digest)
                         and (path not in union or union[path] == digest))
                union[path] = digest
        _require(report['original'] != report['candidate'] and report['available'] == union)
        self._plan(plan)
        pin = plan['networks']['ingress']['ipam']['config'][0]
        _require(pin == {'subnet': policy['subnet'], 'gateway': policy['gateway'].removesuffix('/32')})
        return raw, route, assets, attestation, report, plan, plan_raw, policy_raw

    def _plan(self, plan):
        _require(type(plan) is dict and set(plan) == {'schemaVersion', 'name', 'aiEnabled', 'services', 'networks'}
                 and type(plan['schemaVersion']) is int and plan['schemaVersion'] == 1
                 and type(plan['aiEnabled']) is bool and plan['name'] == PROJECT
                 and type(plan['services']) is dict and set(plan['services']) == set(SERVICES.values())
                 and type(plan['networks']) is dict and {'ingress', 'ui', 'edge', 'guard_odoo'} <= set(plan['networks'])
                 and set(plan['networks']) <= {'ingress', 'ui', 'edge', 'guard_odoo', 'commercial_control', 'web_egress', 'guard_web'})
        for role, name in SERVICES.items():
            service = plan['services'][name]
            _require(type(service) is dict and set(service) == {'image', 'networks', 'environment'}
                     and type(service['environment']) is dict and set(service['environment']) == PROOF_ENVIRONMENT[role]
                     and all(type(value) is str for value in service['environment'].values())
                     and type(service['networks']) is dict)
        networks = plan['networks']
        _require(networks['ui'] == {'internal': True} and set(networks['ingress']) == {'internal', 'ipam'}
                 and networks['ui']['internal'] is True and networks['ingress']['internal'] is True
                 and type(networks['ingress']['ipam']) is dict and set(networks['ingress']['ipam']) == {'config'})
        entries = networks['ingress']['ipam']['config']
        _require(type(entries) is list and len(entries) == 1 and set(entries[0]) == {'subnet', 'gateway'})
        subnet = ipaddress.IPv4Network(entries[0]['subnet'], strict=True)
        gateway = ipaddress.IPv4Address(entries[0]['gateway'])
        _require(subnet.prefixlen == 24 and subnet.is_private and not subnet.is_loopback and gateway in subnet
                 and gateway not in {subnet.network_address, subnet.broadcast_address})
        proxy = plan['services'][SERVICES['proxy']]
        guard = plan['services'][SERVICES['guard']]
        web = plan['services'][SERVICES['web']]
        _require(proxy['networks'] == {'ingress': {}}
                 and guard['networks'] == {'ingress': {'aliases': ['guard']}, 'ui': {'aliases': ['guard']}, 'guard_odoo': {}}
                 and web['networks'].get('ui') == {'aliases': ['web']}
                 and set(web['networks']) <= {'ui', 'commercial_control', 'web_egress', 'guard_web'}
                 and plan['aiEnabled'] == ('guard_web' in web['networks'])
                 and set(networks) == set().union(*(service['networks'] for service in plan['services'].values()))
                 and proxy['environment']['DOMAIN'] == 'http://' + self.tenant['host']
                 and proxy['environment']['LIWAN_TRUSTED_PROXIES'] == str(gateway) + '/32'
                 and web['environment']['NUXT_ODOO_URL'] == 'http://internal-web-guard:8080'
                 and guard['environment']['LIWAN_GUARD_WEB_URL'] == 'http://internal-web-ui:3000')
        recovery = plan['services'][SERVICES['recovery']]
        original = _recovery_baseline(self.layout, self.project)
        trust = original['services']['proxy']['environment']['LIWAN_TRUSTED_PROXIES']
        _require(recovery['networks'] == {'edge': {}}
                 and recovery['environment'] == {'DOMAIN': 'http://' + self.tenant['host'], 'LIWAN_TRUSTED_PROXIES': trust}
                 and plan['networks']['edge'] == {'external': True, 'name': original['networks']['edge']['name']})
        for role, name in SERVICES.items():
            image = self.delivery['images']['linux/amd64'] if role == 'web' else self.baseline['proxy' if role == 'recovery' else role]['digest']
            _require(plan['services'][name]['image'] == image)
            for key, attachment in plan['services'][name]['networks'].items():
                _require(key in networks)
                if key not in {'ingress', 'ui'}:
                    model = networks[key]
                    _require(attachment == {} and type(model) is dict and set(model) == {'external', 'name'}
                             and model['external'] is True and type(model['name']) is str
                             and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', model['name'])
                             and not model['name'].startswith(PROJECT))
        actual = [networks[key]['name'] if key not in {'ingress', 'ui'} else PROJECT + '_' + key for key in networks]
        _require(len(set(actual)) == len(actual))

    def _runtime(self, attestation, report, plan, *, recovery=False):
        ids = [] if recovery else self.run(['/usr/bin/docker', 'ps', '-aq', '--no-trunc', '--filter',
                        'label=com.docker.compose.project=' + PROJECT]).splitlines()
        _require(recovery or (len(ids) == len(SERVICES) and set(ids) == set(attestation['containers'].values())))
        observations = {}
        baseline = self.baseline
        for service, identifier in attestation['containers'].items():
            if recovery and service != 'recovery':
                continue
            row = web_staging._json(self.run(['/usr/bin/docker', 'inspect', '--format', TEMPLATE, identifier]))
            _require(type(row) is dict and set(row) == {'id', 'state', 'health', 'service', 'project', 'oneoff',
                     'memory', 'image', 'configuredImage', 'ports', 'networkMode', 'networks', 'configHash'}
                     and row['id'] == identifier and row['service'] == SERVICES[service] and row['project'] == PROJECT
                     and row['oneoff'] in ('False', 'false', '') and row['state'] == 'running'
                     and row['health'] == 'healthy' and web_staging._integer(row['memory'], 1)
                     and row['memory'] <= 16 * 1024 ** 3 and _digest(row['image'])
                     and row['configHash'] == attestation['configHashes'][service])
            validate_networks(self.run, row, service, plan)
            if service == 'recovery':
                from deploy.release.web_slot_runtime import verify_recovery_guard
                expected_guard = baseline['guard']
                guard_id = local_image_identity(self.run, expected_guard['digest'])
                verify_recovery_guard(lambda args: self.run(['/usr/bin/docker', *args]),
                    _recovery_baseline(self.layout, self.project), self.project, guard_id,
                    configured_images={expected_guard['reference'], expected_guard['digest']})

            if service == 'web':
                pinned = local_image_identity(self.run, attestation['image'], identity=self.identity)
                _require(row['configuredImage'] == attestation['image']
                         and row['image'] == pinned == attestation['imageId'])
            else:
                wanted = baseline['proxy' if service == 'recovery' else service]
                pinned = local_image_identity(self.run, wanted['digest'])
                _require(_digest(pinned) and row['image'] == pinned and row['configuredImage'] == wanted['digest'])
            ports = row['ports']
            _require(type(ports) is dict)
            published = {key: value for key, value in ports.items() if value is not None}
            _require(published == ({'80/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '18182' if service == 'recovery' else '18181'}]}
                                   if service in {'proxy', 'recovery'} else {}))
            observations[service] = row
        original_id = local_image_identity(self.run, baseline['web']['digest'])
        _require(original_id == report['originalImageId'])
        return observations

    def __call__(self, phase):
        _require(phase in ('before', 'after') and self.guard._held
                 and self.guard.delivery == self.delivery == self.guard._verified_delivery)
        observed = self._read()
        _require(self.snapshot is None or self.snapshot == observed)
        runtime = self._runtime(observed[3], observed[4], observed[5])
        _require(self._read() == observed and self._runtime(observed[3], observed[4], observed[5]) == runtime)
        self.snapshot = observed


def _recovery_source(layout):
    baseline = web_staging._served_baseline(layout)
    web_staging._served_proof(layout, baseline, web_staging._HostProbes(layout))
    config = web_staging._env(layout.read(layout.path('/etc/liwan-release/staging.env'), mode=0o600))
    project = config['LIWAN_RELEASE_PROJECT']
    _require(type(project) is str and re.fullmatch('[a-z][a-z0-9_-]{0,62}', project)
             and project not in {PROJECT, web_staging.CONTROL_PROJECT})
    return baseline['serviceImages'], project


class RecoveryAuthority(Authority):
    """Same measured bundle and operator policy, bound to durable exposed state.

    No registry authorization, live candidate, permit or expiry is consulted.
    Only the baseline sources and the independently recorded recovery are used.
    """
    def __init__(self, layout, record, *, run=None, source=_recovery_source):
        web_switch._journal(record, phases={'intent', 'activated', 'restored'})
        self.guard, self.layout = None, layout
        self.delivery = web_delivery._snapshot(record['delivery'])
        self.tenant = dict(record['tenant'])
        self.baseline, self.project = source(layout)
        self.identity = None
        self.run = run or web_staging._HostProbes(layout).run
        self.snapshot = None

    def __call__(self, phase):
        _require(phase in {'recovery', 'restored'})
        with web_switch._Transaction(self.layout) as transaction:
            journal, _, result, _, _, _ = transaction.records()
            record = journal if journal is not None else result
            _require(record is not None and record['delivery'] == self.delivery and record['tenant'] == self.tenant)
        observed = self._read()
        _require(self.snapshot is None or self.snapshot == observed)
        runtime = self._runtime(observed[3], observed[4], observed[5], recovery=True)
        _require(self._read() == observed and self._runtime(observed[3], observed[4], observed[5], recovery=True) == runtime)
        self.snapshot = observed


def activate(guard, *, authority=None, route=None, clock=None, runtime=None, deadline=None, recovery_factory=RecoveryAuthority):
    """Signed admission must have been obtained under these same held locks."""
    authority = authority or Authority(guard)
    route = route or RouteProbe(guard._layout, guard.tenant['host'], run_id=guard.delivery['runId'])
    clock = clock or (lambda: int(time.time()))
    runtime = runtime or (lambda: _original_runtime(guard._layout))
    recovery = None
    def probe(phase):
        nonlocal recovery
        if phase in {'before', 'after'}:
            _require(deadline is None or time.monotonic() < deadline)
            authority(phase)
            route(phase)
            authority(phase)
            now = clock()
            _require(deadline is None or time.monotonic() < deadline)
            _require(web_staging._integer(now, 1) and guard.delivery['issuedAt'] <= now < guard.delivery['expiresAt']
                     and now < guard._snapshot['permit']['expiresAt'])
        else:
            runtime()
            if phase in {'recovery', 'restored'}:
                if recovery is None:
                    with web_switch._Transaction(guard._layout) as transaction:
                        record = transaction.records()[0]
                    recovery = recovery_factory(guard._layout, record)
                recovery(phase)
            route(phase)
            if phase in {'recovery', 'restored'}:
                recovery(phase)
            runtime()
    receipt = web_switch.switch(guard, guard.delivery, probe, clock=clock)
    _require(receipt['status'] == 'activated')
    return receipt


def _original_runtime(layout):
    """Re-observe served-30 core containers without candidate or permit state."""
    baseline = web_staging._served_baseline(layout)
    probes = web_staging._HostProbes(layout)
    signed = web_staging._served_proof(layout, baseline, probes)
    config = web_staging._env(layout.read(layout.path('/etc/liwan-release/staging.env'), mode=0o600))
    project = config['LIWAN_RELEASE_PROJECT']
    _require(type(project) is str and re.fullmatch('[a-z][a-z0-9_-]{0,62}', project)
             and project not in {PROJECT, web_staging.CONTROL_PROJECT})
    run = probes.run
    observations = {}
    for service in ('proxy', 'guard', 'web'):
        ids = run(['/usr/bin/docker', 'ps', '-aq', '--no-trunc', '--filter',
                   'label=com.docker.compose.project=' + project, '--filter',
                   'label=com.docker.compose.service=' + service]).splitlines()
        _require(len(ids) == 1 and web_staging._hex(ids[0]))
        row = web_staging._json(run(['/usr/bin/docker', 'inspect', '--format', TEMPLATE, ids[0]]))
        expected = baseline['serviceImages'][service]
        pinned = local_image_identity(run, expected['digest'])
        _require(row['id'] == ids[0] and row['project'] == project and row['service'] == service
                 and row['oneoff'] in ('False', 'false', '') and row['state'] == 'running' and row['health'] == 'healthy'
                 and row['configuredImage'] == expected['reference'] and _digest(pinned) and row['image'] == pinned)
        if service == 'web':
            _require(web_staging._integer(row['memory'], 1))
        observations[service] = row
    _require(web_staging._served_baseline(layout) == baseline
             and web_staging._served_proof(layout, baseline, probes) == signed
             and web_staging._env(layout.read(layout.path('/etc/liwan-release/staging.env'), mode=0o600)) == config)
    return observations


def restore(layout, *, route=None, runtime=None, authority=None):
    """Caller holds release locks. Recovery reads only durable original authority."""
    with web_switch._Transaction(layout) as transaction:
        journal, _, result, _, _, _ = transaction.records()
        record = journal if journal is not None else result
        _require(record is not None)
        host = record['tenant']['host']
        run_id = record['delivery']['runId']
    runtime = runtime or (lambda: _original_runtime(layout))
    route = route or RouteProbe(layout, host, run_id=run_id)
    recovery = authority
    runtime()
    def probe(phase):
        nonlocal recovery
        runtime()
        if phase in {'recovery', 'restored'}:
            recovery = recovery or RecoveryAuthority(layout, record)
            recovery(phase)
        route(phase)
        if phase in {'recovery', 'restored'}:
            recovery(phase)
        runtime()
    return web_switch.restore(layout, probe)


def _installed_controller(layout):
    controller = Path(__file__).absolute()
    relative = controller.relative_to(layout.path('/opt/liwan/release-engine'))
    _require(len(relative.parts) == 4 and web_staging._hex(relative.parts[0], 40)
             and relative.parts[1:] == ('deploy', 'release', 'web_activate.py'))
    layout.read(controller)


def _activation_job(layout):
    raw = web_staging._HostProbes(layout).run(['/usr/bin/systemctl', 'show', '--property=MainPID', '--value',
                                             'liwan-staging-web-activate.service']).strip()
    _require(raw == str(os.getpid()))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args not in (['activate'], ['restore']):
        sys.stderr.write('web_activate: refused\n')
        return 2
    try:
        deadline = time.monotonic() + 810  # leave 30s before the fixed 840s unit hard stop
        _installed_controller(web_staging._Layout())
        if args == ['activate']:
            _activation_job(web_staging._Layout())
            with web_staging.staging_guard() as guard:
                guard.verify()
                from deploy.release.web_prepare import prepare_and_activate
                prepare_and_activate(guard, deadline=deadline)
        else:
            with web_staging.staging_locks() as layout:
                restore(layout)
        sys.stdout.write('web_activate: ' + ('activated' if args == ['activate'] else 'restored') + '\n')
        return 0
    except (ReleaseError, OSError, ValueError, TypeError, KeyError, RecursionError,
            OverflowError, subprocess.SubprocessError):
        sys.stderr.write('web_activate: refused\n')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
