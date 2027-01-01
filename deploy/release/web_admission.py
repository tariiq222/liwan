"""Strict, expiring lab qualification. This domain never authorizes a release.

Only canonical JSON bytes (no newline) and independently provisioned lab roles
are accepted. Replay state and live readback belong to the isolated host command.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from deploy.ci.lib.web_candidate import validate_source
from . import proof
from .common import ReleaseError
from .manifest import validate_manifest
from .web_handover import _compatible

MAX_BYTES = 131072
MAX_SAFE = 2 ** 53 - 1
MAX_LIFETIME_MS = 900000
KIND = 'liwan.web-qualification.lab.v1'
HOST = 'release-check.liwan.test'
MARKER = '.web-qualification-lab'
MARKER_BYTES = b'isolated-qualification-only\n'
PUBLIC_KEY = 'qualification-public.pem'
PRIVATE_KEY = 'qualification-private.pem'
JSON_ROLES = frozenset({'qualification-payload.json', 'qualification-observed.json',
                        'qualification-readiness.json', 'qualification-probes.json',
                        'qualification-state.json'})
BYTE_ROLES = JSON_ROLES | {'qualification-envelope.json'}
CHECK_STAGES = ('static', 'ai-service', 'control-plane', 'vendor-admin', 'odoo',
                'odoo-app-standalone', 'odoo-bridge', 'upgrade', 'restore-drill', 'image',
                'e2e-mock', 'e2e-odoo', 'rtl-stories', 'contract-fixtures', 'ci-result')
FIELDS = {'kind', 'environment', 'host', 'id', 'sequence', 'issuedAtMs', 'expiresAtMs',
          'source', 'tenant', 'baseline', 'candidate', 'review', 'build', 'controlSchema',
          'controlImage', 'baseAssetsSha256', 'candidateAssetsSha256', 'basePin',
          'candidatePool', 'poolsSha256'}
OBSERVED = {'id', 'sequence', 'approvalId', 'source', 'tenant', 'baseline', 'candidate',
            'build', 'controlSchema', 'controlImage', 'baseAssetsSha256', 'candidateAssetsSha256',
            'basePin', 'candidatePool', 'poolsSha256', 'checks'}
REVIEW = {'reviewer', 'reference', 'changeCommit', 'candidateTree', 'approvalId'}
BUILD = {'candidateTree', 'archiveSha256', 'lockSha256', 'runId', 'attempt', 'platforms', 'checksSha256'}
TENANT = {'tenantId', 'host', 'database', 'filestore', 'enabled', 'registryRevision'}
PIN = {'poolId', 'releaseId', 'routeRevision', 'fence'}
COMPATIBILITY = {'reviewer', 'reference', 'reviewedPaths', 'apiCompatible', 'sessionCompatible',
                 'concurrentWritesCompatible', 'jobsCompatible', 'aiCompatible'}
REPOSITORIES = {'odoo': 'liwan-odoo', 'guard': 'liwan-guard', 'ai': 'liwan-ai-service', 'web': 'liwan-web'}
IDENTIFIER = re.compile(r'[a-z][a-z0-9_-]{0,62}')
METADATA = re.compile(r'[a-z][a-z0-9_.-]{0,127}')
HOSTNAME = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
                      r'(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')
SCRATCH = re.compile(r'liwan_scratch_[a-z0-9_]{1,49}')
OPENSSL = shutil.which('openssl')


def _require(condition, reason='invalid'):
    if not condition:
        raise ValueError('web_qualification_' + reason)


def _object(value, fields):
    _require(type(value) is dict and set(value) == fields)


def _positive(value):
    return type(value) is int and 0 < value <= MAX_SAFE


def _hex(value, length):
    return type(value) is str and re.fullmatch('[0-9a-f]{' + str(length) + '}', value) is not None


def _identifier(value):
    _require(type(value) is str and IDENTIFIER.fullmatch(value) is not None)


def _metadata(value):
    _require(type(value) is str and METADATA.fullmatch(value) is not None
             and not set(re.split(r'[_ .-]', value)) & {'unknown', 'unreviewed', 'placeholder', 'pending', 'none', 'todo'})


def _bounded_value(value):
    """Reject non-JSON, excessive nesting and hidden type coercions before encoding."""
    pending = [(value, 0)]
    count = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        _require(depth <= 12 and count <= 10000)
        if type(item) is dict:
            _require(len(item) <= 2048 and all(type(key) is str and len(key) <= 1024 for key in item))
            pending.extend((child, depth + 1) for child in item.values())
        elif type(item) is list:
            _require(len(item) <= 2048)
            pending.extend((child, depth + 1) for child in item)
        elif type(item) is str:
            _require(len(item) <= 4096)
        else:
            _require(type(item) is bool or (type(item) is int and -MAX_SAFE <= item <= MAX_SAFE))
    encoded = proof.canonical(value)
    _require(len(encoded) <= MAX_BYTES)
    return encoded


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        _require(key not in value)
        value[key] = item
    return value


def parse_lab_json(raw: bytes, *, require_canonical=True) -> dict:
    """Bounded unique JSON; signed envelopes require exact canonical bytes."""
    try:
        _require(type(require_canonical) is bool and type(raw) is bytes and 0 < len(raw) <= MAX_BYTES)
        value = json.loads(raw.decode('ascii'), object_pairs_hook=_pairs)
        _require(type(value) is dict)
        encoded = _bounded_value(value)
        _require(not require_canonical or encoded == raw)
        return value
    except (ValueError, TypeError, RecursionError, UnicodeError, OverflowError):
        raise ValueError('web_qualification_invalid') from None


def _image(value, repository):
    _require(type(value) is str and re.fullmatch(
        'ghcr[.]io/tariiq222/' + re.escape(repository) + '@sha256:[0-9a-f]{64}', value) is not None)


def _manifest(value):
    validate_manifest(value)
    _object(value['images'], set(REPOSITORIES))
    for service, repository in REPOSITORIES.items():
        _image(value['images'][service], repository)
    _identifier(value['releaseId'])
    _identifier(value['assetsId'])
    _require(type(value['aiStateVersion']) is str and re.fullmatch(
        r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', value['aiStateVersion']) is not None)
    _require(bool(value['moduleVersions']) and all(version.isascii() for version in value['moduleVersions'].values()))
    evidence = value['compatibilityEvidence']
    _object(evidence, COMPATIBILITY)
    for field in ('reviewer', 'reference'):
        _metadata(evidence[field])
    _require(all(evidence[field] is True for field in COMPATIBILITY - {'reviewer', 'reference', 'reviewedPaths'}))
    _object(value['rollbackPolicy'], {'oldWritesCompatible'})
    _require(value['rollbackPolicy']['oldWritesCompatible'] is True
             and value['affectedServices'] == ['web'] and value['mode'] == 'online'
             and value['upgradeModules'] == [] and value['installModules'] == [])


def _validate(payload, observed, now_ms):
    _object(payload, FIELDS)
    _object(observed, OBSERVED)
    _require(_positive(now_ms) and _positive(payload['issuedAtMs']) and _positive(payload['expiresAtMs'])
             and payload['issuedAtMs'] <= now_ms < payload['expiresAtMs']
             and 0 < payload['expiresAtMs'] - payload['issuedAtMs'] <= MAX_LIFETIME_MS, 'stale')
    _require(payload['kind'] == KIND and payload['environment'] == 'lab' and payload['host'] == HOST)
    _require(_hex(payload['id'], 32) and _positive(payload['sequence']))
    source = validate_source(payload['source'])
    tenant = payload['tenant']
    _object(tenant, TENANT)
    _identifier(tenant['tenantId'])
    _require(tenant['host'] == HOST and HOSTNAME.fullmatch(tenant['host']) is not None
             and not {'demo', 'restore'} & set(re.split(r'[_ .-]', tenant['host'])))
    _require(tenant['enabled'] is True and _positive(tenant['registryRevision'])
             and type(tenant['database']) is str and SCRATCH.fullmatch(tenant['database']) is not None
             and tenant['database'] == tenant['filestore']
             and not {'demo', 'restore'} & set(re.split(r'[_ .-]', tenant['database']))
             and not {'demo', 'restore'} & set(re.split(r'[_ .-]', tenant['tenantId'])))
    baseline, candidate = payload['baseline'], payload['candidate']
    _manifest(baseline)
    _manifest(candidate)
    _compatible(baseline, candidate)
    _require(baseline['assetsId'] != candidate['assetsId']
             and baseline['liwanCommit'] == source['baseCommit']
             and candidate['liwanCommit'] == source['changeCommit']
             and baseline['images']['web'] != candidate['images']['web']
             and candidate['compatibilityEvidence']['reviewedPaths'] == source['paths'])
    review = payload['review']
    _object(review, REVIEW)
    _require(_hex(review['approvalId'], 32) and review['approvalId'] != payload['id']
             and review['changeCommit'] == source['changeCommit']
             and review['candidateTree'] == source['candidateTree'])
    for field in ('reviewer', 'reference'):
        _metadata(review[field])
        _require(review[field] == candidate['compatibilityEvidence'][field])
    build = payload['build']
    _object(build, BUILD)
    _require(_positive(build['runId']) and _positive(build['attempt']) and _hex(build['checksSha256'], 64))
    for field in ('candidateTree', 'archiveSha256', 'lockSha256'):
        _require(build[field] == source[field])
    platforms = build['platforms']
    _object(platforms, {'linux/amd64', 'linux/arm64'})
    for digest in platforms.values():
        _require(type(digest) is str and re.fullmatch('sha256:[0-9a-f]{64}', digest) is not None)
    _require(platforms['linux/amd64'] != platforms['linux/arm64']
             and candidate['images']['web'].endswith('@' + platforms['linux/amd64']))
    _require(type(payload['controlSchema']) is int and payload['controlSchema'] == 109)
    _image(payload['controlImage'], 'liwan-control-plane')
    for field in ('baseAssetsSha256', 'candidateAssetsSha256', 'poolsSha256'):
        _require(_hex(payload[field], 64))
    _require(payload['baseAssetsSha256'] != payload['candidateAssetsSha256'])
    pin = payload['basePin']
    _object(pin, PIN)
    _identifier(pin['poolId'])
    _identifier(pin['releaseId'])
    _identifier(payload['candidatePool'])
    _require(_positive(pin['routeRevision']) and _positive(pin['fence'])
             and pin['releaseId'] == baseline['releaseId'] and pin['poolId'] != payload['candidatePool'])
    for field in OBSERVED - {'approvalId', 'checks'}:
        _require(proof.canonical(observed[field]) == proof.canonical(payload[field]), 'mismatch')
    _require(observed['approvalId'] == review['approvalId'], 'mismatch')
    checks = observed['checks']
    _object(checks, {'candidateTree', 'archiveSha256', 'runId', 'attempt', 'platforms', 'stages'})
    for field in set(checks) - {'stages'}:
        _require(proof.canonical(checks[field]) == proof.canonical(build[field]), 'mismatch')
    _object(checks['stages'], set(CHECK_STAGES))
    _require(all(result == 'success' for result in checks['stages'].values())
             and proof.document_digest(proof.canonical(checks)) == build['checksSha256'])
    return payload


def validate_qualification(payload, *, observed, now_ms: int) -> dict:
    """Validate detached exact evidence; matching evidence never implies live approval."""
    try:
        # Snapshot caller-owned data before validation/signing, accepting only JSON types.
        candidate = parse_lab_json(_bounded_value(payload))
        observation = parse_lab_json(_bounded_value(observed))
        return _validate(candidate, observation, now_ms)
    except (ValueError, TypeError, KeyError, RecursionError, UnicodeError, OverflowError, ReleaseError):
        raise ValueError('web_qualification_invalid') from None


def _read_private(path: Path, *, exact_mode=0o600, limit=MAX_BYTES) -> bytes:
    proof._require_trusted_file(path, label='lab role', exact_mode=exact_mode,
                                forbidden_bits=stat.S_IWGRP | stat.S_IWOTH)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                 and (exact_mode is None or stat.S_IMODE(info.st_mode) == exact_mode)
                 and not info.st_mode & 0o022 and 0 < info.st_size <= limit, 'trust')
        data = stream.read(limit + 1)
        _require(len(data) == info.st_size and len(data) <= limit, 'trust')
        return data


def qualification_root(root) -> Path:
    """Canonical private temporary root, marked by the independently owned harness."""
    try:
        _require(isinstance(root, (str, Path)), 'trust')
        path = Path(root)
        temporary = Path(tempfile.gettempdir()).resolve()
        _require(path.is_absolute() and path.resolve(strict=True) == path
                 and path != temporary and path.is_relative_to(temporary), 'trust')
        info = path.lstat()
        _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                 and stat.S_IMODE(info.st_mode) == 0o700, 'trust')
        _require(_read_private(path / MARKER, exact_mode=None, limit=128) == MARKER_BYTES, 'trust')
        return path
    except (ValueError, TypeError, OSError, ReleaseError):
        raise ValueError('web_qualification_trust') from None


def read_lab_bytes(root, filename: str) -> bytes:
    """Bounded protected fixed role read; arbitrary paths/filenames are refused."""
    try:
        _require(type(filename) is str and filename in BYTE_ROLES, 'trust')
        return _read_private(qualification_root(root) / filename)
    except (ValueError, TypeError, OSError, ReleaseError):
        raise ValueError('web_qualification_trust') from None


def read_lab_json(root, filename: str) -> dict:
    """Read a protected unique-key JSON role, compatible with write_json."""
    _require(type(filename) is str and filename in JSON_ROLES, 'trust')
    return parse_lab_json(read_lab_bytes(root, filename), require_canonical=False)


def _run(argv, *, check=True):
    _require(OPENSSL is not None and argv[0] == 'openssl', 'key')
    try:
        result = subprocess.run([OPENSSL, *argv[1:]], stdin=subprocess.DEVNULL,
            capture_output=True, timeout=5, env={'PATH': os.defpath, 'OPENSSL_CONF': os.devnull})
        _require(not check or result.returncode == 0, 'key')
        return result.returncode, ''
    except (OSError, subprocess.SubprocessError):
        raise ValueError('web_qualification_key') from None


def qualification_key(value, *, private=False) -> Path:
    """One fixed lab key role; uses proof's protected paths and Ed25519 public DER."""
    try:
        _require(type(private) is bool and isinstance(value, (str, Path)), 'key')
        path = Path(value)
        root = qualification_root(path.parent)
        _require(path == root / (PRIVATE_KEY if private else PUBLIC_KEY), 'key')
        key = proof.private_key_path(path) if private else proof.public_key_paths([path])[0]
        raw = _read_private(key, limit=4096)
        label = b'PRIVATE' if private else b'PUBLIC'
        pattern = b'-----BEGIN ' + label + b' KEY-----\n[A-Za-z0-9+/=\n]+-----END ' + label + b' KEY-----\n'
        _require(re.fullmatch(pattern, raw) is not None, 'key')
        with tempfile.TemporaryDirectory(prefix='liwan-qualification-der-') as work:
            der = proof.public_key_der(key, Path(work) / 'public.der', run=_run, private=private)
        _require(type(der) is bytes and len(der) == 44
                 and der.startswith(bytes.fromhex('302a300506032b6570032100')), 'key')
        if private:
            # A disposable private key must match the harness-pinned public role.
            public = qualification_key(root / PUBLIC_KEY)
            with tempfile.TemporaryDirectory(prefix='liwan-qualification-der-') as work:
                pinned = proof.public_key_der(public, Path(work) / 'public.der', run=_run)
            _require(der == pinned, 'key')
        return key
    except (ValueError, TypeError, OSError, ReleaseError):
        raise ValueError('web_qualification_key') from None


def verify_qualification(raw: bytes, *, public_key, observed: dict, now_ms: int) -> dict:
    """Accept one exact lab envelope under a separately pinned public role only."""
    try:
        document = parse_lab_json(raw)
        _object(document, {'contract', 'payload', 'signature'})
        _require(type(document['contract']) is int and document['contract'] == 1)
        signature = document['signature']
        _require(type(signature) is str and len(signature) == 88)
        decoded = base64.b64decode(signature, validate=True)
        _require(len(decoded) == 64 and base64.b64encode(decoded).decode('ascii') == signature)
        payload = validate_qualification(document['payload'], observed=observed, now_ms=now_ms)
        key = qualification_key(public_key)
        proof.verify(payload, signature, [key], run=_run)
        return payload
    except (ValueError, TypeError, KeyError, OSError, ReleaseError, binascii.Error):
        raise ValueError('web_qualification_invalid') from None
