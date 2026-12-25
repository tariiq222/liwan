# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What ends a long stage, and what room a restore needs: real child processes, and disks that are only figures."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from deploy.alerts import DEFAULT_DISK_USAGE_PERCENT
from deploy.backup import watch
from deploy.backup.disk_space import STORAGE_RESERVE_BYTES, WAL_BYTES, Disk, require_restore_storage, space_for
from deploy.backup.errors import BackupError, StageCeilingError, StageStalledError, StorageInsufficientError

GIB = 1024 ** 3


class TestWatchedRun(unittest.TestCase):
    """A host client that writes one file is ended for standing still or for filling the disk, and leaves no process."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / 'out'

    def client(self, body: str) -> list[str]:
        """A stand-in for ``pg_dump``: the same name and the same flag, running ``body`` with its output in ``out``."""
        script = self.root / 'pg_dump'
        script.write_text(f'#!{sys.executable}\nimport os, sys, time\n'
                          f'open({str(self.root / "pid")!r}, "w").write(str(os.getpid()))\n'
                          f'out = open(sys.argv[2], "wb", buffering=0)\n{body}\n', encoding='utf-8')
        script.chmod(0o755)
        return [str(script), '-f', str(self.output)]

    def assert_ended(self) -> None:
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.root / 'pid').read_text()), 0)

    def test_a_client_that_stands_still_is_ended(self):
        with mock.patch.object(watch, 'STALL_SECONDS', 1.5), self.assertRaisesRegex(StageStalledError, '^artifact_stalled$'):
            watch.run(self.client('time.sleep(60)'), capture_output=True, text=True)
        self.assert_ended()

    def test_a_client_that_moves_outlasts_the_stall_limit_and_is_reported(self):
        reports = []
        watch.report_progress_to(lambda: reports.append(1))
        self.addCleanup(watch.report_progress_to, lambda: None)
        with mock.patch.object(watch, 'STALL_SECONDS', 1.5), mock.patch.object(watch, 'PROGRESS_SECONDS', 0):
            done = watch.run(self.client('for _ in range(12):\n    out.write(b"x"); time.sleep(0.2)\nprint("said"); sys.exit(3)'),
                             capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout, self.output.read_bytes()), (3, 'said\n', b'x' * 12))
        self.assertTrue(reports)

    def test_a_client_is_ended_before_it_fills_the_disk(self):
        usage, pid = shutil.disk_usage(self.root), self.root / 'pid'
        with mock.patch.object(watch.shutil, 'disk_usage', lambda _path: usage._replace(free=0) if pid.exists() and pid.read_text() else usage), \
                self.assertRaises(StorageInsufficientError):
            watch.run(self.client('time.sleep(60)'), capture_output=True, text=True)
        self.assert_ended()

    def test_a_stop_signal_ends_the_client_with_the_run(self):
        with mock.patch.object(watch, 'follow', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            watch.run(self.client('time.sleep(60)'))

    def test_any_other_command_is_plain_subprocess_run(self):
        done = watch.run([sys.executable, '-c', 'print(input())'], input='x', capture_output=True, text=True, check=False)
        self.assertEqual(done.stdout, 'x\n')


class TestCeiling(unittest.TestCase):
    """A job that moves too slowly to finish is ended at the time its size allows, wherever it is."""

    def setUp(self) -> None:
        for name, value in (('CEILING_FLOOR_SECONDS', 0.6), ('SLOWEST_BYTES_PER_SECOND', 10 * GIB), ('STALL_SECONDS', 60), ('PROGRESS_SECONDS', 0)):
            patcher = mock.patch.object(watch, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.reports = []
        watch.report_progress_to(lambda: self.reports.append(1))
        self.addCleanup(watch.report_progress_to, lambda: None)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_a_child_that_trickles_is_ended_at_the_ceiling(self):
        script = self.root / 'pg_dump'
        script.write_text(f'#!{sys.executable}\nimport sys, time\nout = open(sys.argv[2], "wb", buffering=0)\n'
                          'while True:\n    out.write(b"x"); time.sleep(0.05)\n', encoding='utf-8')
        script.chmod(0o755)
        started = time.monotonic()
        with self.assertRaisesRegex(StageCeilingError, '^stage_ceiling$'), watch.ceiling():
            watch.run([str(script), '-f', str(self.root / 'out')], capture_output=True, text=True)
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(self.reports)  # it moved all along: only the ceiling ended it

    def test_work_inside_the_process_and_a_wait_on_the_network_end_there_too(self):
        for job in (lambda: time.sleep(30), lambda: [hash(i) for i in iter(int, 1)]):
            with self.subTest(job=job), self.assertRaises(StageCeilingError), watch.ceiling():
                job()

    def test_the_size_of_the_workspace_extends_the_ceiling_and_a_smaller_one_never_shortens_it(self):
        with watch.ceiling():
            watch.cover(GIB)  # a tenth of a second more
            watch.cover(0)
            time.sleep(0.65)
        self.assertEqual(watch.ceiling_seconds(10 * GIB), 1.6)

    def test_no_size_carries_a_job_past_the_maximum(self):
        started = time.monotonic()
        with mock.patch.object(watch, 'MAXIMUM_JOB_SECONDS', 0.9), \
                self.assertRaisesRegex(StageCeilingError, '^stage_ceiling$'), watch.ceiling():
            watch.cover(1000 * GIB)  # its size alone would allow 100 seconds
            time.sleep(30)
        self.assertLess(time.monotonic() - started, 5)

    def test_only_bytes_moved_count_as_progress(self):
        until = time.process_time() + 0.3
        while time.process_time() < until:
            pass
        self.assertEqual(self.reports, [])
        watch.moved()
        self.assertEqual(self.reports, [1])

    def test_the_rate_is_documented_where_operators_read(self):
        self.assertIn('2 MiB', (Path(__file__).resolve().parent / 'OPERATIONS.md').read_text(encoding='utf-8'))


class TestMaximum(unittest.TestCase):
    """The real figures: the deletion of a workspace relies on no job living longer than a day."""

    def test_no_size_is_allowed_more_than_a_day(self):
        self.assertEqual(watch.MAXIMUM_JOB_SECONDS, 24 * 3600)
        for size in (0, GIB, 161 * GIB, 162 * GIB, 1024 * GIB, 10 ** 18):
            with self.subTest(size=size):
                self.assertLessEqual(watch.ceiling_seconds(size), 24 * 3600)
        self.assertEqual(watch.ceiling_seconds(162 * GIB), 24 * 3600)

    def test_a_size_below_the_maximum_keeps_its_own_ceiling(self):
        self.assertEqual(watch.ceiling_seconds(0), 3600)
        self.assertEqual(watch.ceiling_seconds(12 * GIB), 3600 + 6144)  # 2 hours and 42 minutes


class TestRestoreRoom(unittest.TestCase):
    """A workspace of 10 GiB of files and a 2 GiB database: what each disk must hold at its fullest."""

    MANIFEST = SimpleNamespace(plaintext_bytes=11 * GIB, contents_object_bytes=10 * GIB, contents_object_count=100, database_bytes=2 * GIB)
    ARTIFACT, FILES = space_for(11 * GIB, 100), space_for(10 * GIB, 100)
    TARGET = 2 * GIB + WAL_BYTES + FILES

    def fits(self, work_free: int, docker_free: int, *, shared: bool, fetched: bool = False, kept: bool = False) -> bool:
        work = Disk(1, 1000 * GIB, work_free)
        docker = Disk(1 if shared else 2, 1000 * GIB if shared else 500 * GIB, docker_free)
        try:
            require_restore_storage(work, docker, self.MANIFEST, fetched=fetched, kept=kept)
        except StorageInsufficientError:
            return False
        return True

    def assert_exact(self, needed: int, fits) -> None:
        self.assertTrue(fits(needed + STORAGE_RESERVE_BYTES))
        self.assertFalse(fits(needed + STORAGE_RESERVE_BYTES - 1))

    def test_one_disk_holds_the_artifact_the_tar_and_the_target_at_once(self):
        self.assert_exact(self.ARTIFACT + self.FILES + self.TARGET, lambda free: self.fits(free, free, shared=True))

    def test_two_disks_are_asked_apart(self):
        self.assert_exact(2 * self.ARTIFACT, lambda free: self.fits(free, 1000 * GIB, shared=False))
        self.assert_exact(self.TARGET, lambda free: self.fits(1000 * GIB, free, shared=False))

    def test_after_the_fetch_the_opened_artifact_is_not_asked_for_again(self):
        self.assert_exact(self.FILES + self.TARGET, lambda free: self.fits(free, free, shared=True, fetched=True))
        self.assert_exact(self.FILES, lambda free: self.fits(free, 1000 * GIB, shared=False, fetched=True))

    def test_a_kept_copy_leaves_the_docker_disk_below_its_alert_level(self):
        def level(total: int) -> int:
            return total * (100 - DEFAULT_DISK_USAGE_PERCENT) // 100 + self.TARGET

        for shared, fetched, free in ((False, False, level(500 * GIB)), (False, True, level(500 * GIB)), (True, False, level(1000 * GIB)),
                                      (True, True, level(1000 * GIB) - self.ARTIFACT)):  # the opened artifact is removed at the end
            with self.subTest(shared=shared, fetched=fetched):
                work_free = free if shared else 1000 * GIB
                self.assertFalse(self.fits(work_free, free, shared=shared, fetched=fetched, kept=True))
                self.assertTrue(self.fits(work_free + 1, free + 1, shared=shared, fetched=fetched, kept=True))
                self.assertTrue(self.fits(work_free, free, shared=shared, fetched=fetched))

    def test_a_kept_copy_needs_the_room_of_any_restore_as_well(self):
        self.assertFalse(self.fits(2 * self.ARTIFACT, 500 * GIB, shared=False, kept=True))

    def test_a_volume_with_a_device_of_its_own_on_the_same_file_system_is_the_same_disk(self):
        self.assertTrue(Disk(1, 1000 * GIB, 5).shared_with(Disk(9, 1000 * GIB, 5)))

    def test_an_answer_that_is_no_disk_is_refused(self):
        for figures in (None, [1, 2], [1, 2, -3], [1, 2, '3'], [1, 2, True]):
            with self.subTest(figures=figures), self.assertRaises(BackupError):
                Disk.from_figures(figures)


if __name__ == '__main__':
    unittest.main()
