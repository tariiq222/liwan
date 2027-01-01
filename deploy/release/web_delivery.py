"""One operational staging-web envelope, separate from lab and release proofs.

The operator pins a single Ed25519 key and an opaque deployment audience. The
receiver must obtain evidence/images independently, then verify before acting;
parse_delivery returns untrusted data for locating those independent pins only.
This module grants no whole-release or tenant activation authority.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from deploy.ci.lib.web_candidate import validate_source
from deploy.ci.lib.web_checkout import load_source
from . import proof
from .common import ReleaseError

MAX_BYTES = 32768
MAX_SAFE = 2 ** 53 - 1
LIFETIME = 900
KIND = 'liwan.staging-web.v1'
FIELDS = {'kind', 'environment', 'target', 'audience', 'runId', 'issuedAt',
          'expiresAt', 'evidence', 'images'}
PLATFORMS = {'linux/amd64', 'linux/arm64'}
OPENSSL = shutil.which('openssl')
INVALID = 'web_delivery_invalid'


def _require(condition):
    if not condition:
        raise ValueError(INVALID)


def _object(value, fields):
    _require(type(value) is dict and set(value) == fields)


def _positive(value):
    return type(value) is int and 0 < value <= MAX_SAFE


def _hex(value, length):
    return type(value) is str and re.fullmatch('[0-9a-f]{' + str(length) + '}', value) is not None


def _bounded(value):
    """Allow bounded JSON types only, before serializing caller-owned values."""
    pending, count = [(value, 0)], 0
    while pending:
        item, depth = pending.pop()
        count += 1
        _require(depth <= 8 and count <= 1024)
        if type(item) is dict:
            _require(len(item) <= 32 and all(type(k) is str and len(k) <= 128 for k in item))
            pending.extend((child, depth + 1) for child in item.values())
        elif type(item) is list:
            _require(len(item) <= 32)
            pending.extend((child, depth + 1) for child in item)
        elif type(item) is str:
            _require(len(item) <= 2048)
        else:
            _require(type(item) is bool or (type(item) is int and -MAX_SAFE <= item <= MAX_SAFE))
    raw = proof.canonical(value)
    _require(len(raw) <= MAX_BYTES)
    return raw


def _pairs(pairs):
    result = {}
    for key, item in pairs:
        _require(key not in result)
        result[key] = item
    return result


def _json(raw):
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES)
    value = json.loads(raw.decode('ascii'), object_pairs_hook=_pairs)
    _require(_bounded(value) == raw)
    return value


def _snapshot(value):
    return _json(_bounded(value))


def _evidence(value, run_id):
    _object(value, {'source', 'checkoutCommit', 'mainCi', 'webCi'})
    source = validate_source(value['source'])
    # Exactly the checked-in reviewed set, never an alternate caller/lab source.
    _require({k: v for k, v in source.items() if k != 'mainCommit'} == load_source())
    _require(_hex(value['checkoutCommit'], 40) and value['checkoutCommit'] != '0' * 40
             and source['mainCommit'] != '0' * 40)
    for name in ('mainCi', 'webCi'):
        ci = value[name]
        _object(ci, {'runId', 'attempt', 'jobsSha256'})
        _require(_positive(ci['runId']) and _positive(ci['attempt']) and _hex(ci['jobsSha256'], 64))
    _require(value['webCi']['runId'] < value['mainCi']['runId'] < run_id
             and value['webCi']['jobsSha256'] != value['mainCi']['jobsSha256'])


def _images(value):
    _object(value, PLATFORMS)
    for image in value.values():
        _require(type(image) is str and re.fullmatch(
            r'ghcr\.io/tariiq222/liwan-web@sha256:[0-9a-f]{64}', image) is not None)
    _require(value['linux/amd64'] != value['linux/arm64'])


def _payload(value):
    _object(value, FIELDS)
    _require(value['kind'] == KIND and value['environment'] == 'staging'
             and value['target'] == 'internal-canary')
    _require(_hex(value['audience'], 64) and value['audience'] != '0' * 64
             and _positive(value['runId']) and _positive(value['issuedAt'])
             and _positive(value['expiresAt']) and value['expiresAt'] - value['issuedAt'] == LIFETIME)
    _evidence(value['evidence'], value['runId'])
    _images(value['images'])
    return value


def _document(raw):
    document = _json(raw)
    _object(document, {'contract', 'payload', 'signature'})
    _require(type(document['contract']) is int and document['contract'] == proof.CONTRACT)
    signature = document['signature']
    _require(type(signature) is str and len(signature) == 88)
    decoded = base64.b64decode(signature, validate=True)
    _require(len(decoded) == 64 and base64.b64encode(decoded).decode('ascii') == signature)
    _payload(document['payload'])
    return document


def _run(argv, *, check=True):
    """Use the existing proof primitive without inherited credentials or output."""
    _require(OPENSSL is not None and argv[0] == 'openssl')
    result = subprocess.run([OPENSSL, *argv[1:]], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=5,
                            env={'PATH': os.defpath, 'OPENSSL_CONF': os.devnull, 'LC_ALL': 'C'})
    _require(not check or result.returncode == 0)
    return result.returncode, ''


def _key(value, *, private=False):
    """One trusted bounded PEM role and actual Ed25519 public-key encoding."""
    _require(isinstance(value, Path) and value.is_absolute())
    path = proof._require_trusted_file(value, label='web delivery key',
        exact_mode=0o600 if private else None, forbidden_bits=stat.S_IWGRP | stat.S_IWOTH)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        _require(stat.S_ISREG(info.st_mode) and info.st_uid in {0, os.geteuid()}
                 and not info.st_mode & 0o022 and 0 < info.st_size <= 4096
                 and (not private or stat.S_IMODE(info.st_mode) == 0o600))
        raw = stream.read(4097)
        _require(len(raw) == info.st_size)
    label = b'PRIVATE' if private else b'PUBLIC'
    _require(re.fullmatch(b'-----BEGIN ' + label + b' KEY-----\n[A-Za-z0-9+/=\n]+'
                         b'-----END ' + label + b' KEY-----\n', raw) is not None)
    with tempfile.TemporaryDirectory(prefix='liwan-web-delivery-key-') as work:
        der = proof.public_key_der(path, Path(work) / 'public.der', run=_run, private=private)
    _require(type(der) is bytes and len(der) == 44
             and der.startswith(bytes.fromhex('302a300506032b6570032100')))
    return path


def parse_delivery(raw: bytes) -> dict:
    """Return structurally checked UNTRUSTED payload; this never authorizes use."""
    try:
        return _document(raw)['payload']
    except (ValueError, TypeError, KeyError, OSError, RecursionError, UnicodeError,
            OverflowError, ReleaseError, subprocess.SubprocessError):
        raise ValueError(INVALID) from None


def issue_delivery(*, evidence: dict, images: dict, audience: str, run_id: int,
                   issued_at: int, private_key: Path) -> bytes:
    """Sign the admitted exact web pins, never a lab or whole-release proof.

    The trusted controller must enforce its publication run attempt is 1 and
    independently collect successful web/main evidence before calling this.
    """
    try:
        _require(_positive(issued_at))
        payload = _payload(_snapshot({'kind': KIND, 'environment': 'staging',
            'target': 'internal-canary', 'audience': audience, 'runId': run_id,
            'issuedAt': issued_at, 'expiresAt': issued_at + LIFETIME,
            'evidence': evidence, 'images': images}))
        raw = proof.sign(payload, _key(private_key, private=True), run=_run)
        _document(raw)
        return raw
    except (ValueError, TypeError, KeyError, OSError, RecursionError, UnicodeError,
            OverflowError, ReleaseError, subprocess.SubprocessError):
        raise ValueError(INVALID) from None


def verify_delivery(raw: bytes, *, public_key: Path, expected_evidence: dict,
                    expected_images: dict, audience: str, run_id: int, now: int) -> dict:
    """Verify signature and independently obtained pins, target, sequence and time."""
    try:
        document = _document(raw)
        payload = document['payload']
        _require(_positive(run_id) and _positive(now) and _hex(audience, 64)
                 and audience != '0' * 64)
        evidence, images = _snapshot(expected_evidence), _snapshot(expected_images)
        _evidence(evidence, run_id)
        _images(images)
        _require(payload['audience'] == audience and payload['runId'] == run_id
                 and proof.canonical(payload['evidence']) == proof.canonical(evidence)
                 and proof.canonical(payload['images']) == proof.canonical(images)
                 and payload['issuedAt'] <= now < payload['expiresAt'])
        key = _key(public_key)
        proof.verify(payload, document['signature'], [key], run=_run)
        return payload
    except (ValueError, TypeError, KeyError, OSError, RecursionError, UnicodeError,
            OverflowError, ReleaseError, subprocess.SubprocessError):
        raise ValueError(INVALID) from None
