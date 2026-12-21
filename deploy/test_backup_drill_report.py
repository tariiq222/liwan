# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Tenant drill evidence across the real atomic reporting boundary, with no database or network."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from deploy import alerts
from deploy.backup import drill_report, reports
from deploy.backup.errors import BackupError

TENANT = 'alias-a'
BINDING = {'database': 'bound_db', 'filestore': 'bound_db', 'retired': False}
NOW = datetime(2026, 12, 20, 8, 30, tzinfo=timezone.utc)
STARTED = NOW + timedelta(seconds=1)
OBSERVED_FINISH = NOW + timedelta(seconds=17)
CAPTURED = NOW - timedelta(minutes=15)
DIGEST = hashlib.sha256(b'alias-a\nbound_db\nbound_db').hexdigest()


def record(**overrides):
    return {
        'schema_version': 1, 'tenant': TENANT, 'started_at': STARTED.isoformat(),
        'finished_at': (STARTED + timedelta(seconds=10)).isoformat(),
        'elapsed_seconds': 10.0, 'artifact_captured_at': CAPTURED.isoformat(),
        'artifact_key': f'{TENANT}/hourly/2026-12-20T081500Z/artifact.tar.enc',
        'source_manifest_sha256': '1' * 64,
        'restore_verified': True, 'rpo_ok': True, 'rto_ok': True,
        'target_db': 'scratch_private', 'not_covered': ['internal reasoning'],
        **overrides,
    }


class TestTenantDrillReport(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.evidence = self.directory / f'{TENANT}.drill.json'
        self.env = {reports.REPORT_DIR_ENV: str(self.directory)}

    def attempt(self, execute, *, binding=None):
        calls = []

        def dispatch(argv, *, env):
            self.assertEqual(env, self.env)
            calls.append(argv)
            return 0

        with mock.patch.object(drill_report, '_now', side_effect=[NOW, OBSERVED_FINISH]), \
                mock.patch.object(drill_report.alerts, 'main', side_effect=dispatch), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            try:
                result = drill_report.report_drill(TENANT, execute, binding or (lambda _tenant: BINDING), environ=self.env)
            finally:
                self.calls, self.stderr = calls, stderr.getvalue()
        return result

    def test_verified_offsite_tenant_report_binds_the_exact_record_without_alerting(self):
        restore = record()
        seen = []

        def execute(binding):
            seen.append(binding)
            return restore

        self.assertIs(self.attempt(execute), restore)
        self.assertEqual(seen, [BINDING])
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(self.evidence.read_text(encoding='utf-8')), {
            'version': 1, 'source': TENANT, 'binding_sha256': DIGEST, 'finished_at': '2026-12-20T08:30:17Z',
            'captured_at': '2026-12-20T08:15:00Z', 'verified': True, 'elapsed_seconds': 10,
        })

    def test_raised_failure_replaces_stale_success_and_alerts_without_leaking_error(self):
        self.evidence.write_text('{"verified": true}', encoding='utf-8')
        original = BackupError('private-provider-url; password=secret')

        def execute(_binding):
            self.assertFalse(self.evidence.exists(), 'a terminated process must not leave old success displayed')
            raise original

        with self.assertRaises(BackupError) as caught:
            self.attempt(execute)
        self.assertIs(caught.exception, original)
        self.assertEqual(json.loads(self.evidence.read_text(encoding='utf-8')), {
            'version': 1, 'source': TENANT, 'binding_sha256': DIGEST, 'finished_at': '2026-12-20T08:30:17Z',
            'captured_at': None, 'verified': False, 'elapsed_seconds': None,
        })
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][:3], ['restore_drill_failed', '--database', TENANT])
        self.assertNotIn('secret', str(self.calls) + self.stderr)

    def test_non_verified_restore_reports_the_copy_and_one_alert(self):
        restore = record(restore_verified=False, rto_ok=False)
        self.assertIs(self.attempt(lambda _binding: restore), restore)
        evidence = json.loads(self.evidence.read_text(encoding='utf-8'))
        self.assertEqual((evidence['verified'], evidence['captured_at']), (False, '2026-12-20T08:15:00Z'))
        self.assertEqual([argv[0] for argv in self.calls], ['restore_drill_failed'])

    def test_alert_delivery_keeps_stdout_a_single_drill_record(self):
        restore = record(restore_verified=False, rto_ok=False)
        for error in (None, alerts.DeliveryError('relay unavailable')):
            with self.subTest(error=error):
                relay = mock.Mock(channel='email')
                relay.send.side_effect = error
                with mock.patch.object(drill_report, '_now', side_effect=[NOW, OBSERVED_FINISH]), \
                        mock.patch.object(alerts.AlertConfig, 'build_notifier_set',
                                          return_value=alerts.NotifierSet((relay,))), \
                        contextlib.redirect_stdout(io.StringIO()) as stdout, \
                        contextlib.redirect_stderr(io.StringIO()) as stderr:
                    result = drill_report.report_drill(TENANT, lambda _binding: restore, lambda _tenant: BINDING,
                                                       environ=self.env)
                    print(json.dumps(result))  # the calling CLI writes the record after the wrapper returns
                self.assertEqual(relay.send.call_count, 1)
                self.assertEqual(json.loads(stdout.getvalue()), restore)
                self.assertEqual('alert was not delivered' in stderr.getvalue(), error is not None)

    def test_foreign_candidates_and_bad_record_identity_cannot_claim_offsite_proof(self):
        invalid_records = (
            record(tenant='wrong-source'),
            record(artifact_key=f'{TENANT}/candidate/2026-12-20T081500Z/artifact.tar.enc'),
            record(artifact_key=f'{TENANT}/daily/2026-12-20T080000Z/artifact.tar.enc'),
            record(artifact_key='/local/restore/file'),
            record(source_manifest_sha256='bad'),
            record(finished_at='2099-12-20T08:30:10+00:00'),
        )
        for invalid in invalid_records:
            with self.subTest(invalid=invalid):
                self.attempt(lambda _binding: invalid)
                evidence = json.loads(self.evidence.read_text(encoding='utf-8'))
                self.assertEqual((evidence['verified'], evidence['captured_at'], evidence['elapsed_seconds']), (False, None, None))
                self.assertEqual([argv[0] for argv in self.calls], ['restore_drill_failed'])

    def test_rebound_tenant_never_gets_verified_result_from_old_binding(self):
        reads = iter((BINDING, {'database': 'moved', 'filestore': 'moved', 'retired': False}))
        seen = []

        def execute(binding):
            seen.append(binding)
            return record()

        self.attempt(execute, binding=lambda _tenant: next(reads))
        self.assertEqual(seen, [BINDING])
        evidence = json.loads(self.evidence.read_text(encoding='utf-8'))
        self.assertEqual((evidence['verified'], evidence['binding_sha256']), (False, DIGEST))
        self.assertEqual([argv[0] for argv in self.calls], ['restore_drill_failed'])

    def test_retired_source_prevents_restore_and_removes_previous_green_report(self):
        self.evidence.write_text('{"verified": true}', encoding='utf-8')
        with self.assertRaises(BackupError):
            self.attempt(lambda _binding: self.fail('retired drill reached execute'),
                         binding=lambda _tenant: {**BINDING, 'retired': True})
        self.assertFalse(self.evidence.exists())
        self.assertEqual(self.calls, [
            ['restore_drill_failed', '--database', TENANT, '--reason', drill_report.REASON_BINDING],
        ])

    def test_binding_is_checked_after_a_raised_restore_failure(self):
        reads = []
        original = BackupError('private restore error')

        def resolve(tenant):
            reads.append(tenant)
            return BINDING if len(reads) == 1 else {**BINDING, 'retired': True}

        def execute(_binding):
            raise original

        with self.assertRaises(BackupError) as caught:
            self.attempt(execute, binding=resolve)
        self.assertIs(caught.exception, original)
        self.assertEqual(reads, [TENANT, TENANT])
        evidence = json.loads(self.evidence.read_text(encoding='utf-8'))
        self.assertEqual((evidence['verified'], evidence['binding_sha256']), (False, DIGEST))

    def test_delivery_failure_does_not_mask_the_original_restore_error(self):
        original = BackupError('private restore error')

        def execute(_binding):
            raise original

        with mock.patch.object(drill_report, '_now', side_effect=[NOW, OBSERVED_FINISH]), \
                mock.patch.object(drill_report.alerts, 'main', side_effect=RuntimeError('private alert error')), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(BackupError) as caught:
                drill_report.report_drill(TENANT, execute, lambda _tenant: BINDING, environ=self.env)
        self.assertIs(caught.exception, original)
        self.assertNotIn('private', stderr.getvalue())
        self.assertIn('not delivered', stderr.getvalue())
        self.assertFalse(json.loads(self.evidence.read_text(encoding='utf-8'))['verified'])

    def test_later_same_source_drill_waits_for_publication_without_blocking_other_tenants(self):
        rechecking = threading.Event()
        release_recheck = threading.Event()
        second_started = threading.Event()
        second_executed = threading.Event()
        reads = 0

        def binding(_tenant):
            nonlocal reads
            reads += 1
            if reads == 2:
                rechecking.set()
                if not release_recheck.wait(3):
                    raise AssertionError('first drill stuck in binding recheck')
            return BINDING

        def fresh(source, *, verified):
            instant = datetime.now(timezone.utc)
            captured = instant - timedelta(minutes=2)
            stamp = captured.strftime('%Y-%m-%dT%H%M%SZ')
            return record(tenant=source, started_at=instant.isoformat(), finished_at=instant.isoformat(),
                          artifact_captured_at=captured.isoformat(),
                          artifact_key=f'{source}/hourly/{stamp}/artifact.tar.enc',
                          elapsed_seconds=0, restore_verified=verified)

        def second():
            second_started.set()

            def execute(_binding):
                second_executed.set()
                return fresh(TENANT, verified=False)

            return drill_report.report_drill(TENANT, execute, lambda _: BINDING, environ=self.env)

        with mock.patch.object(drill_report, 'alert_drill_failure'), ThreadPoolExecutor(3) as pool:
            first = pool.submit(drill_report.report_drill, TENANT, lambda _: fresh(TENANT, verified=True),
                                binding, environ=self.env)
            try:
                self.assertTrue(rechecking.wait(3))
                later = pool.submit(second)
                self.assertTrue(second_started.wait(3))
                other = pool.submit(drill_report.report_drill, 'another', lambda _: fresh('another', verified=True),
                                    lambda _: BINDING, environ=self.env)
                self.assertTrue(other.result(timeout=3)['restore_verified'])
                self.assertTrue(json.loads((self.directory / 'another.drill.json').read_text())['verified'])
                self.assertFalse(second_executed.wait(0.1), 'a later report could overtake the paused publication')
            finally:
                release_recheck.set()
            self.assertTrue(first.result(timeout=3)['restore_verified'])
            self.assertFalse(later.result(timeout=3)['restore_verified'])
        self.assertFalse(json.loads(self.evidence.read_text())['verified'])

    def test_evidence_write_failed_does_not_convert_success_to_a_restore_failure(self):
        self.evidence.write_text('{"verified": true}', encoding='utf-8')
        outcome = record()

        def fail_write(*_args, **_kwargs):
            raise OSError('unsanitized storage error')

        with mock.patch.object(reports, 'write_drill_report', side_effect=fail_write):
            self.assertIs(self.attempt(lambda _binding: outcome), outcome)
        self.assertFalse(self.evidence.exists())
        self.assertEqual([argv[0] for argv in self.calls], ['restore_drill_failed'])
        self.assertNotIn('unsanitized', self.stderr)
