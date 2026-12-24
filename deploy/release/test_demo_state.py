"""Tests for deploy/release/demo_state.py on real directories: nothing planted there is followed, and no other name is touched."""
from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deploy.release import demo_state

HEX = '0123456789ab'
DEMO = f'liwan_demo_{HEX}'
SEALED = 'liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16
BUILD = SEALED + '_build'
SNAPSHOT = json.dumps({'schemaVersion': 1, 'snapshotRevision': 3, 'targets': [
    {'host': f'demo-{HEX}.example.test', 'tenantId': f'demo_{HEX}', 'database': DEMO, 'filestore': DEMO, 'enabled': True,
     'registryRevision': 1}]})


class DirectoryCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / 'entries'
        self.directory.mkdir()

    def names(self) -> list[str]:
        return sorted(path.name for path in self.directory.iterdir())


class NameTests(unittest.TestCase):
    def test_only_a_live_demo_and_a_half_built_demo_template_are_ephemeral(self):
        self.assertTrue(demo_state.is_ephemeral(DEMO) and demo_state.is_ephemeral(BUILD))
        for name in (SEALED, 'liwan_demo_manual', f'{DEMO}c', f'{DEMO}\n', DEMO.upper(), 'liwan_demo_template_x_build',
                     'liwan_template_' + 'a' * 16 + '_' + 'b' * 16 + '_build', 'liwan_scratch_' + 'a' * 32, 'postgres', ''):
            with self.subTest(name=name):
                self.assertFalse(demo_state.is_ephemeral(name))


class RegistryTests(DirectoryCase):
    def setUp(self):
        super().setUp()
        self.registry = self.directory / 'registry.json'
        self.pending = self.directory / 'registry.json.pending'

    def test_a_target_a_pending_publication_or_unreadable_content_means_the_registry_is_in_use(self):
        self.assertFalse(demo_state.registry_in_use(self.root / 'absent'))
        self.assertFalse(demo_state.registry_in_use(self.directory))  # nothing was ever published
        self.registry.write_text(demo_state.EMPTY_SNAPSHOT)
        self.assertFalse(demo_state.registry_in_use(self.directory))
        self.registry.write_text(SNAPSHOT)
        self.assertTrue(demo_state.registry_in_use(self.directory))
        self.registry.write_text('{')
        self.assertTrue(demo_state.registry_in_use(self.directory))
        self.registry.write_text(demo_state.EMPTY_SNAPSHOT)
        self.pending.touch()
        self.assertTrue(demo_state.registry_in_use(self.directory))

    def test_a_planted_fifo_or_an_endless_file_is_refused_and_never_waited_for(self):
        os.mkfifo(self.registry)
        with self.assertRaises(demo_state.DemoRegistryError):
            demo_state.published_databases(self.registry)
        self.registry.unlink()
        self.registry.write_text(SNAPSHOT)
        self.assertEqual(demo_state.published_databases(self.registry), [DEMO])
        with mock.patch.object(demo_state, 'MAX_REGISTRY_BYTES', 10), self.assertRaises(demo_state.DemoRegistryError):
            demo_state.published_databases(self.registry)

    def test_the_reset_leaves_the_empty_snapshot_readable_by_the_containers_and_no_barrier(self):
        self.registry.write_text(SNAPSHOT)
        self.registry.chmod(0o600)
        self.pending.touch()
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        demo_state.reset_registry(self.directory)
        self.assertEqual(self.names(), ['registry.json'])
        self.assertEqual(json.loads(self.registry.read_text()), {'schemaVersion': 1, 'snapshotRevision': 0, 'targets': []})
        self.assertEqual(stat.S_IMODE(self.registry.stat().st_mode), 0o644)

    def test_the_barrier_goes_only_after_the_empty_snapshot_is_durable(self):
        self.registry.write_text(SNAPSHOT)
        self.pending.touch()
        steps = []
        real_sync, real_unlink = os.fsync, os.unlink

        def sync(descriptor):
            steps.append('sync directory' if stat.S_ISDIR(os.fstat(descriptor).st_mode) else 'sync file')
            real_sync(descriptor)

        def unlink(name, **options):
            steps.append(f'{name} with {self.registry.read_text().strip()}')
            real_unlink(name, **options)

        with mock.patch.object(demo_state.os, 'fsync', sync), mock.patch.object(demo_state.os, 'unlink', unlink):
            demo_state.reset_registry(self.directory)
        self.assertEqual(steps, ['sync file', 'sync directory', f'registry.json.pending with {demo_state.EMPTY_SNAPSHOT.strip()}',
                                 'sync directory'])

    def test_a_reset_that_fails_keeps_the_barrier_and_leaves_no_temporary_file(self):
        self.registry.write_text(SNAPSHOT)
        self.pending.touch()
        with mock.patch.object(demo_state.os, 'rename', side_effect=OSError('disk')), self.assertRaises(OSError):
            demo_state.reset_registry(self.directory)
        self.assertEqual(self.names(), ['registry.json', 'registry.json.pending'])
        self.assertEqual(self.registry.read_text(), SNAPSHOT)

    def test_a_linked_directory_is_neither_read_nor_reset(self):
        self.registry.write_text(SNAPSHOT)
        link = self.root / 'link'
        link.symlink_to(self.directory)
        with self.assertRaises(demo_state.DemoRegistryError):
            demo_state.published_databases(link / 'registry.json')
        with self.assertRaises(OSError):
            demo_state.reset_registry(link)
        self.assertEqual(self.registry.read_text(), SNAPSHOT)


class RemoveFilesTests(DirectoryCase):
    def test_only_the_entries_of_an_ephemeral_database_go(self):
        ours = [DEMO, BUILD, f'{DEMO}.deleting-0b0c', f'{DEMO}.json', f'{BUILD}.json.tmp']
        others = [SEALED, f'{SEALED}.json', 'liwan_demo_manual', f'{DEMO}c', f'x{DEMO}', 'liwan_scratch_' + 'a' * 32, 'tenant.json']
        for name in ours + others:
            if name.endswith(('.json', '.tmp')):
                (self.directory / name).touch()
            else:
                (self.directory / name / 'ab').mkdir(parents=True)
        self.assertEqual(demo_state.remove_files(self.directory), (sorted(ours), []))
        self.assertEqual(self.names(), sorted(others))
        self.assertEqual(demo_state.remove_files(self.root / 'absent'), ([], []))

    def test_a_link_is_unlinked_and_its_target_kept(self):
        victim = self.root / 'victim'
        victim.mkdir()
        (victim / 'file').touch()
        (self.directory / DEMO).symlink_to(victim)
        self.assertEqual(demo_state.remove_files(self.directory), ([DEMO], []))
        self.assertTrue((victim / 'file').exists())
        link = self.root / 'link'
        link.symlink_to(self.directory)
        with self.assertRaises(OSError):
            demo_state.remove_files(link)

    def test_an_entry_that_cannot_be_removed_is_reported_and_the_others_still_go(self):
        (self.directory / BUILD).mkdir()
        (self.directory / f'{DEMO}.json').touch()
        with mock.patch.object(demo_state.shutil, 'rmtree', side_effect=OSError('busy')):
            self.assertEqual(demo_state.remove_files(self.directory), ([f'{DEMO}.json'], [BUILD]))


if __name__ == '__main__':
    unittest.main()
