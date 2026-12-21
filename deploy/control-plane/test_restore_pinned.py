"""A control restore never substitutes another capture for an approved reference."""
import contextlib
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restore_control_plane
import test_restore_control_plane as fixtures

from deploy.backup import control_drill_report, recover
from deploy.backup.capture import CONTROL_PLANE_SOURCE, capture
from deploy.backup.reports import REPORT_DIR_ENV
from deploy.backup.snapshot import CaptureSource
from deploy.s3_client import FilesystemStore


class PinnedControlRestoreTest(fixtures.RestoreCase):
    def pin(self):
        return recover.select_pinned(FilesystemStore(self.bucket), self.keyring,
                                     source=CONTROL_PLANE_SOURCE, scope='liwan_control')

    def run_offsite(self, tools, *extra):
        stdout, stderr = io.StringIO(), io.StringIO()
        argv = ['restore', '--scratch-root', str(self.root / 'scratch'), '--target-db', 'liwan_control_scratch_x',
                '--psql', '/bin/psql', '--pg-restore', '/bin/pg_restore', *extra]
        with (mock.patch.object(restore_control_plane, 'build_store', return_value=FilesystemStore(self.bucket)),
              contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
            code = restore_control_plane.main(argv, runner=tools)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_verified_scratch_restore_has_exact_provenance_and_summary(self):
        pin = self.pin()
        reports = self.root / 'reports'
        reports.mkdir()
        with mock.patch.dict(os.environ, {REPORT_DIR_ENV: str(reports)}):
            code, stdout, _stderr = self.run_offsite(fixtures.ScriptedTools(), '--artifact-ref', json.dumps(pin.payload()))
        self.assertEqual(code, restore_control_plane.EXIT_OK)
        record = json.loads(stdout)
        self.assertEqual(record['artifact_key'], pin.ref.artifact_key)
        self.assertEqual(record['source_manifest_sha256'], pin.manifest_sha256)
        summary = json.loads((reports / 'control-plane.drill.json').read_text())
        self.assertIs(summary['verified'], True)
        self.assertEqual(set(summary), {'binding_sha256', 'finished_at', 'captured_at', 'verified',
                                       'elapsed_seconds', 'source', 'version'})

    def test_restore_does_not_grant_connect_if_target_oid_changes_after_restore(self):
        pin = self.pin()
        tools = fixtures.ScriptedTools()

        def changed_oid(argv, **kwargs):
            if any(str(argument).startswith('SELECT oid FROM pg_catalog.pg_database') for argument in argv):
                if not any(str(argument).startswith('CREATE DATABASE') for argument in argv):
                    return fixtures.Completed(stdout='23456\n')
            return tools(argv, **kwargs)

        code, _stdout, stderr = self.run_restore(changed_oid, '--artifact-ref', json.dumps(pin.payload()))
        self.assertEqual(code, restore_control_plane.EXIT_REFUSED)
        self.assertIn('restored control database identity changed', stderr)
        self.assertTrue(tools.calls_to('pg_restore'))
        self.assertFalse(tools.control_role_connect_granted)

    def test_replaced_reference_does_no_sql_and_reports_failed_attempt(self):
        pin = self.pin()
        store = FilesystemStore(self.bucket)
        original = store.get(pin.ref.manifest_key)
        store.delete(pin.ref.manifest_key)
        store.put(pin.ref.manifest_key, original + b'\n')
        reports = self.root / 'reports'
        reports.mkdir()
        tools = fixtures.ScriptedTools()
        with (mock.patch.dict(os.environ, {REPORT_DIR_ENV: str(reports)}),
              mock.patch.object(control_drill_report, 'alert_drill_failure') as alert):
            code, _stdout, _stderr = self.run_offsite(tools, '--artifact-ref', json.dumps(pin.payload()))
        self.assertEqual(code, restore_control_plane.EXIT_REFUSED)
        self.assertFalse(tools.calls_to('psql'))
        summary = json.loads((reports / 'control-plane.drill.json').read_text())
        self.assertIs(summary['verified'], False)
        alert.assert_called_once()

    def test_local_copy_does_not_publish_offsite_evidence(self):
        reports = self.root / 'reports'
        reports.mkdir()
        with mock.patch.dict(os.environ, {REPORT_DIR_ENV: str(reports)}):
            code, _stdout, _stderr = self.run_restore(fixtures.ScriptedTools())
        self.assertEqual(code, restore_control_plane.EXIT_OK)
        self.assertFalse(list(reports.iterdir()))

    def test_a_successful_offsite_restore_outside_rpo_publishes_failure(self):
        pin = self.pin()
        reports = self.root / 'reports'
        reports.mkdir()
        late = pin.ref.captured_at + timedelta(hours=2)
        with (mock.patch.dict(os.environ, {REPORT_DIR_ENV: str(reports)}),
              mock.patch.object(control_drill_report, 'as_utc', return_value=late),
              mock.patch.object(control_drill_report, 'alert_drill_failure') as alert):
            code, _stdout, _stderr = self.run_offsite(fixtures.ScriptedTools(), '--artifact-ref', json.dumps(pin.payload()))
        self.assertEqual(code, restore_control_plane.EXIT_OK)
        summary = json.loads((reports / 'control-plane.drill.json').read_text())
        self.assertIs(summary['verified'], False)
        alert.assert_called_once()

    def test_an_alternate_control_database_requires_the_trusted_scope(self):
        store = FilesystemStore(self.bucket)
        capture(store=store, tenant=CONTROL_PLANE_SOURCE, source=CaptureSource('control_scratch_a', None, self.root / 'pg_dump'),
                kind='daily', work_root=self.root / 'work', keyring=self.keyring, now=datetime.now(timezone.utc),
                runner=fixtures.ScriptedTools())
        pin = recover.select_pinned(store, self.keyring, source=CONTROL_PLANE_SOURCE, scope='control_scratch_a', kind='daily')
        wrong = fixtures.ScriptedTools()
        args = '--artifact-ref', json.dumps(pin.payload())
        code, _stdout, _stderr = self.run_restore(wrong, *args, scratch='wrong')
        self.assertEqual(code, restore_control_plane.EXIT_REFUSED)
        self.assertFalse(wrong.calls_to('psql'))
        code, _stdout, _stderr = self.run_restore(fixtures.ScriptedTools(), *args, '--source-db', 'control_scratch_a')
        self.assertEqual(code, restore_control_plane.EXIT_OK)
