"""Bounded observations for the private loopback handover lab.

Capacity and trial counts are fresh harness samples, not host attestation. HTTP
identity/session checks and retained asset bytes are measured here under the
handover lock. No credentials or arbitrary URLs/paths are accepted.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import subprocess
import time
import zlib
from urllib.parse import urlsplit

from deploy.shared.assets import asset_receipt, snapshot_assets

from .common import EXIT_REFUSED, ReleaseError

SAMPLES = {'sampledAtMs', 'memoryTotalBytes', 'memoryAvailableBytes', 'diskAvailableBytes',
           'rollbackBytes', 'cpuPercent', 'cpuWindowSeconds', 'activeTrials', 'queuedTrials'}
PROBE_PATH = '/.well-known/liwan-web-readiness'
FIXTURE = '.web-readiness-session.json'
MAX_SAMPLE_AGE_MS = 15_000
PROBE_SECONDS = 2
MAX_RESPONSE = 16 * 1024
STATIC_DECODE_SECONDS = 5


def _require(condition):
    if not condition:
        raise ReleaseError('web_rehearsal_refused', EXIT_REFUSED)


def unique_json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_key')
        result[key] = value
    return result


def samples(readiness, identity):
    """Validate exact measured data and its binding again immediately before CAS."""
    _require(isinstance(readiness, dict) and set(readiness) == set(identity) | SAMPLES | {'sessionIdentity'})
    _require(all(type(readiness[key]) is type(value) and readiness[key] == value
                 for key, value in identity.items()))
    _require(all(type(readiness[key]) is int and 0 <= readiness[key] <= 2 ** 53 - 1 for key in SAMPLES))
    _require(0 <= time.time_ns() // 1_000_000 - readiness['sampledAtMs'] <= MAX_SAMPLE_AGE_MS)
    _require(readiness['memoryTotalBytes'] > 0 and readiness['rollbackBytes'] > 0
             and readiness['memoryAvailableBytes'] <= readiness['memoryTotalBytes']
             and readiness['memoryAvailableBytes'] * 4 >= readiness['memoryTotalBytes']
             and readiness['diskAvailableBytes'] >= readiness['rollbackBytes']
             and readiness['cpuPercent'] <= 80 and 120 <= readiness['cpuWindowSeconds'] <= 600
             and readiness['activeTrials'] == 0 and readiness['queuedTrials'] == 0)
    _require(isinstance(readiness['sessionIdentity'], str)
             and re.fullmatch(r'lab_[a-z0-9_]{1,58}', readiness['sessionIdentity']) is not None)


def _read(root, parts, maximum):
    """Open every component beneath the fixed store without following links."""
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        child = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
        with os.fdopen(child, 'rb') as stream:
            info = os.fstat(stream.fileno())
            _require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum)
            data = stream.read(maximum + 1)
            _require(len(data) == info.st_size)
            return data
    finally:
        os.close(descriptor)


def _static_path(name):
    return (Path(name).suffix in {'.png', '.svg'} or name in {'favicon.ico', 'robots.txt'}
            or re.fullmatch(r'fonts/LICENSE(?:-[A-Za-z0-9_-]{1,64})?\.txt', name) is not None)


def _gzip_original(encoded, original, deadline):
    """Accept exactly one complete gzip member, with output bounded by its original."""
    decoder, offset = zlib.decompressobj(16 + zlib.MAX_WBITS), 0
    try:
        for start in range(0, len(encoded), 64 * 1024):
            _remaining(deadline)
            decoded = decoder.decompress(encoded[start:start + 64 * 1024], len(original) - offset + 1)
            _require(not decoder.unused_data and not decoder.unconsumed_tail
                     and decoded == original[offset:offset + len(decoded)]
                     and offset + len(decoded) <= len(original))
            offset += len(decoded)
        _require(decoder.eof and offset == len(original))
        _remaining(deadline)
    except zlib.error:
        raise ReleaseError('web_rehearsal_refused', EXIT_REFUSED) from None


def _brotli_originals(variants, deadline):
    """One bounded codec process per build, only when static Brotli companions exist."""
    if not variants:
        return
    node = shutil.which('node')
    _require(node is not None)
    payload = b''.join(len(encoded).to_bytes(4, 'big') + len(original).to_bytes(4, 'big')
                       + encoded + original for encoded, original in variants)
    try:
        result = subprocess.run([node, '--no-addons', '--no-global-search-paths',
            str(Path(__file__).with_name('static_brotli.mjs').resolve())], input=payload,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=_remaining(deadline),
            env={'PATH': os.defpath})
        _require(result.returncode == 0)
        _remaining(deadline)
    except (OSError, subprocess.SubprocessError):
        raise ReleaseError('web_rehearsal_refused', EXIT_REFUSED) from None


def _unsupported(files, receipt):
    """Classify paths that the immutable store deliberately leaves on each web."""
    stable, brotli = {}, []
    deadline = time.monotonic() + STATIC_DECODE_SECONDS
    for url in receipt['unsupported']:
        name = url[1:]
        if name.endswith(('.br', '.gz')):
            original = name.rsplit('.', 1)[0]
            _require(original in files)
            if '/' + original in receipt['assets']:
                _require(receipt['assets']['/' + original]['immutable'] is True)
            else:
                _require(_static_path(original))
                # Encodings are optional transport representations, never facts
                # compared between builds. Each must prove its own plain bytes.
                if name.endswith('.gz'):
                    _gzip_original(files[name], files[original], deadline)
                else:
                    brotli.append((files[name], files[original]))
        elif name == '_nuxt/builds/latest.json':
            latest = json.loads(files[name], object_pairs_hook=unique_json_pairs)
            _require(isinstance(latest, dict) and isinstance(latest.get('id'), str)
                     and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', latest['id']) is not None
                     and '/_nuxt/builds/meta/' + latest['id'] + '.json' in receipt['assets'])
        else:
            # Static images/licenses/robots remain on the selected web only
            # while identical across complete builds. Scripts/other JSON refuse.
            _require(_static_path(name))
            stable[name] = files[name]
    _brotli_originals(brotli, deadline)
    return stable


def retained_assets(root, releases):
    """Bind complete source receipts to all managed retained bytes, both ways."""
    retained, live_paths = {}, []
    for release in releases:
        asset_id = release['assetsId']
        _require(isinstance(asset_id, str) and re.fullmatch(r'[a-z][a-z0-9_-]{0,62}', asset_id) is not None)
        files = snapshot_assets(root / ('public-' + asset_id), max_files=10000, max_bytes=256 * 1024 * 1024)
        receipt = json.loads(_read(root, ['assets', 'releases', asset_id + '.json'], 1024 * 1024),
                             object_pairs_hook=unique_json_pairs)
        rebuilt = asset_receipt(files, asset_id)
        # Canonical JSON also rejects bool/int substitution accepted by ==.
        _require(json.dumps(receipt, sort_keys=True) == json.dumps(rebuilt, sort_keys=True)
                 and 0 < len(rebuilt['assets']) <= 4096)
        immutable = False
        for url, entry in rebuilt['assets'].items():
            _require(entry['size'] > 0)
            data = _read(root, ['assets', *Path(url[1:]).parts], entry['size'])
            _require(data == files[url[1:]] and hashlib.sha256(data).hexdigest() == entry['sha256'])
            retained[url] = entry['size']
            immutable = immutable or entry['immutable']
        _require(immutable)
        live_paths.append(_unsupported(files, rebuilt))
    _require(live_paths[0] == live_paths[1])
    return sum(retained.values())


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    _require(remaining > 0)
    return remaining


def _probe(url, challenge, cookie, deadline):
    parsed = urlsplit(url)
    # Validate here too: this module never becomes a general HTTP client.
    _require(parsed.scheme == 'http' and parsed.hostname is not None
             and ipaddress.ip_address(parsed.hostname).is_loopback and parsed.port is not None
             and not parsed.username and not parsed.password and parsed.path in ('', '/')
             and not parsed.query and not parsed.fragment)
    _require(isinstance(challenge, str) and re.fullmatch(r'[a-f0-9]{64}', challenge) is not None
             and challenge != '0' * 64)
    request_body = json.dumps({'challenge': challenge}, separators=(',', ':')).encode('ascii')
    _require(0 < len(request_body) <= 128)
    headers = [f'POST {PROBE_PATH} HTTP/1.1', f'Host: {parsed.netloc}', 'Connection: close',
               'Content-Type: application/json', f'Content-Length: {len(request_body)}']
    if cookie:
        headers.append('Cookie: ' + cookie)
    with socket.create_connection((parsed.hostname, parsed.port), timeout=_remaining(deadline)) as connection:
        connection.settimeout(_remaining(deadline))
        connection.sendall(('\r\n'.join(headers) + '\r\n\r\n').encode('ascii') + request_body)
        data = b''
        while b'\r\n\r\n' not in data:
            connection.settimeout(_remaining(deadline))
            chunk = connection.recv(4096)
            _require(chunk)
            data += chunk
            _require(len(data) <= MAX_RESPONSE)
        head, body = data.split(b'\r\n\r\n', 1)
        lines = head.decode('ascii').split('\r\n')
        _require(lines[0] in ('HTTP/1.0 200 OK', 'HTTP/1.1 200 OK'))
        response_headers = {}
        for line in lines[1:]:
            key, value = line.split(':', 1)
            key, value = key.lower(), value.strip()
            _require(key not in response_headers)
            response_headers[key] = value
        length = response_headers.get('content-length', '')
        _require(re.fullmatch(r'[0-9]{1,5}', length) is not None and 0 < int(length) <= MAX_RESPONSE
                 and response_headers.get('content-type') == 'application/json'
                 and not {'transfer-encoding', 'content-encoding'} & response_headers.keys())
        length = int(length)
        while len(body) < length:
            connection.settimeout(_remaining(deadline))
            chunk = connection.recv(min(4096, length - len(body)))
            _require(chunk)
            body += chunk
        _require(len(body) == length)
        return json.loads(body, object_pairs_hook=unique_json_pairs), response_headers.get('set-cookie')


def probe_sessions(root, tenant, current, candidate, session_identity, *, recover=False):
    """Fresh cross-pool continuity, or pinned retained-target recovery continuity."""
    fixture = {'challenge': secrets.token_hex(32), 'sessionId': secrets.token_hex(32),
               'sessionIdentity': session_identity}
    path = root / FIXTURE
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, 'w') as output:
            json.dump(fixture, output)
        deadline = time.monotonic() + PROBE_SECONDS
        cookie = 'liwan_lab_session=' + fixture['sessionId']
        checks = (candidate, candidate) if recover else (current, candidate, current)
        for index, pool in enumerate(checks):
            response, received_cookie = _probe(pool['webUrl'], fixture['challenge'], cookie if index else None, deadline)
            _require(response == {'challenge': fixture['challenge'], 'tenantId': tenant['tenantId'],
                     'identityRevision': tenant['registryRevision'], 'releaseId': pool['releaseId'],
                     'poolId': pool['poolId'], 'sessionIdentity': session_identity}
                     and type(response['identityRevision']) is int
                     and received_cookie == cookie)
        _remaining(deadline)
    finally:
        path.unlink()
