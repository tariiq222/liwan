"""Managed host guards, using the real CLI with the existing fake service boundary."""
import unittest

from deploy.release import test_release as fixtures

KEY = 'LIWAN_RELEASE_STAGING_MAINTENANCE_COMMIT'


class StagingMaintenanceTest(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.ReleaseTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def assert_untouched(self):
        case = self.case
        self.assertFalse((case.state / 'run.json').exists())
        self.assertEqual(case.product_pulls(), [])
        self.assertEqual(case.commands('capture'), [])
        self.assertEqual(case.worker_mutations(), [])
        self.assertEqual(case.compose_stops(), [])
        self.assertEqual(case.renames(), [])
        self.assertFalse(case.pool.marker.exists())
        self.assertTrue(case.worker_running)
        self.assertEqual(case.served(), fixtures.OLD)

    def test_unapproved_fresh_serving_staging_refuses_before_any_release_effect(self):
        for value in (None, '', '*', '1', fixtures.OLD, fixtures.NEW[:12], fixtures.NEW.upper()):
            with self.subTest(value=value):
                self.setUp()
                case = self.case
                case.drop_config(KEY)
                if value is not None:
                    case.add_config(f'{KEY}={value}\n')
                self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                self.assertEqual(case.result(), 'refused staging_maintenance_not_authorized')
                self.assert_untouched()

    def test_environment_and_shared_env_cannot_grant_maintenance(self):
        case = self.case
        case.drop_config(KEY)
        shared = case.root / 'shared.env'
        shared.write_text(shared.read_text() + f'{KEY}={fixtures.NEW}\n')
        self.assertEqual(case.main(environ={**case.environ, KEY: fixtures.NEW}), fixtures.release.EXIT_REFUSED)
        self.assert_untouched()

    def test_nonprivate_approval_config_refuses_without_commands(self):
        case = self.case
        (case.paths.config_root / 'staging.env').chmod(0o644)
        self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused config_not_private')
        self.assertEqual(case.runner.calls, [])

    def test_pre_stop_resume_without_approval_cannot_reach_maintenance(self):
        for phase in ('verified', 'quiescing', 'captured', 'stopping'):
            with self.subTest(phase=phase):
                self.setUp()
                case = self.case
                case.interrupted(phase)
                case.drop_config(KEY)
                self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
                self.assertEqual(case.result(), 'refused staging_maintenance_not_authorized')
                self.assertFalse(case.pool.marker.exists())
                self.assertEqual(case.compose_stops(), [])
                self.assertEqual(case.product_pulls(), [])
                if phase != 'stopping':
                    self.assertTrue(case.worker_running)
                    self.assertTrue(case.permit.exists())
                    self.assertFalse((case.state / 'failed.json').exists())

    def test_matching_maintenance_is_required_but_does_not_override_trials(self):
        case = self.case
        case.make_demos(case.DEMO)
        self.assertEqual(case.main(), fixtures.release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused staging_trials_present')
        self.assertEqual(case.compose_stops(), [])
        self.assertTrue(case.worker_running)

    def test_matching_maintenance_allows_deliberate_upgrade(self):
        case = self.case
        self.assertEqual(case.main(), fixtures.release.EXIT_OK)
        self.assertEqual(case.served(), fixtures.NEW)
        self.assertTrue(case.compose_stops())

    def test_noop_does_not_need_maintenance_approval(self):
        case = self.case
        case.drop_config(KEY)
        case.tags = {'release/19.0.1.0.6': fixtures.OLD}
        self.assertEqual(case.main(), fixtures.release.EXIT_OK)
        self.assert_untouched()

    def test_explicit_pre_stop_rollback_still_returns_the_safe_worker_without_approval(self):
        case = self.case
        case.interrupted('captured')
        case.drop_config(KEY)
        self.assertEqual(case.main('rollback', '--environment', 'staging'), fixtures.release.EXIT_OK)
        self.assertTrue(case.worker_running)
        self.assertFalse(case.pool.marker.exists())
        self.assertEqual(case.compose_stops(), [])
        self.assertEqual(case.renames(), [])

    def test_first_deploy_and_post_stop_recovery_do_not_need_maintenance_approval(self):
        for phase in ('first', 'snapshotted', 'upgrading', 'starting', 'opening', 'committed'):
            with self.subTest(phase=phase):
                self.setUp()
                case = self.case
                case.drop_config(KEY)
                if phase == 'first':
                    case.first_deploy()
                else:
                    case.interrupted(phase)
                expected = fixtures.release.EXIT_FAILED if phase in ('upgrading', 'starting') else fixtures.release.EXIT_OK
                self.assertEqual(case.main(), expected)
                self.assertFalse((case.state / 'halted.json').exists())


class ControlRestartSchemaTest(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.ReleaseTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def prepare_rollback(self):
        case = self.case
        case.interrupted('starting')
        versions = [version for version in range(1, 114) if version not in (40, 41)]
        case.postgres.control_versions[case.postgres.oid('liwan_control')] = versions

    def assert_old_writers_not_started(self):
        case = self.case
        self.assertFalse(any(event[2] & {'control-api', 'vendor-console'} for event in case.runner.up_events))
        self.assertFalse(case.worker_running)
        self.assertFalse(case.permit.exists())
        self.assertTrue(case.pool.marker.exists())

    def test_schema_113_refuses_old_109_after_swap_before_starting_any_old_writer(self):
        self.prepare_rollback()
        case = self.case
        snap = fixtures.databases.snapshot_name('liwan_control')
        case.postgres.control_versions[case.postgres.oid(snap)] = [
            version for version in range(1, 114) if version not in (40, 41)]
        self.assertEqual(case.main(), fixtures.release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(case.result(), 'halted control_restart_schema_incompatible')
        self.assertTrue(case.renames())
        self.assert_old_writers_not_started()

    def test_unavailable_missing_malformed_or_incomplete_inventory_halts_old_writers(self):
        for inventory in ((1, ''), (124, ''), (0, ''), (0, '{}'), (0, '1\n109\n'), (0, '1\n1\n'), (0, '0\n')):
            with self.subTest(inventory=inventory):
                self.setUp()
                self.prepare_rollback()
                case = self.case
                case.control_schema_inventory = inventory
                self.assertEqual(case.main(), fixtures.release.EXIT_ROLLBACK_FAILED)
                self.assert_old_writers_not_started()

    def test_matching_restored_109_starts_only_after_swap_and_bounded_readonly_inventory(self):
        self.prepare_rollback()
        case = self.case
        self.assertEqual(case.main(), fixtures.release.EXIT_FAILED)
        self.assertEqual(case.result(), 'rolled back interrupted')
        self.assertTrue(case.worker_running)
        inventories = [(index, argv, sql, timeout) for index, (argv, sql, timeout) in enumerate(
            zip(case.runner.calls, case.runner.stdins, case.runner.timeouts)) if sql and 'CONTROL_RESTART_SCHEMA' in sql]
        self.assertTrue(inventories)
        for index, argv, sql, timeout in inventories:
            self.assertEqual(argv[argv.index('-d') + 1], 'liwan_control')
            self.assertIn('BEGIN READ ONLY;', sql)
            self.assertIn('ROLLBACK;', sql)
            self.assertIn('-q', argv)
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, fixtures.release.CHECK_SCRIPT_TIMEOUT_SECONDS)
            swaps = [i for i, statement in enumerate(case.runner.stdins) if statement and 'RENAME TO' in statement]
            self.assertLess(max(swaps), index)

    def test_interrupted_rollback_rechecks_actual_schema_before_restart(self):
        case = self.case
        case.interrupted('starting')
        run = case.phase_record()
        run.update(phase='rolled_back', failedPhase='starting', failure='interrupted')
        fixtures.release.write_json(case.state / 'run.json', run)
        case.postgres.control_versions[case.postgres.oid('liwan_control')] = [
            version for version in range(1, 114) if version not in (40, 41)]
        self.assertEqual(case.main('rollback', '--environment', 'staging'), fixtures.release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(case.result(), 'halted control_restart_schema_incompatible')
        self.assertEqual(case.renames(), [])
        self.assert_old_writers_not_started()

    def test_missing_checkout_migration_inventory_halts_before_old_writers(self):
        for damage in ('last', 'gap', 'directory', 'malformed'):
            with self.subTest(damage=damage):
                self.setUp()
                self.prepare_rollback()
                case = self.case
                path = case.paths.releases / fixtures.OLD / 'apps/control-plane/src/migrations'
                if damage == 'directory':
                    path.rename(path.with_name('not-the-migration-inventory'))
                elif damage == 'malformed':
                    (path / 'unexpected.sql').write_text('SELECT 1;')
                else:
                    (path / ('schema_109.sql' if damage == 'last' else 'schema_108.sql')).unlink()
                self.assertEqual(case.main(), fixtures.release.EXIT_ROLLBACK_FAILED)
                self.assert_old_writers_not_started()
