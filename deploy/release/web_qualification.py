"""Signed admission to a private loopback lab, never an operational release.

Fixed roles belong to a separate harness; this module provisions no authority.
The outer operation lock serializes permits; the handover lock owns the route CAS.
"""
from __future__ import annotations

import hashlib
import os
import re
import socket
import time
from urllib.parse import urlsplit

from deploy.shared.assets import asset_receipt, snapshot_assets
from . import proof, web_admission as admission, web_handover as handover, web_readiness
from .common import Lock, ReleaseError, write_json

GET_SECONDS = 2
MAX_BODY = 64 * 1024 * 1024
TOKEN = re.compile(r'[A-Za-z0-9_-]{32,128}')
JS_SAMPLE = re.compile(r'/_nuxt/[A-Za-z0-9_.-]+\.js')
MESSAGE_SAMPLE = re.compile(r'/_i18n/[a-f0-9]{8,64}/(ar|en)/messages\.json')


def _require(condition):
    if not condition:
        raise ValueError('web_qualification_refused')


def _digest(value):
    return hashlib.sha256(proof.canonical(value)).hexdigest()


def _get(url, path, token, *, maximum, deadline):
    """Native direct loopback HTTP, no redirects, proxy, cookies or credentials."""
    handover._url(url)
    parsed = urlsplit(url)
    headers = [f'GET {path} HTTP/1.1', f'Host: {parsed.netloc}', 'Connection: close',
               'Accept-Encoding: identity']
    if token is not None:
        headers.append('x-liwan-release-probe: ' + token)
    with socket.create_connection((parsed.hostname, parsed.port),
                                  timeout=web_readiness._remaining(deadline)) as connection:
        connection.settimeout(web_readiness._remaining(deadline))
        connection.sendall(('\r\n'.join(headers) + '\r\n\r\n').encode('ascii'))
        data = b''
        while b'\r\n\r\n' not in data:
            connection.settimeout(web_readiness._remaining(deadline))
            chunk = connection.recv(4096)
            _require(chunk)
            data += chunk
            _require(len(data) <= 16384)
        head, body = data.split(b'\r\n\r\n', 1)
        lines = head.decode('ascii').split('\r\n')
        _require(lines[0] in ('HTTP/1.0 200 OK', 'HTTP/1.1 200 OK'))
        response = {}
        for line in lines[1:]:
            key, value = line.split(':', 1)
            key = key.lower()
            _require(re.fullmatch(r'[a-z0-9-]+', key) is not None and key not in response)
            response[key] = value.strip()
        _require(not {'transfer-encoding', 'content-encoding', 'set-cookie', 'location'} & set(response))
        length = response.get('content-length', '')
        _require(re.fullmatch(r'[0-9]{1,9}', length) is not None and 0 < int(length) <= maximum)
        if token is not None:
            _require(re.fullmatch(r'application/json(?:;\s*charset=utf-8)?',
                                 response.get('content-type', ''), re.I) is not None)
        body = bytearray(body)
        while len(body) < int(length):
            connection.settimeout(web_readiness._remaining(deadline))
            chunk = connection.recv(min(65536, int(length) - len(body)))
            _require(chunk)
            body.extend(chunk)
        _require(len(body) == int(length))
        web_readiness._remaining(deadline)
        return bytes(body)


def _native_probe(root, pool, manifest, token):
    deadline = time.monotonic() + GET_SECONDS
    raw = _get(pool['webUrl'], '/_liwan/release-readiness', token, maximum=16384, deadline=deadline)
    response = admission.parse_lab_json(raw, require_canonical=False)
    _require(set(response) == {'releaseId', 'poolId', 'assetsId', 'aiStateVersion', 'assets'}
             and all(response[key] == value for key, value in {
                 'releaseId': manifest['releaseId'], 'poolId': pool['poolId'],
                 'assetsId': manifest['assetsId'], 'aiStateVersion': manifest['aiStateVersion']}.items()))
    paths = response['assets']
    _require(type(paths) is list and 3 <= len(paths) <= 5 and all(type(path) is str for path in paths)
             and len(paths) == len(set(paths)))
    scripts = [path for path in paths if JS_SAMPLE.fullmatch(path)]
    messages = [path for path in paths if MESSAGE_SAMPLE.fullmatch(path)]
    _require(1 <= len(scripts) <= 3 and len(messages) == 2 and len(scripts) + 2 == len(paths)
             and {MESSAGE_SAMPLE.fullmatch(path)[1] for path in messages} == {'ar', 'en'})
    files = snapshot_assets(root / ('public-' + manifest['assetsId']), max_bytes=256 * 1024 * 1024)
    receipt = asset_receipt(files, manifest['assetsId'])
    for path in paths:
        _require(path in receipt['assets'] and receipt['assets'][path]['immutable'] is True
                 and 0 < len(files[path[1:]]) <= MAX_BODY)
        body = _get(pool['webUrl'], path, None, maximum=len(files[path[1:]]), deadline=deadline)
        _require(body == files[path[1:]])
    web_readiness._remaining(deadline)


def _authority(root, signal_id):
    _require(not os.path.lexists(root / admission.PRIVATE_KEY))
    raw = admission.read_lab_bytes(root, 'qualification-envelope.json')
    observed = admission.read_lab_json(root, 'qualification-observed.json')
    payload = admission.verify_qualification(raw, public_key=root / admission.PUBLIC_KEY,
                        observed=observed, now_ms=time.time_ns() // 1_000_000)
    _require(payload['id'] == signal_id)
    return payload, hashlib.sha256(raw).hexdigest()


WORK_MARKERS = ('active-jobs.json', 'uncertain-jobs.json', 'active-trials.json', 'uncertain-trials.json')


def _idle(root, payload, route):
    handover._unblocked(root, payload['tenant']['tenantId'], [route, *route.get('draining', [])])
    _require(not any(os.path.lexists(root / name) for name in WORK_MARKERS))


def _assets(root, payload, readiness):
    _require(readiness['rollbackBytes'] >= web_readiness.retained_assets(root, (payload['baseline'], payload['candidate'])))
    for manifest, field in ((payload['baseline'], 'baseAssetsSha256'), (payload['candidate'], 'candidateAssetsSha256')):
        receipt = handover._json(root / 'assets/releases' / (manifest['assetsId'] + '.json'))
        _require(receipt['sourceDigest'] == payload[field])


def _measure(root, payload, envelope_digest, expected_route, *, reverse, native):
    current_payload, current_digest = _authority(root, payload['id'])
    _require(current_payload == payload and current_digest == envelope_digest)
    registry = handover._registry(root)
    handover._identity(payload['tenant'], registry)
    pools_document = handover._json(root / 'pools.json')
    _require(_digest(pools_document) == payload['poolsSha256'])
    pools = handover._pools(pools_document)
    _require(set(pools) == {'blue', 'green'} == {payload['basePin']['poolId'], payload['candidatePool']})
    route = handover._json(root / (payload['tenant']['tenantId'] + '.json'))
    handover._route(route, payload['tenant'])
    _require(route == expected_route)
    readiness = admission.read_lab_json(root, 'qualification-readiness.json')
    target = payload['baseline'] if reverse else payload['candidate']
    target_pool = payload['basePin']['poolId'] if reverse else payload['candidatePool']
    identity = {'tenantId': payload['tenant']['tenantId'], 'identityRevision': payload['tenant']['registryRevision'],
                'releaseId': target['releaseId'], 'poolId': target_pool,
                'routeRevision': route['routeRevision'], 'fence': route['fence']}
    web_readiness.samples(readiness, identity)
    _idle(root, payload, route)
    tokens = admission.read_lab_json(root, 'qualification-probes.json')
    _require(set(tokens) == set(pools) and all(type(value) is str and TOKEN.fullmatch(value) for value in tokens.values()))
    for manifest, pool_id, field in ((payload['baseline'], payload['basePin']['poolId'], 'baseAssetsSha256'),
                                    (payload['candidate'], payload['candidatePool'], 'candidateAssetsSha256')):
        receipt = handover._json(root / 'assets/releases' / (manifest['assetsId'] + '.json'))
        _require(receipt['sourceDigest'] == payload[field] and pools[pool_id]['releaseId'] == manifest['releaseId'])
        # Reversal relies only on the retained baseline listener; failed green
        # cannot prevent recovery. Both complete retained builds are still checked.
        if native and (not reverse or pool_id == target_pool):
            _native_probe(root, pools[pool_id], manifest, tokens[pool_id])
    _assets(root, payload, readiness)
    # Probe and asset-check time is charged against samples and approval too.
    _require(_authority(root, payload['id']) == (payload, envelope_digest)
             and handover._registry(root) == registry and handover._json(root / 'pools.json') == pools_document
             and admission.read_lab_json(root, 'qualification-readiness.json') == readiness
             and admission.read_lab_json(root, 'qualification-probes.json') == tokens
             and handover._json(root / (payload['tenant']['tenantId'] + '.json')) == expected_route)
    web_readiness.samples(readiness, identity)
    _idle(root, payload, route)
    return readiness


STATE_FIELDS = {'contract', 'id', 'sequence', 'approvalId', 'envelopeSha256', 'registrySha256',
                'phase', 'priorRoute', 'switchRoute', 'reverseRoute', 'sessionIdentity', 'forwardProof'}


def _next_route(route, manifest, pool):
    _require(route['routeRevision'] < handover.MAX_REVISION and route['fence'] < handover.MAX_REVISION)
    return {**route, 'releaseId': manifest['releaseId'], 'poolId': pool,
            'routeRevision': route['routeRevision'] + 1, 'fence': route['fence'] + 1,
            'draining': [*route.get('draining', []), handover._generation(route)], 'drainMode': 'web-only'}


def _state(root, payload, envelope_digest):
    if not os.path.lexists(root / 'qualification-state.json'):
        return None
    state = admission.read_lab_json(root, 'qualification-state.json')
    _require(set(state) == STATE_FIELDS and type(state['contract']) is int and state['contract'] == 1
             and admission._positive(state['sequence']) and admission._hex(state['id'], 32)
             and admission._hex(state['approvalId'], 32) and admission._hex(state['envelopeSha256'], 64)
             and admission._hex(state['registrySha256'], 64)
             and state['phase'] in ('switching', 'switched', 'reversing', 'reversed')
             and type(state['sessionIdentity']) is str
             and re.fullmatch(r'lab_[a-z0-9_]{1,58}', state['sessionIdentity']))
    # This single-operation root retains its two generations. A new operation
    # needs independently prepared assets/routes, never a reset of this journal.
    _require(state['id'] == payload['id'] and state['sequence'] == payload['sequence']
             and state['approvalId'] == payload['review']['approvalId']
             and state['envelopeSha256'] == envelope_digest)
    handover._route(state['priorRoute'], payload['tenant'])
    _require(handover._generation(state['priorRoute']) == payload['basePin']
             and not state['priorRoute'].get('draining')
             and state['switchRoute'] == _next_route(state['priorRoute'], payload['candidate'], payload['candidatePool'])
             and state['reverseRoute'] == _next_route(state['switchRoute'], payload['baseline'], payload['basePin']['poolId']))
    expected_proof = handover._forward_proof(payload['tenant'], payload['baseline'], payload['candidate'],
        payload['basePin'], handover._generation(state['switchRoute']), handover._json(root / 'pools.json'), state['sessionIdentity'])
    _require(state['forwardProof'] == expected_proof and _digest(handover._registry(root)) == state['registrySha256'])
    return state


def _summary(action, payload, route, *, recovered=False):
    return {'action': action, 'id': payload['id'], 'sequence': payload['sequence'],
            'generation': handover._generation(route), 'recovered': recovered}


def qualify_web(request, *, action):
    """Consume only an opaque wake-up. Fixed harness roles supply all evidence."""
    _require(type(request) is dict and set(request) == {'root', 'id'}
             and type(request['root']) is str and admission._hex(request['id'], 32)
             and action in ('preflight', 'switch', 'reverse'))
    try:
        root = handover._lab_root(admission.qualification_root(request['root']))
        _require(request['root'] == str(root))
        with Lock(root / 'qualification-lock') as held:
            _require(held)
            payload, digest = _authority(root, request['id'])
            state = _state(root, payload, digest)
            probe_tokens = admission.read_lab_json(root, 'qualification-probes.json')
            route_path = root / (payload['tenant']['tenantId'] + '.json')
            route = handover._json(route_path)
            if state and state['phase'] in ('switching', 'reversing'):
                # Never replay a possibly completed write. Readback must prove
                # exactly its target and durable forward authority, or refuse.
                pending_reverse = state['phase'] == 'reversing'
                _require(action == ('reverse' if pending_reverse else 'switch'))
                with Lock(root / 'lock') as writer:
                    _require(writer)
                    wanted = state['reverseRoute'] if pending_reverse else state['switchRoute']
                    _require(route == wanted)
                    handover._require_proof(root / (payload['tenant']['tenantId'] + '.web-readiness.json'), state['forwardProof'])
                    ready = _measure(root, payload, digest, wanted, reverse=pending_reverse, native=True)
                    pools = handover._pools(handover._json(root / 'pools.json'))
                    selected = pools[wanted['poolId']]
                    web_readiness.probe_sessions(root, payload['tenant'], selected, selected,
                                                 ready['sessionIdentity'], recover=True)
                    _require(_measure(root, payload, digest, wanted, reverse=pending_reverse, native=False) == ready)
                    handover._require_proof(root / (payload['tenant']['tenantId'] + '.web-readiness.json'), state['forwardProof'])
                    _require(ready['sessionIdentity'] == state['sessionIdentity']
                             and _state(root, payload, digest) == state
                             and admission.read_lab_json(root, 'qualification-probes.json') == probe_tokens)
                    state['phase'] = 'reversed' if pending_reverse else 'switched'
                    write_json(root / 'qualification-state.json', state)
                    return _summary(action, payload, route, recovered=True)
            reverse = action == 'reverse'
            if reverse:
                _require(state is not None and state['phase'] == 'switched' and route == state['switchRoute'])
            else:
                _require(state is None and handover._generation(route) == payload['basePin'])
                _require(not os.path.lexists(root / (payload['tenant']['tenantId'] + '.web-readiness.json')))
            registry_digest = _digest(handover._registry(root))
            readiness = _measure(root, payload, digest, route, reverse=reverse, native=False)

            def check(phase, current, next_route, forward_proof):
                nonlocal state
                _require(current == route and _digest(handover._registry(root)) == registry_digest
                         and _state(root, payload, digest) == state
                         and admission.read_lab_json(root, 'qualification-probes.json') == probe_tokens)
                # The native listener is measured after the session challenge,
                # before durable intent/proof. Publication rechecks authority,
                # freshness and complete retained bytes after these writes.
                native = phase == 'prepare'
                _require(_measure(root, payload, digest, route, reverse=reverse, native=native) == readiness
                         and admission.read_lab_json(root, 'qualification-probes.json') == probe_tokens)
                if state is not None:
                    _require(readiness['sessionIdentity'] == state['sessionIdentity']
                             and forward_proof == state['forwardProof'])
                if phase == 'prepare' and action != 'preflight':
                    state = state or {'contract': 1, 'id': payload['id'], 'sequence': payload['sequence'],
                        'approvalId': payload['review']['approvalId'], 'envelopeSha256': digest,
                        'registrySha256': registry_digest, 'priorRoute': route, 'switchRoute': next_route,
                        'reverseRoute': _next_route(next_route, payload['baseline'], payload['basePin']['poolId']),
                        'sessionIdentity': readiness['sessionIdentity'], 'forwardProof': forward_proof}
                    state = {**state, 'phase': 'reversing' if reverse else 'switching'}
                    write_json(root / 'qualification-state.json', state)

            next_route = handover.rehearse_web_handover(root, tenant=payload['tenant'],
                source=payload['candidate'] if reverse else payload['baseline'],
                target=payload['baseline'] if reverse else payload['candidate'], expected=handover._generation(route),
                target_pool=payload['basePin']['poolId'] if reverse else payload['candidatePool'],
                readiness=readiness, reverse=reverse, dry_run=action == 'preflight', _qualification_check=check)
            if action != 'preflight':
                _require(state is not None and handover._json(route_path) == next_route)
                state['phase'] = 'reversed' if reverse else 'switched'
                write_json(root / 'qualification-state.json', state)
            return _summary(action, payload, next_route)
    except (ReleaseError, OSError, ValueError, TypeError, KeyError, OverflowError):
        raise ValueError('web_qualification_refused') from None
