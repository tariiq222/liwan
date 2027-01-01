# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Provision cleanup effect: what authorises a removal, the order of the steps, and a rerun after a stop at each one.

Every leftover here is made by the real provision (`odoo_effect.Runner.apply_owned`) failing over a fake host, so the records the
cleanup reads are the ones the provision writes. The real-SQL tests use the throwaway cluster of `test_tenant_drop_effect`.
"""
import errno
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import uuid

from deploy.release.tenant_template import BUILD_CONTAINER_SUFFIX, copy_filestore_script, template_name
from tools.shared_saas_lifecycle import odoo_effect
from tools.shared_saas_lifecycle import provision_cleanup_effect as effect
from tools.shared_saas_lifecycle import tenant_drop_effect as drop
from tools.shared_saas_lifecycle import tenant_drop_files as files
from tools.shared_saas_lifecycle.odoo_effect import EffectError
from tools.shared_saas_lifecycle.test_founding_execution_host import ATTEMPT, DATABASE, request as founded_request
from tools.shared_saas_lifecycle.test_tenant_drop_effect import POSTGRES_AVAILABLE, PostgresCluster

OTHER_ATTEMPT = '99999999-9999-4999-8999-999999999999'
STEPS = ('database', 'filestore', 'credential', 'classification', 'pending', 'reservation', 'gate')


def provision_request(root, *, founded=False, attempt=ATTEMPT):
    value = founded_request(root)
    value['attemptId'] = attempt
    if not founded:
        del value['founding'], value['foundingExecution'], value['job']['foundingSha256']
    return value


def cleanup_request(root, *, founded=False, **over):
    value = provision_request(root, founded=founded)
    for key in ('admin', 'companyName', 'founding'):
        value.pop(key, None)
    return {**value, 'action': 'clean_up', **over}


class Stopped(BaseException):
    """The process died right after a step."""


class FakeHost(drop.LocalBackend):
    """In-memory databases, sessions and containers; the filestore is a real temporary directory."""

    def __init__(self, root):
        super().__init__({}, {'odoo': root / 'data'})
        self.databases = set()
        self.containers = []
        self.writers = 0
        self.copying = False
        self.dropped = []

    def psql(self, service, database, sql):
        if (service, database) != ('db', 'postgres'):
            raise AssertionError('only the maintenance database of the shared stack is asked')
        if 'FROM pg_database WHERE datname = ' in sql:
            return 'true|\n' if sql.rsplit("'", 2)[1] in self.databases else ''
        if sql == effect.writer_sql(DATABASE):
            return f'{self.writers}\n'
        if sql.startswith('SELECT count(*) FROM pg_stat_activity WHERE datname = '):
            return '0\n'
        name = sql.removeprefix('DROP DATABASE "').removesuffix('" WITH (FORCE)')
        self.databases.remove(name)
        self.dropped.append(name)
        return ''

    def command(self, args, *, stdin='', timeout=90):
        if args[:2] == ['docker', 'ps']:
            return '\n'.join(self.containers)
        if args[-1] == effect.COPY_PROBE:
            return json.dumps(self.copying) + '\n'
        raise EffectError('runtime_command_failed')


class CleanupCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='liwan-provision-cleanup-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.filestores = self.root / 'data' / 'filestore'
        self.filestores.mkdir(parents=True)
        self.host = FakeHost(self.root)
        self.permits = []

    # ---- a provision that failed -----------------------------------------------------------------------

    def create_workspace(self):
        self.host.databases.add(DATABASE)
        (self.filestores / DATABASE / 'ab').mkdir(parents=True)
        (self.filestores / DATABASE / 'ab' / ('c' * 40)).write_bytes(b'template file')

    def fail_provision(self, *, founded=False, attempt=ATTEMPT, preflight=lambda: False, clone=None, code='runtime_command_failed'):
        """The real provision over the fake host. It dies in its first tenant write after the clone (or in `preflight` or `clone`)."""
        runner = odoo_effect.Runner(provision_request(self.root, founded=founded, attempt=attempt))
        runner.permit = lambda stage: None
        runner.command = self.host.command
        runner.preflight = preflight
        runner.exists = lambda: DATABASE in self.host.databases
        runner.filestore_exists = lambda: (self.filestores / DATABASE).exists()
        runner.clone_template = clone or self.create_workspace
        with self.assertRaisesRegex(EffectError, f'^{code}$'):
            runner.apply_owned()

    def fail_before_the_reservation(self, **kwargs):
        def refuse():
            raise EffectError('foreign_project')
        self.fail_provision(preflight=refuse, code='foreign_project', **kwargs)

    def fail_before_the_database(self):
        """Reserved, then the template build or the CREATE DATABASE failed: neither a database nor a filestore was made."""
        def refuse():
            raise EffectError('runtime_command_failed')
        self.fail_provision(clone=refuse)

    # ---- the cleanup -----------------------------------------------------------------------------------

    def cleanup(self, **request):
        subject = effect.ProvisionCleanup(cleanup_request(self.root, **request), self.host, self.permits.append)
        subject.runner.command = self.host.command
        return subject

    def run_cleanup(self, **request):
        return self.cleanup(**request).run()

    def path(self, directory, suffix='.json'):
        return self.root / directory / (DATABASE + suffix)

    def rewrite(self, path, **change):
        path.write_text(json.dumps({**json.loads(path.read_text()), **change}))

    def everything(self):
        """Every path with its content, and the databases: equal before and after means nothing changed."""
        return ({str(path): path.read_bytes() if path.is_file() else None for path in self.root.rglob('*')}, set(self.host.databases))

    def refuse(self, code, **request):
        before = self.everything()
        with self.assertRaisesRegex(EffectError, f'^{code}$'):
            self.run_cleanup(**request)
        self.assertEqual(self.everything(), before)

    def assert_clean(self):
        self.assertEqual(self.host.databases, set())
        self.assertEqual(list(self.filestores.glob('*')), [])
        for directory, suffix in (('credentials', '.json'), ('classifications', '.json'), ('reservations', '.json'), ('founding-executions', '.pending')):
            self.assertFalse(self.path(directory, suffix).exists(), directory)
        self.assertFalse((self.root / odoo_effect.GATE_NAME).exists())


class CleanupTests(CleanupCase):
    def test_removes_all_five_artefacts_and_archives_the_gate(self):
        self.fail_provision()
        owner = (self.root / odoo_effect.GATE_NAME / 'owner.json').read_bytes()
        for directory in ('credentials', 'classifications', 'reservations'):
            self.assertTrue(self.path(directory).is_file())
        result = self.run_cleanup()
        self.assertEqual({step: result[step]['state'] for step in STEPS}, {
            'database': 'dropped', 'filestore': 'removed', 'credential': 'removed', 'classification': 'removed', 'pending': 'absent',
            'reservation': 'removed', 'gate': 'released'})
        self.assertEqual(self.permits, ['clean-up'])
        self.assert_clean()
        self.assertEqual((self.root / 'runtime-gate-history' / ATTEMPT / 'owner.json').read_bytes(), owner)
        self.assertEqual(self.host.dropped, [DATABASE])

    def test_nothing_left_is_done_without_a_permit(self):
        self.fail_provision()
        self.run_cleanup()
        self.permits.clear()
        self.assertEqual({self.run_cleanup()[step]['state'] for step in STEPS}, {'absent'})
        self.assertEqual(self.permits, [])

    def test_another_workspace_is_untouched(self):
        other = 'liwan_scratch_' + 'f' * 32
        self.fail_provision()
        self.host.databases.add(other)
        kept = [self.filestores / other, *(self.root / directory / (other + '.json') for directory in ('credentials', 'classifications', 'reservations'))]
        for path in kept:
            path.write_text('{}')
        self.run_cleanup()
        self.assertEqual(self.host.databases, {other})
        self.assertTrue(all(path.read_text() == '{}' for path in kept))

    def test_refuses_a_completed_workspace(self):
        self.fail_provision()
        for content in ('{}', ''):  # its presence decides, whatever it holds
            with self.subTest(content=content):
                self.path('reservations', '.complete').write_text(content)
                self.refuse('provision_completed')

    def refuse_while_unreadable(self, path, code):
        """`path` is there, but the disk or the permissions do not let it be examined."""
        real, before = os.lstat, self.everything()

        def lstat(target, **kwargs):
            if os.fspath(target) == str(path):
                raise OSError(code, os.strerror(code))
            return real(target, **kwargs)
        with mock.patch.object(effect.os, 'lstat', lstat), self.assertRaisesRegex(EffectError, '^state_unreadable$'):
            self.run_cleanup(founded=True)
        self.assertEqual(self.everything(), before)

    def test_refuses_a_completed_workspace_whose_completion_cannot_be_read(self):
        self.fail_provision(founded=True)
        completion = self.path('reservations', '.complete')
        completion.write_text('{}')
        for code in (errno.EIO, errno.EACCES, errno.ENOTDIR, errno.ELOOP):
            with self.subTest(code=errno.errorcode[code]):
                self.refuse_while_unreadable(completion, code)

    def test_only_not_found_means_absent_for_every_record(self):
        self.fail_provision(founded=True)
        gate = self.root / odoo_effect.GATE_NAME
        for path in (gate, gate / 'owner.json', self.root / 'reservations', self.path('reservations'), self.path('credentials'),
                     self.path('classifications'), self.path('founding-executions', '.pending')):
            for code in (errno.EIO, errno.EACCES, errno.ENOTDIR):
                with self.subTest(path=path.name, parent=path.parent.name, code=errno.errorcode[code]):
                    self.refuse_while_unreadable(path, code)

    def test_a_record_the_file_helpers_call_absent_while_it_is_there_refuses(self):
        """From Python 3.14 `Path.exists` answers False on any error, so the helpers' word alone is no proof."""
        self.fail_provision(founded=True)
        real = files._entry_state
        for path in (self.path('credentials'), self.path('classifications'), self.path('founding-executions', '.pending'), self.path('reservations')):
            with self.subTest(path=path.parent.name), \
                    mock.patch.object(files, '_entry_state', lambda target, path=path: 'absent' if target == path else real(target)):
                self.refuse('state_unreadable', founded=True)
        read = files.read_record
        for directory, suffix in (('reservations', '.json'), ('founding-executions', '.pending')):
            with self.subTest(read=directory), mock.patch.object(
                    files, 'read_record', lambda parent, name, lost=DATABASE + suffix: None if name == lost else read(parent, name)):
                self.refuse('state_unreadable', founded=True)

    def test_refuses_a_foreign_attempt(self):
        """The reservation, then the gate: each record of another attempt, request, payload or later fence."""
        self.fail_provision()
        gate = self.root / odoo_effect.GATE_NAME / 'owner.json'
        foreign = ({'attemptId': OTHER_ATTEMPT}, {'digest': 'e' * 64}, {'fence': 2}, {'fence': True}, {'fence': '1'}, {'extra': 1})
        for path, changes in ((self.path('reservations'), (*foreign, {'requestId': OTHER_ATTEMPT}, {'state': 'other'})), (gate, foreign)):
            original = path.read_text()
            for change in changes:
                with self.subTest(path=path.parent.name, change=change):
                    self.rewrite(path, **change)
                    self.refuse('provision_attempt_mismatch')
                    path.write_text(original)
        self.run_cleanup()
        self.assert_clean()

    def test_refuses_a_gate_whose_owner_cannot_be_read(self):
        self.fail_provision()
        owner = self.root / odoo_effect.GATE_NAME / 'owner.json'
        for content in ('', '{"attemptId": "1'):
            with self.subTest(content=content):
                owner.write_text(content)
                self.refuse('provision_gate_unreadable')
        owner.unlink()
        self.refuse('provision_gate_unreadable')

    def test_refuses_a_database_without_a_reservation(self):
        """`existing_target_refused` leaves this attempt's gate beside somebody else's workspace: the gate authorises no removal."""
        self.create_workspace()
        self.fail_provision(code='existing_target_refused')
        self.assertTrue((self.root / odoo_effect.GATE_NAME).exists())
        self.refuse('provision_unreserved')
        self.host.databases.clear()
        self.refuse('provision_unreserved')  # the filestore alone
        shutil.rmtree(self.filestores / DATABASE)
        for directory in ('credentials', 'classifications'):
            with self.subTest(directory=directory):
                self.path(directory).write_text('{}')
                self.refuse('provision_unreserved')
                self.path(directory).unlink()
        self.run_cleanup()
        self.assert_clean()

    def test_accepts_a_fence_raised_by_lease_expiry(self):
        self.fail_provision()
        recorded = json.loads((self.root / odoo_effect.GATE_NAME / 'owner.json').read_text())
        self.assertEqual(recorded['fence'], 1)
        self.run_cleanup(fence=2)
        self.assert_clean()
        # the archived evidence still names the fence the provision ran under
        self.assertEqual(json.loads((self.root / 'runtime-gate-history' / ATTEMPT / 'owner.json').read_text()), recorded)

    def test_refuses_a_live_writer(self):
        self.fail_provision()
        for name in ('liwan-shared-tests-effect-11111111-install', 'liwan-shared-tests-effect-99999999-observe-abcd1234',
                     'liwan-shared-tests' + BUILD_CONTAINER_SUFFIX):
            with self.subTest(container=name):
                self.host.containers = ['liwan-shared-tests-odoo-1', name]
                self.refuse('runtime_writer_present')
        self.host.containers = ['liwan-shared-tests-odoo-1']
        self.host.writers = 1
        self.refuse('runtime_writer_present')
        self.host.writers, self.host.copying = 0, True
        self.refuse('runtime_writer_present')
        self.host.copying = False
        lock = odoo_effect.RuntimeLock(self.root)
        lock.acquire()
        self.refuse('runtime_requires_intervention')
        lock.release()
        self.run_cleanup()
        self.assert_clean()

    def test_an_unclear_writer_observation_refuses(self):
        self.fail_provision()
        for name, value in (('writers', 'many'), ('writers', ''), ('copying', None), ('copying', 0)):
            with self.subTest(name=name, value=value):
                before = getattr(self.host, name)
                setattr(self.host, name, value)
                self.refuse('writer_observation_invalid')
                setattr(self.host, name, before)

    def test_the_state_is_proven_again_after_the_permit(self):
        self.fail_provision()

        def completed_meanwhile(_stage):
            self.path('reservations', '.complete').write_text('{}')
        subject = self.cleanup()
        subject.permit = completed_meanwhile
        with self.assertRaisesRegex(EffectError, '^provision_completed$'):
            subject.run()
        self.assertEqual(self.host.databases, {DATABASE})

    def test_a_refused_permit_changes_nothing(self):
        self.fail_provision()
        before = self.everything()

        def refuse(_stage):
            raise EffectError('authority_lost')
        subject = self.cleanup()
        subject.permit = refuse
        with self.assertRaisesRegex(EffectError, '^authority_lost$'):
            subject.run()
        self.assertEqual(self.everything(), before)

    def test_the_lock_is_held_to_the_last_step_and_released_after_it(self):
        self.fail_provision()

        def attempt_while_running(_stage):
            with self.assertRaisesRegex(EffectError, '^runtime_requires_intervention$'):
                odoo_effect.RuntimeLock(self.root).acquire()
        subject = self.cleanup()
        subject.permit = attempt_while_running
        real = odoo_effect.RuntimeGate.complete

        def complete(gate, **kwargs):
            real(gate, **kwargs)
            attempt_while_running('gate')
        with mock.patch.object(odoo_effect.RuntimeGate, 'complete', complete):
            subject.run()
        lock = odoo_effect.RuntimeLock(self.root)
        lock.acquire()
        lock.release()

    def stop_after(self, count, *, founded):
        """Kill the run right after its `count`-th physical change (from 1; the filestore rename is a change of its own)."""
        done = []

        def counted(operation, changes=lambda *args, **kwargs: True):
            def run(*args, **kwargs):
                result = operation(*args, **kwargs)
                if changes(*args, **kwargs):
                    done.append(operation)
                    if len(done) == count:
                        raise Stopped
                return result
            return run
        with mock.patch.object(self.host, 'psql', counted(self.host.psql, lambda _s, _d, sql: sql.startswith('DROP'))), \
                mock.patch.object(files.os, 'rename', counted(os.rename, lambda source, _target: Path(source).parent == self.filestores)), \
                mock.patch.object(files, '_remove_tree', counted(files._remove_tree)), \
                mock.patch.object(files, 'remove_file', counted(files.remove_file, lambda _p, name, dry: not dry)), \
                mock.patch.object(odoo_effect.RuntimeGate, 'complete', counted(odoo_effect.RuntimeGate.complete)), \
                self.assertRaises(Stopped):
            self.run_cleanup(founded=founded)

    def test_rerun_after_a_stop_at_each_step(self):
        # drop, filestore rename and removal, three files (and the pending write of a founded one), gate
        for founded, changes in ((False, 7), (True, 8)):
            for count in range(1, changes + 1):
                with self.subTest(founded=founded, count=count):
                    self.setUp()
                    self.fail_provision(founded=founded)
                    self.stop_after(count, founded=founded)
                    self.run_cleanup(founded=founded)
                    self.assert_clean()

    def test_gate_only_failure_releases_the_gate(self):
        self.fail_before_the_reservation()
        self.assertFalse((self.root / 'reservations').exists())
        result = self.run_cleanup()
        self.assertEqual({step for step in STEPS if result[step]['state'] != 'absent'}, {'gate'})
        self.assert_clean()
        self.assertTrue((self.root / 'runtime-gate-history' / ATTEMPT / 'owner.json').is_file())

    def test_a_failure_before_any_filestore_existed_is_cleaned(self):
        """No `filestore/` at all: only the gate, a torn reservation, then a reservation whose database was never made."""
        for fail, left in ((self.fail_before_the_reservation, {'gate'}), (self.torn_reservation, {'reservation', 'gate'}),
                           (self.fail_before_the_database, {'credential', 'classification', 'reservation', 'gate'})):
            with self.subTest(fail=fail.__name__):
                self.setUp()
                fail()
                self.filestores.rmdir()
                result = self.run_cleanup()
                self.assertEqual({step for step in STEPS if result[step]['state'] != 'absent'}, left)
                self.assert_clean()

    def test_a_missing_filestore_root_beside_the_database_refuses(self):
        """The clone makes the files right after the database, so a root that is gone means the volume is not the one they are on."""
        self.fail_provision()
        shutil.rmtree(self.filestores)
        self.refuse('path_invalid')

    def test_an_existing_filestore_root_is_checked_the_same_without_a_database(self):
        self.fail_before_the_database()
        elsewhere = self.root / 'elsewhere'
        (elsewhere / DATABASE).mkdir(parents=True)
        (self.filestores / DATABASE).symlink_to(elsewhere / DATABASE)
        self.refuse('path_symlink')
        (self.filestores / DATABASE).unlink()
        self.filestores.rmdir()
        self.filestores.symlink_to(elsewhere)
        self.refuse('path_invalid')
        self.filestores.unlink()
        self.filestores.parent.rmdir()  # no data directory: the wrong container or volume
        self.refuse('path_invalid')

    def torn_reservation(self):
        self.fail_before_the_reservation()
        (self.root / 'reservations').mkdir(mode=0o700)
        self.path('reservations').write_text('{"requestId": "2222')

    def test_torn_reservation(self):
        self.torn_reservation()
        self.create_workspace()
        self.refuse('provision_unreserved')
        self.host.databases.clear()
        self.refuse('provision_unreserved')
        shutil.rmtree(self.filestores / DATABASE)
        (self.root / 'credentials').mkdir(mode=0o700)
        self.path('credentials').write_text('{}')
        self.refuse('provision_unreserved')
        self.path('credentials').unlink()
        result = self.run_cleanup()
        self.assertEqual({step for step in STEPS if result[step]['state'] != 'absent'}, {'reservation', 'gate'})
        self.assert_clean()

    def test_a_torn_reservation_without_the_gate_of_this_attempt_stays(self):
        self.torn_reservation()
        gate = self.root / odoo_effect.GATE_NAME
        self.rewrite(gate / 'owner.json', attemptId=OTHER_ATTEMPT)
        self.refuse('provision_attempt_mismatch')
        shutil.rmtree(gate)
        self.refuse('provision_unreserved')

    def test_a_reservation_without_a_gate_still_authorises_the_removal(self):
        """`close_founding` moved the gate to history; the reservation is the proof."""
        self.fail_provision()
        shutil.rmtree(self.root / odoo_effect.GATE_NAME)
        self.assertEqual(self.run_cleanup()['gate'], {'state': 'absent'})
        self.assert_clean()

    def test_founded_attempt_clears_pending_and_keeps_admission(self):
        self.fail_provision(founded=True)
        admission, stopped = self.path('founding-executions'), self.path('founding-executions', '.stopped')
        self.assertTrue(self.path('founding-executions', '.pending').is_file())
        stopped.write_text('{"closed": true}')
        kept = admission.read_bytes(), stopped.read_bytes()
        self.assertEqual(self.run_cleanup(founded=True)['pending'], {'state': 'removed'})
        self.assert_clean()
        self.assertEqual((admission.read_bytes(), stopped.read_bytes()), kept)

    def test_refuses_the_pending_write_of_another_attempt(self):
        self.fail_provision(founded=True)
        pending = self.path('founding-executions', '.pending')
        original = pending.read_text()
        for content in ('{"unknown": "writer"}', original.replace(ATTEMPT, OTHER_ATTEMPT)):
            with self.subTest(content=content[:20]):
                pending.write_text(content)
                self.refuse('provision_attempt_mismatch', founded=True)
        pending.write_text('{"attemptId": "1')  # torn by the crash: the reservation proves whose it is
        self.run_cleanup(founded=True)
        self.assert_clean()

    def test_same_database_name_can_be_reserved_again(self):
        self.fail_provision()
        self.run_cleanup()
        self.fail_provision(attempt=OTHER_ATTEMPT)  # reserves, creates and fails after the clone, like the first one
        self.assertEqual(json.loads(self.path('reservations').read_text())['attemptId'], OTHER_ATTEMPT)
        self.assertEqual(odoo_effect.gate_owner(self.root), OTHER_ATTEMPT)
        self.refuse('provision_attempt_mismatch')  # the first attempt has no claim on the second one's workspace

    def test_dry_run_changes_nothing(self):
        self.fail_provision(founded=True)
        before = self.everything()
        result = self.run_cleanup(founded=True, dryRun=True)
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.permits, [])
        self.assertIs(result['dryRun'], True)
        self.assertEqual({step: result[step]['state'] for step in STEPS}, {
            **dict.fromkeys(STEPS, 'would_remove'), 'database': 'would_drop', 'gate': 'would_release'})
        self.path('reservations', '.complete').write_text('{}')
        self.refuse('provision_completed', founded=True, dryRun=True)  # a dry run answers what a real run would

    def test_a_link_in_place_of_an_artefact_refuses_before_the_first_removal(self):
        self.fail_provision()
        outside = self.root / 'outside.json'
        outside.write_text('{}')
        for directory in ('credentials', 'classifications'):
            path = self.path(directory)
            content = path.read_text()
            path.unlink()
            path.symlink_to(outside)
            with self.subTest(directory=directory):
                self.refuse('path_symlink')
            path.unlink()
            path.write_text(content)
        store = self.filestores / DATABASE
        store.rename(self.root / 'elsewhere')
        store.symlink_to(self.root / 'elsewhere')
        self.refuse('path_symlink')


class RequestTests(CleanupCase):
    def test_a_request_that_does_not_fit_the_schema_is_refused(self):
        name = 'liwan_acme'
        customer = cleanup_request(self.root)
        customer['job']['binding'].update(database=name, filestore=name)
        for request in (customer, cleanup_request(self.root, action='apply'), cleanup_request(self.root, dryRun=1),
                        cleanup_request(self.root, extra=1), {**cleanup_request(self.root, founded=True), 'foundingExecution': None}):
            with self.subTest(request=request.get('action')), self.assertRaisesRegex(EffectError, '^input_invalid$'):
                effect.ProvisionCleanup(request, self.host, self.permits.append)

    def main(self, line):
        out = io.StringIO()
        handlers = [signal.getsignal(signum) for signum in odoo_effect.TERMINATION_SIGNALS]
        code = effect.main(io.StringIO(line), out)
        self.assertEqual([signal.getsignal(signum) for signum in odoo_effect.TERMINATION_SIGNALS], handlers)
        return code, json.loads(out.getvalue())

    def test_main_answers_one_line_and_only_an_allowlisted_code(self):
        line = json.dumps(cleanup_request(self.root)) + '\n'
        with mock.patch.object(effect.ProvisionCleanup, 'run', return_value={'dryRun': False}):
            self.assertEqual(self.main(line), (0, {'result': {'dryRun': False}}))
        for error, code in ((EffectError('provision_unreserved'), 'provision_unreserved'), (EffectError('/private/path'), 'provision_cleanup_failed'),
                            (RuntimeError('secret detail'), 'provision_cleanup_failed')):
            with self.subTest(code=code), mock.patch.object(effect.ProvisionCleanup, 'run', side_effect=error):
                self.assertEqual(self.main(line), (1, {'error_code': code}))
        self.assertEqual(self.main('not json\n'), (1, {'error_code': 'provision_cleanup_failed'}))
        self.assertEqual(self.main('x' * (odoo_effect.MAX_OUTPUT + 1)), (1, {'error_code': 'input_invalid'}))


class CopyProbeTests(unittest.TestCase):
    """The probe that runs in the `odoo` container, over a made-up process table."""

    def probe(self, *commands):
        with tempfile.TemporaryDirectory() as raw:
            table = Path(raw)
            (table / 'self').mkdir()
            (table / '7').mkdir()  # a process that ended while the table was read
            for pid, argv in enumerate(commands, 100):
                (table / str(pid)).mkdir()
                (table / str(pid) / 'cmdline').write_bytes('\0'.join(argv).encode())
            done = subprocess.run([sys.executable, '-I', '-c', effect.COPY_PROBE], input=effect.copy_probe_input(DATABASE, str(table)),
                                  text=True, capture_output=True, check=True)
        return json.loads(done.stdout)

    def test_only_a_process_that_works_on_this_filestore_counts(self):
        template = template_name('sha256:' + 'e' * 64, ['liwan_core'])
        python = '/opt/venv/bin/python'
        self.assertIs(self.probe([python, '-c', copy_filestore_script(template, DATABASE)]), True)
        self.assertIs(self.probe([python, '-c', copy_filestore_script(template, 'liwan_scratch_' + 'f' * 32)],
                                 ['odoo: WorkerCron 12 ' + DATABASE], ['odoo', '-c', '/etc/odoo/odoo.conf']), False)
        self.assertIs(self.probe(), False)


@unittest.skipUnless(POSTGRES_AVAILABLE, 'initdb, pg_ctl and psql are required for the real PostgreSQL tests')
class RealSqlTests(unittest.TestCase):
    """The writer query against a real throwaway server."""

    @classmethod
    def setUpClass(cls):
        cls.cluster = PostgresCluster()
        cls.addClassCleanup(cls.cluster.stop)
        cls.backend = drop.LocalBackend({'db': cls.cluster.argv}, {})

    def setUp(self):
        self.database = 'liwan_scratch_' + uuid.uuid4().hex
        self.cluster.sql('postgres', f'CREATE DATABASE "{self.database}"')

    def writers(self):
        return int(self.backend.psql('db', 'postgres', effect.writer_sql(self.database)))

    def session(self, database, statement, role='postgres'):
        """A client that is still running `statement`, or idles after it when the statement ends."""
        argv = list(self.cluster.argv)
        argv[argv.index('-U') + 1] = role
        child = subprocess.Popen(argv + ['-X', '-q', '-d', database], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(child.wait, 5)
        self.addCleanup(child.kill)
        self.addCleanup(child.stdin.close)
        child.stdin.write(statement + ';\n')
        child.stdin.flush()
        deadline = time.monotonic() + 5
        while self.cluster.sql('postgres', f"SELECT count(*) FROM pg_stat_activity WHERE query = '{statement};'") == '0':
            self.assertLess(time.monotonic(), deadline, 'the session never started its statement')
            time.sleep(0.02)

    def test_an_active_statement_that_names_the_database_is_a_writer(self):
        self.assertEqual(self.writers(), 0)
        self.session('postgres', f'SELECT pg_sleep(30) /* {self.database} */')
        self.assertEqual(self.writers(), 1)

    def test_an_active_admin_session_inside_the_database_is_a_writer(self):
        self.session(self.database, 'SELECT pg_sleep(31)')
        self.assertEqual(self.writers(), 1)

    def test_idle_sessions_other_databases_and_the_serving_role_are_not_writers(self):
        self.session('postgres', f'SELECT 1 /* {self.database} */')
        self.session('postgres', 'SELECT pg_sleep(32)')
        self.session(self.database, 'SELECT pg_sleep(33)', role='odoo')
        time.sleep(0.2)  # the first statement ends
        self.assertEqual(self.writers(), 0)
        self.assertEqual(self.backend.drop_database('db', self.database, dry_run=False)['state'], 'dropped')


if __name__ == '__main__':
    unittest.main()
