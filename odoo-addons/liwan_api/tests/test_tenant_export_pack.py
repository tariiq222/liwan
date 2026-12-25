# Part of Odoo. See LICENSE file for full copyright and licensing details.
import contextlib
import copy
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from odoo.tests import BaseCase, tagged

from odoo.addons.liwan_api.models import tenant_export_pack as pack
from odoo.addons.liwan_api.models.tenant_export_archive import exported_files

FILES = {
    'base/users.xlsx': b'PK users' * 40,
    'files/crm/leads/7/12_عقد الإيجار.pdf': 'نص العقد'.encode() * 30,
    'files/crm/leads/7-a/1_dash.txt': b'dash',
    'files/crm/leads/7/9_ملاحظات.txt': 'ملاحظة '.encode() * 50,
    'files/crm/leads/70/3_empty.txt': b'',
    'files/crm/leads/8/1_notes.txt': b'notes ' * 60,
    'manifest.json': b'{"tenant": 1}',
    'overflow/crm/leads/7_note.txt': b'long ' * 80,
}
TEMPORARY = 'files/crm/leads/8/2_half.txt.part~'


@tagged('post_install', '-at_install', 'liwan')
class TestTenantExportPack(BaseCase):

    def setUp(self):
        super().setUp()
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.build = self.base / 'build'
        for name, content in {**FILES, TEMPORARY: b'half'}.items():
            path = self.build / pack.TREE / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def plan(self):
        state = pack.new_state()
        while pack.run_plan_step(self.build, state):
            pass
        return state

    def step(self, build, state):
        pack.delete_packed(build, state)
        return pack.run_step(build, state)

    def finish(self, build, state):
        while self.step(build, state):
            pass

    def assert_complete(self, build, expected=None):
        with zipfile.ZipFile(build / pack.ZIP_NAME) as zipped:
            self.assertIsNone(zipped.testzip())
            self.assertEqual(sorted(zipped.namelist()), sorted(expected or FILES))
            self.assertEqual({name: zipped.read(name) for name in zipped.namelist()}, expected or FILES)

    def test_a_tree_is_packed_in_parts_of_limited_size(self):
        limit = 600
        with patch.object(pack, 'STEP_BYTES', limit):
            state = self.plan()
            self.assertEqual((state['files'], state['bytes']), (len(FILES), sum(map(len, FILES.values()))))
            self.assertGreater(state['steps'], 2)
            before, steps, more = 0, 0, True
            while more:
                needed = pack.needed_bytes(state)
                more = self.step(self.build, state)
                steps += 1
                packed = state['packed_bytes']
                self.assertLessEqual(packed - before, max(limit, *map(len, FILES.values())))
                self.assertLessEqual(needed, limit + state['directory'])
                before = packed
        self.assertEqual(pack.needed_bytes(state), state['directory'])
        self.assertEqual((steps, state['part']), (state['steps'],) * 2)
        self.assert_complete(self.build)
        pack.delete_work(self.build)
        self.assertEqual([path.name for path in self.build.iterdir()], [pack.ZIP_NAME])

    def test_a_plan_made_in_several_steps_is_the_plan_made_in_one(self):
        copied = [len(content) for name, content in FILES.items() if name.startswith('files/')]
        for limit in (2, 3, 100):
            with self.subTest(limit=limit), patch.object(pack, 'STEP_FILES', limit):
                whole = self.plan()
                with patch.object(pack, 'PLAN_FILES', 1):
                    self.assertTrue(pack.run_plan_step(self.build, state := pack.new_state()))
                    self.assertEqual((state['steps'], state['planned']), (1, False))
                    while pack.run_plan_step(self.build, state):
                        pass
                self.assertEqual(state, whole)
                self.assertTrue(whole['planned'])
                self.assertEqual((whole['copied_files'], whole['copied_bytes']), (len(copied), sum(copied)))

    def test_a_walk_continues_after_any_file(self):
        tree = self.build / pack.TREE
        names = [path.relative_to(tree).as_posix() for path, _size in exported_files(tree)]
        self.assertEqual(names, sorted(FILES))
        for index, name in enumerate(names):
            self.assertEqual([path.relative_to(tree).as_posix() for path, _size in exported_files(tree, name)], names[index + 1:])

    def test_the_sources_of_a_part_are_deleted_before_the_next_step_only(self):
        with patch.object(pack, 'STEP_FILES', 3):
            state = self.plan()
            committed = 0
            while self.step(self.build, state):
                left = [name for name in FILES if (self.build / pack.TREE / name).is_file()]
                self.assertEqual(len(left), len(FILES) - committed)
                committed += 3
        self.assertGreater(committed, 3)

    def test_a_step_reads_only_the_end_of_what_is_packed(self):
        """The records of the earlier parts stay in their file: a step appends to it and never loads it."""
        with patch.object(pack, 'STEP_FILES', 3):
            state = self.plan()
            self.step(self.build, state)
            kept = (self.build / pack.DIRECTORY).read_bytes()
            self.assertEqual(len(kept), state['directory'])
            with patch.object(zipfile.ZipFile, '_RealGetContents', side_effect=AssertionError('the packed entries were read')):
                self.step(self.build, state)
            self.assertTrue((self.build / pack.DIRECTORY).read_bytes().startswith(kept))
            self.assertEqual((self.build / pack.ZIP_NAME).stat().st_size, state['offset'], 'entries only until the last step')

    @contextlib.contextmanager
    def at_every_line(self, snapshot):
        """Call ``snapshot`` before every line that the packing module runs, as if the process died there."""
        def local(_frame, event, _arg):
            if event == 'line':
                sys.settrace(None)
                snapshot()
                sys.settrace(trace)
            return local

        def trace(frame, _event, _arg):
            return local if frame.f_code.co_filename == pack.__file__ else None

        previous = sys.gettrace()
        sys.settrace(trace)
        try:
            yield
        finally:
            sys.settrace(previous)

    def test_a_kill_at_every_point_of_every_step_then_a_retry_gives_the_complete_zip(self):
        killed = []
        with patch.object(pack, 'STEP_FILES', 3), patch.object(pack, 'CHUNK', 64):
            state = self.plan()
            more = True
            while more:
                committed = copy.deepcopy(state)

                def snapshot(committed=committed):
                    # The disk as a SIGKILL leaves it: what the process had not flushed is not in the copy.
                    left = self.base / f'killed_{len(killed)}'
                    shutil.copytree(self.build, left)
                    killed.append((committed, left))

                with self.at_every_line(snapshot):
                    more = self.step(self.build, state)
            self.assertEqual({committed['part'] for committed, _left in killed}, set(range(state['steps'])))
            self.assertGreater(len(killed), 100)
            for index, (committed, left) in enumerate(killed):
                with self.subTest(part=committed['part'], point=index):
                    self.finish(left, copy.deepcopy(committed))
                    self.assert_complete(left)
                shutil.rmtree(left)
        self.assert_complete(self.build)

    def test_a_cut_zip_or_a_lost_source_is_an_error_not_a_short_zip(self):
        with patch.object(pack, 'STEP_FILES', 3):
            state = self.plan()
            self.step(self.build, state)
            for name in (pack.ZIP_NAME, pack.DIRECTORY):
                path = self.build / name
                content = path.read_bytes()
                path.write_bytes(content[:-1])
                with self.assertRaises(ValueError):
                    self.step(self.build, copy.deepcopy(state))
                path.write_bytes(content)
            (self.build / pack.TREE / 'manifest.json').unlink()
            with self.assertRaises(ValueError):
                self.finish(self.build, state)

    def test_a_file_added_after_the_plan_never_takes_the_place_of_a_planned_one(self):
        tree = self.build / pack.TREE
        shutil.rmtree(tree)
        tree.mkdir()
        for name in ('a.txt', 'c.txt'):
            (tree / name).write_bytes(b'same size')
        with patch.object(pack, 'STEP_FILES', 1):
            state = self.plan()
            (tree / 'b.txt').write_bytes(b'same size')
            self.assertTrue(self.step(self.build, state))
            with self.assertRaises(ValueError):
                self.step(self.build, state)

    def test_an_entry_above_the_zip64_limit_is_zip64_and_a_small_one_is_not(self):
        with patch.object(zipfile, 'ZIP64_LIMIT', 300):
            self.finish(self.build, self.plan())
        self.assert_complete(self.build)
        raw = (self.build / pack.ZIP_NAME).read_bytes()
        with zipfile.ZipFile(self.build / pack.ZIP_NAME) as zipped:
            for info in zipped.infolist():
                sizes = raw[info.header_offset + 18:info.header_offset + 26]
                self.assertEqual(sizes == b'\xff' * 8, info.file_size * 1.05 > 300, info.filename)

    def test_a_zip_above_four_gibibytes_is_zip64_and_stays_resumable(self):
        beyond = 2**32 + 7
        with patch.object(pack, 'STEP_FILES', 3):
            state = self.plan()
            self.step(self.build, state)
            # A hole in the file: the next entries start above 4 GiB without 4 GiB of data on the disk.
            os.truncate(self.build / pack.ZIP_NAME, beyond)
            state['offset'] = beyond
            self.finish(self.build, state)
        self.assertGreater((self.build / pack.ZIP_NAME).stat().st_size, beyond)
        with zipfile.ZipFile(self.build / pack.ZIP_NAME) as zipped:
            self.assertGreaterEqual(max(info.header_offset for info in zipped.infolist()), beyond)
        self.assert_complete(self.build)

    def test_a_zip_with_more_entries_than_the_plain_end_record_counts_is_zip64(self):
        with patch.object(pack, 'MAX_COUNT', 3), patch.object(pack, 'STEP_FILES', 3):
            self.finish(self.build, self.plan())
        self.assertIn(b'PK\x06\x06', (self.build / pack.ZIP_NAME).read_bytes()[-98:])
        self.assert_complete(self.build)

    def test_a_file_larger_than_a_part_is_a_part_of_its_own(self):
        with patch.object(pack, 'STEP_BYTES', 1):
            state = self.plan()
            self.assertGreaterEqual(state['steps'], len(FILES) - 1)
            self.finish(self.build, state)
        self.assert_complete(self.build)
