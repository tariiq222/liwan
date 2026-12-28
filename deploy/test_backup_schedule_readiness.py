# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Cold-start readiness at the live scheduler boundary; no real service or email."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from deploy.backup import cli, daily, schedule
from deploy.test_backup_schedule import DAILY_HOUR, Clock, age_reply, ok_reply


class TestLiveScheduleReadiness(unittest.TestCase):
    def test_startup_recovery_precedes_daily_attempt_and_captures_each_kind_only_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for name in ('pg_dump', 'pg_isready'):
                (root / name).touch()
            config = schedule.ScheduleConfig(root / 'work', root / 'data', root / 'pg_dump',
                                             pg_host='127.0.0.1', pg_port='15433', pg_user='backup')
            calls, probes = [], []
            ready = False

            def probe(argv, **_options):
                nonlocal ready
                # A wait is not a daily capture attempt, even when a due ledger exists.
                for source in ('a', 'b'):
                    state = daily.read(config.daily_path(source))
                    self.assertTrue(state is None or state.state == 'owed')
                probes.append(argv)
                ready = len(probes) >= 3
                return subprocess.CompletedProcess(argv, 0 if ready else 2, '', '')

            def command(argv, *, stdout):
                calls.append(argv)
                if argv[0] == 'capture' and not ready:
                    return cli.EXIT_REFUSED
                code, payload = age_reply(60) if argv[0] == 'age' else ok_reply(argv)
                stdout.write(payload)
                return code

            clock = Clock()
            stop = threading.Event()
            with mock.patch('subprocess.run', side_effect=probe), mock.patch.object(cli, 'main', side_effect=command), \
                    mock.patch.object(stop, 'wait', side_effect=lambda seconds: setattr(clock, 'now', clock.now + seconds) or False), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = schedule.run(config, now=DAILY_HOUR, clock=clock, tenants=lambda: ['a', 'b'], alert=lambda _args: 0,
                                      stop=stop)
            self.assertEqual(result, schedule.EXIT_OK)
            self.assertEqual(len(probes), 3)
            captures = [(args[args.index('--tenant') + 1], args[args.index('--kind') + 1])
                        for args in calls if args[0] == 'capture']
            self.assertEqual(captures, [('a', 'hourly'), ('a', 'daily'), ('b', 'hourly'), ('b', 'daily')])
            for source in ('a', 'b'):
                self.assertEqual((daily.read(config.daily_path(source)).state,
                                  daily.read(config.daily_path(source)).attempts), ('ok', 1))


class TestPostgresReadiness(unittest.TestCase):
    @contextlib.contextmanager
    def fixture(self, *, host='127.0.0.1'):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / 'pg_isready').touch()
            config = schedule.ScheduleConfig(root / 'work', root / 'data', root / 'pg_dump',
                                             pg_host=host, pg_port='15433', pg_user='backup')
            clock, stop = Clock(), threading.Event()
            with mock.patch.dict('os.environ', {}, clear=True), \
                    mock.patch.object(stop, 'wait', side_effect=lambda seconds: setattr(clock, 'now', clock.now + seconds) or False):
                yield config, clock, stop

    def test_a_listener_that_never_responds_exhausts_one_bounded_wait(self):
        with self.fixture() as (config, clock, stop):
            with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], 2)) as probe:
                self.assertFalse(schedule.wait_for_postgres(config, stop, stop.is_set, clock))
            self.assertEqual(clock.now, 60)
            self.assertEqual(probe.call_count, 60)
            self.assertLessEqual(max(call.kwargs['timeout'] for call in probe.call_args_list), 2)

    def test_acceptance_after_the_readiness_deadline_does_not_start_a_capture(self):
        with self.fixture() as (config, clock, stop):
            def late(_argv, **_options):
                clock.now = 61
                return subprocess.CompletedProcess([], 0)
            with mock.patch('subprocess.run', side_effect=late):
                self.assertFalse(schedule.wait_for_postgres(config, stop, stop.is_set, clock))

    def test_stop_during_a_probe_prevents_another_probe_or_capture(self):
        with self.fixture() as (config, clock, stop):
            def stopped(_argv, **_options):
                stop.set()
                return subprocess.CompletedProcess([], 2)
            with mock.patch('subprocess.run', side_effect=stopped) as probe:
                self.assertFalse(schedule.wait_for_postgres(config, stop, stop.is_set, clock))
            self.assertEqual(probe.call_count, 1)

    def test_a_control_run_deadline_is_not_extended_by_readiness(self):
        with self.fixture() as (config, clock, stop):
            with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], 2)) as probe:
                self.assertFalse(schedule.wait_for_postgres(config, stop, lambda: clock() >= 3, clock))
            self.assertEqual((clock.now, probe.call_count), (3, 3))

    def test_invalid_or_unknown_probe_results_never_retry(self):
        for result in (3, 99, -15):
            with self.subTest(result=result), self.fixture() as (config, clock, stop):
                with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], result)) as probe:
                    self.assertFalse(schedule.wait_for_postgres(config, stop, stop.is_set, clock))
                self.assertEqual((clock.now, probe.call_count), (0, 1))

    def test_missing_or_hung_probe_is_not_a_startup_retry(self):
        for error in (OSError('missing'), subprocess.TimeoutExpired('probe', 2)):
            with self.subTest(error=type(error).__name__), self.fixture() as (config, clock, stop):
                with mock.patch('subprocess.run', side_effect=error) as probe:
                    self.assertFalse(schedule.wait_for_postgres(config, stop, stop.is_set, clock))
                self.assertEqual((clock.now, probe.call_count), (0, 1))

    def test_only_explicit_literal_loopback_connections_are_probed(self):
        for host in (None, 'db', 'localhost', '10.0.0.1', '/run/postgresql'):
            with self.subTest(host=host), self.fixture(host=host) as (config, clock, stop):
                with mock.patch('subprocess.run') as probe:
                    self.assertTrue(schedule.wait_for_postgres(config, stop, stop.is_set, clock))
                probe.assert_not_called()

    def test_libpq_address_and_service_overrides_are_not_probed_as_local(self):
        for key in ('PGHOSTADDR', 'PGSERVICE'):
            with self.subTest(key=key), self.fixture() as (config, clock, stop):
                with mock.patch.dict('os.environ', {key: 'elsewhere'}), mock.patch('subprocess.run') as probe:
                    self.assertTrue(schedule.wait_for_postgres(config, stop, stop.is_set, clock))
                probe.assert_not_called()

    def test_the_probe_uses_the_configured_client_and_connection_without_a_password_argument(self):
        with self.fixture(host='::1') as (config, clock, stop):
            with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0)) as probe:
                self.assertTrue(schedule.wait_for_postgres(config, stop, stop.is_set, clock))
            self.assertEqual(probe.call_args.args[0], [str((config.pg_dump.parent / 'pg_isready').resolve()), '-q', '-t', '1', '-d',
                                                      'postgres', '-h', '::1', '-p', '15433', '-U', 'backup'])


class TestReadinessFailureState(unittest.TestCase):
    def test_unready_database_does_not_spend_the_daily_attempt_or_start_copy_commands(self):
        with TestPostgresReadiness().fixture() as (config, clock, stop):
            commands, alerts = [], []
            def command(argv, *, stdout):
                commands.append(argv[0])
                stdout.write(age_reply(60)[1])
                return 0
            with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], 2)), \
                    mock.patch.object(cli, 'main', side_effect=command), contextlib.redirect_stderr(io.StringIO()):
                result = schedule.run(config, now=DAILY_HOUR, clock=clock, stop=stop, tenants=lambda: ['a', 'b'],
                                      alert=lambda argv: alerts.append(argv) or 0)
            self.assertEqual(result, schedule.EXIT_FAILED)
            self.assertEqual(commands, ['age', 'age'])
            for source in ('a', 'b'):
                state = daily.read(config.daily_path(source))
                self.assertEqual((state.state, state.attempts), ('owed', 0))
            self.assertTrue(any(schedule.REASON_POSTGRES in argv for argv in alerts))

    def test_readiness_exhaustion_reports_unknown_capture_and_freshness_without_a_success_receipt(self):
        with TestPostgresReadiness().fixture() as (config, clock, stop):
            report_dir = config.work_root.parent / 'reports'
            report_dir.mkdir()
            config = dataclasses.replace(config, report_dir=report_dir, control_db='backup_fixture')
            def command(_argv, *, stdout):
                stdout.write(age_reply(60)[1])
                return 0
            with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], 2)), \
                    mock.patch.object(cli, 'main', side_effect=command), contextlib.redirect_stderr(io.StringIO()):
                result = schedule.run(config, now=DAILY_HOUR, clock=clock, stop=stop,
                                      control_mode='daily', alert=lambda _argv: 0)
            self.assertEqual(result, schedule.EXIT_FAILED)
            report = json.loads((report_dir / 'control-plane.json').read_text())
            self.assertEqual((report['outcome'], report['daily'], report['prune']), ('unknown', 'owed', 'unknown'))
            self.assertIsNone(report['captured_at'])
            self.assertIsNone(report['rpo_breached'])

    def test_accepting_listener_does_not_retry_failed_capture_or_change_daily_failure_rules(self):
        for code in (cli.EXIT_REFUSED, cli.EXIT_OBJECT_STORAGE, cli.EXIT_TRANSIENT):
            with self.subTest(code=code), TestPostgresReadiness().fixture() as (config, clock, stop):
                kinds = []
                def command(argv, *, stdout):
                    if argv[0] == 'capture':
                        kinds.append(argv[argv.index('--kind') + 1])
                        return code
                    stdout.write(age_reply(60)[1])
                    return 0
                with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0)) as probe, \
                        mock.patch.object(cli, 'main', side_effect=command), contextlib.redirect_stderr(io.StringIO()):
                    result = schedule.run(config, now=DAILY_HOUR, clock=clock, stop=stop, tenants=lambda: ['a'],
                                          alert=lambda _argv: 0)
                self.assertEqual(result, schedule.EXIT_FAILED)
                self.assertEqual((probe.call_count, kinds), (1, ['hourly', 'daily']))
                state = daily.read(config.daily_path('a'))
                self.assertEqual((state.state, state.attempts), ('retry' if code == cli.EXIT_TRANSIENT else 'failed', 1))


if __name__ == '__main__':
    unittest.main()
