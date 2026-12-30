"""Staging delivery must preserve trials; commands run only through ReleaseTest's fake host."""
import unittest

from deploy.release import test_release as fixtures


class StagingTrialsTest(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.ReleaseTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def trial_bytes(self):
        case = self.case
        roots = (case.root / 'control-state/demo-registry', case.root / 'control-state/classifications',
                 case.root / 'data/filestore')
        files = [path for root in roots for path in root.rglob('*')
                 if path.is_file() and not path.name.startswith('.liwan-copies-')]
        receipt = case.root / 'control-state/receipts.json'
        if receipt.exists():
            files.append(receipt)
        return {str(path.relative_to(case.root)): path.read_bytes() for path in files}

    def assert_trials_preserved(self, before):
        case = self.case
        self.assertEqual(self.trial_bytes(), before)
        self.assertEqual(case.commands('demo-drain'), [])
        self.assertFalse([sql for sql in case.sql if 'DROP DATABASE' in sql and 'liwan_demo_' in sql])
        self.assertEqual(case.compose_stops(), [])
        self.assertFalse(case.pool.marker.exists())
        self.assertEqual(case.served(), fixtures.OLD)
        self.assertTrue(case.worker_running)

    def assert_refused_before_effects(self, reason):
        case = self.case
        before, permit = self.trial_bytes(), case.permit.read_bytes()
        self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
        self.assertEqual(case.result(), f'refused {reason}')
        self.assert_trials_preserved(before)
        self.assertEqual(case.worker_mutations(), [])
        self.assertEqual(case.permit.read_bytes(), permit)

    def test_live_trial_refuses_before_fence_even_when_demo_drain_would_fail(self):
        case = self.case
        case.make_demos(case.DEMO)
        case.fail_demo_drain = True
        (case.root / 'control-state/receipts.json').write_bytes(b'{"receipt":"keep"}')
        self.assert_refused_before_effects('staging_trials_present')
        self.assertIn(case.DEMO, case.postgres.databases)

    def test_trial_inventory_missing_malformed_or_failed_refuses(self):
        case = self.case
        for inventory in ((0, ''), (0, '{}'), (0, '-1|0|0|0'), (0, '0|0|0'),
                          (0, '9' * 20 + '|0|0|0'), (1, 'unavailable'), (124, '')):
            with self.subTest(inventory=inventory):
                self.setUp()
                case = self.case
                case.trial_inventory = inventory
                self.assert_refused_before_effects('staging_trials_unknown')

    def test_trial_registry_missing_malformed_or_pending_refuses(self):
        case = self.case
        for state in ('missing', 'malformed', 'pending'):
            with self.subTest(state=state):
                self.setUp()
                case = self.case
                if state == 'missing':
                    case.demo_registry().unlink()
                elif state == 'malformed':
                    case.demo_registry().write_text('{broken')
                else:
                    case.demo_registry().with_name('registry.json.pending').touch()
                self.assert_refused_before_effects('staging_trials_unknown')

    def test_registry_only_trial_refuses(self):
        case = self.case
        case.make_demos(case.DEMO)
        case.postgres.databases.remove(case.DEMO)
        self.assert_refused_before_effects('staging_trials_present')

    def test_undropped_session_and_each_pending_sales_delivery_refuse(self):
        case = self.case
        for inventory in ('1|0|0|0', '0|1|0|0', '0|0|1|0', '0|0|0|1'):
            with self.subTest(inventory=inventory):
                self.setUp()
                case = self.case
                case.trial_inventory = (0, inventory)
                self.assert_refused_before_effects('staging_trials_present')

    def test_late_trial_after_first_observation_refuses_and_restores_worker(self):
        case = self.case
        before = []

        def register(argv, _stdin):
            if argv[:2] == ['systemctl', 'stop'] and not before:
                case.make_demos(case.DEMO)
                before.append(self.trial_bytes())
        case.on_command = register
        self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused staging_trials_present')
        self.assertEqual(len(before), 1)
        self.assert_trials_preserved(before[0])
        self.assertTrue(case.permit.exists())
        self.assertIn(case.DEMO, case.postgres.databases)
        self.assertFalse((case.state / 'failed.json').exists())  # natural trial expiry must not poison this candidate

    def test_resumed_trial_forward_refuses_without_advancing_or_stopping(self):
        case = self.case
        for phase in ('quiescing', 'captured', 'stopping', 'snapshotted', 'opening', 'committed', 'cleanup'):
            with self.subTest(phase=phase):
                self.setUp()
                case = self.case
                case.interrupted(phase)
                if phase in ('committed', 'cleanup'):
                    case.pool.maintenance.mkdir(exist_ok=True)
                    case.pool.marker.touch()  # recovery would stop the permitted worker and restart private services
                case.make_demos(case.DEMO)
                journal = (case.state / 'run.json').read_bytes()
                before = self.trial_bytes()
                permit = case.permit.read_bytes() if case.permit.exists() else None
                runtime = (case.worker_running, case.served(), case.pool.marker.exists())
                self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                self.assertEqual(case.result(), 'refused staging_trials_present')
                self.assertEqual(self.trial_bytes(), before)
                self.assertEqual((case.worker_running, case.served(), case.pool.marker.exists()), runtime)
                self.assertEqual(case.permit.read_bytes() if case.permit.exists() else None, permit)
                self.assertEqual(case.worker_mutations(), [])
                self.assertEqual(case.commands('demo-drain'), [])
                self.assertEqual(case.compose_stops(), [])
                self.assertEqual((case.state / 'run.json').read_bytes(), journal)

    def test_late_post_open_trial_does_not_strand_a_serving_commit_or_cleanup(self):
        for phase in ('committed', 'cleanup'):
            with self.subTest(phase=phase):
                self.setUp()
                case = self.case
                case.interrupted(phase)
                fixtures.release.write_json(case.permit, {'commit': fixtures.NEW, 'state': 'committed', 'at': fixtures.release.now()}, mode=0o644)
                case.reboot_worker()
                case.make_demos(case.DEMO)
                before, permit = self.trial_bytes(), case.permit.read_bytes()
                self.assertEqual(case.main(), fixtures.release.EXIT_OK)
                self.assertEqual(case.result(), f'committed {fixtures.NEW}')
                self.assertEqual(self.trial_bytes(), before)
                self.assertEqual(case.permit.read_bytes(), permit)
                self.assertTrue(case.worker_running)
                self.assertFalse(case.pool.marker.exists())
                self.assertEqual(case.commands('demo-drain'), [])
                self.assertFalse([call for call in case.worker_mutations() if call[1] == 'stop'])
                self.assertEqual(case.compose_stops(), [])
                self.assertIn(case.DEMO, case.postgres.databases)

    def test_trial_admitted_by_newly_permitted_worker_survives_fresh_cleanup(self):
        case = self.case
        admitted = []

        def admit(argv, _stdin):
            if argv[:2] == ['systemctl', 'start'] and not admitted:
                case.make_demos(case.DEMO)
                admitted.append({name: content for name, content in self.trial_bytes().items()
                                 if case.DEMO in name or 'demo-registry/' in name})
        case.on_command = admit
        self.assertEqual(case.main(), fixtures.release.EXIT_OK)
        self.assertEqual(case.result(), f'committed {fixtures.NEW}')
        self.assertEqual(len(admitted), 1)
        self.assertEqual({name: content for name, content in self.trial_bytes().items()
                          if case.DEMO in name or 'demo-registry/' in name}, admitted[0])
        self.assertTrue(case.worker_running)
        self.assertFalse(case.pool.marker.exists())
        self.assertEqual(case.commands('demo-drain'), [])
        self.assertIn(case.DEMO, case.postgres.databases)

    def test_trial_appearing_during_capture_refuses_before_maintenance_and_restores_worker(self):
        case = self.case
        before = []

        def admit(argv, _stdin):
            if 'capture' in argv and not before:
                case.make_demos(case.DEMO)
                before.append(self.trial_bytes())
        case.on_command = admit
        self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused staging_trials_present')
        self.assertEqual(len(before), 1)
        self.assert_trials_preserved(before[0])
        self.assertFalse((case.state / 'failed.json').exists())

    def test_empty_trial_inventory_allows_simulated_maintenance(self):
        case = self.case
        self.assertEqual(case.main(), fixtures.release.EXIT_OK)
        self.assertEqual(case.result(), f'committed {fixtures.NEW}')
        self.assertEqual(case.commands('demo-drain'), [])
        inventories = [(call, sql, timeout) for call, sql, timeout
                       in zip(case.runner.calls, case.runner.stdins, case.runner.timeouts)
                       if sql and 'STAGING_TRIAL_INVENTORY' in sql]
        self.assertTrue(inventories)
        for call, sql, timeout in inventories:
            self.assertEqual(call[call.index('-d') + 1], 'liwan_control')
            self.assertIn('-At', call)
            self.assertIn('-q', call)  # BEGIN/ROLLBACK command tags must not become malformed aggregate output
            self.assertIn('BEGIN READ ONLY;', sql)
            self.assertTrue(sql.endswith('ROLLBACK;\n'))
            self.assertIn("WHERE dropped_at IS NULL OR state IN ('provisioning','active')", sql)
            self.assertIn("WHERE intake_state='pending'", sql)
            self.assertIn("WHERE kind='demo.intake' AND status='pending'", sql)
            self.assertIn("WHERE kind='demo.quote' AND status='pending'", sql)
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, fixtures.release.CHECK_SCRIPT_TIMEOUT_SECONDS)

    def test_trial_cleanup_boundary_preserves_even_files_not_in_the_inventory(self):
        case = self.case
        case.make_demos(case.DEMO)
        case.postgres.databases.remove(case.DEMO)
        case.demo_registry().write_text(fixtures.demo_state.EMPTY_SNAPSHOT)
        before = self.trial_bytes()
        releaser = fixtures.release.Releaser('staging', fixtures.release.load_config(case.paths, 'staging'),
                                            case.paths, case.runner, lambda _: None, case.environ, case.machine)
        run = {'commit': fixtures.NEW, 'previous': {'commit': fixtures.OLD}, 'phase': 'quiescing'}
        releaser.drop_ephemeral_demos(run, case.paths.releases / fixtures.OLD)
        self.assert_trials_preserved(before)
        case.postgres.databases.add(case.DEMO)
        with self.assertRaises(fixtures.release.ReleaseError) as refused:
            releaser.drop_ephemeral_demos(run, case.paths.releases / fixtures.OLD)
        self.assertEqual(refused.exception.reason, 'staging_trials_present')
        self.assert_trials_preserved(before)

    def test_trial_appearing_during_forward_upgrade_survives_start_and_repeated_run(self):
        for canary, upgrade_fails in ((False, False), (True, False), (False, True)):
            with self.subTest(canary=canary, upgrade_fails=upgrade_fails):
                self.setUp()
                case = self.case
                if canary:
                    case.two_tenants()
                if upgrade_fails:
                    case.fail_upgrade_of = 'tenant_one'
                admitted = []

                def admit(argv, _stdin):
                    if '-u' in argv and not admitted:
                        case.make_demos(case.DEMO)
                        admitted.append({name: content for name, content in self.trial_bytes().items()
                                         if case.DEMO in name or 'demo-registry/' in name})
                case.on_command = admit
                self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                self.assertEqual(case.result(), 'refused staging_trials_present')
                self.assertEqual(len(admitted), 1)
                journal = (case.state / 'run.json').read_bytes()
                self.assertIn(case.phase_record()['phase'], ('upgrading', 'starting'))
                for _ in range(2):
                    self.assertIn(case.DEMO, case.postgres.databases)
                    self.assertEqual({name: content for name, content in self.trial_bytes().items()
                                      if case.DEMO in name or 'demo-registry/' in name}, admitted[0])
                    self.assertEqual(case.commands('demo-drain'), [])
                    self.assertFalse([sql for sql in case.sql if 'DROP DATABASE' in sql and case.DEMO in sql])
                    self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                    self.assertEqual((case.state / 'run.json').read_bytes(), journal)

    def test_failed_post_open_probe_cannot_interrupt_a_permitted_trial_on_repeated_run(self):
        for phase in ('committed', 'cleanup'):
            with self.subTest(phase=phase):
                self.setUp()
                case = self.case
                case.interrupted(phase)
                fixtures.release.write_json(case.permit, {'commit': fixtures.NEW, 'state': 'committed', 'at': fixtures.release.now()}, mode=0o644)
                case.reboot_worker()
                case.make_demos(case.DEMO)
                case.runner.tenant_request = lambda write=False: 502  # the prospect ingress probe fails; trial data is intact
                before, permit = self.trial_bytes(), case.permit.read_bytes()
                journal = (case.state / 'run.json').read_bytes()
                for _ in range(2):
                    self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                    self.assertEqual(case.result(), 'refused staging_trials_present')
                    self.assertEqual(self.trial_bytes(), before)
                    self.assertEqual(case.permit.read_bytes(), permit)
                    self.assertEqual((case.state / 'run.json').read_bytes(), journal)
                    self.assertTrue(case.worker_running)
                    self.assertFalse(case.pool.marker.exists())
                    self.assertEqual(case.worker_mutations(), [])
                    self.assertEqual(case.compose_stops(), [])

    def test_post_open_recovery_preserves_unknown_or_late_trial_before_maintenance(self):
        for state in ('unknown', 'late'):
            with self.subTest(state=state):
                self.setUp()
                case = self.case
                case.interrupted('cleanup')
                case.reboot_worker()
                if state == 'unknown':
                    case.trial_inventory = (0, '')
                before = [self.trial_bytes()]

                def admit(argv, _stdin):
                    if state == 'late' and 'up' in argv and argv[-1] == 'proxy':
                        case.make_demos(case.DEMO)
                        before[0] = self.trial_bytes()
                case.on_command = admit
                case.runner.tenant_request = lambda write=False: 502
                permit, journal = case.permit.read_bytes(), (case.state / 'run.json').read_bytes()
                for _ in range(2):
                    self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                    self.assertEqual(case.result(), 'refused staging_trials_unknown' if state == 'unknown'
                                     else 'refused staging_trials_present')
                    self.assertEqual(self.trial_bytes(), before[0])
                    self.assertEqual(case.permit.read_bytes(), permit)
                    self.assertEqual((case.state / 'run.json').read_bytes(), journal)
                    self.assertTrue(case.worker_running)
                    self.assertFalse(case.pool.marker.exists())
                    self.assertEqual(case.worker_mutations(), [])
                    self.assertEqual(case.commands('demo-drain'), [])

    def test_first_deployment_post_open_preserves_trials_with_healthy_or_failed_ingress(self):
        for phase, healthy, inventory in ((phase, healthy, inventory) for phase in ('committed', 'cleanup')
                                          for healthy in (True, False) for inventory in ('active', 'unknown')):
            with self.subTest(phase=phase, healthy=healthy, inventory=inventory):
                self.setUp()
                case = self.case
                case.first_deploy()
                boundary = 'write_proof' if phase == 'committed' else 'cleanup'
                with fixtures.mock.patch.object(fixtures.release.Releaser, boundary, side_effect=KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        case.main()
                self.assertEqual(case.phase_record()['phase'], phase)
                self.assertIsNone(case.phase_record()['previous'])
                self.assertTrue(case.worker_running)
                self.assertFalse(case.pool.marker.exists())
                if inventory == 'active':
                    case.make_demos(case.DEMO)
                else:
                    case.trial_inventory = (0, '')
                if not healthy:
                    case.runner.tenant_request = lambda write=False: 502
                before, permit = self.trial_bytes(), case.permit.read_bytes()
                journal = (case.state / 'run.json').read_bytes()
                mutations, stops = len(case.worker_mutations()), len(case.compose_stops())
                if healthy:
                    self.assertEqual(case.main(), fixtures.release.EXIT_OK)
                    self.assertEqual(case.result(), f'committed {fixtures.NEW}')
                    self.assertFalse((case.state / 'run.json').exists())
                else:
                    for _ in range(2):
                        self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                        self.assertEqual(case.result(), 'refused staging_trials_present' if inventory == 'active'
                                         else 'refused staging_trials_unknown')
                        self.assertEqual((case.state / 'run.json').read_bytes(), journal)
                self.assertEqual(self.trial_bytes(), before)
                self.assertEqual(case.permit.read_bytes(), permit)
                self.assertTrue(case.worker_running)
                self.assertFalse(case.pool.marker.exists())
                self.assertFalse([call for call in case.worker_mutations()[mutations:] if call[1] == 'stop'])
                self.assertEqual(case.compose_stops()[stops:], [])
                self.assertEqual(case.commands('demo-drain'), [])

    def test_first_deployment_without_a_live_control_inventory_remains_available(self):
        case = self.case
        case.first_deploy()
        case.demo_registry().unlink()
        case.trial_inventory = (1, 'control schema is not initialized')
        self.assertEqual(case.main(), fixtures.release.EXIT_OK)
        self.assertEqual(case.result(), f'committed {fixtures.NEW}')
        self.assertFalse([sql for sql in case.sql if 'STAGING_TRIAL_INVENTORY' in sql])
        self.assertEqual(case.commands('demo-drain'), [])

    def test_same_served_candidate_is_a_noop_with_active_or_unknown_trial_inventory(self):
        for state in ('active', 'unknown'):
            with self.subTest(state=state):
                self.setUp()
                case = self.case
                case.serve(fixtures.NEW)
                if state == 'active':
                    case.make_demos(case.DEMO)
                else:
                    case.trial_inventory = (0, '')
                before, permit = self.trial_bytes(), case.permit.read_bytes()
                self.assertEqual(case.main(), fixtures.release.EXIT_OK)
                self.assertEqual(case.result(), f'nothing to do: serving {fixtures.NEW}')
                self.assertEqual(case.sql, [])
                self.assertEqual(self.trial_bytes(), before)
                self.assertEqual(case.permit.read_bytes(), permit)
                self.assertEqual(case.worker_mutations(), [])

    def test_resumed_verified_validates_rendering_before_trial_queries(self):
        case = self.case
        case.interrupted('verified')
        case.missing_required = 'LIWAN_REQUIRED_BY_CANDIDATE'
        permit = case.permit.read_bytes()
        self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused invalid_shared_env')
        self.assertEqual(case.sql, [])
        self.assertEqual(case.permit.read_bytes(), permit)
        self.assertEqual(case.worker_mutations(), [])
