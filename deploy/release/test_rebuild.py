"""Tests for ``release.py rebuild`` with the fake host of test_release.py: no docker, git, psql or network is used.

A rebuilt host has no served release, no worker permit, no ``current`` link and no registry. The fixture of
``test_release.ReleaseTest`` is built once per test and then emptied the way a lost host is, so the same fake runner,
fake PostgreSQL and fake registry answer the first call, the operator's restores (written here as the files they leave)
and the second call.
"""
from __future__ import annotations

import fcntl
import json
import os
import unittest
from unittest import mock

from deploy.backup import lock as backup_lock
from deploy.release import pools, proof, release, test_release
from deploy.release.test_release import NEW, OLD, FakeRunner

TAG = 'release/19.0.1.0.7'
VERSION_SCRIPT_HEAD = '# restored version check'
VERSION_SCRIPT = f'{VERSION_SCRIPT_HEAD} (test double)\nprint("RESTORED_VERSION_OK")\n'
VERSION_OK = (0, f'{release.RESTORED_VERSION_MARKER}\n')


class RebuildRunner(FakeRunner):
    """The fake host, plus the answer of the restored-version check each tenant's Odoo shell gives."""

    def __init__(self, case):
        super().__init__(case)
        self.fail_reopen = False  # a statement that opens a database to connections fails
        self.version_answers = {}  # database -> (exit code, output); the default is an accepted database
        self.version_checks = []  # (index of the command, database) in the order they ran

    def answer(self, argv, stdin):
        if 'shell' in argv and stdin.startswith(VERSION_SCRIPT_HEAD):
            if self.case.on_command:
                self.case.on_command(argv, stdin)
            database = argv[argv.index('-d') + 1]
            self.version_checks.append((len(self.calls) - 1, database))
            return self.version_answers.get(database, VERSION_OK)
        if 'psql' in argv:
            if self.fail_reopen and 'ALLOW_CONNECTIONS true' in stdin:
                return 1, 'psql: error: connection to server failed'
        return super().answer(argv, stdin)


def write_version_check(checkout):
    """The version check of the candidate, as ``tar`` would extract it."""
    (checkout / release.RESTORED_VERSION_SCRIPT).write_text(VERSION_SCRIPT)


class RebuildTest(unittest.TestCase):
    def setUp(self):
        self.case = test_release.ReleaseTest()  # the fake host; its own tests belong to test_release
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        case = self.case
        case.runner = RebuildRunner(case)
        case.candidate_stack = write_version_check
        self.lose_the_host()

    def lose_the_host(self):
        """What a rebuilt host lacks: the served release, its env, the permit, the links and the registry."""
        case = self.case
        for path in (case.state / 'served.json', case.state / 'release.env', case.registry_file, case.permit,
                     case.pool.current, case.paths.current):
            path.unlink()
        case.postgres.databases -= {'tenant_one', 'tenant_two'}
        case.reboot_worker()
        case.runner.reachable.clear()

    # --- the commands ------------------------------------------------------------------------------------------
    def rebuild(self, *extra, environment=None, tag=TAG):
        argv = ['rebuild', '--environment', environment or self.case.environment, *(['--tag', tag] if tag else []), *extra]
        return self.case.main(*argv)

    def restores(self, tenants=(('t1', 'tenant_one'),), control=True):
        """What the operator's restores leave behind: the registry the control plane recovered, one record per tenant
        (``restore-original``) and the control plane's own record (``restore_control_plane.py``)."""
        case = self.case
        case.registry_file.write_text('{}')
        directory = case.state / 'runs' / NEW / 'restore'
        (directory / 'control').mkdir(parents=True, exist_ok=True)
        for tenant, database in tenants:
            case.postgres.databases.add(database)
            case.postgres.restored.add(database)
            self.write_record(f'{tenant}.json', self.tenant_record(tenant, database))
        if control:
            self.write_record(release.CONTROL_RESTORE_RECORD, {'restore_verified': True, 'target_db': 'liwan_control'})

    def write_record(self, name, record):
        (self.case.state / 'runs' / NEW / 'restore' / name).write_text(
            record if isinstance(record, str) else json.dumps(record))

    @staticmethod
    def tenant_record(tenant_id, database_name, **changes):
        return {'tenant': tenant_id, 'database': database_name, 'restore_verified': True, 'bucket_references': 0, **changes}

    def waiting(self, tenants=(('t1', 'tenant_one'),)):
        """The first call has run and the operator has restored: the host is ready for the second call."""
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)
        self.assertEqual(self.case.result(), f'waiting {NEW} restore')
        self.restores(tenants)

    def two_tenants(self):
        self.case.two_tenants()
        return (('t1', 'tenant_one'), ('t2', 'tenant_two'))

    # --- what a call may have done ---------------------------------------------------------------------------------
    @staticmethod
    def is_read(call, stdin):
        stdin = stdin or ''
        return (call[:2] == ['systemctl', 'show'] or call[0] in ('busctl', 'node')
                or call[:4] == ['python3', '-B', '-m', 'deploy.stack.render']
                or ('psql' in call and stdin.lstrip().startswith(('SELECT', 'DO $$')))  # a role assertion changes nothing
                or ('shell' in call and stdin.startswith(VERSION_SCRIPT_HEAD)))

    def mutations(self, since=0):
        """Every command after ``since`` that is not a read: the reads of the fence check, the registry, SELECTs and the version check."""
        runner = self.case.runner
        return [call for call, stdin in list(zip(runner.calls, runner.stdins))[since:] if not self.is_read(call, stdin)]

    def upgrades(self):
        return [call for call in self.case.runner.calls if '-u' in call]

    def up_services(self):
        return sorted({call[-1] for call in self.case.runner.calls if call[:2] == ['docker', 'compose'] and 'up' in call})

    def untouched(self):
        case = self.case
        return not any(path.exists() for path in (case.state / 'served.json', case.state / 'halted.json',
                                                  case.state / 'failed.json', case.permit, case.pool.marker))

    def refused(self, reason, *, phase='restoring', **options):
        """The call is refused and changes nothing: no command but reads, the same journal, no record of a failure."""
        case = self.case
        journal = (case.state / 'run.json').read_bytes() if (case.state / 'run.json').exists() else None
        mark = len(case.runner.calls)
        self.assertEqual(self.rebuild(**options), release.EXIT_REFUSED)
        self.assertEqual(case.result(), f'refused {reason}')
        self.assertEqual(self.mutations(mark), [])
        self.assertTrue(self.untouched())
        self.assertEqual(case.alerts, [])
        if journal is not None:
            self.assertEqual((case.state / 'run.json').read_bytes(), journal)
            self.assertEqual(case.phase_record()['phase'], phase)

    # --- the tag --------------------------------------------------------------------------------------------------
    def test_a_rebuild_without_its_tag_is_refused_under_both_policies_before_any_command(self):
        for environment in ('staging', 'production'):
            with self.subTest(environment=environment):
                self.case.runner.calls.clear()
                self.assertEqual(self.rebuild(environment=environment, tag=None), release.EXIT_REFUSED)
                self.assertEqual(self.case.result(), 'refused tag_required')
                self.assertEqual(self.case.runner.calls, [])

    def test_a_malformed_tag_and_a_pool_are_refused_before_any_command(self):
        self.assertEqual(self.rebuild(tag='release/x'), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused invalid_tag')
        self.assertEqual(self.rebuild('--pool', 'default'), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused pool_not_allowed')
        self.assertEqual(self.case.runner.calls, [])

    def test_the_tag_is_accepted_by_rebuild_under_highest_and_by_no_other_command(self):
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)  # staging is `highest`
        self.assertEqual(self.case.result(), f'waiting {NEW} restore')
        self.assertEqual(self.case.main('run', '--environment', 'staging', '--tag', TAG), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused tag_not_allowed')  # `run` takes no tag under `highest`, rebuild or not
        for command in ('status', 'rollback', 'prune-snapshots'):
            with self.subTest(command=command):
                self.assertEqual(self.case.main(command, '--environment', 'staging', '--tag', TAG), release.EXIT_REFUSED)
                self.assertEqual(self.case.result(), 'refused tag_not_allowed')

    # --- the host must be one a rebuild is for ------------------------------------------------------------------------
    def test_a_customer_pool_on_an_arm64_host_is_refused_before_any_command(self):
        self.case.machine = 'aarch64'
        mark = len(self.case.runner.calls)
        self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused pool_platform_refused')
        self.assertEqual(self.case.runner.calls[mark:], [])
        self.assertFalse((self.case.state / 'run.json').exists())

    def test_a_host_that_serves_a_release_is_refused(self):
        self.case.serve(OLD)  # served.json, release.env and the pool's link, as a host that serves has them
        mark = len(self.case.runner.calls)
        self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused rebuild_host_serves')
        self.assertEqual(self.mutations(mark), [])
        self.assertFalse((self.case.state / 'run.json').exists())

    def test_a_halt_record_is_refused_until_rollback_clears_it(self):
        release.write_json(self.case.state / 'halted.json', {'commit': NEW, 'phase': 'upgrading', 'reason': 'upgrade_failed',
                                                             'event': 'deploy_failed', 'at': release.now()})
        mark = len(self.case.runner.calls)
        self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused halt_record_present')
        self.assertEqual(self.mutations(mark), [])
        self.assertFalse((self.case.state / 'run.json').exists())

    def test_an_ordinary_unfinished_run_is_refused(self):
        release.write_json(self.case.state / 'run.json', {'commit': NEW, 'ref': f'refs/tags/{TAG}', 'phase': 'verified',
                                                          'previous': None})
        journal = (self.case.state / 'run.json').read_bytes()
        mark = len(self.case.runner.calls)
        self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused run_unfinished')
        self.assertEqual(self.mutations(mark), [])
        self.assertEqual((self.case.state / 'run.json').read_bytes(), journal)

    def test_a_rebuild_is_refused_not_skipped_while_another_run_holds_a_lock(self):
        for lock in (self.case.paths.state_root / 'lock', self.case.state / 'lock'):
            with self.subTest(lock=str(lock.parent.name)):
                lock.parent.mkdir(parents=True, exist_ok=True)
                with open(lock, 'a+') as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
                self.assertEqual(self.case.result(), 'refused lock_held')
                self.assertFalse((self.case.state / 'run.json').exists())

    # --- the first call ------------------------------------------------------------------------------------------------
    def test_the_first_call_prepares_the_host_starts_only_the_databases_and_waits(self):
        case = self.case
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)
        self.assertEqual(case.result(), f'waiting {NEW} restore')
        run = case.phase_record()
        self.assertEqual((run['mode'], run['phase'], run['previous'], run['commit']), ('rebuild', 'restoring', None, NEW))
        self.assertEqual(self.up_services(), ['control-db', 'db'])
        self.assertEqual(set(case.runner.reachable), {'db'})
        self.assertEqual(len(case.role_calls), 1)
        self.assertIn(f'LIWAN_IMAGE_TAG={NEW}', (case.state / 'release.env').read_text())
        self.assertTrue((case.root / 'shared.compose.json').exists())  # the file restore-original reads
        self.assertEqual(os.readlink(case.paths.current), str(case.paths.releases / NEW))
        self.assertEqual(os.readlink(case.pool.current), str(case.paths.releases / NEW))
        self.assertTrue(self.untouched())  # no served record, no halt, no permit, no maintenance marker
        self.assertEqual(case.worker_mutations(), [])
        self.assertEqual((case.control_migrations(), self.upgrades(), case.commands('capture'), case.alerts), ([], [], [], []))
        self.assertFalse(any(release.CONTROL_ALLOW_EMPTY_DATABASE in ' '.join(call) for call in case.runner.calls))

    def test_the_staging_proof_is_checked_before_any_pull_and_nothing_skips_it(self):
        case = self.case
        case.use_environment('production', OLD, [1, 0, 6])
        for name in ('served.json', 'release.env'):
            (case.state / name).unlink()
        case.pool.current.unlink()
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
            self.assertEqual(self.rebuild(environment='production'), release.EXIT_REFUSED)  # no proof pair at all
            self.assertEqual(case.result(), 'refused invalid_config')
            self.assertEqual(case.pulls(), [])
        case.require_proof('production')
        with mock.patch.object(proof, 'https_get', side_effect=proof.ProofError(proof.PROOF_MISSING, 'HTTP 404')):
            self.assertEqual(self.rebuild(environment='production'), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused staging_proof_missing')
        self.assertEqual(case.pulls(), [])  # a proof that cannot be fetched stops before the document image is pulled
        with mock.patch.object(proof, 'https_get', return_value=case.proof_body(commit=OLD)):
            self.assertEqual(self.rebuild(environment='production'), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused staging_proof_invalid')
        self.assertEqual(case.product_pulls(), [])  # one that does not match stops before every product image
        self.assertEqual(self.up_services(), [])
        self.assertFalse((case.state / 'run.json').exists() or (case.state / 'release.env').exists())
        with self.assertRaises(SystemExit), mock.patch('sys.stderr'):
            self.rebuild('--skip-proof', environment='production')
        self.assertEqual(case.product_pulls(), [])
        with mock.patch.object(proof, 'https_get', return_value=case.proof_body()):  # a valid proof lets the first call through
            self.assertEqual(self.rebuild(environment='production'), release.EXIT_HALTED)
        self.assertEqual(case.result(), f'waiting {NEW} restore')

    def test_a_tag_github_does_not_have_is_refused_before_anything_is_prepared(self):
        self.case.tags = {}
        self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused tag_not_found')
        self.assertEqual(self.up_services(), [])
        self.assertFalse((self.case.state / 'run.json').exists())

    def test_repeating_the_command_before_the_restores_changes_nothing(self):
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)
        self.refused('rebuild_no_tenants')
        self.refused('rebuild_no_tenants')
        self.assertEqual(self.up_services(), ['control-db', 'db'])

    def test_a_first_call_killed_before_it_finished_is_repeated_by_the_same_command(self):
        case = self.case

        def kill(argv, stdin):
            if argv[0].endswith(release.ENSURE_ROLES_SCRIPT):
                raise KeyboardInterrupt  # the process is killed while it makes the control roles
        case.on_command = kill
        with self.assertRaises(KeyboardInterrupt):
            self.rebuild()
        self.assertEqual(case.phase_record()['phase'], 'verified')
        case.on_command = None
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)
        self.assertEqual((case.result(), case.phase_record()['phase']), (f'waiting {NEW} restore', 'restoring'))

    def test_run_refuses_while_a_rebuild_is_unfinished_and_rollback_abandons_it(self):
        case = self.case
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)
        mark = len(case.runner.calls)
        self.assertEqual(case.main('run', '--environment', 'staging'), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused rebuild_in_progress')
        self.assertEqual(self.mutations(mark), [])
        self.assertEqual([call for call in case.runner.calls[mark:] if 'login' in call], [])
        self.assertEqual(case.main('rollback', '--environment', 'staging'), release.EXIT_OK)
        self.assertFalse((case.state / 'run.json').exists() or (case.state / 'halted.json').exists())
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)  # the host is prepared again from nothing

    def test_run_on_a_host_with_tenants_and_no_previous_release_still_refuses_a_first_deploy(self):
        case = self.case
        case.registry_file.write_text('{}')
        self.assertEqual(case.main(), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused bootstrap_with_tenants')
        self.assertEqual((self.upgrades(), case.control_migrations()), ([], []))
        self.assertFalse((case.state / 'served.json').exists() or case.permit.exists())

    # --- the second call: one test per refusal -------------------------------------------------------------------------
    def test_no_tenant_in_the_registry_is_refused(self):
        self.waiting()
        self.case.registry_file.unlink()
        self.refused('rebuild_no_tenants')

    def test_a_tenant_without_a_restore_record_is_refused(self):
        self.waiting()
        (self.case.state / 'runs' / NEW / 'restore' / 't1.json').unlink()
        self.refused('tenant_restore_record_missing')
        self.assertIn(str(self.case.state / 'runs' / NEW / 'restore' / 't1.json'), self.case.log_stream.getvalue())

    def test_a_tenant_record_that_does_not_show_a_verified_restore_of_its_database_is_refused(self):
        self.waiting()
        for name, changes in {'not verified': {'restore_verified': False}, 'verified as a string': {'restore_verified': 'true'},
                              'another tenant': {'tenant': 't9'}, 'another database': {'database': 'tenant_two'},
                              'no bucket count': {'bucket_references': None}}.items():
            with self.subTest(name):
                self.write_record('t1.json', self.tenant_record('t1', 'tenant_one', **changes))
                self.refused('tenant_restore_unverified')

    def test_a_tenant_record_with_bucket_references_is_refused(self):
        self.waiting()
        for references in (1, 12):
            with self.subTest(references=references):
                self.write_record('t1.json', self.tenant_record('t1', 'tenant_one', bucket_references=references))
                self.refused('tenant_restore_bucket_references')

    def test_matching_object_counts_and_binding_proof_allow_a_bucket_backed_tenant(self):
        self.waiting()
        self.write_record('t1.json', self.tenant_record('t1', 'tenant_one', bucket_references=2,
                                                      bucket_objects_verified=2, bucket_binding_verified=True))
        self.assertEqual(self.rebuild(), release.EXIT_OK)

    def test_negative_and_wrong_type_bucket_proofs_refuse_to_start(self):
        self.waiting()
        for references, verified, binding in ((-1, -1, True), (1, True, True), (2, 1, True), (1, 1, 'true')):
            with self.subTest(references=references, verified=verified, binding=binding):
                self.write_record('t1.json', self.tenant_record('t1', 'tenant_one', bucket_references=references,
                                                              bucket_objects_verified=verified,
                                                              bucket_binding_verified=binding))
                self.refused('tenant_restore_bucket_references')

    def test_approved_rebuild_cannot_begin_before_keys_are_confirmed(self):
        plan = self.case.root.resolve() / 'plan.json'
        release.write_json(plan, {
            'version': 1, 'environment': 'staging', 'tag': TAG,
            'targets': [{'artifact_ref': {'source': 'control-plane', 'scope': 'liwan_control', 'kind': 'hourly',
                                         'manifest_sha256': 'a' * 64, 'captured_at': '2026-11-29T123456Z'},
                         'approved_until': '2035-01-01T00:00:00Z'}],
        })
        self.assertEqual(self.rebuild('--restore-plan', str(plan)), release.EXIT_REFUSED)
        self.assertEqual(self.case.result(), 'refused rebuild_keys_confirmation_missing')
        self.assertFalse(self.case.phase_record())

    def test_an_unreadable_record_is_refused(self):
        self.waiting()
        for text in ('{not json', '[]'):
            with self.subTest(text=text):
                self.write_record('t1.json', text)
                self.refused('restore_record_unreadable')

    def test_a_tenant_database_missing_from_postgres_is_refused(self):
        self.waiting()
        self.case.postgres.databases.discard('tenant_one')
        self.refused('tenant_database_missing')

    def test_a_tenant_filestore_that_is_missing_is_refused(self):
        self.waiting()
        for entry in self.case.filestore('tenant_one').iterdir():
            entry.unlink()
        self.case.filestore('tenant_one').rmdir()
        self.refused('tenant_filestore_missing')

    def test_a_control_plane_restore_that_is_missing_or_not_verified_for_liwan_control_is_refused(self):
        self.waiting()
        record = self.case.state / 'runs' / NEW / 'restore' / release.CONTROL_RESTORE_RECORD
        record.unlink()
        self.refused('control_restore_missing')
        for name, content in {'not verified': {'restore_verified': False, 'target_db': 'liwan_control'},
                             'another database': {'restore_verified': True, 'target_db': 'liwan_control_rehearsal'},
                             'no database': {'restore_verified': True}}.items():
            with self.subTest(name):
                self.write_record(release.CONTROL_RESTORE_RECORD, content)
                self.refused('control_restore_unverified')

    def test_a_missing_version_marker_is_refused_before_any_tenant_is_upgraded(self):
        self.waiting(self.two_tenants())
        runner = self.case.runner
        runner.version_answers['tenant_two'] = (0, 'Odoo shell closed\n')  # exits 0 and never prints the marker
        self.refused('restored_version_refused')
        self.assertEqual([database for _, database in runner.version_checks], ['tenant_one', 'tenant_two'])
        self.assertEqual(self.upgrades(), [])

    def test_a_restored_database_newer_than_the_checkout_is_refused_with_its_modules_named(self):
        self.waiting()
        refusal = f'{release.RESTORED_VERSION_REFUSAL}liwan_core installed=19.0.1.0.9 checkout=19.0.1.0.7'
        for name, answer in {'exit code': (1, f'{refusal}\n'), 'a refusal line next to the marker': (0, f'{refusal}\n{VERSION_OK[1]}'),
                             'timed out': (release.TIMED_OUT, '')}.items():
            with self.subTest(name):
                self.case.runner.version_answers['tenant_one'] = answer
                self.refused('restored_version_refused')
        self.assertIn(f'tenant t1: {refusal}', self.case.log_stream.getvalue())
        self.assertEqual(self.upgrades(), [])

    def test_a_tenant_database_closed_to_connections_is_refused_by_name_never_as_a_version_problem(self):
        self.waiting()
        self.case.postgres.closed.add('tenant_one')
        self.refused('tenant_database_closed')
        self.assertIn('ALLOW_CONNECTIONS true', self.case.log_stream.getvalue())
        self.assertEqual(self.case.runner.version_checks, [])

    def test_a_restored_database_the_runtime_role_owns_is_refused_before_any_shell_or_upgrade(self):
        self.waiting(self.two_tenants())
        self.case.runtime_role_violation = True
        self.refused('runtime_role_rejected')
        self.assertEqual(self.case.runner.version_checks, [])
        self.assertEqual([call for call in self.case.runner.calls if 'shell' in call], [])
        self.assertEqual(self.upgrades(), [])

    def test_a_canary_the_config_does_not_name_is_refused_before_anything_changes(self):
        self.case.tenant_names = ['tenant_one', 'tenant_two']  # two tenants, and no LIWAN_RELEASE_CANARY_TENANT
        self.waiting((('t1', 'tenant_one'), ('t2', 'tenant_two')))
        self.refused('canary_required')

    def test_a_pool_whose_image_set_changed_during_the_wait_is_refused_before_any_restore_check_and_can_go_on_once_set_back(self):
        case = self.case
        case.vendor_pool()  # the Liwan host: no upstream gate, it signs
        self.waiting()
        case.drop_config(pools.IMAGE_SETS_KEY)  # the proofs of the record cover the vendor set, the config now says customer
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')) as fetch:
            self.refused('image_set_changed')
        fetch.assert_not_called()
        self.assertIn('rebuild keeps waiting', case.log_stream.getvalue())
        case.add_config(f'{pools.IMAGE_SETS_KEY}=default:vendor\n')
        self.assertEqual(self.rebuild(), release.EXIT_OK)
        self.assertEqual(case.result(), f'committed {NEW}')

    def test_a_database_that_cannot_be_read_is_refused_not_failed(self):
        self.waiting()
        self.case.db_unreachable = True
        self.refused('rebuild_gate_failed')

    def test_the_second_call_with_another_tag_is_refused(self):
        self.waiting()
        self.case.tags['release/19.0.1.0.8'] = 'c' * 40
        self.refused('rebuild_tag_mismatch', tag='release/19.0.1.0.8')

    # --- the second call: success ---------------------------------------------------------------------------------------
    def committed(self, tenants=1):
        case = self.case
        self.assertEqual(self.rebuild(), release.EXIT_OK)
        self.assertEqual(case.result(), f'committed {NEW}')
        served = json.loads((case.state / 'served.json').read_text())
        self.assertEqual((served['commit'], served['ref']), (NEW, f'refs/tags/{TAG}'))
        permit = release.read_json(case.permit)
        self.assertEqual((permit['commit'], permit['state']), (NEW, 'committed'))
        self.assertTrue(case.worker_running)
        self.assertFalse((case.state / 'run.json').exists() or (case.state / 'halted.json').exists() or case.pool.marker.exists())
        self.assertEqual(case.alerts, [])
        self.assertEqual(len(self.upgrades()), tenants)
        for call in self.upgrades():  # a rebuild raises every installed module of the restored tenants too
            case.assert_upgrades_every_installed_module(call)

    def test_the_second_call_upgrades_probes_every_enabled_tenant_and_commits_without_the_empty_database_flag(self):
        case = self.case
        self.waiting(self.two_tenants())
        probes, early = [], []

        def watch(argv, stdin):
            phase = case.phase_record().get('phase')
            if phase in ('quiescing', 'captured', 'stopping', 'snapshotted', 'upgrading', 'starting', 'opening'):
                if (case.state / 'served.json').exists() or case.permit.exists():
                    early.append((phase, argv[:3]))  # nothing is recorded as served, and no worker may start, before the probes passed
            if 'exec' in argv and 'node' in argv:
                probes.append((phase, 'sign-in', argv[-1]))
            elif 'shell' in argv and release.CANARY_MARKER in stdin:
                probes.append((phase, 'api', argv[argv.index('-d') + 1]))
        case.on_command = watch
        self.committed(tenants=2)
        self.assertEqual(early, [])
        started = [(kind, who) for phase, kind, who in probes if phase == 'starting']
        self.assertEqual(started, [('sign-in', 't1'), ('api', 'tenant_one'), ('sign-in', 't2'), ('api', 'tenant_two')])
        self.assertEqual([who for phase, _, who in probes if phase == 'upgrading'], ['t1', 'tenant_one'])  # the canary, alone
        # The version check of every tenant runs before the first upgrade; the control plane migrates once and never as a first deploy.
        first_upgrade = case.runner.calls.index(self.upgrades()[0])
        self.assertEqual([database for _, database in case.runner.version_checks], ['tenant_one', 'tenant_two'])
        self.assertTrue(all(index < first_upgrade for index, _ in case.runner.version_checks))
        (migration,) = case.control_migrations()
        self.assertNotIn('-e', migration)
        self.assertFalse(any(release.CONTROL_ALLOW_EMPTY_DATABASE in ' '.join(call) for call in case.runner.calls))
        self.assertFalse(any(env and release.CONTROL_ALLOW_EMPTY_DATABASE in env for env in case.runner.envs))

    def test_a_suspended_tenant_is_upgraded_and_not_probed(self):
        case = self.case
        case.suspended_tenants = {'t2'}
        self.waiting(self.two_tenants())
        api_probed = set()
        case.on_command = lambda argv, stdin: api_probed.add(argv[argv.index('-d') + 1]) if (
            'shell' in argv and release.CANARY_MARKER in stdin) else None
        self.committed(tenants=2)
        self.assertEqual({call[-1] for call in case.sign_in_calls}, {'t1'})
        self.assertEqual(api_probed, {'tenant_one'})

    def test_the_second_call_without_a_canary_probes_the_one_tenant_once(self):
        self.waiting()
        self.committed()
        self.assertEqual([call[-1] for call in self.case.sign_in_calls], ['t1'])

    # --- failure --------------------------------------------------------------------------------------------------------
    def assert_halted(self, reason):
        case = self.case
        self.assertEqual(case.result(), f'halted {reason}')
        self.assertTrue(case.compose_stops())  # the stack is stopped and stays in maintenance
        self.assertTrue((case.state / 'halted.json').exists() and case.pool.marker.exists())
        self.assertEqual(case.alert_events(), ['deploy_failed'])
        self.assertFalse((case.state / 'served.json').exists() or case.permit.exists() or case.worker_running)
        self.assertFalse((case.state / 'run.json').exists())
        self.assertFalse(any(release.CONTROL_ALLOW_EMPTY_DATABASE in ' '.join(call) for call in case.runner.calls))

    def test_a_failed_upgrade_stops_the_stack_halts_and_serves_nothing(self):
        case = self.case
        self.waiting()
        case.fail_upgrade_of = 'tenant_one'
        self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        self.assert_halted('upgrade_failed')
        self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused halt_record_present')

    def test_after_a_halt_rollback_and_the_first_call_again_the_restored_data_and_records_stay(self):
        case = self.case
        self.waiting()
        case.fail_upgrade_of = 'tenant_one'
        self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        records = sorted(path.name for path in (case.state / 'runs' / NEW / 'restore').rglob('*.json'))
        self.assertEqual(records, ['control-plane-restore.json', 't1.json'])
        case.fail_upgrade_of = None
        self.start_over('tenant_one')
        self.assertFalse((case.state / 'halted.json').exists())
        self.committed(tenants=2)  # the failed attempt's upgrade is counted too
        self.assertEqual(sorted(path.name for path in (case.state / 'runs' / NEW / 'restore').rglob('*.json')), records)

    def test_a_failed_probe_of_a_tenant_halts_before_anything_is_served_or_permitted(self):
        case = self.case
        self.waiting(self.two_tenants())
        seen = []

        def watch(argv, stdin):
            if 'exec' in argv and 'node' in argv and case.phase_record().get('phase') == 'starting':
                seen.append(argv[-1])
                case.sign_in = 'fails' if argv[-1] == 't2' else 'passes'  # the canary passed; the second tenant does not
        case.on_command = watch
        self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        self.assertEqual(seen, ['t1', 't2'])
        self.assert_halted('canary_probe_failed')

    def test_a_failed_canary_reopens_the_other_tenants_and_the_documented_resume_commits(self):
        case = self.case
        self.waiting(self.two_tenants())
        case.sign_in = 'fails'  # the canary t1 fails its sign-in probe while t2 is closed
        self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        self.assert_halted('canary_probe_failed')
        self.assertEqual(case.postgres.closed, set())  # t2 is open again: nothing is left closed by the halt
        self.start_over('tenant_one', 'tenant_two')
        case.sign_in = 'passes'
        self.committed(tenants=3)  # the failed attempt upgraded the canary once
        self.assertEqual(case.postgres.closed, set())

    def reopen_and_stop_calls(self):
        """The index of the first statement that opens a database to connections, and of every compose `stop` before it."""
        runner = self.case.runner
        reopen = next(index for index, stdin in enumerate(runner.stdins) if stdin and 'ALLOW_CONNECTIONS true' in stdin)
        stops = [index for index, call in enumerate(runner.calls) if call[:2] == ['docker', 'compose'] and 'stop' in call]
        return reopen, [index for index in stops if index < reopen]

    def test_a_failed_canary_stops_the_stack_before_it_opens_any_database(self):
        case = self.case
        self.waiting(self.two_tenants())
        case.sign_in = 'fails'
        self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        reopen, stops = self.reopen_and_stop_calls()
        probe = case.runner.calls.index(case.sign_in_calls[-1])
        self.assertTrue([index for index in stops if index > probe])  # the candidate's stack, cron included, was stopped after the probe

    def test_a_reopen_that_fails_leaves_the_stack_stopped_and_names_the_failure(self):
        case = self.case
        self.waiting(self.two_tenants())
        case.sign_in = 'fails'
        case.runner.fail_reopen = True
        self.assertEqual(self.rebuild(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(case.result(), 'halted tenant_reopen_failed')
        reopen, stops = self.reopen_and_stop_calls()
        self.assertTrue([index for index in stops if index > case.runner.calls.index(case.sign_in_calls[-1])])
        self.assertTrue((case.state / 'halted.json').exists() and case.pool.marker.exists())
        self.assertEqual(case.alert_events(), ['deploy_rollback_failed'])
        self.assertEqual(case.phase_record()['phase'], 'rolling_back')  # the journal stays, so the same rollback can finish it
        self.assertFalse((case.state / 'served.json').exists() or case.permit.exists())
        case.runner.fail_reopen = False
        self.assertEqual(case.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)  # finishes the halt like a first deploy's
        self.assertEqual(case.result(), 'halted canary_probe_failed')
        self.assertEqual(case.postgres.closed, set())
        self.assertEqual(case.main('rollback', '--environment', 'staging'), release.EXIT_OK)
        self.assertFalse((case.state / 'halted.json').exists() or (case.state / 'run.json').exists())

    # --- the backup hold of a resumed rebuild ----------------------------------------------------------------------
    def held_at_every_upgrade(self):
        """A hook that records, at each `-u`, whether another process finds tenant_one held against the backup timer."""
        held = []

        def watch(argv, stdin):
            if '-u' in argv:
                probe = backup_lock.ReleaseHold(self.case.locks)
                held.append(probe.acquire(['tenant_one'], wait_seconds=0) == ['tenant_one'])
                probe.release()
        self.case.on_command = watch
        return held

    def killed_after(self, phase):
        original = release.Releaser.set_phase

        def kill(releaser, run, name):
            original(releaser, run, name)
            if name == phase:
                raise KeyboardInterrupt  # the process dies once the phase is journaled
        with mock.patch.object(release.Releaser, 'set_phase', kill), self.assertRaises(KeyboardInterrupt):
            self.rebuild()
        self.assertEqual(self.case.phase_record()['phase'], phase)

    def test_a_rebuild_resumed_at_stopping_or_snapshotted_holds_every_database_before_the_canary_closes_any(self):
        for phase in ('stopping', 'snapshotted'):
            with self.subTest(phase=phase):
                self.setUp()
                self.waiting(self.two_tenants())
                self.killed_after(phase)
                held = self.held_at_every_upgrade()
                self.committed(tenants=2)
                self.assertEqual(held, [True, True])

    def test_a_rebuild_without_a_canary_resumed_after_the_kill_still_upgrades_under_the_hold(self):
        self.waiting()
        self.killed_after('snapshotted')
        held = self.held_at_every_upgrade()
        self.committed(tenants=1)
        self.assertEqual(held, [True])

    def test_a_rebuild_killed_after_the_open_resumes_and_commits(self):
        case = self.case
        self.waiting()

        def kill(argv, stdin):
            if case.phase_record().get('phase') == 'opened' and release.RELEASE_MODULES_SCRIPT in ' '.join(argv):
                raise KeyboardInterrupt  # the process is killed once the candidate is open and served.json is written
        case.on_command = kill
        with self.assertRaises(KeyboardInterrupt):
            self.rebuild()
        self.assertEqual((case.phase_record()['phase'], case.phase_record()['mode']), ('opened', 'rebuild'))
        self.assertFalse(case.permit.exists())
        case.on_command = None
        self.committed()

    def test_a_rebuild_killed_during_the_upgrade_is_rolled_back_to_a_halt_by_the_same_command(self):
        case = self.case
        self.waiting()

        def kill(argv, stdin):
            if '-u' in argv:
                raise KeyboardInterrupt
        case.on_command = kill
        with self.assertRaises(KeyboardInterrupt):
            self.rebuild()
        self.assertEqual(case.phase_record()['phase'], 'upgrading')
        case.on_command = None
        self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        self.assert_halted('interrupted')

    # --- the hourly prune beside a rebuild --------------------------------------------------------------------------
    def printed_by_the_prune(self, said):
        """``prune-snapshots`` is refused, changes nothing and names the state of the rebuild; the commands it prints."""
        case = self.case
        journal, mark = (case.state / 'run.json').read_bytes(), len(case.runner.calls)
        commands = case.assert_prune_is_refused_for_the_run(said)
        self.assertEqual(((case.state / 'run.json').read_bytes(), case.runner.calls[mark:]), (journal, []))
        return commands

    REBUILD = ['rebuild', '--environment', 'staging', '--tag', TAG]
    ROLLBACK = ['rollback', '--environment', 'staging', '--pool', 'default']

    def test_the_prune_beside_a_waiting_rebuild_is_refused_and_prints_what_continues_and_what_abandons_it(self):
        self.waiting()
        said = "it is a rebuild that waits for the operator's restores"
        self.assertEqual(self.printed_by_the_prune(said), [self.REBUILD, self.ROLLBACK])
        self.assertEqual(self.case.main(*self.REBUILD), release.EXIT_OK)
        self.assertEqual(self.case.result(), f'committed {NEW}')
        self.setUp()
        self.waiting()
        self.assertEqual(self.case.main(*self.printed_by_the_prune(said)[1]), release.EXIT_OK)
        self.assertEqual(self.case.result(), f'cancelled {NEW} before anything was stopped or snapshotted')

    def test_the_commands_the_prune_prints_for_an_interrupted_rebuild_end_it(self):
        for phase, expected in (('quiescing', [self.REBUILD, self.ROLLBACK]), ('snapshotted', [self.REBUILD, self.ROLLBACK]),
                                ('upgrading', [self.REBUILD, self.ROLLBACK]), ('committed', [self.REBUILD])):
            for chosen in range(len(expected)):
                with self.subTest(phase=phase, command=expected[chosen][0]):
                    self.setUp()
                    self.waiting()
                    self.killed_after(phase)
                    self.assertEqual(self.printed_by_the_prune('it was interrupted: rebuild resumes it'), expected)
                    self.case.main(*expected[chosen])
                    self.assertFalse((self.case.state / 'run.json').exists(), self.case.result())

    def test_a_prune_before_the_first_call_changes_nothing_of_the_rebuild(self):
        journals = []
        for prunes in (0, 1):
            self.setUp()
            for _hour in range(prunes):
                self.assertEqual(self.case.prune_snapshots(), release.EXIT_OK)
                self.assertEqual(self.case.result(), f'nothing to do: {self.case.state} records no release')
            self.waiting()
            journals.append({key: value for key, value in self.case.phase_record().items() if not key.endswith('At')})
            self.committed()
        self.assertEqual(*journals)

    def test_a_rebuild_that_starts_while_the_prune_runs_is_refused_and_can_be_repeated(self):
        lock = self.case.paths.state_root / 'lock'
        lock.parent.mkdir(parents=True, exist_ok=True)
        self.waiting()
        with open(lock, 'a+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.refused('lock_held')
        self.committed()

    # --- the registry's bound database list does not answer -----------------------------------------------------------
    def test_a_bound_list_that_hangs_in_the_checks_of_the_second_call_is_refused_and_can_be_repeated(self):
        self.waiting()
        with self.case.the_bound_list_hangs():
            self.refused('tenant_registry_unavailable')
        self.committed()

    def test_a_role_check_that_fails_for_another_reason_than_the_role_is_refused_not_failed(self):
        self.waiting()
        real = self.case.runner.answer

        def restarting(argv, stdin):
            return (1, 'service "db" is not running') if stdin.startswith('DO $$') else real(argv, stdin)

        with mock.patch.object(self.case.runner, 'answer', restarting):
            self.refused('runtime_role_check_failed')
        self.committed()

    def assert_the_rebuild_can_start_over(self):
        self.assertFalse((self.case.state / 'run.json').exists() or self.case.permit.exists() or self.case.worker_running)
        self.start_over('tenant_one')
        self.committed(tenants=len(self.upgrades()) + 1)

    # --- starting over with the restored databases in place ----------------------------------------------------------
    def allow_connections(self, allowed, *names):
        """The statement the README gives the operator, run on the database server; ``names`` are what the registry binds."""
        statement = 'ALTER DATABASE \\"$db\\" ALLOW_CONNECTIONS ' + allowed
        self.assertIn(statement, (test_release.REPOSITORY / 'deploy/release/README.md').read_text(encoding='utf-8'))
        for name in names:
            sql = statement.replace('\\"', '"').replace('$db', name) + ';\n'
            self.assertEqual(self.case.postgres.run(sql, self.case), (0, ''))

    def start_over(self, *names):
        """README, "Starting over with the restored databases in place", up to the second call."""
        case = self.case
        cleared = 'nothing to do: the halt record is cleared and no run is unfinished'
        self.assertIn(f'`{cleared}`', case.README)
        for _repeat in range(3):
            case.main('rollback', '--environment', 'staging')
            if case.result() == cleared:
                break
        self.assertEqual(case.result(), cleared)
        case.alerts.clear()  # the failure's own alerts were sent when it ended
        self.allow_connections('false', *names)
        self.assertEqual(self.rebuild(), release.EXIT_HALTED, case.result())
        self.assertEqual(case.result(), f'waiting {NEW} restore')
        self.allow_connections('true', *names)

    def test_a_rebuild_killed_past_the_stop_starts_over_once_rollback_has_cleared_the_halt_it_makes(self):
        for phase in ('stopping', 'snapshotted', 'upgrading', 'starting'):
            with self.subTest(phase=phase):
                self.setUp()
                self.waiting()
                self.killed_after(phase)
                self.start_over('tenant_one')
                self.committed(tenants=len(self.upgrades()) + 1)

    def test_a_first_call_beside_open_restored_databases_is_refused_by_name_and_the_start_over_still_works(self):
        case = self.case
        self.waiting(self.two_tenants())
        self.assertEqual(case.main('rollback', '--environment', 'staging'), release.EXIT_OK)  # the operator abandons the wait
        self.assertEqual(self.rebuild(), release.EXIT_REFUSED)
        self.assertEqual(case.result(), 'refused runtime_role_rejected')
        self.assertIn('unbound_database_granted: tenant_one, tenant_two', case.log_stream.getvalue())
        self.start_over('tenant_one', 'tenant_two')
        self.committed(tenants=2)

    def test_a_restored_database_left_closed_is_refused_by_the_second_call_with_nothing_changed(self):
        self.waiting()
        self.assertEqual(self.case.main('rollback', '--environment', 'staging'), release.EXIT_OK)
        self.allow_connections('false', 'tenant_one')
        self.assertEqual(self.rebuild(), release.EXIT_HALTED)
        self.refused('tenant_database_closed')
        self.allow_connections('true', 'tenant_one')
        self.committed()

    def test_a_bound_list_that_hangs_after_the_checks_ends_the_rebuild_and_the_restores_stay(self):
        self.waiting()
        with self.case.the_bound_list_hangs('quiescing'):
            self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        self.assertEqual(self.case.result(), 'rolled back tenant_registry_unavailable')
        self.assertFalse((self.case.state / 'halted.json').exists() or self.case.pool.marker.exists())
        self.assert_the_rebuild_can_start_over()

    def test_a_bound_list_that_hangs_at_the_start_of_an_old_rebuild_record_halts_like_every_failed_start(self):
        self.waiting()
        self.killed_after('snapshotted')
        self.case.without_bound(self.case.state / 'run.json')
        with self.case.the_bound_list_hangs('starting'):
            self.assertEqual(self.rebuild(), release.EXIT_FAILED)
        self.assert_halted('bound_databases_unreadable')
        self.assert_the_rebuild_can_start_over()

if __name__ == '__main__':
    unittest.main()
