"""An isolated web-routing rehearsal for the release command.

Only a marked private temporary tree and pre-provisioned loopback pools are
accepted. Readiness combines harness samples and direct checks, not host attestation. Old
generations stay retained until their leases drain; nothing here deletes a pool,
lease, or user operation.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import urlsplit

from deploy.ci.lib.release_manifest import REVIEWER as UNREVIEWED_CI

from .common import EXIT_REFUSED, Lock, ReleaseError, write_json
from .manifest import validate_manifest
from . import web_readiness

IDENTIFIER = re.compile(r'[a-z][a-z0-9_-]{0,62}')
# Keep the existing lab identity check aligned with tenantHostResolver.ts and
# tenantRegistry.ts; the demo/AI Python readers have narrower, different contracts.
HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
                  r'(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')
RESOURCE = re.compile(r'[a-z][a-z0-9_]{0,62}')
MAX_REVISION = 2 ** 53 - 1  # the guard's Number.isSafeInteger boundary
PIN = {'releaseId', 'poolId', 'routeRevision', 'fence'}
TENANT = {'tenantId', 'host', 'database', 'filestore', 'enabled', 'registryRevision'}
COMPATIBILITY = {'reviewer', 'reference', 'reviewedPaths', 'apiCompatible', 'sessionCompatible',
                 'concurrentWritesCompatible', 'jobsCompatible', 'aiCompatible'}


def _require(condition):
    if not condition:
        raise ReleaseError('web_rehearsal_refused', EXIT_REFUSED)


def _identifier(value):
    _require(isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None)


def _positive(value):
    return type(value) is int and 0 < value <= MAX_REVISION


def _regular(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        _require(stat.S_ISREG(info.st_mode) and info.st_size <= 1024 * 1024)
        data = stream.read(1024 * 1024 + 1)
        _require(len(data) == info.st_size)
        return data.decode('utf-8')


def _json(path):
    return json.loads(_regular(path), object_pairs_hook=web_readiness.unique_json_pairs)


def _registry_available(root):
    # Only ENOENT establishes absence. lexists/exists would hide stat errors or
    # follow a dangling link, accepting a stale enabled registry publication.
    try:
        (root / 'registry.json.pending').lstat()
    except FileNotFoundError:
        return
    _require(False)


def _registry(root):
    _registry_available(root)
    registry = _json(root / 'registry.json')
    _registry_available(root)
    return registry


def _publish(root, path, value):
    _registry_available(root)
    write_json(path, value)


def _qualification_owner(root, check=None):
    # Losing one marker must not reopen a partially provisioned/used root to
    # legacy writers. Reserved roles and its operation lock retain ownership.
    qualified = (os.path.lexists(root / '.web-qualification-lab')
                 or any(path.name.startswith('qualification-') for path in root.iterdir()))
    _require(not qualified or callable(check))


def _lab_root(root):
    path = Path(root)
    temporary = Path(tempfile.gettempdir()).resolve()
    _require(path.is_absolute() and path.resolve() == path and path != temporary
             and path.is_relative_to(temporary))
    info = path.lstat()
    _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
             and not info.st_mode & 0o077)
    _require(_regular(path / '.web-handover-lab') == 'isolated-loopback-only\n')
    return path


def _pin(value):
    _require(isinstance(value, dict) and set(value) == PIN)
    for field in ('releaseId', 'poolId'):
        _identifier(value[field])
    _require(_positive(value['routeRevision']) and _positive(value['fence']))
    return value


def _generation(route):
    return {key: route[key] for key in PIN}


def _identity(tenant, registry):
    _require(isinstance(tenant, dict) and set(tenant) == TENANT)
    _identifier(tenant['tenantId'])
    _require(tenant['enabled'] is True and _positive(tenant['registryRevision']))
    _require(all(isinstance(tenant[field], str) and tenant[field] for field in ('host', 'database', 'filestore')))
    _require(isinstance(registry, dict) and set(registry) == {'schemaVersion', 'snapshotRevision', 'targets'}
             and type(registry['schemaVersion']) is int and registry['schemaVersion'] == 1
             and _positive(registry['snapshotRevision']) and isinstance(registry['targets'], list))
    identities = {field: set() for field in ('tenantId', 'host', 'database', 'filestore')}
    for item in registry['targets']:
        _require(isinstance(item, dict) and set(item) == TENANT and type(item['enabled']) is bool
                 and _positive(item['registryRevision']) and item['database'] == item['filestore'])
        _identifier(item['tenantId'])
        _require(isinstance(item['host'], str) and HOST.fullmatch(item['host']) is not None)
        _require(all(isinstance(item[field], str) and RESOURCE.fullmatch(item[field]) is not None
                     for field in ('database', 'filestore')))
        for field, seen in identities.items():
            _require(isinstance(item[field], str) and item[field] and item[field] not in seen)
            seen.add(item[field])
    _require(tenant in registry['targets'])


def _route(route, tenant):
    fields = PIN | {'schemaVersion', 'tenantId', 'identityRevision', 'state'}
    _require(isinstance(route, dict) and fields <= set(route)
             and set(route) <= fields | {'draining', 'aiStateVersion', 'drainMode'})
    _pin(_generation(route))
    _require(type(route['schemaVersion']) is int and route['schemaVersion'] == 1
             and route['tenantId'] == tenant['tenantId'] and route['state'] == 'serving'
             and type(route['identityRevision']) is int
             and route['identityRevision'] == tenant['registryRevision'])
    old = route.get('draining', [])
    _require(isinstance(old, list) and len(old) <= 8)
    if 'drainMode' in route:
        _require(route['drainMode'] == 'web-only' and bool(old))
    seen = set()
    for prior in old:
        _pin(prior)
        _require(prior['routeRevision'] < route['routeRevision'] and prior['fence'] < route['fence'])
        key = (prior['routeRevision'], prior['fence'])
        _require(key not in seen)
        seen.add(key)


def _url(value):
    _require(isinstance(value, str))
    url = urlsplit(value)
    _require(url.scheme == 'http' and url.hostname is not None and not url.username and not url.password
             and url.path in ('', '/') and not url.query and not url.fragment
             and url.port is not None and url.port > 0 and ipaddress.ip_address(url.hostname).is_loopback)


def _pools(document):
    _require(isinstance(document, dict) and set(document) == {'schemaVersion', 'pools'}
             and type(document['schemaVersion']) is int and document['schemaVersion'] == 1
             and isinstance(document['pools'], dict) and len(document['pools']) == 2)
    fields = {'poolId', 'releaseId', 'odooUrl', 'webUrl', 'wsUrl'}
    for key, pool in document['pools'].items():
        _identifier(key)
        _require(isinstance(pool, dict) and fields <= set(pool)
                 and set(pool) <= fields | {'aiUrl', 'aiStateVersion'} and pool['poolId'] == key)
        _identifier(pool['releaseId'])
        for field in ('odooUrl', 'webUrl', 'wsUrl'):
            _url(pool[field])
        if 'aiUrl' in pool:
            _url(pool['aiUrl'])
            _identifier(pool.get('aiStateVersion'))
        _require(('aiUrl' in pool) == ('aiStateVersion' in pool))
    return document['pools']


def _marked_destinations(route, pools):
    if route.get('drainMode') != 'web-only':
        return
    current = pools[route['poolId']]
    for prior in route['draining']:
        _require(all(pools[prior['poolId']].get(field) == current.get(field)
                     for field in ('odooUrl', 'wsUrl', 'aiUrl', 'aiStateVersion')))


def _compatible(source, target):
    source, target = validate_manifest(source), validate_manifest(target)
    for release in (source, target):
        _identifier(release['releaseId'])
        _require(set(release['compatibilityEvidence']) <= COMPATIBILITY
                 and release['compatibilityEvidence']['reviewer'] != UNREVIEWED_CI
                 and set(release['rollbackPolicy']) == {'oldWritesCompatible'}
                 and release['mode'] == 'online' and set(release['affectedServices']) == {'web'})
    _require(source['releaseId'] != target['releaseId'])
    for field in ('odooCommit', 'moduleVersions', 'aiStateVersion'):
        _require(source[field] == target[field])
    _require({key: value for key, value in source['images'].items() if key != 'web'}
             == {key: value for key, value in target['images'].items() if key != 'web'})
    return source, target


def _unblocked(root, tenant_id, generations):
    markers = ['run.json', 'halted.json', 'maintenance/active', 'ai.maintenance', f'{tenant_id}.maintenance']
    markers += [f'{tenant_id}.{pin["poolId"]}.{pin["routeRevision"]}.retired' for pin in generations]
    _require(not any(os.path.lexists(root / marker) for marker in markers))


def _forward_proof(tenant, source, target, prior, next_pin, pools, session_identity):
    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'schemaVersion': 1, 'tenant': tenant, 'source': prior, 'target': next_pin,
            'sourceManifestDigest': digest(source), 'targetManifestDigest': digest(target),
            'poolsDigest': digest(pools), 'sessionIdentity': session_identity}


def _require_proof(path, expected):
    _require(json.dumps(_json(path), sort_keys=True) == json.dumps(expected, sort_keys=True))


def rehearse_web_handover(root, *, tenant, source, target, expected, target_pool, readiness, reverse=False, dry_run=False,
                         _qualification_check=None):
    """CAS one lab route, keeping every accepted generation across a reversal.

    Reviewed manifests, fresh harness capacity/activity samples, direct synthetic
    session probes and retained byte receipts bind to this exact route. These
    checks prove only this lab. Dry run performs the same checks without publishing.
    A second forward is blocked until old generations are proven retired.
    """
    try:
        root = _lab_root(root)
        # A qualified lab has a separate admission owner. Legacy callers cannot
        # bypass that owner's envelope, sequencing or durable intent journal.
        _qualification_owner(root, _qualification_check)
        _require(type(reverse) is bool and type(dry_run) is bool)
        source, target = _compatible(source, target)
        expected = dict(_pin(expected))
        _identifier(target_pool)
        _require(isinstance(readiness, dict))
        readiness = dict(readiness)
        _require(isinstance(tenant, dict))
        tenant = dict(tenant)
        _identifier(tenant.get('tenantId'))
        with Lock(root / 'lock') as held:
            _require(held)
            _qualification_owner(root, _qualification_check)
            registry, pool_document = _registry(root), _json(root / 'pools.json')
            _registry_available(root)
            _identity(tenant, registry)
            pools = _pools(pool_document)
            route_path = root / f'{tenant["tenantId"]}.json'
            route = _json(route_path)
            _route(route, tenant)
            _require(_generation(route) == expected and route['releaseId'] == source['releaseId']
                     and route['poolId'] != target_pool and target_pool in pools)
            for pin in [route, *route.get('draining', [])]:
                _require(pin['poolId'] in pools and pools[pin['poolId']]['releaseId'] == pin['releaseId'])
            _marked_destinations(route, pools)
            current, candidate = pools[route['poolId']], pools[target_pool]
            _require(candidate['releaseId'] == target['releaseId']
                     and (ipaddress.ip_address(urlsplit(current['webUrl']).hostname), urlsplit(current['webUrl']).port)
                     != (ipaddress.ip_address(urlsplit(candidate['webUrl']).hostname), urlsplit(candidate['webUrl']).port))
            for field in ('odooUrl', 'wsUrl', 'aiUrl', 'aiStateVersion'):
                _require(current.get(field) == candidate.get(field))
            _require(route.get('aiStateVersion', source['aiStateVersion']) == source['aiStateVersion']
                     and current.get('aiStateVersion', source['aiStateVersion']) == source['aiStateVersion'])
            draining = route.get('draining', [])
            if reverse:
                _require(route.get('drainMode') == 'web-only' and len(draining) == 1
                         and draining[0]['poolId'] == target_pool
                         and draining[0]['releaseId'] == target['releaseId'])
            else:
                _require(not draining)
            proof_identity = {'tenantId': tenant['tenantId'], 'identityRevision': tenant['registryRevision'],
                              'releaseId': target['releaseId'], 'poolId': target_pool,
                              'routeRevision': route['routeRevision'], 'fence': route['fence']}
            web_readiness.samples(readiness, proof_identity)
            _require(route['routeRevision'] < MAX_REVISION and route['fence'] < MAX_REVISION)
            next_route = {**route, 'releaseId': target['releaseId'], 'poolId': target_pool,
                          'routeRevision': route['routeRevision'] + 1, 'fence': route['fence'] + 1,
                          'draining': [*draining, _generation(route)], 'drainMode': 'web-only'}
            proof_path = root / f'{tenant["tenantId"]}.web-readiness.json'
            if reverse:
                proof_record = _forward_proof(tenant, target, source, draining[0], expected,
                                              pool_document, readiness['sessionIdentity'])
                _require_proof(proof_path, proof_record)
            else:
                proof_record = _forward_proof(tenant, source, target, expected, _generation(next_route),
                                              pool_document, readiness['sessionIdentity'])
            _unblocked(root, tenant['tenantId'], [route, next_route, *draining])
            _require(readiness['rollbackBytes'] >= web_readiness.retained_assets(root, (source, target)))
            web_readiness.probe_sessions(root, tenant, current, candidate, readiness['sessionIdentity'], recover=reverse)
            _require(readiness['rollbackBytes'] >= web_readiness.retained_assets(root, (source, target)))
            # All cooperating writers hold this lock. A changed input is never overwritten.
            _require(_json(route_path) == route and _json(root / 'pools.json') == pool_document
                     and _registry(root) == registry)
            _unblocked(root, tenant['tenantId'], [route, next_route, *draining])
            _identity(tenant, registry)
            _route(route, tenant)
            web_readiness.samples(readiness, proof_identity)
            _registry_available(root)
            if reverse:
                _require_proof(proof_path, proof_record)
            _qualification_owner(root, _qualification_check)
            if _qualification_check is not None:
                _qualification_check('prepare', route, next_route, proof_record)
            if not dry_run:
                if not reverse:
                    # Publish proof before its target route. A crash leaves either
                    # an unused proof or a route with its exact durable proof.
                    _publish(root, proof_path, proof_record)
                web_readiness.samples(readiness, proof_identity)
                _qualification_owner(root, _qualification_check)
                if _qualification_check is not None:
                    _qualification_check('publish', route, next_route, proof_record)
                _publish(root, route_path, next_route)
                if _qualification_check is not None:
                    _qualification_check('complete', route, next_route, proof_record)
            return next_route
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        raise ReleaseError('web_rehearsal_refused', EXIT_REFUSED) from None


def _lease_blocks(path, tenant_id, generation, admitted):
    _require(re.fullmatch(r'[a-f0-9-]{36}\.json(?:\.tmp)?', path.name) is not None)
    if path.name.endswith('.tmp'):
        _regular(path)
        return True  # a durable admission is being published; its destination is uncertain
    record = _json(path)
    _require(isinstance(record, dict)
             and set(record) == {'tenantId', 'pid', 'operation', 'poolId', 'routeRevision', 'fence'}
             and record['tenantId'] == tenant_id and _positive(record['pid'])
             and isinstance(record['operation'], str) and 0 < len(record['operation']) <= 64)
    if record['poolId'] == 'pending':
        _require(type(record['routeRevision']) is int and record['routeRevision'] == 0
                 and type(record['fence']) is int and record['fence'] == 0)
        return True
    _require(_positive(record['routeRevision']) and _positive(record['fence']))
    selected = {field: record[field] for field in ('poolId', 'routeRevision', 'fence')}
    matches = lambda pin: all(pin[key] == value for key, value in selected.items())
    _require(any(matches(pin) for pin in admitted))
    return matches(generation)


def _leases_block(root, tenant_id, generation, admitted):
    leases = root / 'leases'
    directory = leases / tenant_id
    for path in (leases, directory):
        if not os.path.lexists(path):
            return False
        _require(path.resolve() == path and stat.S_ISDIR(path.lstat().st_mode))
    # Every entry is checked even when an earlier lease already blocks. Missing,
    # malformed, symlinked, or changing entries fail closed instead of being ignored.
    blocked = False
    for path in directory.iterdir():
        blocked = _lease_blocks(path, tenant_id, generation, admitted) or blocked
    return blocked


def retire_web_generation(root, *, tenant, expected, generation):
    """Close one old generation to new admissions, retaining it until safely empty.

    The existing JS lease protocol records pending admission before checking this
    marker, checks again after publication, and permits only held-parent
    continuations. Thus a pending/parent lease blocks retirement, while any late
    new admission observes the durable marker before it can dispatch. Uncertainty
    keeps the route and every lease. The marker intentionally stays on refusal.
    """
    try:
        root = _lab_root(root)
        _qualification_owner(root)
        expected, generation = _pin(expected), _pin(generation)
        _require(isinstance(tenant, dict))
        _identifier(tenant.get('tenantId'))
        with Lock(root / 'lock') as held:
            _require(held)
            _qualification_owner(root)
            registry, pool_document = _registry(root), _json(root / 'pools.json')
            _registry_available(root)
            _identity(tenant, registry)
            pools = _pools(pool_document)
            route_path = root / f'{tenant["tenantId"]}.json'
            route = _json(route_path)
            _route(route, tenant)
            _require(_generation(route) == expected and generation in route.get('draining', []))
            for pin in [route, *route['draining']]:
                _require(pin['poolId'] in pools and pools[pin['poolId']]['releaseId'] == pin['releaseId'])
            _marked_destinations(route, pools)
            _unblocked(root, tenant['tenantId'], [route])
            marker = root / f'{tenant["tenantId"]}.{generation["poolId"]}.{generation["routeRevision"]}.retired'
            record = {'tenantId': tenant['tenantId'], **generation}
            if os.path.lexists(marker):
                _require(_json(marker) == record)
            else:
                _qualification_owner(root)
                _publish(root, marker, record)
            if _leases_block(root, tenant['tenantId'], generation, [route, *route['draining']]):
                return False
            _require(_json(route_path) == route and _json(root / 'pools.json') == pool_document
                     and _registry(root) == registry)
            _unblocked(root, tenant['tenantId'], [route])
            # This removes only old pins. The serving generation and its fence stay
            # unchanged, so active current-generation continuations keep their pin.
            remaining = [pin for pin in route['draining'] if pin != generation]
            retired_route = {**route, 'draining': remaining}
            if not remaining:
                retired_route.pop('drainMode', None)
            _qualification_owner(root)
            _publish(root, route_path, retired_route)
            return True
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        raise ReleaseError('web_rehearsal_refused', EXIT_REFUSED) from None
