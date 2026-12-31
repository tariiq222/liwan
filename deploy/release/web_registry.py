"""Bounded read-only GHCR metadata/carrier access through provisioned Docker.

Only the signed-document carrier is pulled/created, never started. Application
images are inspected remotely by immutable digest. The operator supplies a
private auth-only Docker configuration with read-only GHCR package access.
"""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tarfile
import time
import uuid

from . import proof
from .common import ReleaseError
from .web_delivery import MAX_BYTES, MAX_SAFE

DOCKER = '/usr/bin/docker'
REGISTRY = 'ghcr.io/tariiq222/'
WEB = REGISTRY + 'liwan-web'
CARRIER = REGISTRY + 'liwan-release'
INVALID = 'web_registry_refused'
MAX_OUTPUT = 1024 * 1024
COMMAND_TIMEOUT = 60
MAX_ARCHIVE = 65536
MANIFEST_TYPES = {'application/vnd.oci.image.manifest.v1+json',
                  'application/vnd.docker.distribution.manifest.v2+json'}
CONFIG_TYPES = {'application/vnd.oci.image.config.v1+json',
                'application/vnd.docker.container.image.v1+json'}
LAYER_TYPES = {'application/vnd.oci.image.layer.v1.tar',
               'application/vnd.oci.image.layer.v1.tar+gzip',
               'application/vnd.oci.image.layer.v1.tar+zstd',
               'application/vnd.docker.image.rootfs.diff.tar.gzip'}
REFERENCE = re.compile(r'ghcr\.io/tariiq222/(?:liwan-web(?::staging-web-[1-9][0-9]*-(?:amd64|arm64)|@sha256:[0-9a-f]{64})'
                       r'|liwan-release(?::staging-web-[1-9][0-9]*|@sha256:[0-9a-f]{64}))')


def _require(condition):
    if not condition:
        raise ValueError(INVALID)


def _positive(value):
    return type(value) is int and 0 < value <= MAX_SAFE


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _json(raw):
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_OUTPUT)
    return json.loads(raw, object_pairs_hook=_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError(INVALID)))


def _digest(value):
    return type(value) is str and re.fullmatch(r'sha256:[0-9a-f]{64}', value) is not None


def _archive(raw):
    """Read one raw USTAR file without extracting paths or interpreting extensions."""
    _require(type(raw) is bytes and 1536 <= len(raw) <= MAX_ARCHIVE and len(raw) % 512 == 0)
    first = raw[:512]
    _require(first[156:157] in (b'0', b'\0') and first[257:263] == b'ustar\0'
             and not first[345:500].strip(b'\0') and not first[157:257].strip(b'\0'))
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as archive:
        entry = archive.next()
        _require(entry is not None and entry.name == 'staging-web.json' and entry.isreg()
                 and not entry.pax_headers and 0 < entry.size <= MAX_BYTES and entry.offset_data == 512)
        end = 512 + ((entry.size + 511) // 512) * 512
        _require(len(raw) >= end + 1024 and not any(raw[512 + entry.size:]))
        stream = archive.extractfile(entry)
        _require(stream is not None)
        with stream:
            result = stream.read(MAX_BYTES + 1)
        _require(len(result) == entry.size)
        return result


class Registry:
    """No login, arbitrary references, inherited environment, or serving objects."""

    def __init__(self, docker_config: Path):
        try:
            _require(isinstance(docker_config, Path) and docker_config.is_absolute())
            info = docker_config.lstat()
            _require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700
                     and info.st_uid in {0, os.geteuid()})
            path = proof._require_trusted_file(docker_config / 'config.json',
                label='read-only registry configuration', exact_mode=0o600)
            with path.open('rb') as stream:
                config = _json(stream.read(16385))
            _require(path.stat().st_size <= 16384 and type(config) is dict and set(config) == {'auths'}
                     and type(config['auths']) is dict and set(config['auths']) == {'ghcr.io'})
            auth = config['auths']['ghcr.io']
            _require(type(auth) is dict and set(auth) == {'auth'} and type(auth['auth']) is str
                     and 0 < len(auth['auth']) <= 8192)
            decoded = base64.b64decode(auth['auth'], validate=True)
            _require(b':' in decoded and all(decoded.split(b':', 1)))
            self.config = str(docker_config)
        except (ValueError, TypeError, OSError, ReleaseError, RecursionError, UnicodeError):
            raise ValueError(INVALID) from None

    def _docker(self, arguments, *, limit=MAX_OUTPUT):
        """Fixed local Docker socket, finite output/deadline, no CLI/helper logs."""
        process = None
        try:
            process = subprocess.Popen([DOCKER, '--config', self.config,
                '--host', 'unix:///var/run/docker.sock', *arguments], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                env={'PATH': '/usr/bin:/bin', 'HOME': self.config, 'LC_ALL': 'C',
                     'DOCKER_CONFIG': self.config})
            deadline = time.monotonic() + COMMAND_TIMEOUT
            output = bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    _require(remaining > 0)
                    events = selector.select(remaining)
                    _require(events)
                    block = os.read(process.stdout.fileno(), min(65536, limit + 1 - len(output)))
                    if not block:
                        break
                    output.extend(block)
                    _require(len(output) <= limit)
            _require(process.wait(timeout=max(0.001, deadline - time.monotonic())) == 0)
            return bytes(output)
        except (ValueError, TypeError, OSError, subprocess.SubprocessError):
            raise ValueError(INVALID) from None
        finally:
            if process is not None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                if process.stdout is not None:
                    process.stdout.close()

    def digest(self, reference: str) -> str:
        try:
            _require(type(reference) is str and REFERENCE.fullmatch(reference))
            result = _json(self._docker(['buildx', 'imagetools', 'inspect', reference,
                                        '--format', '{{json .Manifest}}']))
            _require(type(result) is dict and result.get('mediaType') in MANIFEST_TYPES
                     and _digest(result.get('digest')) and _positive(result.get('size'))
                     and result['size'] <= MAX_OUTPUT and 'manifests' not in result)
            if '@' in reference:
                _require(result['digest'] == reference.split('@')[1])
            return result['digest']
        except (ValueError, TypeError, KeyError, OSError, RecursionError, UnicodeError):
            raise ValueError(INVALID) from None

    def _metadata(self, reference):
        digest = self.digest(reference)
        immutable = reference.split(':staging-web-')[0].split('@')[0] + '@' + digest
        manifest = _json(self._docker(['buildx', 'imagetools', 'inspect', '--raw', immutable]))
        _require(type(manifest) is dict and manifest.get('schemaVersion') == 2
                 and type(manifest.get('schemaVersion')) is int
                 and manifest.get('mediaType') in MANIFEST_TYPES and 'manifests' not in manifest)
        config, layers = manifest.get('config'), manifest.get('layers')
        _require(type(config) is dict and _digest(config.get('digest'))
                 and config.get('mediaType') in CONFIG_TYPES and _positive(config.get('size')) and 'urls' not in config
                 and type(layers) is list and 0 < len(layers) <= 128)
        for layer in layers:
            _require(type(layer) is dict and _digest(layer.get('digest')) and _positive(layer.get('size'))
                     and layer.get('mediaType') in LAYER_TYPES and 'urls' not in layer)
        image = _json(self._docker(['buildx', 'imagetools', 'inspect', immutable,
                                   '--format', '{{json .Image}}']))
        _require(type(image) is dict and image.get('os') == 'linux'
                 and image.get('architecture') in {'amd64', 'arm64'} and type(image.get('config')) is dict)
        return immutable, image, config['digest'], manifest

    def image_identity(self, reference: str) -> dict:
        try:
            _, image, config, _ = self._metadata(reference)
            return {'platform': image['os'] + '/' + image['architecture'], 'imageId': config}
        except (ValueError, TypeError, KeyError, OSError, RecursionError, UnicodeError):
            raise ValueError(INVALID) from None

    def images(self, run_id: int) -> dict:
        try:
            _require(_positive(run_id))
            result = {}
            for architecture in ('amd64', 'arm64'):
                tag = f'{WEB}:staging-web-{run_id}-{architecture}'
                digest = self.digest(tag)
                reference = WEB + '@' + digest
                identity = self.image_identity(reference)
                _require(identity['platform'] == 'linux/' + architecture and self.digest(tag) == digest)
                result[identity['platform']] = reference
            _require(len(set(result.values())) == 2)
            return result
        except (ValueError, TypeError, KeyError, OSError, RecursionError, UnicodeError):
            raise ValueError(INVALID) from None

    def delivery(self, run_id: int, *, expected_digest: str | None = None) -> bytes:
        try:
            _require(_positive(run_id))
            tag = f'{CARRIER}:staging-web-{run_id}'
            reference, image, _, manifest = self._metadata(tag)
            _require(image['architecture'] == 'amd64' and not image['config'].get('Volumes')
                     and len(manifest['layers']) == 1 and manifest['layers'][0]['size'] <= MAX_ARCHIVE
                     and manifest['config']['size'] <= 16384)
            _require(expected_digest is None or (_digest(expected_digest)
                     and reference == CARRIER + '@' + expected_digest))
            name = 'liwan-web-read-' + uuid.uuid4().hex
            try:
                created = self._docker(['create', '--name', name, '--network=none', '--read-only',
                    '--cap-drop=ALL', '--security-opt=no-new-privileges', '--pull=always',
                    '--platform', 'linux/amd64', reference, '/staging-web.json'], limit=1024)
                _require(re.fullmatch(b'[0-9a-f]{64}\n?', created) is not None)
                raw = self._docker(['cp', name + ':/staging-web.json', '-'], limit=MAX_ARCHIVE)
                result = _archive(raw)
            finally:
                self._docker(['rm', '--force', '--volumes', name], limit=1024)
            _require(self.digest(tag) == reference.split('@')[1])
            return result
        except (ValueError, TypeError, KeyError, OSError, RecursionError, UnicodeError,
                tarfile.TarError, subprocess.SubprocessError):
            raise ValueError(INVALID) from None
