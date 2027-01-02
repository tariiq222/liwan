"""Offline synthetic image archives; never contact Docker or a registry."""
import gzip
import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

from deploy.release.common import ReleaseError
from deploy.release.web_staging import _Layout


OLD = 'sha256:' + '1' * 64
NEW = 'sha256:' + '2' * 64
IMAGE = 'ghcr.io/tariiq222/liwan-web@sha256:' + '3' * 64
OLD_BUILD = '12345678-1234-1234-1234-123456789abc'
NEW_BUILD = 'abcdef12-1234-1234-1234-123456789abc'


def archive(files, extra=()):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w', format=tarfile.USTAR_FORMAT) as output:
        root = tarfile.TarInfo('public')
        root.type = tarfile.DIRTYPE
        output.addfile(root)
        for name, body in files.items():
            entry = tarfile.TarInfo('public/' + name)
            entry.size = len(body)
            output.addfile(entry, io.BytesIO(body))
        for entry, body in extra:
            output.addfile(entry, io.BytesIO(body))
    return stream.getvalue()


def public(build, name, body):
    return {'_nuxt/' + name: body,
            '_nuxt/builds/latest.json': json.dumps({'id': build}).encode(),
            '_nuxt/builds/meta/' + build + '.json': b'{}',
            'fonts/a.woff2': b'font', 'favicon.ico': b'icon', 'robots.txt': b'robots'}


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('deploy.release.web_slot_assets'),
                             'retained asset preparation is missing')
        self.subject = importlib.import_module('deploy.release.web_slot_assets')
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.base.chmod(0o700)
        self.layout = _Layout(root=self.base, owner=os.getuid())
        self.root = self.base / 'run'
        self.root.mkdir(mode=0o700)
        self.original = public(OLD_BUILD, 'old.abcdefgh.js', b'original')
        self.candidate = public(NEW_BUILD, 'new.ijklmnop.js', b'candidate')
        self.archives = {OLD: archive(self.original), NEW: archive(self.candidate)}
        self.containers, self.commands = {}, []
        self.delivery = {'images': {'linux/amd64': IMAGE}}
        self.counter = 0

    def docker(self, layout, args, *, maximum, deadline=None):
        self.assertIs(layout, self.layout)
        self.commands.append(args)
        if args[:2] == ['image', 'inspect']:
            return json.dumps({'id': args[-1], 'os': 'linux', 'arch': 'amd64', 'volumes': None}).encode()
        if args[0] == 'create':
            self.counter += 1
            identifier = str(self.counter) * 64
            name = args[args.index('--name') + 1]
            label = args[args.index('--label') + 1].split('=', 1)[1]
            self.containers[identifier] = {'id': identifier, 'image': args[-1], 'name': '/' + name,
                'state': 'created', 'running': False, 'label': label, 'mounts': []}
            return (identifier + '\n').encode()
        if args[0] == 'inspect':
            match = [v for k, v in self.containers.items() if args[-1] in (k, v['name'][1:])]
            return json.dumps(match[0]).encode() if match else b''
        if args[0] == 'cp':
            self.assertEqual(args[-1], '-')
            identifier, source = args[1].split(':', 1)
            self.assertEqual(source, '/app/.output/public')
            return self.archives[self.containers[identifier]['image']]
        if args[0] == 'rm':
            self.assertEqual(len(args), 2)
            del self.containers[args[1]]
            return b''
        raise AssertionError(args)

    def prepare(self):
        with patch.object(self.subject, '_docker', self.docker):
            return self.subject.prepare_assets(self.layout, self.delivery, OLD, NEW, self.root)

    def test_full_union_excludes_latest_static_and_fonts_and_pins_both_versions(self):
        report, original, candidate = self.prepare()
        retained = self.root / 'retained'
        self.assertEqual(sorted(str(p.relative_to(retained)) for p in retained.rglob('*') if p.is_file()),
            ['_nuxt/builds/meta/' + OLD_BUILD + '.json', '_nuxt/builds/meta/' + NEW_BUILD + '.json',
             '_nuxt/new.ijklmnop.js', '_nuxt/old.abcdefgh.js'])
        self.assertEqual((retained / '_nuxt/old.abcdefgh.js').read_bytes(), b'original')
        self.assertEqual(report['originalImageId'], OLD)
        self.assertEqual(report['candidateImage'], IMAGE)
        self.assertEqual(report['available']['/_nuxt/new.ijklmnop.js'], hashlib.sha256(b'candidate').hexdigest())
        self.assertEqual(original, {'asset': {'path': '/_nuxt/old.abcdefgh.js',
            'sha256': hashlib.sha256(b'original').hexdigest()},
            'generationSha256': hashlib.sha256(self.original['_nuxt/builds/latest.json']).hexdigest()})
        self.assertEqual(candidate['asset']['path'], '/_nuxt/new.ijklmnop.js')
        self.assertFalse(self.containers)
        self.assertFalse(any(cmd[0] in ('start', 'run', 'pull') for cmd in self.commands))

    def test_bad_archive_names_types_duplicates_and_collisions_never_publish(self):
        for name, kind in [('public/../escape', tarfile.REGTYPE), ('/public/escape', tarfile.REGTYPE),
                           ('public/link', tarfile.SYMTYPE), ('public/hard', tarfile.LNKTYPE),
                           ('public/fifo', tarfile.FIFOTYPE), ('public/_nuxt/old.abcdefgh.js', tarfile.REGTYPE),
                           ('public/_nuxt/old.abcdefgh.js/child', tarfile.REGTYPE)]:
            with self.subTest(name=name, kind=kind):
                entry = tarfile.TarInfo(name)
                entry.type, entry.size, entry.linkname = kind, 1 if kind == tarfile.REGTYPE else 0, 'outside'
                self.archives[OLD] = archive(self.original, [(entry, b'x')])
                with self.assertRaises(ReleaseError):
                    self.prepare()
                self.assertFalse((self.root / 'retained').exists())
                self.assertFalse(self.containers)

    def test_changed_static_fonts_unknown_scripts_and_hash_collision_refuse(self):
        for path, body in [('favicon.ico', b'changed'), ('fonts/a.woff2', b'changed'),
                           ('unknown.js', b'new'), ('_nuxt/old.abcdefgh.js', b'changed')]:
            with self.subTest(path=path):
                altered = dict(self.candidate, **{path: body})
                self.archives[NEW] = archive(altered)
                with self.assertRaises(ReleaseError): self.prepare()
                self.assertFalse((self.root / 'retained').exists())
                self.assertFalse(self.containers)

    def test_latest_generation_requires_distinct_complete_metadata_and_unique_json(self):
        for latest in [b'{}', b'{"id":"' + OLD_BUILD.encode() + b'"}',
                       b'{"id":"' + NEW_BUILD.encode() + b'","id":"' + NEW_BUILD.encode() + b'"}']:
            with self.subTest(latest=latest):
                self.archives[NEW] = archive(dict(self.candidate, **{'_nuxt/builds/latest.json': latest}))
                with self.assertRaises(ReleaseError): self.prepare()
                self.assertFalse((self.root / 'retained').exists())
                self.assertFalse(self.containers)

    def test_malformed_encoded_asset_and_oversized_archive_refuse(self):
        for changes in [{'_nuxt/new.ijklmnop.js.gz': gzip.compress(b'wrong')},
                        {'robots.txt.gz': b'not-gzip'}]:
            with self.subTest(changes=changes):
                self.archives[NEW] = archive(dict(self.candidate, **changes))
                with self.assertRaises(ReleaseError): self.prepare()
        self.archives[NEW] = archive(self.candidate)
        with patch.object(self.subject, 'MAX_ARCHIVE', 100):
            with self.assertRaises(ReleaseError): self.prepare()
        self.assertFalse(self.containers)

    def test_hidden_second_archive_and_trailing_bytes_cannot_escape_full_inventory(self):
        for tail in [archive({'hidden.js': b'not inventoried'}), b'not tar data']:
            with self.subTest(tail_size=len(tail)):
                self.archives[NEW] = archive(self.candidate) + tail
                with self.assertRaises(ReleaseError): self.prepare()
                self.assertFalse((self.root / 'retained').exists())
                self.assertFalse(self.containers)

    def test_public_files_remain_readable_under_private_service_umask(self):
        mask = os.umask(0o077)
        try:
            self.prepare()
        finally:
            os.umask(mask)
        retained = self.root / 'retained'
        self.assertEqual(retained.stat().st_mode & 0o777, 0o755)
        for path in retained.rglob('*'):
            self.assertEqual(path.stat().st_mode & 0o777, 0o755 if path.is_dir() else 0o644)

    def test_docker_image_without_volumes_field_uses_safe_index_lookup(self):
        original = self.docker
        def missing_field(layout, args, **kwargs):
            if args[:2] == ['image', 'inspect'] and '.Config.Volumes' in args[3]:
                raise ReleaseError('external_template_refused', 2)
            return original(layout, args, **kwargs)
        with patch.object(self.subject, '_docker', missing_field):
            self.subject.prepare_assets(self.layout, self.delivery, OLD, NEW, self.root)
        self.assertEqual((self.root / 'retained/_nuxt/old.abcdefgh.js').read_bytes(), b'original')

    def test_ambiguous_create_failure_cleans_only_owned_stopped_source(self):
        original = self.docker
        def fail_after_create(layout, args, **kwargs):
            raw = original(layout, args, **kwargs)
            if args[0] == 'create':
                raise ReleaseError('untrusted diagnostic /private/path', 2)
            return raw
        with patch.object(self.subject, '_docker', fail_after_create):
            with self.assertRaises(ReleaseError) as raised:
                self.subject.prepare_assets(self.layout, self.delivery, OLD, NEW, self.root)
        self.assertEqual(str(raised.exception), 'web_slot_assets_refused')
        self.assertFalse(self.containers)
        self.assertEqual([cmd[0] for cmd in self.commands], ['image', 'create', 'inspect', 'rm'])
        self.assertFalse((self.root / 'retained').exists())

    def test_binary_command_bounds_and_deadline_kill_without_inheriting_environment(self):
        for payload in (b'x' * 4096, None):
            with self.subTest(hanging=payload is None):
                reader, writer = os.pipe()
                class Process:
                    def __init__(this):
                        this.stdout = os.fdopen(reader, 'rb')
                        this.returncode = None
                        this.killed = False
                    def poll(this): return this.returncode
                    def kill(this):
                        this.killed = True
                        if payload is None: os.close(writer)
                    def wait(this, timeout):
                        this.returncode = 0
                        return 0
                process = Process()
                if payload is not None:
                    os.write(writer, payload)
                    os.close(writer)
                def launch(argv, **kwargs):
                    self.assertEqual(argv[:5], ['/usr/bin/docker', '--config', str(self.layout.docker_config),
                                               '--host', 'unix:///var/run/docker.sock'])
                    self.assertEqual(set(kwargs['env']), {'PATH', 'LC_ALL', 'DOCKER_CONFIG'})
                    return process
                with patch.object(self.subject.subprocess, 'Popen', launch):
                    with self.assertRaises(ReleaseError):
                        self.subject._docker(self.layout, ['cp', 'source:/app/.output/public', '-'],
                                             maximum=128, deadline=time.monotonic() + 0.02)
                self.assertTrue(process.killed)
                self.assertTrue(process.stdout.closed)

    def test_expired_deadline_refuses_before_source_or_publication(self):
        with patch.object(self.subject, '_docker', self.docker):
            with self.assertRaises(ReleaseError):
                self.subject.prepare_assets(self.layout, self.delivery, OLD, NEW, self.root,
                                             deadline=time.monotonic() - 1)
        self.assertFalse(self.commands)
        self.assertFalse((self.root / 'retained').exists())

    def test_root_must_be_private_empty_and_no_follow_before_docker(self):
        self.root.chmod(0o755)
        with self.assertRaises(ReleaseError): self.prepare()
        self.root.chmod(0o700)
        (self.root / 'existing').write_bytes(b'keep')
        with self.assertRaises(ReleaseError): self.prepare()
        self.assertEqual((self.root / 'existing').read_bytes(), b'keep')
        self.assertFalse(self.commands)


if __name__ == '__main__': unittest.main()
