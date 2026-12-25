# Part of Odoo. See LICENSE file for full copyright and licensing details.
import contextlib
import copy
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from odoo.tests import BaseCase, tagged

from odoo.addons.liwan_api.models import tenant_export_pack as pack

FILES = {
    'base/users.xlsx': b'PK users' * 40,
    'files/crm/leads/7/12_عقد الإيجار.pdf': 'نص العقد'.encode() * 30,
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

    def finish(self, build, state):
        while pack.run_step(build, state):
            pass

    def assert_complete(self, build, expected=None):
        with zipfile.ZipFile(build / pack.ZIP_NAME) as zipped:
            self.assertIsNone(zipped.testzip())
            self.assertEqual(sorted(zipped.namelist()), sorted(expected or FILES))
            self.assertEqual({name: zipped.read(name) for name in zipped.namelist()}, expected or FILES)

    def test_a_tree_is_packed_in_parts_of_limited_size(self):
        limit = 600
        with patch.object(pack, 'STEP_BYTES', limit):
            state = pack.plan(self.build)
            self.assertEqual((state['files'], state['bytes']), (len(FILES), sum(map(len, FILES.values()))))
            self.assertGreater(state['steps'], 2)
            before, steps, more = 0, 0, True
            while more:
                more = pack.run_step(self.build, state)
                steps += 1
                with zipfile.ZipFile(self.build / pack.ZIP_NAME) as zipped:
                    packed = sum(info.file_size for info in zipped.infolist())
                self.assertLessEqual(packed - before, max(limit, *map(len, FILES.values())))
                before = packed
        self.assertEqual((steps, state['part']), (state['steps'],) * 2)
        self.assert_complete(self.build)
        pack.delete_work(self.build)
        self.assertEqual([path.name for path in self.build.iterdir()], [pack.ZIP_NAME])

    def test_the_sources_of_a_part_are_deleted_by_the_next_step_only(self):
        with patch.object(pack, 'STEP_FILES', 3):
            state = pack.plan(self.build)
            committed = 0
            while pack.run_step(self.build, state):
                left = [name for name in FILES if (self.build / pack.TREE / name).is_file()]
                self.assertEqual(len(left), len(FILES) - committed)
                committed += 3
        self.assertGreater(committed, 3)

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
            state = pack.plan(self.build)
            more = True
            while more:
                committed = copy.deepcopy(state)

                def snapshot(committed=committed):
                    # The disk as a SIGKILL leaves it: what the process had not flushed is not in the copy.
                    left = self.base / f'killed_{len(killed)}'
                    shutil.copytree(self.build, left)
                    killed.append((committed, left))

                with self.at_every_line(snapshot):
                    more = pack.run_step(self.build, state)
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
            state = pack.plan(self.build)
            pack.run_step(self.build, state)
            zipped = self.build / pack.ZIP_NAME
            content = zipped.read_bytes()
            zipped.write_bytes(content[:state['offset'] - 1])
            with self.assertRaises(ValueError):
                pack.run_step(self.build, copy.deepcopy(state))
            zipped.write_bytes(content)
            (self.build / pack.TREE / 'manifest.json').unlink()
            with self.assertRaises(ValueError):
                self.finish(self.build, state)

    def test_an_entry_above_the_zip64_limit_is_zip64_and_a_small_one_is_not(self):
        with patch.object(zipfile, 'ZIP64_LIMIT', 300):
            self.finish(self.build, pack.plan(self.build))
        self.assert_complete(self.build)
        raw = (self.build / pack.ZIP_NAME).read_bytes()
        with zipfile.ZipFile(self.build / pack.ZIP_NAME) as zipped:
            for info in zipped.infolist():
                sizes = raw[info.header_offset + 18:info.header_offset + 26]
                self.assertEqual(sizes == b'\xff' * 8, info.file_size * 1.05 > 300, info.filename)

    def test_a_zip_above_four_gibibytes_is_zip64_and_stays_resumable(self):
        beyond = 2**32 + 7
        with patch.object(pack, 'STEP_FILES', 3):
            state = pack.plan(self.build)
            pack.run_step(self.build, state)
            with zipfile.ZipFile(self.build / pack.ZIP_NAME, 'a') as zipped:
                # A hole in the file: the next entries start above 4 GiB without 4 GiB of data on the disk.
                zipped.start_dir = beyond
                zipped.comment = b'moved'
            state['offset'] = beyond
            pack._keep_directory(self.build, state)
            self.finish(self.build, state)
        self.assertGreater((self.build / pack.ZIP_NAME).stat().st_size, beyond)
        with zipfile.ZipFile(self.build / pack.ZIP_NAME) as zipped:
            self.assertGreaterEqual(max(info.header_offset for info in zipped.infolist()), beyond)
        self.assert_complete(self.build)

    def test_a_file_larger_than_a_part_is_a_part_of_its_own(self):
        with patch.object(pack, 'STEP_BYTES', 1):
            state = pack.plan(self.build)
            self.assertGreaterEqual(state['steps'], len(FILES) - 1)
            self.finish(self.build, state)
        self.assert_complete(self.build)
