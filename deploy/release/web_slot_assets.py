"""Bounded immutable public assets from offline, stopped, pinned image sources.

No image executes; no mutable reference is resolved. The caller has already
verified the delivery and actual image IDs. Only an empty operator-owned run
root is writable. Source archives never become filesystem extraction targets.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import shutil
import subprocess
import tarfile
import time

from deploy.shared.assets import COMPONENT, asset_receipt
from .common import ReleaseError
from . import web_readiness

REFUSED = 'web_slot_assets_refused'
MAX_BYTES = 64 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
MAX_ARCHIVE = 80 * 1024 * 1024
MAX_FILES = 10000
LABEL = 'io.liwan.staging-asset-source'
IMAGE_TEMPLATE = '{"id":{{json .Id}},"os":{{json .Os}},"arch":{{json .Architecture}},"volumes":{{json (index .Config "Volumes")}}}'
CONTAINER_TEMPLATE = ('{"id":{{json .Id}},"image":{{json .Image}},"name":{{json .Name}},'
    '"state":{{json .State.Status}},"running":{{json .State.Running}},'
    '"label":{{json (index .Config.Labels "' + LABEL + '")}},"mounts":{{json .Mounts}}}')


def _require(value):
    if not value:
        raise ReleaseError(REFUSED, 2)


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    _require(remaining > 0)
    return remaining


def _docker(layout, args, *, maximum, deadline=None):
    """One fixed endpoint, bounded binary stdout and wall time, no inherited auth."""
    argv = ['/usr/bin/docker', '--config', str(layout.docker_config),
            '--host', 'unix:///var/run/docker.sock', *args]
    deadline = min(time.monotonic() + 15, deadline if deadline is not None else float('inf'))
    _remaining(deadline)
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C',
                                     'DOCKER_CONFIG': str(layout.docker_config)})
    output = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = _remaining(deadline)
                if not selector.select(min(remaining, 0.5)):
                    continue
                block = os.read(process.stdout.fileno(), min(65536, maximum + 1 - len(output)))
                if not block:
                    break
                output.extend(block)
                _require(len(output) <= maximum)
        _require(process.wait(timeout=_remaining(deadline)) == 0)
        return bytes(output)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        process.stdout.close()


def _json(raw):
    return json.loads(raw, object_pairs_hook=web_readiness.unique_json_pairs,
                      parse_constant=lambda _: _require(False))


def _call(layout, args, maximum=65536, *, deadline=None):
    raw = _docker(layout, args, maximum=maximum, deadline=deadline)
    _require(type(raw) is bytes and len(raw) <= maximum)
    return raw


def _container(layout, name, image, token, *, deadline=None):
    row = _json(_call(layout, ['inspect', '--format', CONTAINER_TEMPLATE, name], deadline=deadline))
    _require(type(row) is dict and set(row) == {'id', 'image', 'name', 'state', 'running', 'label', 'mounts'}
             and type(row['id']) is str and re.fullmatch('[a-f0-9]{64}', row['id'])
             and row['image'] == image and row['name'] == '/' + name
             and row['state'] == 'created' and row['running'] is False
             and row['label'] == token and row['mounts'] == [])
    return row['id']


def _archive(raw, deadline):
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_ARCHIVE)
    files, seen, directories, total = {}, set(), set(), 0
    deadline = min(time.monotonic() + 15, deadline)
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as source:
        for entry in source:
            _remaining(deadline)
            _require(len(seen) < MAX_FILES * 2 and not entry.pax_headers
                     and not entry.issparse() and (entry.isdir() or entry.isreg()))
            name = entry.name[:-1] if entry.isdir() and entry.name.endswith('/') else entry.name
            parts = name.split('/')
            _require(1 <= len(parts) <= 18 and len(name) <= 512 and parts[0] == 'public'
                     and all(part not in ('', '.', '..') and COMPONENT.fullmatch(part) for part in parts)
                     and name not in seen)
            seen.add(name)
            parents = {'/'.join(parts[:index]) for index in range(1, len(parts))}
            _require(not any(parent in files for parent in parents)
                     and not any('public/' + file == name for file in files))
            if entry.isdir():
                _require(entry.size == 0 and name not in {'public/' + file for file in files})
                directories.add(name)
                continue
            _require(len(parts) > 1 and name not in directories
                     and not any(existing.startswith(name + '/') for existing in seen)
                     and 0 <= entry.size <= MAX_FILE and len(files) < MAX_FILES)
            # Parent names must never have appeared as a regular file.
            _require(not any(parent.removeprefix('public/') in files for parent in parents if parent != 'public'))
            directories.update(parents)
            total += entry.size
            _require(total <= MAX_BYTES)
            stream = source.extractfile(entry)
            _require(stream is not None)
            with stream:
                data = stream.read(entry.size + 1)
            _require(len(data) == entry.size)
            files['/'.join(parts[1:])] = data
        _require(len(raw) % 512 == 0 and not any(memoryview(raw)[source.offset:]))
    _require(files and 'public' in seen)
    return files


def _source(layout, image, deadline):
    row = _json(_call(layout, ['image', 'inspect', '--format', IMAGE_TEMPLATE, image], deadline=deadline))
    _require(type(row) is dict and set(row) == {'id', 'os', 'arch', 'volumes'}
             and row['id'] == image and row['os'] == 'linux' and row['arch'] == 'amd64'
             and row['volumes'] in (None, {}))
    token = secrets.token_hex(16)
    name = 'liwan-staging-assets-' + token
    # This private name is chosen before create so ambiguous create failures can
    # still be inspected safely. Removal requires the exact label, ID and state.
    try:
        raw = _call(layout, ['create', '--name', name, '--label', LABEL + '=' + token,
            '--network', 'none', '--read-only', '--cap-drop', 'ALL', '--security-opt',
            'no-new-privileges', '--log-driver', 'none', '--no-healthcheck',
            '--entrypoint', '/bin/false', image], deadline=deadline)
        identifier = _container(layout, name, image, token, deadline=deadline)
        _require(raw.decode('ascii').strip() == identifier)
        return _archive(_call(layout, ['cp', identifier + ':/app/.output/public', '-'], MAX_ARCHIVE, deadline=deadline), deadline)
    finally:
        # Never force removal and never remove volumes/images/networks. If the
        # ownership/state cannot be proved, refuse rather than touch that object.
        identifier = _container(layout, name, image, token)
        _call(layout, ['rm', identifier])


def _inventory(files, name, deadline):
    _remaining(deadline)
    receipt = asset_receipt(files, name)
    entries = {url: entry['sha256'] for url, entry in receipt['assets'].items() if entry['immutable'] is True}
    _require(0 < len(entries) <= 4096 and all(entry['size'] > 0 for entry in receipt['assets'].values()))
    stable = web_readiness._unsupported(files, receipt)
    for url, entry in receipt['assets'].items():
        if not entry['immutable']:
            stable[url[1:]] = files[url[1:]]
    # Validate encoded immutable companions as well as ordinary static variants.
    decode_deadline, brotli = min(deadline, time.monotonic() + web_readiness.STATIC_DECODE_SECONDS), []
    for url in receipt['unsupported']:
        if url.endswith(('.gz', '.br')):
            original = url[1:].rsplit('.', 1)[0]
            if '/' + original in entries:
                if url.endswith('.gz'):
                    web_readiness._gzip_original(files[url[1:]], files[original], decode_deadline)
                else:
                    brotli.append((files[url[1:]], files[original]))
    web_readiness._brotli_originals(brotli, decode_deadline)
    _remaining(deadline)
    latest = files.get('_nuxt/builds/latest.json')
    _require(type(latest) is bytes and 0 < len(latest) <= 16384)
    generation = _json(latest)
    _require(type(generation) is dict and type(generation.get('id')) is str
             and '/_nuxt/builds/meta/' + generation['id'] + '.json' in entries)
    return entries, stable, hashlib.sha256(latest).hexdigest()


def _version(entries, other, generation):
    eligible = [path for path in sorted(entries) if path not in other
                and re.fullmatch(r'/_nuxt/[A-Za-z0-9_.-]+\.js', path)
                and entries[path] not in other.values()]
    _require(eligible)
    path = eligible[0]
    return {'asset': {'path': path, 'sha256': entries[path]}, 'generationSha256': generation}


def _write(retained, relative, data):
    descriptor = os.open(retained, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(descriptor, 0o755)
        for component in relative.parts[:-1]:
            try:
                os.mkdir(component, mode=0o755, dir_fd=descriptor)
            except FileExistsError:
                pass
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.fsync(descriptor)
            os.close(descriptor)
            descriptor = child
            os.fchmod(descriptor, 0o755)
        fd = os.open(relative.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o644, dir_fd=descriptor)
        with os.fdopen(fd, 'wb') as output:
            os.fchmod(output.fileno(), 0o644)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def prepare_assets(layout, delivery, baseline_image_id, candidate_image_id, root, *, deadline=None):
    """Return measured Authority report and route fingerprints; publish last only."""
    deadline = min(time.monotonic() + 120, deadline if deadline is not None else float('inf'))
    owned = False
    descriptor = None
    try:
        _require(isinstance(root, Path) and root.is_absolute()
                 and all(type(value) is str and re.fullmatch('sha256:[a-f0-9]{64}', value)
                         for value in (baseline_image_id, candidate_image_id))
                 and baseline_image_id != candidate_image_id
                 and type(delivery) is dict and type(delivery.get('images')) is dict)
        image = delivery['images'].get('linux/amd64')
        _require(type(image) is str and re.fullmatch(r'ghcr\.io/tariiq222/liwan-web@sha256:[a-f0-9]{64}', image))
        descriptor = layout.open(root, directory=True, mode=0o700)
        _require(not os.listdir(descriptor))
        _remaining(deadline)
        original = _source(layout, baseline_image_id, deadline)
        candidate = _source(layout, candidate_image_id, deadline)
        old, old_stable, old_generation = _inventory(original, 'original', deadline)
        new, new_stable, new_generation = _inventory(candidate, 'candidate', deadline)
        _require(old_stable == new_stable and old_generation != new_generation and old != new)
        union = dict(old)
        for path, digest in new.items():
            _require(path not in union or union[path] == digest)
            if path in old:
                _require(original[path[1:]] == candidate[path[1:]])
            union[path] = digest
        versions = (_version(old, new, old_generation), _version(new, old, new_generation))
        _require(not os.listdir(descriptor))
        os.mkdir('retained', mode=0o755, dir_fd=descriptor)
        owned = True
        for url in sorted(union):
            _remaining(deadline)
            relative = Path(url[1:])
            data = original[url[1:]] if url in old else candidate[url[1:]]
            _write(root / 'retained', relative, data)
        os.fsync(descriptor)
        return ({'schemaVersion': 1, 'originalImageId': baseline_image_id, 'candidateImage': image,
                 'original': old, 'candidate': new, 'available': union}, *versions)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError,
            subprocess.SubprocessError, tarfile.TarError, ReleaseError):
        if owned:
            try:
                shutil.rmtree(root / 'retained')
            except OSError:
                raise ReleaseError(REFUSED, 2) from None
        raise ReleaseError(REFUSED, 2) from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
