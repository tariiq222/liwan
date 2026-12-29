"""Upgrade admission with fake commands only: no Docker, database, host or network."""
import json
import unittest

from deploy.release import release
from deploy.release import test_release as fixtures

NEW, OLD = fixtures.NEW, fixtures.OLD


class UpgradeAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.ReleaseTest(methodName='runTest')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.exec_ids = None
        self.schema = 'legacy'
        self.rows = []
        self.database_proof = {'existing': [], 'writers': False}
        self.container_id = '1' * 64
        self.guard_calls = []
        answer = self.case.runner.answer

        def fake(argv, stdin):
            if argv[:2] == ['docker', 'ps'] and '--no-trunc' in argv and '--filter' in argv:
                self.guard_calls.append(argv)
                return 0, self.container_id + '\n'
            if argv[:3] == ['docker', 'inspect', '--type=container']:
                self.guard_calls.append(argv)
                # The requested project's label is pinned by the fake listing.
                project = self.guard_calls[-2][self.guard_calls[-2].index('--filter') + 1].split('=', 2)[-1]
                return 0, json.dumps([{'Id': self.container_id, 'Config': {'Labels': {'com.docker.compose.project': project}},
                                       'ExecIDs': self.exec_ids}])
            if 'FOUNDING_UPGRADE_SCHEMA' in stdin:
                self.guard_calls.append(argv)
                return 0, self.schema
            if 'FOUNDING_UPGRADE_ROWS' in stdin:
                self.guard_calls.append(argv)
                return 0, json.dumps(self.rows)
            if 'FOUNDING_UPGRADE_DATABASES' in stdin:
                self.guard_calls.append(argv)
                return 0, json.dumps(self.database_proof)
            return answer(argv, stdin)

        self.case.runner.answer = fake

    @staticmethod
    def attempt():
        digest = 'a' * 64
        return {
            'onboarding': {'request_id': 'request', 'control_tenant_id': 'control', 'database_name': 'liwan_scratch_' + 'b' * 32,
                           'host': 'tenant.example.test', 'job_id': 'job', 'job_digest': digest,
                           'stage': 'queued', 'founding_sha256': 'c' * 64},
            'job': {'id': 'job', 'control_tenant_id': 'control', 'state': 'queued', 'attempt_id': None,
                    'fence': 0, 'payload_digest': digest, 'journal_present': False, 'receipt': None,
                    'payload': {'operation': 'provision', 'requestId': 'request', 'foundingSha256': 'c' * 64,
                                'binding': {'tenantId': 'tenant', 'database': 'liwan_scratch_' + 'b' * 32,
                                            'filestore': 'liwan_scratch_' + 'b' * 32, 'registryRevision': 1}}},
            'binding': {'control_tenant_id': 'control', 'tenant_id': 'tenant', 'database_name': 'liwan_scratch_' + 'b' * 32,
                        'filestore': 'liwan_scratch_' + 'b' * 32, 'host': 'tenant.example.test', 'registry_revision': 1},
            'execution': None,
        }

    def assert_refused(self, reason):
        self.assertEqual(self.case.main(), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused ' + reason)
        self.assertEqual(self.case.commands('-u'), [])
        self.assertEqual(self.case.served(), OLD)

    def test_an_orphan_compose_exec_blocks_before_any_backup_or_upgrade(self):
        self.exec_ids = ['orphan']
        self.assert_refused('founding_upgrade_unproven')
        self.assertEqual(self.case.commands('capture') + self.case.compose_stops(), [])

    def test_an_ambiguous_old_attempt_blocks_even_after_processes_disappear(self):
        row = self.attempt()
        row['job'].update(state='needs_intervention', attempt_id='attempt', fence=1, journal_present=True)
        self.rows = [row]
        self.assert_refused('founding_upgrade_unresolved')

    def test_a_never_started_job_requires_positive_target_absence(self):
        self.rows = [self.attempt()]
        self.database_proof['existing'] = [self.rows[0]['onboarding']['database_name']]
        self.assert_refused('founding_upgrade_unresolved')

    def test_a_never_started_job_with_an_absent_target_can_upgrade(self):
        self.rows = [self.attempt()]
        self.assertEqual(self.case.main(), release.EXIT_OK)
        self.assertEqual(self.case.served(), NEW)
        self.assertTrue(self.guard_calls)

    def test_a_target_database_writer_blocks_untouched_admission(self):
        self.rows = [self.attempt()]
        self.database_proof['writers'] = True
        self.assert_refused('founding_upgrade_unproven')

    def test_a_verified_original_delivery_remains_ordinary_service(self):
        row = self.attempt()
        row['onboarding']['stage'] = 'active'
        row['job'].update(state='verified', attempt_id='attempt', fence=1, journal_present=True,
                          receipt={'status': 'verified', 'payloadDigest': 'a' * 64, 'attemptId': 'attempt'})
        row['binding']['registry_revision'] = 3  # later ordinary lifecycle updates do not undo delivery
        self.rows = [row]
        self.assertEqual(self.case.main(), release.EXIT_OK)

    def test_a_delivered_label_without_the_matching_receipt_is_ambiguous(self):
        row = self.attempt()
        row['onboarding']['stage'] = 'active'
        row['job'].update(state='verified', attempt_id='attempt', fence=1,
                          receipt={'status': 'verified', 'payloadDigest': 'd' * 64, 'attemptId': 'attempt'})
        self.rows = [row]
        self.assert_refused('founding_upgrade_unresolved')

    def test_pre_founding_schema_and_pristine_deployments_do_not_need_reconciliation(self):
        self.schema = 'absent'
        self.assertEqual(self.case.main(), release.EXIT_OK)

    def test_resumed_preopen_phases_recheck_instead_of_trusting_old_admission(self):
        for phase in ('captured', 'stopping', 'snapshotted', 'opening'):
            with self.subTest(phase=phase):
                self.setUp()
                self.case.interrupted(phase)
                self.exec_ids = ['orphan']
                self.assertNotEqual(self.case.main(), release.EXIT_OK)
                self.assertIn('founding_upgrade_unproven', self.case.result())
                self.assertEqual(self.case.commands('-u'), [])

    def test_old_postopen_journals_cannot_grant_a_permit_without_admission(self):
        for phase in ('opened', 'committed', 'cleanup'):
            with self.subTest(phase=phase):
                self.setUp()
                self.case.interrupted(phase)
                journal = self.case.phase_record()
                journal.pop('foundingAdmissionVersion', None)
                release.write_json(self.case.state / 'run.json', journal)
                self.exec_ids = ['orphan']
                self.assertEqual(self.case.main(), release.EXIT_FAILED)
                self.assertIn('founding_upgrade_unproven', self.case.result())
                self.assertFalse(self.case.permit.exists())
                self.assertTrue(self.case.pool.marker.exists())

    def test_resumed_snapshotted_admission_runs_after_drain_with_every_database_held(self):
        self.case.interrupted('snapshotted')
        self.case.assert_all_lockable()
        answer = self.case.runner.answer
        fences = []

        def check_fence(argv, stdin):
            if 'FOUNDING_UPGRADE_SCHEMA' in stdin:
                fences.append((self.case.phase_record()['phase'], self.case.worker_running, self.case.permit.exists(),
                               self.case.held_by_the_release('tenant_one'), self.case.held_by_the_release('liwan_control')))
            return answer(argv, stdin)

        self.case.runner.answer = check_fence
        self.assertEqual(self.case.main(), release.EXIT_OK)
        self.assertEqual(fences, [('snapshotted', False, False, True, True), ('upgrading', False, False, True, True)])

    def test_rollback_is_available_despite_a_legacy_unresolved_attempt(self):
        self.case.interrupted('starting')
        self.exec_ids = ['orphan']
        self.assertEqual(self.case.main(), release.EXIT_FAILED)
        self.assertIn('rolled back interrupted', self.case.result())
        self.assertFalse(self.guard_calls)

    def test_a_new_tracked_attempt_has_its_own_closure_boundary(self):
        row = self.attempt()
        row['job'].update(state='needs_intervention', attempt_id='attempt', fence=2, journal_present=True)
        row['execution'] = {'job_id': 'job', 'request_id': 'request', 'control_tenant_id': 'control',
                            'attempt_id': 'attempt', 'fence': 2, 'payload_digest': 'a' * 64, 'founding_digest': 'c' * 64,
                            'database_name': row['onboarding']['database_name'], 'filestore': row['onboarding']['database_name'],
                            'host': 'tenant.example.test', 'state': 'closing'}
        self.rows = [row]
        self.schema = 'tracked'
        self.assertEqual(self.case.main(), release.EXIT_OK)

    def test_a_tracked_attempt_cannot_cover_a_different_generation(self):
        row = self.attempt()
        row['job'].update(state='needs_intervention', attempt_id='attempt', fence=2, journal_present=True)
        row['execution'] = {'job_id': 'job', 'request_id': 'request', 'control_tenant_id': 'control',
                            'attempt_id': 'earlier-attempt', 'fence': 1, 'payload_digest': 'a' * 64, 'founding_digest': 'c' * 64,
                            'database_name': row['onboarding']['database_name'], 'filestore': row['onboarding']['database_name'],
                            'host': 'tenant.example.test', 'state': 'closed'}
        self.rows = [row]
        self.schema = 'tracked'
        self.assert_refused('founding_upgrade_unresolved')

    def test_an_untouched_job_with_a_leftover_filestore_is_unresolved(self):
        self.rows = [self.attempt()]
        self.case.filestore(self.rows[0]['onboarding']['database_name']).mkdir()
        self.assert_refused('founding_upgrade_unresolved')

    def test_unknown_docker_or_database_answers_fail_closed(self):
        for bad in ('inspect-missing-execids', 'inspect-foreign-project', 'inspect-incomplete',
                    'list-failure', 'schema-unknown', 'rows-malformed', 'physical-malformed'):
            with self.subTest(answer=bad):
                self.setUp()
                self.rows = [self.attempt()]
                answer = self.case.runner.answer

                def broken(argv, stdin):
                    if bad.startswith('inspect-') and argv[:3] == ['docker', 'inspect', '--type=container']:
                        item = {'Id': self.container_id, 'Config': {'Labels': {'com.docker.compose.project': 'foreign'}}}
                        if bad == 'inspect-missing-execids':
                            listing = self.guard_calls[-1]
                            item['Config']['Labels']['com.docker.compose.project'] = listing[listing.index('--filter') + 1].split('=', 2)[-1]
                        elif bad == 'inspect-foreign-project':
                            item['ExecIDs'] = None
                        return 0, json.dumps([] if bad == 'inspect-incomplete' else [item])
                    if bad == 'list-failure' and argv[:2] == ['docker', 'ps'] and '--no-trunc' in argv:
                        return 1, 'cannot inspect daemon'
                    if bad == 'schema-unknown' and 'FOUNDING_UPGRADE_SCHEMA' in stdin:
                        return 0, ''
                    if bad == 'rows-malformed' and 'FOUNDING_UPGRADE_ROWS' in stdin:
                        return 0, '{}'
                    if bad == 'physical-malformed' and 'FOUNDING_UPGRADE_DATABASES' in stdin:
                        return 0, '{"writers":null}'
                    return answer(argv, stdin)

                self.case.runner.answer = broken
                self.assert_refused('founding_upgrade_unproven')

    def test_failed_final_admission_resumes_in_hold_without_an_automatic_database_swap(self):
        answer = self.case.runner.answer

        def orphan_after_snapshot(argv, stdin):
            if self.case.phase_record().get('phase') == 'upgrading':
                self.exec_ids = ['orphan']
            return answer(argv, stdin)

        self.case.runner.answer = orphan_after_snapshot
        self.assertEqual(self.case.main(), release.EXIT_FAILED)
        self.assertEqual(self.case.phase_record()['phase'], 'snapshotted')
        self.assertEqual(self.case.commands('-u') + self.case.renames(), [])
        self.assertFalse(self.case.permit.exists())
        self.assertEqual(self.case.main(), release.EXIT_FAILED)
        self.assertEqual(self.case.phase_record()['phase'], 'snapshotted')
        self.assertEqual(self.case.commands('-u') + self.case.renames(), [])

    def test_admission_has_one_deadline_and_does_not_retry_an_unknown_host(self):
        self.case.fake_clock()
        answer = self.case.runner.answer

        def exhaust(argv, stdin):
            if 'FOUNDING_UPGRADE_SCHEMA' in stdin:
                self.case.now += 31
            return answer(argv, stdin)

        self.case.runner.answer = exhaust
        self.assert_refused('founding_upgrade_unproven')
        self.assertEqual([call for call in self.guard_calls if call[:2] == ['docker', 'ps']], [])

    def test_a_pristine_first_deploy_runs_without_a_control_database_read(self):
        self.case.first_deploy()
        self.assertEqual(self.case.main(), release.EXIT_OK)
        self.assertEqual([call for call in self.guard_calls if 'psql' in call], [])

    def test_a_rebuild_cannot_use_the_pristine_first_deploy_exemption(self):
        self.case.interrupted('quiescing')
        journal = self.case.phase_record()
        journal.update(previous=None, mode='rebuild')
        release.write_json(self.case.state / 'run.json', journal)
        self.rows = [self.attempt()]
        self.rows[0]['job'].update(state='running', fence=1, attempt_id='attempt')
        self.assertEqual(self.case.main('rebuild', '--environment', 'staging', '--tag', 'release/19.0.1.0.7'), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused founding_upgrade_unresolved')
        self.assertEqual(self.case.commands('-u'), [])


if __name__ == '__main__':
    unittest.main()
