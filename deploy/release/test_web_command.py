"""Offline CLI admission and rehearsal; fake hosts never run external commands."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from deploy.release import release, web_handover
from deploy.release import test_release as fixtures


def online(document):
    result = copy.deepcopy(document)
    manifest = result['release']
    manifest.update(mode='online', affectedServices=['web'], upgradeModules=[], installModules=[])
    manifest['rollbackPolicy'] = {'oldWritesCompatible': True}
    manifest['compatibilityEvidence'].update(
        apiCompatible=True, sessionCompatible=True, concurrentWritesCompatible=True, jobsCompatible=True)
    return result


class OnlineAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.host = fixtures.ReleaseTest('runTest')
        self.host.setUp()
        self.addCleanup(self.host.doCleanups)

    def test_fresh_valid_online_document_is_refused_before_product_changes(self):
        host = self.host
        host.document = online(host.document)
        self.assertEqual(host.main(), release.EXIT_REFUSED)
        self.assertEqual(host.result(), 'refused document_invalid')
        self.assertFalse(host.product_pulls() or host.compose_stops() or host.worker_mutations())
        self.assertFalse(host.commands('tag') or host.commands('capture') or host.renames())
        self.assertFalse(host.pool.marker.exists())
        self.assertEqual(host.served(), fixtures.OLD)
        self.assertIsNone(release.read_json(host.state / 'run.json'))

    def test_online_pre_stop_journal_is_refused_without_cancelling_or_mutating_it(self):
        host = self.host
        host.interrupted('verified')
        journal = host.phase_record()
        journal['document'] = online(journal['document'])
        release.write_json(host.state / 'run.json', journal)
        self.assertEqual(host.main(), release.EXIT_REFUSED)
        self.assertEqual(host.result(), 'refused online_release_unavailable')
        self.assertFalse(host.product_pulls() or host.compose_stops() or host.worker_mutations())
        self.assertFalse(host.commands('tag') or host.commands('capture') or host.renames())
        self.assertFalse(host.pool.marker.exists())
        self.assertEqual(host.served(), fixtures.OLD)
        self.assertEqual(host.phase_record(), journal)

    def test_online_interrupted_forward_phases_preserve_recovery_state(self):
        host = self.host
        for phase in ('quiescing', 'captured', 'stopping', 'snapshotted', 'opening'):
            with self.subTest(phase=phase):
                host.interrupted(phase)
                journal = host.phase_record()
                journal['document'] = online(journal['document'])
                release.write_json(host.state / 'run.json', journal)
                if phase in ('stopping', 'snapshotted', 'opening'):
                    host.pool.maintenance.mkdir(exist_ok=True)
                    host.pool.marker.touch()
                permit = host.permit.read_bytes() if host.permit.exists() else None
                marker = host.pool.marker.read_bytes() if host.pool.marker.exists() else None
                runtime = (host.worker_running, dict(host.runner.reachable), host.served(),
                           (host.state / 'release.env').read_bytes())
                calls = len(host.runner.calls)
                self.assertEqual(host.main(), release.EXIT_REFUSED)
                self.assertEqual(host.result(), 'refused online_release_unavailable')
                self.assertEqual(host.phase_record(), journal)
                mutations = host.runner.calls[calls:]
                self.assertFalse([call for call in mutations if 'stop' in call or 'start' in call or 'pull' in call or 'tag' in call])
                self.assertEqual(host.permit.read_bytes() if host.permit.exists() else None, permit)
                self.assertEqual(host.pool.marker.read_bytes() if host.pool.marker.exists() else None, marker)
                self.assertEqual((host.worker_running, dict(host.runner.reachable), host.served(),
                                  (host.state / 'release.env').read_bytes()), runtime)

    def test_online_journal_does_not_block_explicit_rollback(self):
        host = self.host
        host.interrupted('snapshotted')
        journal = host.phase_record()
        journal['document'] = online(journal['document'])
        release.write_json(host.state / 'run.json', journal)
        self.assertEqual(host.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(host.served(), fixtures.OLD)
        self.assertFalse((host.state / 'run.json').exists())
        self.assertFalse(host.pool.marker.exists())

    def test_online_journal_already_opened_completes_instead_of_rolling_back(self):
        host = self.host
        host.interrupted('cleanup')
        journal = host.phase_record()
        journal['document'] = online(journal['document'])
        release.write_json(host.state / 'run.json', journal)
        self.assertEqual(host.main(), release.EXIT_OK)
        self.assertEqual(host.served(), fixtures.NEW)
        self.assertFalse(host.compose_stops() or host.renames())

    def test_online_automatic_rollback_phases_keep_their_recovery_path(self):
        host = self.host
        for phase in ('upgrading', 'starting', 'rolling_back'):
            with self.subTest(phase=phase):
                host.interrupted(phase)
                journal = host.phase_record()
                journal['document'] = online(journal['document'])
                release.write_json(host.state / 'run.json', journal)
                self.assertEqual(host.main(), release.EXIT_FAILED)
                self.assertEqual(host.result(), 'rolled back interrupted')
                self.assertEqual(host.served(), fixtures.OLD)
                self.assertFalse((host.state / 'run.json').exists())

    def test_ended_online_run_only_cleans_its_recorded_ending(self):
        host = self.host
        host.interrupted('verified')
        journal = host.phase_record()
        journal.update(document=online(journal['document']), ended={'code': 4, 'result': 'rolled back interrupted'})
        release.write_json(host.state / 'run.json', journal)
        self.assertEqual(host.main(), release.EXIT_FAILED)
        self.assertEqual(host.result(), 'rolled back interrupted')
        self.assertFalse(host.compose_stops() or host.worker_mutations() or host.product_pulls())
        self.assertFalse((host.state / 'run.json').exists())

    def test_emergency_restore_journal_keeps_recovery_available(self):
        host = self.host
        host.interrupted('opening')
        journal = host.phase_record()
        journal.update(document=online(journal['document']), emergency=True)
        release.write_json(host.state / 'run.json', journal)
        self.assertEqual(host.main(), release.EXIT_OK)
        self.assertEqual(host.served(), fixtures.NEW)

    def test_maintenance_release_keeps_existing_driver(self):
        self.assertEqual(self.host.main(), release.EXIT_OK)
        self.assertEqual(self.host.served(), fixtures.NEW)
        self.assertTrue(self.host.compose_stops())


class RehearsalCommandTests(unittest.TestCase):
    def request(self):
        return dict(root='/private/tmp/synthetic-lab', tenant={}, source={}, target={}, expected={}, target_pool='green', readiness={})

    def invoke(self, request=None, *, raw=None, argv=()):
        if raw is None:
            raw = json.dumps(self.request() if request is None else request).encode()
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch.object(release.sys, 'stdin', io.TextIOWrapper(io.BytesIO(raw), encoding='utf-8')), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                code = release.main(['rehearse-web', '--environment', 'lab', *argv], environ={})
            except SystemExit as error:
                code = error.code
        return code, output.getvalue(), errors.getvalue()

    def test_actions_bind_only_their_intended_callable_and_flags(self):
        request, route = self.request(), {'releaseId': 'r2', 'routeRevision': 2}
        for action, reverse, dry_run in (('preflight', False, True), ('switch', False, False), ('reverse', True, False)):
            with self.subTest(action=action), mock.patch.object(web_handover, 'rehearse_web_handover', return_value=route) as handover, \
                    mock.patch.object(web_handover, 'retire_web_generation') as retire, \
                    mock.patch.object(release, 'load_config', side_effect=AssertionError('host config read')):
                code, output, errors = self.invoke(argv=('--action', action))
                self.assertEqual(code, 0, errors)
                self.assertEqual((code, json.loads(output), errors), (0, {'action': action, 'route': route}, ''))
                handover.assert_called_once_with(request['root'], **{k: v for k, v in request.items() if k != 'root'},
                                                 reverse=reverse, dry_run=dry_run)
                retire.assert_not_called()

    def test_default_is_preflight_and_retire_has_its_own_exact_input(self):
        with mock.patch.object(web_handover, 'rehearse_web_handover', return_value={}) as handover:
            code, output, _ = self.invoke()
            self.assertEqual(code, 0)
            self.assertEqual((code, json.loads(output)['action'], handover.call_args.kwargs['dry_run']), (0, 'preflight', True))
        request = dict(root='/private/tmp/synthetic-lab', tenant={}, expected={}, generation={})
        with mock.patch.object(web_handover, 'retire_web_generation', return_value=False) as retire:
            code, output, errors = self.invoke(request, argv=('--action', 'retire'))
            self.assertEqual(code, 0, errors)
            self.assertEqual((code, json.loads(output), errors), (0, {'action': 'retire', 'retired': False}, ''))
            retire.assert_called_once_with(request['root'], tenant={}, expected={}, generation={})

    def test_strict_bounded_single_json_input_rejects_without_dispatch(self):
        valid = json.dumps(self.request())
        invalid = [b'', b'[]', b'null', b'{}', (valid + valid).encode(),
                   valid.replace('"tenant": {}', '"tenant": {}, "tenant": {}').encode(),
                   json.dumps({**self.request(), 'reverse': True}).encode(),
                   json.dumps({**self.request(), 'dry_run': False}).encode(),
                   json.dumps({**self.request(), 'secret': 'private-never-logged'}).encode(),
                   valid.replace('"readiness": {}', '"readiness": NaN').encode(),
                   b' ' * 65537, b'\xff', b'[' * 2000]
        with mock.patch.object(web_handover, 'rehearse_web_handover') as dispatch, \
                mock.patch.object(release, 'load_config', side_effect=AssertionError('host config read')):
            for raw in invalid:
                with self.subTest(raw_length=len(raw)):
                    code, output, errors = self.invoke(raw=raw)
                    self.assertEqual((code, output), (release.EXIT_REFUSED, ''))
                    self.assertEqual(errors, 'RESULT: refused web_rehearsal_refused\n')
            dispatch.assert_not_called()

    def test_operational_options_and_nonlab_environment_refuse_safely(self):
        options = [('--environment', 'production'), ('--tag', 'private-never-logged'), ('--pool', 'private-never-logged'),
                   ('--release', 'private-never-logged'), ('--copy', 'private-never-logged'), ('--note', 'private-never-logged'),
                   ('--restore-plan', 'private-never-logged'), ('--confirm-recovery-keys',),
                   ('--confirm-financial-reconciliation',), ('--start-restored-services',),
                   ('--action', 'private-never-logged'), ('--unknown-private-never-logged',)]
        with mock.patch.object(web_handover, 'rehearse_web_handover') as dispatch, \
                mock.patch.object(release, 'load_config', side_effect=AssertionError('host config read')):
            for argv in options:
                with self.subTest(option=argv[0]):
                    code, output, errors = self.invoke(argv=argv)
                    self.assertEqual((code, output), (release.EXIT_REFUSED, ''))
                    self.assertNotIn('private-never-logged', errors)
            dispatch.assert_not_called()

    def test_dispatch_failure_never_prints_exception_or_request(self):
        for error in (release.ReleaseError('private-never-logged', detail='private-never-logged'),
                      ValueError('private-never-logged'), OSError('private-never-logged')):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(web_handover, 'rehearse_web_handover', side_effect=error):
                code, output, errors = self.invoke()
                self.assertEqual((code, output, errors), (2, '', 'RESULT: refused web_rehearsal_refused\n'))

    def test_unexpected_dispatch_failure_has_a_distinct_safe_result(self):
        with mock.patch.object(web_handover, 'rehearse_web_handover', side_effect=RuntimeError('private-never-logged')):
            code, output, errors = self.invoke()
            self.assertEqual((code, output, errors), (4, '', 'RESULT: failed web_rehearsal_failed\n'))

    def test_action_flag_is_not_available_to_operational_commands(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            with self.assertRaises(SystemExit):
                release.parse_args(['run', '--environment', 'staging', '--action', 'switch'])

    def test_rehearsal_word_in_an_operational_value_does_not_select_lab_command(self):
        args = release.parse_args(['settle-copy', '--environment', 'staging', '--copy', 'copy-1', '--note', 'rehearse-web'])
        self.assertEqual((args.command, args.note), ('settle-copy', 'rehearse-web'))

    def test_repeated_options_and_duplicate_nested_keys_refuse_without_dispatch(self):
        # Duplicates are rejected throughout JSON, before any nested evidence is trusted.
        raw = json.dumps(self.request()).replace('"readiness": {}', '"readiness": {"x": 1, "x": 2}').encode()
        with mock.patch.object(web_handover, 'rehearse_web_handover') as dispatch:
            for argv, body in ((('--environment', 'lab'), None), (('--action', 'switch', '--action', 'reverse'), None),
                               ((), raw)):
                with self.subTest(argv=argv):
                    code, output, errors = self.invoke(raw=body, argv=argv)
                    self.assertEqual((code, output, errors), (2, '', 'RESULT: refused web_rehearsal_refused\n'))
            dispatch.assert_not_called()

    def test_stdin_that_never_closes_has_a_bounded_refusal(self):
        # A pipe with a complete object but no EOF must not hold the CLI indefinitely.
        process = subprocess.Popen(
            [sys.executable, '-B', str(release.ROOT / 'deploy/release/release.py'), 'rehearse-web', '--environment', 'lab'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={'PATH': os.environ.get('PATH', '')})
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.addCleanup(process.wait)
        self.addCleanup(process.stdin.close)
        process.stdin.write(json.dumps(self.request()).encode())
        process.stdin.flush()
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            self.fail('CLI did not bound an unfinished stdin stream')
        self.assertEqual(process.returncode, 2)
        self.assertEqual(process.stdout.read(), b'')
        self.assertEqual(process.stderr.read(), b'RESULT: refused web_rehearsal_refused\n')
        process.stdout.close()
        process.stderr.close()


if __name__ == '__main__':
    unittest.main()
