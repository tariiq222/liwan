# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The host checks run and the watcher: which commands run, how outcomes add up, what is remembered, and the systemd units.

Nothing here opens a socket or starts a database: the dispatcher, the registry, the probes and the heartbeat are replaced by
recorders, and the end-to-end cases drive the real ``alerts.dispatch`` with injected probes and transports.
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import http.client
import inspect
import io
import json
import shutil
import ssl
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from deploy import alerts, host_checks
from deploy.backup import artifact, cli, schedule
from deploy.backup.errors import BackupError
from deploy.release import demo_state, demo_template, tenant_postgres, tenant_template
from deploy.s3_client import FilesystemStore

HERE = Path(__file__).resolve().parent / 'control-plane'
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
ENV = {
    'LIWAN_HOST_CHECKS_HOST': 'app-1',
    'LIWAN_HOST_CHECKS_TLS_HOST': 'app.example.test',
    'LIWAN_HOST_CHECKS_INODES_PATH': '/var/lib/docker',
    'LIWAN_ALERT_TELEGRAM_BOT_TOKEN': '123456:bot-token-7bd2e4',
    'LIWAN_ALERT_TELEGRAM_CHAT_ID': '42',
}
WATCH_ENV = {
    **{name: value for name, value in ENV.items() if name.startswith('LIWAN_ALERT_')},
    'LIWAN_HOST_WATCH_NAME': 'production',
    'LIWAN_HOST_WATCH_URLS': 'https://app.example.test/healthz, https://admin.example.test/healthz',
    'LIWAN_HOST_WATCH_BACKUP_SOURCES': 'control-plane,acme',
}
HEARTBEAT = 'https://heartbeat.example.test/ping-1f3a'
CONFIG = host_checks.HostChecksConfig.from_environment({**ENV, 'LIWAN_HOST_CHECKS_HEARTBEAT_URL': HEARTBEAT})
WATCH = host_checks.WatchConfig.from_environment(WATCH_ENV)
# The SMS budget check runs once per budget: sign-in and mobile verification.
TENANT_COMMANDS = ('queue_stuck', 'cron_stuck', 'checkout_unresolved', 'sms_budget_high', 'sms_budget_high')
STALE = json.dumps({'age_seconds': 7200})


class Recorder:
    """A dispatcher that records every command and answers from a script (default: delivered)."""

    def __init__(self, codes: dict[str, int] | None = None, raises: dict[str, BaseException] | None = None,
                 timed_out: frozenset[str] = frozenset()) -> None:
        self.calls: list[list[str]] = []
        self.codes = codes or {}
        self.raises = raises or {}
        self.timed_out = timed_out

    def __call__(self, argv, gate) -> alerts.Outcome:
        self.calls.append(argv)
        if argv[0] in self.raises:
            raise self.raises[argv[0]]
        return alerts.Outcome(self.codes.get(argv[0], alerts.EXIT_OK), timed_out=argv[0] in self.timed_out)

    def commands(self) -> list[str]:
        return [argv[0] for argv in self.calls]


class StateCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name) / 'state.json'

    def memory(self, now: datetime = NOW) -> host_checks.Announcements:
        return host_checks.Announcements.load(self.state, now)

    def quietly(self, call):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            return call(), stderr.getvalue()


class HostRunCase(StateCase):
    def run_host(self, dispatch, *, tenants=lambda: ['acme', 'beta'], heartbeat=None, config=CONFIG,
                 binding=lambda tenant: {'database': f'db_{tenant}'}, databases=lambda: ['db_acme', 'db_beta'],
                 unbound=lambda psql, bound: [], now: datetime = NOW):
        heartbeats: list[str] = []
        code, stderr = self.quietly(lambda: host_checks.run(
            config, dispatch, self.memory(now), tenants=tenants, binding=binding, databases=databases, unbound=unbound,
            heartbeat=heartbeat or heartbeats.append))
        return code, heartbeats, stderr


class TestWhatRuns(HostRunCase):
    def test_the_host_checks_run_once_and_the_tenant_checks_per_registered_tenant(self):
        recorder = Recorder()
        code, _, _ = self.run_host(recorder)
        self.assertEqual(code, host_checks.EXIT_OK)
        self.assertEqual(recorder.commands(), ['tls_expiring', 'disk_high', 'inodes_high', 'db_connections_high',
                                               *TENANT_COMMANDS, *TENANT_COMMANDS])
        databases = [argv[2] for argv in recorder.calls if argv[0] in TENANT_COMMANDS]
        self.assertEqual(databases, ['db_acme'] * len(TENANT_COMMANDS) + ['db_beta'] * len(TENANT_COMMANDS))
        budgets = [argv[argv.index('--purpose') + 1] for argv in recorder.calls if argv[0] == 'sms_budget_high']
        self.assertEqual(budgets, ['signin', 'verify_mobile'] * 2)

    def test_the_commands_name_what_the_environment_configured(self):
        config = host_checks.HostChecksConfig.from_environment(
            {**ENV, 'LIWAN_HOST_CHECKS_TLS_PORT': '8443', 'LIWAN_HOST_CHECKS_PSQL': '/opt/psql'})
        recorder = Recorder()
        self.run_host(recorder, tenants=lambda: ['acme'], config=config)
        self.assertEqual(recorder.calls[0], ['tls_expiring', '--host', 'app.example.test', '--port', '8443'])
        self.assertEqual(recorder.calls[1], ['disk_high', '--host', 'app-1', '--path', '/var/lib/docker'])
        self.assertEqual(recorder.calls[2], ['inodes_high', '--host', 'app-1', '--path', '/var/lib/docker'])
        self.assertEqual(recorder.calls[3], ['db_connections_high', '--host', 'app-1', '--psql', '/opt/psql'])
        self.assertEqual(recorder.calls[4], ['queue_stuck', '--database', 'db_acme', '--psql', '/opt/psql'])

    def test_every_tenant_check_the_alerts_module_defines_is_run(self):
        self.assertEqual(set(TENANT_COMMANDS), alerts.TENANT_CHECK_COMMANDS)


class TestOneFailureNeverStopsTheOthers(HostRunCase):
    def test_a_failing_check_does_not_skip_the_rest_and_the_run_fails(self):
        for failing, code_of_it in (('tls_expiring', alerts.EXIT_DELIVERY_FAILED),
                                    ('inodes_high', alerts.EXIT_CHECK_FAILED),
                                    ('queue_stuck', alerts.EXIT_REFUSED)):
            with self.subTest(failing=failing):
                recorder = Recorder({failing: code_of_it})
                code, heartbeats, stderr = self.run_host(recorder)
                self.assertEqual(len(recorder.calls), 4 + 2 * len(TENANT_COMMANDS))
                self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))
                self.assertIn('did not end well', stderr)

    def test_an_exception_from_one_check_is_counted_named_by_type_and_the_rest_still_run(self):
        for error in (RuntimeError('detail-the-owner-must-not-see'), SystemExit(2), http.client.BadStatusLine('x')):
            with self.subTest(error=type(error).__name__):
                recorder = Recorder(raises={'inodes_high': error})
                code, heartbeats, stderr = self.run_host(recorder)
                self.assertEqual(len(recorder.calls), 4 + 2 * len(TENANT_COMMANDS))
                self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))
                self.assertIn(type(error).__name__, stderr)
                self.assertNotIn('detail-the-owner', stderr)

    def test_an_unreadable_tenant_list_is_reported_and_the_host_checks_still_ran(self):
        def broken():
            message = 'registry unavailable'
            raise BackupError(message)

        recorder = Recorder()
        code, heartbeats, stderr = self.run_host(recorder, tenants=broken)
        self.assertEqual(recorder.commands(), ['tls_expiring', 'disk_high', 'inodes_high', 'db_connections_high', 'check_failed'])
        self.assertIn('tenant-registry', recorder.calls[-1])
        self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))
        self.assertIn('tenant_list', stderr)

    def test_a_registry_file_that_is_not_there_is_not_an_empty_host(self):
        with mock.patch.dict(host_checks.os.environ, {'LIWAN_TENANT_REGISTRY_PATH': '/no/such/registry.json'}), \
                self.assertRaises(BackupError):
            host_checks.registered_tenants()
        recorder = Recorder()
        code, _, _ = self.run_host(recorder, tenants=host_checks.registered_tenants)
        self.assertEqual((code, recorder.commands()[-1]), (host_checks.EXIT_FAILED, 'check_failed'))

    def test_an_unreadable_binding_of_any_kind_skips_only_that_tenant(self):
        for error in (BackupError('no binding'), TypeError('shape'), AttributeError('shape')):
            def binding(tenant, error=error):
                if tenant == 'acme':
                    raise error
                return {'database': f'db_{tenant}'}

            with self.subTest(error=type(error).__name__):
                recorder = Recorder()
                code, _, _ = self.run_host(recorder, binding=binding)
                self.assertEqual(code, host_checks.EXIT_FAILED)
                self.assertEqual(recorder.commands()[4:], ['check_failed', *TENANT_COMMANDS])
                self.assertEqual(recorder.calls[4][recorder.calls[4].index('--target') + 1], 'acme')


class TestADeadDatabaseCostsOneWait(HostRunCase):
    def test_after_the_first_database_timeout_the_other_database_checks_are_not_run(self):
        for first, expected in (('db_connections_high', ['db_connections_high']),
                                ('queue_stuck', ['db_connections_high', 'queue_stuck'])):
            with self.subTest(first=first):
                recorder = Recorder({first: alerts.EXIT_CHECK_FAILED}, timed_out=frozenset({first}))
                code, heartbeats, stderr = self.run_host(recorder)
                database_calls = [name for name in recorder.commands() if name in host_checks.DATABASE_COMMANDS]
                self.assertEqual(database_calls, expected)
                self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))
                self.assertIn('were not run', stderr)
                self.assertEqual(recorder.commands()[:3], ['tls_expiring', 'disk_high', 'inodes_high'])


class TestHeartbeat(HostRunCase):
    def test_a_clean_run_calls_the_heartbeat_once(self):
        code, heartbeats, _ = self.run_host(Recorder())
        self.assertEqual((code, heartbeats), (host_checks.EXIT_OK, [HEARTBEAT]))

    def test_without_an_address_nothing_is_called(self):
        config = host_checks.HostChecksConfig.from_environment(ENV)
        send = mock.Mock()
        code, _, _ = self.run_host(Recorder(), config=config, heartbeat=send)
        self.assertEqual(code, host_checks.EXIT_OK)
        send.assert_not_called()

    def test_a_failed_heartbeat_fails_the_run_without_printing_the_address(self):
        def refuse(url):
            message = 'the heartbeat call failed (URLError)'
            raise host_checks.HeartbeatError(message)

        code, _, stderr = self.run_host(Recorder(), heartbeat=refuse)
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertNotIn(HEARTBEAT, stderr)

    def test_the_real_call_raises_a_closed_error_whatever_the_library_throws(self):
        for error in (urllib.error.HTTPError(HEARTBEAT, 302, 'Found', {}, None), urllib.error.URLError(HEARTBEAT),
                      http.client.InvalidURL(f"URL can't contain control characters. {HEARTBEAT}"),
                      ValueError(HEARTBEAT), TimeoutError(HEARTBEAT)):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(host_checks.OPENER, 'open', side_effect=error), \
                    self.assertRaises(host_checks.HeartbeatError) as raised:
                host_checks.send_heartbeat(HEARTBEAT)
            self.assertNotIn('ping-1f3a', str(raised.exception))

    def test_an_address_with_a_space_or_control_character_is_refused_at_configuration(self):
        for address in ('https://heartbeat.example.test/ping 1f3a', 'https://heartbeat.example.test/pi\nng', 'https://h.test/\x00'):
            with self.subTest(address=repr(address)), self.assertRaises(host_checks.ConfigError) as raised:
                host_checks.HostChecksConfig.from_environment({**ENV, 'LIWAN_HOST_CHECKS_HEARTBEAT_URL': address})
            self.assertNotIn('ping', str(raised.exception))


class TestConfiguration(unittest.TestCase):
    def test_a_missing_required_value_is_refused(self):
        for name in ('LIWAN_HOST_CHECKS_HOST', 'LIWAN_HOST_CHECKS_TLS_HOST', 'LIWAN_HOST_CHECKS_INODES_PATH'):
            with self.subTest(name=name), self.assertRaisesRegex(host_checks.ConfigError, name):
                host_checks.HostChecksConfig.from_environment({k: v for k, v in ENV.items() if k != name})

    def test_a_heartbeat_that_is_not_https_and_a_bad_port_are_refused(self):
        for name, value in (('LIWAN_HOST_CHECKS_HEARTBEAT_URL', 'http://heartbeat.example.test/x'),
                            ('LIWAN_HOST_CHECKS_TLS_PORT', 'https')):
            with self.subTest(name=name), self.assertRaises(host_checks.ConfigError):
                host_checks.HostChecksConfig.from_environment({**ENV, name: value})

    def test_the_state_file_comes_from_its_variable_or_the_systemd_directory_or_is_refused(self):
        self.assertEqual(host_checks.state_path({'X': '/a/b.json'}, 'X', 'f.json'), Path('/a/b.json'))
        self.assertEqual(host_checks.state_path({'STATE_DIRECTORY': '/var/lib/u:/other'}, 'X', 'f.json'),
                         Path('/var/lib/u/f.json'))
        with self.assertRaises(host_checks.ConfigError):
            host_checks.state_path({}, 'X', 'f.json')


class Telling(Recorder):
    """A dispatcher whose ``check_failed`` commands are delivered (or not) and come back with their check and message."""

    def __init__(self, *, delivered: bool = True) -> None:
        super().__init__()
        self.delivered = delivered

    def __call__(self, argv, gate) -> alerts.Outcome:
        super().__call__(argv, gate)
        if argv[0] != 'check_failed':
            return alerts.Outcome(alerts.EXIT_OK)
        check, target = f'check_failed.{argv[argv.index("--check") + 1]}', argv[argv.index('--target') + 1]
        message = alerts.check_failed_message(check=check, target=target, reason='r', timestamp=NOW)
        if not gate((check, target), message):
            return alerts.Outcome(alerts.EXIT_OK, check=(check, target), message=message, suppressed=True)
        if not self.delivered:
            return alerts.Outcome(alerts.EXIT_DELIVERY_FAILED, check=(check, target), message=message)
        return alerts.Outcome(alerts.EXIT_OK, True, (check, target), message)


class TestNoChannelFailsLoudly(StateCase):
    def main(self, argv, env, recorder=None):
        recorder = recorder or Telling()
        code, stderr = self.quietly(lambda: host_checks.main(
            argv, {**env, 'LIWAN_HOST_CHECKS_STATE_FILE': str(self.state), 'LIWAN_HOST_WATCH_STATE_FILE': str(self.state)},
            dispatch=recorder, now=NOW))
        return code, recorder.calls, stderr

    def test_no_channel_refuses_before_any_check_runs_in_both_modes(self):
        for argv, env in (([], ENV), (['watch'], WATCH_ENV)):
            stripped = {k: v for k, v in env.items() if not k.startswith('LIWAN_ALERT_')}
            with self.subTest(argv=argv):
                code, calls, stderr = self.main(argv, stripped)
                self.assertEqual((code, calls), (host_checks.EXIT_REFUSED, []))
                self.assertIn('no alert channel is configured', stderr)

    def test_a_missing_measuring_value_refuses(self):
        code, calls, stderr = self.main([], {k: v for k, v in ENV.items() if k != 'LIWAN_HOST_CHECKS_HOST'})
        self.assertEqual((code, calls), (host_checks.EXIT_REFUSED, []))
        self.assertIn('LIWAN_HOST_CHECKS_HOST', stderr)

    def test_an_unknown_argument_refuses(self):
        code, calls, _ = self.main(['probe'], ENV)
        self.assertEqual((code, calls), (host_checks.EXIT_REFUSED, []))

    def test_a_damaged_state_file_is_told_to_the_owner_the_run_goes_on_and_the_file_is_repaired(self):
        self.state.write_text('{not json', encoding='utf-8')
        code, calls, stderr = self.main([], ENV)
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertEqual(calls[0][:3], ['check_failed', '--check', 'state_file'])
        self.assertIn('tls_expiring', [call[0] for call in calls])
        self.assertIn('state_file', stderr)
        self.memory()  # the file was rewritten after the announcement and loads again
        self.assertEqual(len([call for call in self.main([], ENV)[1] if call[:3] == ['check_failed', '--check', 'state_file']]), 0)

    def test_a_damaged_file_stays_damaged_until_its_announcement_was_delivered(self):
        self.state.write_text('{not json', encoding='utf-8')
        code, calls, _ = self.main([], ENV, Telling(delivered=False))
        self.assertEqual((code, calls[0][:3]), (host_checks.EXIT_FAILED, ['check_failed', '--check', 'state_file']))
        self.assertEqual(self.state.read_text(encoding='utf-8'), '{not json')
        code, calls, _ = self.main([], ENV)
        self.assertEqual((code, calls[0][:3]), (host_checks.EXIT_FAILED, ['check_failed', '--check', 'state_file']))
        self.memory()

    def test_an_unreadable_state_file_is_treated_the_same_way(self):
        with mock.patch.object(Path, 'read_text', side_effect=PermissionError):
            code, calls, _ = self.main([], ENV)
        self.assertEqual((code, calls[0][:3]), (host_checks.EXIT_FAILED, ['check_failed', '--check', 'state_file']))

    def test_the_watcher_reports_a_damaged_state_file_before_probing(self):
        recorder = Recorder()
        memory = host_checks.Announcements.load_or_reset(self.state, NOW)
        memory.damaged = True
        self.quietly(lambda: host_checks.watch(WATCH, recorder, memory, probe=lambda url: None,
                                               invoke=lambda argv: (0, '{"age_seconds":60}')))
        self.assertEqual(recorder.calls[0][:3], ['check_failed', '--check', 'state_file'])


def healthy_probes(*, cron: str = '0', error: str | None = None, disk_free: int = 900,
                   budgets: dict[str, str] | None = None) -> alerts.Probes:
    """``budgets`` maps an SMS budget to the row psql prints for it; a budget nobody neared prints nothing."""
    def query(psql, database, sql):
        if error is not None:
            raise alerts.CheckError(error)
        if 'liwan_login_code_alert' in sql:
            return next((row for purpose, row in (budgets or {}).items() if f"'{purpose}'" in sql), '')
        if 'pg_stat_activity' in sql:
            return '10|100'
        if 'to_regclass' in sql:
            return '1'
        return cron if 'ir_cron' in sql else '0'

    return alerts.Probes(tls_expiry=lambda *args: NOW + timedelta(days=90), inodes=lambda path: (1000, 900),
                         disk=lambda path: (1000, disk_free), query=query)


class TestWhatIsRemembered(HostRunCase):
    def real_run(self, now: datetime, probes: alerts.Probes, *, transport=None, unbound=lambda psql, bound: [],
                 tenants=('acme',)):
        sent: list[str] = []
        failing = transport

        def dispatch(argv, gate):
            transports = alerts.Transports(telegram=failing or sent.append)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return alerts.dispatch(argv, env=ENV, transports=transports, now=now, probes=probes, gate=gate)

        memory = host_checks.Announcements.load_or_reset(self.state, now)
        code, _ = self.quietly(lambda: host_checks.run(
            CONFIG, dispatch, memory, tenants=lambda: list(tenants), binding=lambda tenant: {'database': 'db_acme'},
            databases=lambda: ['db_acme'], unbound=unbound, heartbeat=lambda url: None))
        return code, sent

    def test_the_first_alert_is_sent_and_the_same_one_is_held_back_within_the_interval(self):
        probes = healthy_probes(cron='2')
        self.assertEqual(len(self.real_run(NOW, probes)[1]), 1)
        code, sent = self.real_run(NOW + timedelta(minutes=5), probes)
        self.assertEqual((code, sent), (host_checks.EXIT_OK, []))

    def test_a_changed_value_is_sent_again(self):
        self.real_run(NOW, healthy_probes(cron='2'))
        _, sent = self.real_run(NOW + timedelta(minutes=5), healthy_probes(cron='3'))
        self.assertEqual(len(sent), 1)
        self.assertIn('ir_cron: 3', sent[0])

    def test_the_same_alert_is_sent_again_once_the_interval_has_passed(self):
        probes = healthy_probes(cron='2')
        self.real_run(NOW, probes)
        self.assertEqual(self.real_run(NOW + host_checks.RENOTIFY_AFTER - timedelta(minutes=1), probes)[1], [])
        self.assertEqual(len(self.real_run(NOW + host_checks.RENOTIFY_AFTER, probes)[1]), 1)

    def test_a_cleared_condition_is_forgotten_so_the_next_one_is_sent(self):
        self.real_run(NOW, healthy_probes(cron='2'))
        self.real_run(NOW + timedelta(minutes=5), healthy_probes(cron='0'))
        self.assertNotIn('cron_stuck|db_acme', json.loads(self.state.read_text(encoding='utf-8'))['announced'])
        _, sent = self.real_run(NOW + timedelta(minutes=10), healthy_probes(cron='2'))
        self.assertEqual(len(sent), 1)

    def test_a_drifting_measurement_does_not_repeat_every_run(self):
        low_inodes = alerts.Probes(tls_expiry=lambda *args: NOW + timedelta(days=3), inodes=lambda path: (1000, 100),
                                   disk=healthy_probes().disk, query=healthy_probes().query)
        first = self.real_run(NOW, low_inodes)[1]
        self.assertEqual(len(first), 2)  # the certificate and the inodes
        self.assertEqual(self.real_run(NOW + timedelta(minutes=5), low_inodes)[1], [])

    def test_a_full_disk_is_sent_once_and_again_only_after_it_cleared(self):
        self.assertEqual(self.real_run(NOW, healthy_probes(disk_free=151))[1], [])
        self.assertEqual(len(self.real_run(NOW + timedelta(minutes=5), healthy_probes(disk_free=150))[1]), 1)
        self.assertEqual(self.real_run(NOW + timedelta(minutes=10), healthy_probes(disk_free=50))[1], [])
        self.real_run(NOW + timedelta(minutes=15), healthy_probes(disk_free=900))
        self.assertEqual(len(self.real_run(NOW + timedelta(minutes=20), healthy_probes(disk_free=50))[1]), 1)

    def test_a_days_sms_budget_alert_is_told_once_even_after_the_interval(self):
        probes = healthy_probes(budgets={'signin': '2026-12-11 near'})
        self.assertEqual(len(self.real_run(NOW, probes)[1]), 1)
        for later in (timedelta(minutes=5), host_checks.RENOTIFY_AFTER, 2 * host_checks.RENOTIFY_AFTER):
            with self.subTest(later=later):
                self.assertEqual(self.real_run(NOW + later, probes)[1], [])

    def test_a_spent_budget_and_a_new_day_are_each_told_and_so_is_the_other_budget(self):
        self.real_run(NOW, healthy_probes(budgets={'signin': '2026-12-11 near'}))
        for minutes, budgets in ((5, {'signin': '2026-12-11 reached'}),
                                 (10, {'signin': '2026-12-11 reached', 'verify_mobile': '2026-12-11 near'}),
                                 (1440, {'signin': '2026-12-12 near', 'verify_mobile': '2026-12-11 near'})):
            with self.subTest(budgets=budgets):
                sent = self.real_run(NOW + timedelta(minutes=minutes), healthy_probes(budgets=budgets))[1]
                self.assertEqual(len(sent), 1)
        self.real_run(NOW + timedelta(days=3), healthy_probes())
        self.assertNotIn('sms_budget_high', self.state.read_text(encoding='utf-8'))

    def budget_run(self, minutes: float, level: str | None = None, *, down: bool = False) -> tuple[list[str], list[str]]:
        """One run ``minutes`` after NOW that reads ``level`` for the sign-in budget, or cannot read the database at all
        when it is None; ``down`` fails the delivery. The budget alerts sent, and the failed checks of that budget."""
        probes = healthy_probes(error='unavailable') if level is None else healthy_probes(
            budgets={'signin': f'2026-12-11 {level}'})

        def unreachable(message):
            reason = 'network down'
            raise OSError(reason)

        sent = self.real_run(NOW + timedelta(minutes=minutes), probes, transport=unreachable if down else None)[1]
        return ([text for text in sent if '(sms_budget_high)' in text],
                [text for text in sent if 'sms_budget_high.signin: unavailable' in text])

    def told(self, *args, **kwargs) -> tuple[int, int]:
        budgets, failures = self.budget_run(*args, **kwargs)
        return len(budgets), len(failures)

    def test_a_failed_budget_check_never_replaces_the_warning_already_told(self):
        self.assertEqual(self.told(0, 'near'), (1, 0))
        self.assertEqual(self.told(5), (0, 1))
        self.assertEqual(self.told(10, 'near'), (0, 0))
        # The check measured again in between, so its next failure is news, and the warning stays told.
        self.assertEqual(self.told(15), (0, 1))
        self.assertEqual(self.told(20, 'near'), (0, 0))

    def test_a_failing_budget_check_keeps_its_own_retry_and_interval_while_the_warning_waits(self):
        interval = host_checks.RENOTIFY_AFTER / timedelta(minutes=1)
        self.assertEqual(self.told(0, 'near'), (1, 0))
        self.assertEqual(self.told(5, down=True), (0, 0))
        self.assertEqual(self.told(10), (0, 1))
        self.assertEqual(self.told(15), (0, 0))
        self.assertEqual(self.told(10 + interval), (0, 1))
        self.assertEqual(self.told(15 + interval, 'near'), (0, 0))

    def test_a_spent_budget_after_a_failed_check_is_told_once_and_retried_until_delivered(self):
        self.assertEqual(self.told(0, 'near'), (1, 0))
        self.assertEqual(self.told(5), (0, 1))
        self.assertEqual(self.told(10, 'reached', down=True), (0, 0))
        self.assertEqual(self.told(15, 'reached'), (1, 0))
        self.assertEqual(self.told(20), (0, 1))
        self.assertEqual(self.told(25, 'reached'), (0, 0))

    def test_a_retired_tenant_leaves_neither_a_told_budget_nor_its_failed_check_behind(self):
        self.budget_run(0, 'near')
        self.budget_run(5)
        self.assertIn('check_failed.sms_budget_high.signin|db_acme', self.memory().entries)
        self.assertIn('sms_budget_high.signin|db_acme', self.memory().entries)
        self.real_run(NOW + timedelta(minutes=10), healthy_probes(), tenants=())
        self.assertNotIn('sms_budget_high', self.state.read_text(encoding='utf-8'))

    def test_an_alert_nobody_received_is_tried_again_next_run(self):
        def down(message):
            reason = 'network down'
            raise OSError(reason)

        probes = healthy_probes(cron='2')
        code, _ = self.real_run(NOW, probes, transport=down)
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertEqual(len(self.real_run(NOW + timedelta(minutes=5), probes)[1]), 1)

    def test_a_check_that_cannot_measure_is_held_back_but_the_run_still_fails(self):
        probes = healthy_probes(error='probe broke')
        code, sent = self.real_run(NOW, probes)
        self.assertEqual((code, len(sent) > 0), (host_checks.EXIT_FAILED, True))
        code, sent = self.real_run(NOW + timedelta(minutes=5), probes)
        self.assertEqual((code, sent), (host_checks.EXIT_FAILED, []))

    def test_a_state_file_that_cannot_be_written_announces_only_itself_and_fails_the_run(self):
        for damaged in (False, True):
            with self.subTest(damaged=damaged):
                self.state.unlink(missing_ok=True)
                if damaged:
                    self.state.write_text('{not json', encoding='utf-8')
                with mock.patch.object(host_checks.tempfile, 'mkstemp', side_effect=PermissionError):
                    for minute in (0, 5):
                        code, sent = self.real_run(NOW + timedelta(minutes=minute), healthy_probes(cron='2'))
                        self.assertEqual((code, len(sent)), (host_checks.EXIT_FAILED, 1))
                        self.assertIn('cannot be written', sent[0])
                        self.assertNotIn('ir_cron', sent[0])

    def test_a_run_that_withholds_its_alerts_says_so_and_still_runs_every_check(self):
        recorder = Telling()
        memory = self.memory()
        with mock.patch.object(host_checks.tempfile, 'mkstemp', side_effect=PermissionError):
            code, stderr = self.quietly(lambda: host_checks.run(
                CONFIG, recorder, memory, tenants=lambda: ['acme'], binding=lambda tenant: {'database': 'db_acme'},
                heartbeat=lambda url: None))
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertIn('withheld', stderr)
        self.assertEqual(recorder.commands()[0], 'check_failed')
        self.assertIn('checkout_unresolved', recorder.commands())

    def test_a_retired_tenant_leaves_no_entry_behind(self):
        self.real_run(NOW, healthy_probes(cron='2'))
        memory = host_checks.Announcements.load(self.state, NOW)
        self.assertIn('cron_stuck|db_acme', memory.entries)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            host_checks.run(CONFIG, Recorder(), memory, tenants=list, databases=list, unbound=lambda psql, bound: [],
                            heartbeat=lambda url: None)
        self.assertEqual(host_checks.Announcements.load(self.state, NOW).entries, {})

    def test_the_state_is_flushed_to_disk_before_it_replaces_the_old_file(self):
        memory = self.memory()
        memory.entries['cron_stuck|db'] = {'event': 'cron_stuck', 'signature': 's', 'at': NOW.isoformat()}
        memory.dirty = True
        with mock.patch.object(host_checks.os, 'fsync') as fsync:
            memory.save()
        fsync.assert_called_once()
        self.assertIn('cron_stuck|db', self.memory().entries)

    def test_an_entry_stamped_in_the_future_never_mutes_the_alert(self):
        memory = self.memory()
        message = alerts.check_crons(healthy_probes(cron='2'), psql='psql', database='db', timestamp=NOW)
        memory.entries['cron_stuck|db'] = {'event': 'cron_stuck', 'signature': message.observed,
                                           'at': (NOW + timedelta(days=30)).isoformat()}
        self.assertTrue(memory.gate(('cron_stuck', 'db'), message))
        memory.entries['cron_stuck|db']['at'] = (NOW - timedelta(minutes=5)).isoformat()
        self.assertFalse(memory.gate(('cron_stuck', 'db'), message))

    def test_a_damaged_entry_is_refused(self):
        self.state.write_text(json.dumps({'version': 1, 'announced': {'k|t': {'event': 'x'}}}), encoding='utf-8')
        with self.assertRaises(host_checks.StateError):
            self.memory()


STRAY = 'cap_tpl'
DEMO_BUILD = 'liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16 + '_build'
UNBOUND_COMMAND = ['database_unbound', '--host', 'app-1', '--databases', STRAY]
PROVISIONING = timedelta(seconds=host_checks.PROVISIONING_WORST_CASE_SECONDS)
AGED = NOW + PROVISIONING + timedelta(seconds=1)  # a database first seen at NOW is older than any provisioning by now


class TestUnboundDatabases(HostRunCase):
    """A database the runtime role can be served that the registry does not bind (what stalled cron on staging)."""

    def run_real(self, now, *stray, bound=lambda: ['db_acme'], unbound=None):
        sent: list[str] = []

        def dispatch(argv, gate):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return alerts.dispatch(argv, env=ENV, transports=alerts.Transports(telegram=sent.append), now=now,
                                       probes=healthy_probes(), gate=gate)

        memory = host_checks.Announcements.load_or_reset(self.state, now)
        code, _ = self.quietly(lambda: host_checks.run(
            CONFIG, dispatch, memory, tenants=lambda: ['acme'], binding=lambda tenant: {'database': 'db_acme'},
            databases=bound, unbound=unbound or (lambda psql, known: list(stray)), heartbeat=lambda url: None))
        return code, sent

    def test_it_runs_once_after_the_tenant_checks_with_the_names_and_never_when_nothing_is_unbound(self):
        recorder = Recorder()
        first = self.memory()
        host_checks.run(CONFIG, Recorder(), first, tenants=list, databases=list, unbound=lambda psql, bound: [STRAY, 'other_db'],
                        heartbeat=lambda url: None)
        first.save()
        self.run_host(recorder, unbound=lambda psql, bound: [STRAY, 'other_db'], now=AGED)
        self.assertEqual(recorder.calls[-1], ['database_unbound', '--host', 'app-1', '--databases', f'{STRAY},other_db'])
        self.assertEqual(recorder.commands().count('database_unbound'), 1)
        clean = Recorder()
        self.run_host(clean)
        self.assertNotIn('database_unbound', clean.commands())

    def test_the_query_gets_the_registry_databases_and_the_configured_psql(self):
        seen = []
        config = host_checks.HostChecksConfig.from_environment({**ENV, 'LIWAN_HOST_CHECKS_PSQL': '/opt/psql'})
        self.run_host(Recorder(), config=config, unbound=lambda psql, bound: seen.append((psql, bound)) or [])
        self.assertEqual(seen, [('/opt/psql', ['db_acme', 'db_beta'])])

    def test_it_fires_once_the_database_is_older_than_the_provisioning_worst_case_and_names_it(self):
        code, sent = self.run_real(NOW, STRAY)
        self.assertEqual((code, sent), (host_checks.EXIT_OK, []))
        for minutes in (5, 10, 15):  # two timer runs, and more, while a tenant is still being provisioned
            self.assertEqual(self.run_real(NOW + timedelta(minutes=minutes), STRAY), (host_checks.EXIT_OK, []))
        self.assertEqual(self.run_real(NOW + PROVISIONING, STRAY)[1], [])
        code, sent = self.run_real(AGED, STRAY)
        self.assertEqual((code, len(sent)), (host_checks.EXIT_OK, 1))
        self.assertIn(STRAY, sent[0])
        self.assertIn('database_unbound', sent[0])

    def test_a_standing_one_is_not_repeated_within_the_interval(self):
        self.run_real(NOW, STRAY)
        self.assertEqual(len(self.run_real(AGED, STRAY)[1]), 1)
        self.assertEqual(self.run_real(AGED + timedelta(minutes=5), STRAY)[1], [])

    def test_one_that_vanished_between_two_runs_never_fires_and_is_forgotten(self):
        self.run_real(NOW, STRAY)
        self.run_real(NOW + timedelta(minutes=5))
        self.assertEqual(self.run_real(NOW + timedelta(minutes=10), STRAY)[1], [])
        self.assertEqual(self.memory().sightings, {STRAY: NOW + timedelta(minutes=10)})

    def test_it_clears_when_gone_so_the_next_appearance_waits_for_its_own_worst_case(self):
        self.run_real(NOW, STRAY)
        self.run_real(AGED, STRAY)
        self.assertIn('database_unbound|app-1', self.memory().entries)
        self.run_real(AGED + timedelta(minutes=5))
        self.assertEqual((self.memory().entries, self.memory().sightings), ({}, {}))
        self.assertEqual(self.run_real(AGED + timedelta(minutes=10), STRAY)[1], [])
        self.assertEqual(self.run_real(AGED + timedelta(minutes=15), STRAY)[1], [])

    def test_a_new_database_waits_for_its_own_worst_case_and_the_standing_one_is_named_alone(self):
        self.run_real(NOW, STRAY)
        sent = self.run_real(AGED, STRAY, 'second_db')[1]
        self.assertEqual(len(sent), 1)
        self.assertNotIn('second_db', sent[0])
        sent = self.run_real(AGED + PROVISIONING + timedelta(seconds=1), STRAY, 'second_db')[1]
        self.assertEqual(len(sent), 1)
        self.assertIn('second_db', sent[0])

    def test_an_alert_nobody_received_is_tried_again_on_the_next_run(self):
        self.run_real(NOW, STRAY)
        calls = []

        def down(message):
            calls.append(message)
            raise OSError('down')

        def dispatch(argv, gate):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return alerts.dispatch(argv, env=ENV, transports=alerts.Transports(telegram=down),
                                       now=AGED, probes=healthy_probes(), gate=gate)

        code, _ = self.quietly(lambda: host_checks.run(
            CONFIG, dispatch, self.memory(AGED), tenants=lambda: ['acme'],
            binding=lambda tenant: {'database': 'db_acme'}, databases=lambda: [],
            unbound=lambda psql, bound: [STRAY], heartbeat=lambda url: None))
        self.assertEqual((code, len(calls)), (host_checks.EXIT_FAILED, 1))
        self.assertEqual(len(self.run_real(AGED + timedelta(minutes=5), STRAY)[1]), 1)

    def test_an_unreadable_registry_is_a_failed_check_and_nothing_is_called_clean(self):
        def broken():
            raise BackupError('could not read the bound databases from the registry')

        recorder = Recorder()
        code, heartbeats, stderr = self.run_host(recorder, databases=broken, unbound=lambda psql, bound: self.fail('queried'))
        self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))
        self.assertIn('bound_databases', stderr)
        self.assertIn('check_failed', recorder.commands())
        self.assertNotIn('database_unbound', recorder.commands())

    def test_a_failing_query_is_a_failed_check_and_a_timeout_stops_later_database_checks(self):
        def broken(psql, bound):
            raise alerts.CheckError('psql exited 2')

        recorder = Recorder()
        code, _, stderr = self.run_host(recorder, unbound=broken)
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertIn('unbound_databases app-1', stderr)
        self.assertNotIn('database_unbound', recorder.commands())

        def slow(psql, bound):
            raise alerts.CheckTimeout('slow')

        session = host_checks.Session(Recorder(), self.memory())
        self.quietly(lambda: host_checks.check_unbound_databases(session, CONFIG, databases=lambda: [], unbound=slow))
        self.assertTrue(session.database_down)
        host_checks.check_unbound_databases(session, CONFIG, databases=lambda: [], unbound=slow)
        self.assertEqual(session.skipped, 1)

    def test_a_database_check_that_timed_out_earlier_in_the_run_skips_this_one(self):
        recorder = Recorder(codes={'db_connections_high': alerts.EXIT_CHECK_FAILED}, timed_out=frozenset({'db_connections_high'}))
        code, _, stderr = self.run_host(recorder, unbound=lambda psql, bound: self.fail('queried'))
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertIn('database check(s) were not run', stderr)


class TestTheUnboundQuery(unittest.TestCase):
    def probes(self, answer: str, seen: list[str] | None = None) -> alerts.Probes:
        def query(psql, database, sql):
            if seen is not None:
                seen.append(sql)
            return answer

        return alerts.Probes(query=query)

    def test_it_uses_the_release_rules_with_the_role_and_the_bound_databases(self):
        seen: list[str] = []
        host_checks.unbound_databases('psql', ['db_acme', 'db_beta'], self.probes('', seen))
        for reason in host_checks.UNBOUND_RULES:
            self.assertIn(tenant_postgres.runtime_role_offenders_sql(reason, 'odoo', ['db_acme', 'db_beta']), seen[0])

    def test_an_empty_registry_still_renders_a_typed_array(self):
        seen: list[str] = []
        host_checks.unbound_databases('psql', [], self.probes('', seen))
        self.assertIn('ARRAY[]::text[]', seen[0])

    def test_names_are_sorted_and_what_the_registry_binds_is_not_reported(self):
        answer = 'zz_stray\ncap_tpl\ndb_acme\ncap_tpl\n'
        self.assertEqual(host_checks.unbound_databases('psql', ['db_acme'], self.probes(answer)), ['cap_tpl', 'zz_stray'])

    def test_only_a_template_build_name_is_a_build(self):
        build = 'liwan_template_' + 'a' * 16 + '_' + 'b' * 16 + '_build'
        self.assertTrue(host_checks.is_template_build(build))
        self.assertFalse(host_checks.is_template_build(build.removesuffix('_build')))
        self.assertFalse(host_checks.is_template_build('liwan_template_x_build'))
        self.assertTrue(host_checks.is_template_build(DEMO_BUILD))
        self.assertFalse(host_checks.is_template_build(DEMO_BUILD.removesuffix('_build')))
        self.assertFalse(host_checks.is_template_build(DEMO))

    def test_a_template_build_is_not_filtered_by_the_query_and_it_needs_no_file_time(self):
        build = 'liwan_template_' + 'a' * 16 + '_' + 'b' * 16 + '_build'
        seen: list[str] = []
        names = host_checks.unbound_databases('psql', [], self.probes(f'{build}\ncap_tpl\n', seen))
        self.assertEqual(names, sorted([build, 'cap_tpl']))
        self.assertNotIn('pg_stat_file', ''.join(seen))


    def test_an_answer_that_is_not_a_list_of_names_is_a_failed_check(self):
        with self.assertRaises(alerts.CheckError):
            host_checks.unbound_databases('psql', [], self.probes('ERROR: permission denied; drop table'))

    def test_a_bound_name_that_is_not_an_identifier_is_refused_before_any_query(self):
        probes = alerts.Probes(query=lambda *args: self.fail('queried'))
        with self.assertRaises(ValueError):
            host_checks.unbound_databases('psql', ["x'; drop"], probes)


class TestStrayDatabasesMemory(StateCase):
    BUILD = 'liwan_template_' + 'a' * 16 + '_' + 'b' * 16 + '_build'
    WORST_CASE = timedelta(seconds=tenant_template.BUILD_WORST_CASE_SECONDS)
    PROVISIONING = PROVISIONING

    def sight(self, now: datetime, *names: str) -> list[str]:
        memory = self.memory(now)
        stray = memory.stray_databases(names)
        memory.dirty = True
        memory.save()
        return stray

    def test_any_other_database_is_tolerated_until_it_was_first_seen_longer_ago_than_the_provisioning_worst_case(self):
        self.assertEqual(self.sight(NOW, STRAY), [])
        for minutes in (5, 10, 15):
            self.assertEqual(self.sight(NOW + timedelta(minutes=minutes), STRAY), [])
        self.assertEqual(self.sight(NOW + self.PROVISIONING, STRAY), [])
        self.assertEqual(self.sight(NOW + self.PROVISIONING + timedelta(seconds=1), STRAY), [STRAY])
        self.assertEqual(self.sight(NOW + self.WORST_CASE + timedelta(minutes=5), STRAY), [STRAY])  # still announced, never silenced

    def test_the_provisioning_worst_case_covers_the_clone_the_shells_the_password_check_and_the_ai_setup(self):
        self.assertEqual(host_checks.PROVISIONING_WORST_CASE_SECONDS, 300 + 180 + 45 + 180 + 300)
        self.assertGreater(host_checks.PROVISIONING_WORST_CASE_SECONDS, 2 * 300)  # more than two timer runs
        self.assertLess(host_checks.PROVISIONING_WORST_CASE_SECONDS, tenant_template.BUILD_WORST_CASE_SECONDS)

    def test_a_template_build_is_tolerated_until_it_was_first_seen_longer_ago_than_the_worst_case(self):
        self.assertEqual(self.sight(NOW, self.BUILD, STRAY), [])
        self.assertEqual(self.sight(NOW + timedelta(minutes=5), self.BUILD, STRAY), [])
        self.assertEqual(self.sight(NOW + self.PROVISIONING + timedelta(seconds=1), self.BUILD, STRAY), [STRAY])
        self.assertEqual(self.sight(NOW + self.WORST_CASE, self.BUILD, STRAY), [STRAY])
        self.assertEqual(self.sight(NOW + self.WORST_CASE + timedelta(seconds=1), self.BUILD, STRAY), [STRAY, self.BUILD])

    def test_a_demo_template_build_has_its_own_longer_worst_case(self):
        worst_case = timedelta(seconds=demo_template.DEMO_BUILD_WORST_CASE_SECONDS)
        self.assertGreater(worst_case, self.WORST_CASE)
        self.assertEqual(self.sight(NOW, DEMO_BUILD), [])
        self.assertEqual(self.sight(NOW + worst_case, DEMO_BUILD), [])
        self.assertEqual(self.sight(NOW + worst_case + timedelta(seconds=1), DEMO_BUILD), [DEMO_BUILD])

    def test_a_build_that_disappeared_starts_its_clock_again(self):
        self.sight(NOW, self.BUILD)
        self.sight(NOW + timedelta(minutes=5))
        self.assertEqual(self.memory().sightings, {})
        self.assertEqual(self.sight(NOW + self.WORST_CASE + timedelta(minutes=10), self.BUILD), [])

    def test_a_first_sighting_stamped_in_the_future_is_taken_again(self):
        self.sight(NOW + timedelta(days=30), self.BUILD, STRAY)
        self.assertEqual(self.sight(NOW, self.BUILD, STRAY), [])
        self.assertEqual(self.memory().sightings, {self.BUILD: NOW, STRAY: NOW})

    def test_a_sighting_without_a_time_zone_is_a_damaged_state(self):
        self.state.write_text(json.dumps({'version': 1, 'announced': {}, 'sightings': {STRAY: '2026-12-11T12:00:00'}}),
                              encoding='utf-8')
        with self.assertRaises(host_checks.StateError):
            self.memory()


class TestRegisteredDatabases(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.registry = Path(directory.name) / 'registry.json'
        self.registry.write_text('{}', encoding='utf-8')
        patcher = mock.patch.dict('os.environ', {cli.REGISTRY_ENVIRONMENT_VARIABLE: str(self.registry)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def answer(self, stdout='', returncode=0):
        return mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], returncode, stdout, ''))

    def test_every_database_the_registry_prints_is_returned_through_the_binding_reader(self):
        with self.answer('db_acme\ndb_retired\n') as run:
            self.assertEqual(host_checks.registered_databases(), ['db_acme', 'db_retired'])
        self.assertEqual(run.call_args.args[0], ['node', str(cli.REGISTRY_RESOLVER), '--databases', str(self.registry)])

    def test_a_registry_that_binds_nothing_is_an_empty_list(self):
        with self.answer(''):
            self.assertEqual(host_checks.registered_databases(), [])

    def test_a_failing_reader_and_a_bad_name_are_errors_never_an_empty_list_but_a_missing_file_binds_nothing(self):
        with self.answer('', returncode=2), self.assertRaises(BackupError):
            host_checks.registered_databases()
        with self.answer('bad name;\n'), self.assertRaises(BackupError):
            host_checks.registered_databases()
        with mock.patch('subprocess.run', side_effect=subprocess.TimeoutExpired('node', 10)), self.assertRaises(BackupError):
            host_checks.registered_databases()
        self.registry.unlink()
        self.assertEqual(host_checks.registered_databases(), [])


HEX, OTHER_HEX = '0123456789ab', 'fedcba987654'
DEMO, ORPHAN_DEMO = f'liwan_demo_{HEX}', f'liwan_demo_{OTHER_HEX}'


def demo_target(hex12: str = HEX, **changes: object) -> dict[str, object]:
    return {'host': f'demo-{hex12}.example.test', 'tenantId': f'demo_{hex12}', 'database': f'liwan_demo_{hex12}',
            'filestore': f'liwan_demo_{hex12}', 'enabled': True, 'registryRevision': 1, **changes}


def demo_snapshot(*targets: dict[str, object], revision: int = 4) -> str:
    return json.dumps({'schemaVersion': 1, 'snapshotRevision': revision, 'targets': list(targets)})


@unittest.skipUnless(shutil.which('node'), 'node reads the tenant registry')
class TestDemoDatabases(HostRunCase):
    """The live 24-hour demos on a host with one paying tenant, read from the two registry files the control plane publishes."""

    def setUp(self):
        super().setUp()
        root = self.state.parent
        self.tenant_registry = root / 'registry.json'
        self.tenant_registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
            {'host': 'a.example', 'tenantId': 'acme', 'database': 'liwan_acme', 'filestore': 'liwan_acme', 'enabled': True,
             'registryRevision': 1}]}), encoding='utf-8')
        self.demo_registry = root / 'demo-registry' / 'registry.json'
        self.demo_registry.parent.mkdir()
        self.demo_registry.write_text(demo_snapshot(demo_target()), encoding='utf-8')
        patcher = mock.patch.dict('os.environ', {cli.REGISTRY_ENVIRONMENT_VARIABLE: str(self.tenant_registry),
                                                 host_checks.ENV_DEMO_REGISTRY: str(self.demo_registry)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_registries(self, now: datetime, served: tuple[str, ...]):
        """One run on the real registry readers; PostgreSQL answers that the runtime role is served ``served``."""
        recorder = Telling()
        probes = alerts.Probes(query=lambda psql, database, sql: '\n'.join(name for name in served if f"'{name}'" not in sql))
        memory = self.memory(now)
        code, stderr = self.quietly(lambda: host_checks.run(
            CONFIG, recorder, memory, unbound=lambda psql, bound: host_checks.unbound_databases(psql, bound, probes),
            heartbeat=lambda url: None))
        return code, recorder.calls, stderr

    def test_a_live_demo_joins_the_bound_databases_and_never_the_tenants(self):
        self.assertEqual(host_checks.registered_databases(), ['liwan_acme', DEMO])
        self.assertEqual(host_checks.registered_tenants(), ['acme'])

    def test_a_live_demo_raises_nothing_and_an_orphan_one_is_a_stray(self):
        served = ('liwan_acme', DEMO, ORPHAN_DEMO)
        self.assertEqual(self.run_registries(NOW, served)[0], host_checks.EXIT_OK)
        code, calls, _ = self.run_registries(AGED, served)
        self.assertEqual(code, host_checks.EXIT_OK)
        self.assertEqual(calls[-1], ['database_unbound', '--host', 'app-1', '--databases', ORPHAN_DEMO])
        self.assertEqual([call[2] for call in calls if call[0] in TENANT_COMMANDS], ['liwan_acme'] * len(TENANT_COMMANDS))
        self.assertNotIn(DEMO, json.dumps(calls))

    def test_an_orphan_whose_drop_stopped_after_it_was_closed_and_revoked_is_still_a_stray(self):
        def closed(psql, database, sql):  # no rule of the runtime role names it any more; only the list of databases does
            sealed = 'liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16
            return f'{DEMO}\n{ORPHAN_DEMO}\n{sealed}\nliwan_demo_manual\n' if sql == demo_state.DEMO_DATABASES_SQL else ''

        def stray_calls(now):
            recorder = Recorder()
            self.quietly(lambda: host_checks.run(
                CONFIG, recorder, self.memory(now), heartbeat=lambda url: None,
                unbound=lambda psql, bound: host_checks.unbound_databases(psql, bound, alerts.Probes(query=closed))))
            return [call for call in recorder.calls if call[0] == 'database_unbound']

        self.assertEqual(stray_calls(NOW), [])  # a drop that is running now looks the same
        self.assertEqual(stray_calls(AGED), [['database_unbound', '--host', 'app-1', '--databases', ORPHAN_DEMO]])

    def test_an_unset_path_a_missing_file_an_empty_snapshot_and_a_pending_publication_name_no_demo(self):
        pending = self.demo_registry.with_name('registry.json.pending')
        pending.touch()
        self.assertEqual(host_checks.registered_databases(), ['liwan_acme'])
        pending.unlink()
        self.demo_registry.write_text(demo_snapshot(revision=0), encoding='utf-8')
        self.assertEqual(host_checks.registered_databases(), ['liwan_acme'])
        self.demo_registry.unlink()
        self.assertEqual(host_checks.registered_databases(), ['liwan_acme'])
        self.demo_registry.parent.rmdir()  # a host whose control state has no demo registry directory yet
        self.assertEqual(host_checks.registered_databases(), ['liwan_acme'])
        with mock.patch.dict('os.environ', {host_checks.ENV_DEMO_REGISTRY: ''}):
            self.assertEqual(host_checks.registered_demos(), [])

    def test_a_target_that_does_not_bind_one_demo_makes_the_registry_untrusted(self):
        for label, body in {
            'not JSON': '{',
            'not an object': '[]',
            'another schema': json.dumps({'schemaVersion': 2, 'snapshotRevision': 1, 'targets': []}),
            'an extra key': json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [], 'x': 1}),
            'a tenant database': demo_snapshot(demo_target(database='liwan_acme', filestore='liwan_acme')),
            'a sealed template': demo_snapshot(demo_target(database='liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16)),
            'another demo database': demo_snapshot(demo_target(database=ORPHAN_DEMO)),
            'another filestore': demo_snapshot(demo_target(filestore=ORPHAN_DEMO)),
            'another tenant id': demo_snapshot(demo_target(tenantId=f'demo_{OTHER_HEX}')),
            'another host': demo_snapshot(demo_target(host=f'demo-{OTHER_HEX}.example.test')),
            'a host that is no demo': demo_snapshot(demo_target(host='acme.example.test')),
            'a disabled target': demo_snapshot(demo_target(enabled=False)),
            'another revision': demo_snapshot(demo_target(registryRevision=2)),
            'a boolean revision': demo_snapshot(demo_target(registryRevision=True)),
            'a target twice': demo_snapshot(demo_target(), demo_target()),
            'one bad target beside a good one': demo_snapshot(demo_target(), demo_target(OTHER_HEX, enabled=1)),
        }.items():
            with self.subTest(label):
                self.demo_registry.write_text(body, encoding='utf-8')
                with self.assertRaises(demo_state.DemoRegistryError):
                    host_checks.registered_demos()
                self.assertEqual(host_checks.registered_databases(), ['liwan_acme'])

    def test_an_untrusted_demo_registry_is_its_own_failed_check_and_every_paying_tenant_check_still_runs(self):
        def planted_link():
            elsewhere = self.state.parent / 'elsewhere.json'
            elsewhere.write_text(demo_snapshot(demo_target()), encoding='utf-8')
            self.demo_registry.symlink_to(elsewhere)

        for label, plant in (('garbage', lambda: self.demo_registry.write_text('{', encoding='utf-8')), ('link', planted_link),
                             ('directory', self.demo_registry.mkdir)):
            with self.subTest(label):
                self.demo_registry.unlink()
                plant()
                self.state.unlink(missing_ok=True)
                self.run_registries(NOW, ('liwan_acme', 'cap_tpl'))
                code, calls, stderr = self.run_registries(AGED, ('liwan_acme', 'cap_tpl'))
                self.assertEqual(code, host_checks.EXIT_FAILED)
                self.assertIn('demo_registry demo-registry', stderr)
                self.assertEqual([call[0] for call in calls], ['tls_expiring', 'disk_high', 'inodes_high', 'db_connections_high', *TENANT_COMMANDS,
                                                               'check_failed', 'database_unbound'])
                self.assertEqual(calls[-2][:5], ['check_failed', '--check', 'demo_registry', '--target', 'demo-registry'])
                self.assertEqual(calls[-1][-1], 'cap_tpl')
            if label == 'directory':
                self.demo_registry.rmdir()

    def test_the_owner_receives_the_untrusted_demo_registry_through_the_real_alerts(self):
        self.demo_registry.write_text('{', encoding='utf-8')
        sent: list[str] = []

        def dispatch(argv, gate):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return alerts.dispatch(argv, env=ENV, transports=alerts.Transports(telegram=sent.append), now=NOW,
                                       probes=healthy_probes(), gate=gate)

        self.quietly(lambda: host_checks.run(CONFIG, dispatch, self.memory(), unbound=lambda psql, bound: [],
                                             heartbeat=lambda url: None))
        self.assertEqual(len(sent), 1)
        self.assertIn('demo-registry', sent[0])

    def test_no_backup_path_can_select_a_demo_database(self):
        """The timer, its daily pass and the release capture take their sources from the tenant registry; the watcher takes them from
        a copy of it. Not one of them reads the demo registry, and a demo's id names no source."""
        self.assertEqual(cli.registry_tenants(), ['acme'])
        self.assertIs(inspect.signature(schedule.run).parameters['tenants'].default, cli.registry_tenants)
        self.assertEqual(sorted(host_checks.expected_backup_sources(self.tenant_registry)), ['acme', 'control-plane'])
        self.assertEqual(cli.registry_databases(self.tenant_registry), ['liwan_acme'])
        with self.assertRaises(BackupError):
            cli.registry_binding(f'demo_{HEX}')
        for module in sorted((Path(cli.__file__).parent).glob('*.py')):
            with self.subTest(module=module.name):
                text = module.read_text(encoding='utf-8')
                self.assertNotIn(host_checks.ENV_DEMO_REGISTRY, text)
                self.assertNotRegex(text, r'SELECT\s+datname')  # no backup module lists the databases of the server


class TestTheWatcher(StateCase):
    def watch(self, *, probe=None, invoke=None, dispatch=None, config=WATCH):
        recorder = dispatch or Recorder()
        probed: list[str] = []

        def default_probe(url):
            probed.append(url)

        code, stderr = self.quietly(lambda: host_checks.watch(
            config, recorder, self.memory(), probe=probe or default_probe,
            invoke=invoke or (lambda argv: (0, '{"age_seconds":60}'))))
        return code, recorder, probed, stderr

    def test_configuration_lists_addresses_and_sources_and_refuses_anything_else(self):
        self.assertEqual(WATCH.urls, ('https://app.example.test/healthz', 'https://admin.example.test/healthz'))
        self.assertEqual(WATCH.sources, ('control-plane', 'acme'))
        for name, value in (('LIWAN_HOST_WATCH_URLS', 'http://app.example.test/healthz'),
                            ('LIWAN_HOST_WATCH_URLS', 'https://app.example.test/a b'),
                            ('LIWAN_HOST_WATCH_BACKUP_SOURCES', 'Not A Tenant'),
                            ('LIWAN_HOST_WATCH_URLS', ' , ')):
            with self.subTest(name=name, value=value), self.assertRaises(host_checks.ConfigError):
                host_checks.WatchConfig.from_environment({**WATCH_ENV, name: value})
        for name in ('LIWAN_HOST_WATCH_NAME', 'LIWAN_HOST_WATCH_URLS', 'LIWAN_HOST_WATCH_BACKUP_SOURCES'):
            with self.subTest(missing=name), self.assertRaisesRegex(host_checks.ConfigError, name):
                host_checks.WatchConfig.from_environment({k: v for k, v in WATCH_ENV.items() if k != name})

    def test_all_good_is_clean_and_asks_nothing_of_the_channels(self):
        code, recorder, probed, _ = self.watch()
        self.assertEqual((code, recorder.calls, probed), (host_checks.EXIT_OK, [], list(WATCH.urls)))

    def test_watch_alerts_if_read_only_inventory_takes_the_copy_past_its_rpo(self):
        store = FilesystemStore(self.state.parent / 'store')
        prefix = artifact.artifact_prefix('control-plane', 'hourly', NOW - timedelta(seconds=3590))
        for name in (artifact.ARTIFACT_CIPHERTEXT_NAME, artifact.CHECKSUMS_NAME, artifact.MANIFEST_NAME):
            store.put(prefix + name, b'listing only')
        reading_at = NOW
        actual_list = store.list

        def slow_inventory(prefix):
            nonlocal reading_at
            reading_at += timedelta(seconds=30)
            return actual_list(prefix)

        def invoke(argv):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = cli.main(argv)
            return code, output.getvalue()

        with mock.patch.object(store, 'list', side_effect=slow_inventory), \
             mock.patch('deploy.backup.capture.as_utc', side_effect=lambda _now: reading_at), \
             mock.patch.object(cli, '_store', return_value=store), \
             mock.patch.object(cli, 'keyring_from_environment', side_effect=AssertionError('watch opened the keyring')):
            code, recorder, _, _ = self.watch(config=dataclasses.replace(WATCH, sources=('control-plane',)), invoke=invoke)
        self.assertEqual((code, recorder.commands()), (host_checks.EXIT_OK, ['backup_stale']))
        self.assertEqual(recorder.calls[0][recorder.calls[0].index('--age-seconds') + 1], '3620')

    def test_a_new_published_source_not_on_the_monitoring_list_is_reported(self):
        registry = Path('/operator/readonly/registry.json')
        config = dataclasses.replace(WATCH, expected_registry=registry)
        with mock.patch.object(host_checks, 'expected_backup_sources', return_value={'control-plane': None, 'acme': 'a' * 64, 'new': 'b' * 64}):
            code, recorder, probed, _ = self.watch(config=config)
        self.assertEqual((code, recorder.commands(), probed), (host_checks.EXIT_FAILED, ['check_failed'], list(WATCH.urls)))
        self.assertEqual(recorder.calls[0][recorder.calls[0].index('--target') + 1], 'new')

    def test_watch_evidence_has_current_binding_and_distinguishes_uncovered_and_stale(self):
        directory = self.state.parent.resolve()
        registry = directory / 'registry.json'
        registry.write_text('{}')
        config = host_checks.WatchConfig.from_environment({
            **WATCH_ENV, 'LIWAN_HOST_WATCH_EXPECTED_REGISTRY_PATH': str(registry),
            'LIWAN_HOST_WATCH_REPORT_DIR': str(directory),
        })
        rows = [
            {'tenantId': 'acme', 'database': 'db_acme', 'filestore': 'db_acme'},
            {'tenantId': 'new', 'database': 'db_new', 'filestore': 'db_new'},
        ]
        with mock.patch.object(cli, 'resolve_registry', return_value=(0, json.dumps(rows))):
            code, recorder, _, _ = self.watch(config=config,
                invoke=lambda argv: (3, STALE) if 'acme' in argv else (0, '{"age_seconds":60}'))
        self.assertEqual((code, recorder.commands()), (host_checks.EXIT_FAILED, ['check_failed', 'backup_stale']))
        for source, status, digest in (
            ('control-plane', 'fresh', None),
            ('acme', 'stale', hashlib.sha256(b'acme\ndb_acme\ndb_acme').hexdigest()),
            ('new', 'uncovered', hashlib.sha256(b'new\ndb_new\ndb_new').hexdigest()),
        ):
            with self.subTest(source=source):
                evidence = json.loads((directory / f'{source}.watch.json').read_text())
                self.assertTrue(evidence.pop('checked_at').endswith('Z'))
                self.assertEqual(evidence, {'version': 1, 'source': source, 'binding_sha256': digest, 'status': status})

    def test_watch_evidence_does_not_associate_a_previous_probe_with_a_rebound_tenant(self):
        directory = self.state.parent.resolve()
        registry = directory / 'registry.json'
        registry.write_text('{}')
        config = host_checks.WatchConfig.from_environment({
            **WATCH_ENV, 'LIWAN_HOST_WATCH_EXPECTED_REGISTRY_PATH': str(registry),
            'LIWAN_HOST_WATCH_REPORT_DIR': str(directory),
        })
        rows = iter((['before'], ['after']))

        def resolve(_args):
            names = next(rows)
            return 0, json.dumps([{'tenantId': 'acme', 'database': name, 'filestore': name} for name in names])

        with mock.patch.object(cli, 'resolve_registry', side_effect=resolve):
            code, _, _, _ = self.watch(config=config, invoke=lambda _argv: (2, ''))
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertFalse((directory / 'acme.watch.json').exists())
        evidence = json.loads((directory / 'control-plane.watch.json').read_text())
        self.assertEqual(evidence['status'], 'unknown')

    def test_a_dead_endpoint_alerts_by_label_without_the_address_and_the_rest_still_run(self):
        def probe(url):
            if 'app.' in url:
                message = 'the address did not answer (TimeoutError)'
                raise host_checks.ProbeError(message)

        code, recorder, _, _ = self.watch(probe=probe)
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertEqual(recorder.commands(), ['check_failed'])
        self.assertEqual(recorder.calls[0][recorder.calls[0].index('--target') + 1], 'production app.example.test/healthz')
        self.assertEqual(recorder.calls[0][recorder.calls[0].index('--check') + 1], 'https_probe')

    def test_a_stale_backup_alerts_through_the_existing_backup_check(self):
        def invoke(argv):
            return (3, STALE) if 'acme' in argv else (0, '{"age_seconds":60}')

        code, recorder, _, _ = self.watch(invoke=invoke)
        self.assertEqual(code, host_checks.EXIT_OK)
        self.assertEqual(recorder.calls, [['backup_stale', '--database', 'acme', '--age-seconds', '7200',
                                           '--rpo-seconds', '3600']])

    def test_a_backup_check_that_cannot_run_and_a_missing_backup_alert_too(self):
        recorder = Recorder()
        code, _, _, _ = self.watch(dispatch=recorder, invoke=lambda argv: (2, ''))
        self.assertEqual(code, host_checks.EXIT_OK)
        self.assertEqual([argv[:3] for argv in recorder.calls],
                         [['backup_failed', '--database', 'control-plane'], ['backup_failed', '--database', 'acme']])
        recorder = Recorder()
        self.watch(dispatch=recorder, invoke=lambda argv: (3, json.dumps({'age_seconds': None})))
        self.assertEqual(len(recorder.calls), 2)

    def test_one_failing_probe_or_exception_does_not_stop_the_others(self):
        probed: list[str] = []
        queried: list[list[str]] = []

        def probe(url):
            probed.append(url)
            if len(probed) == 1:
                message = 'the address answered HTTP 503'
                raise host_checks.ProbeError(message)

        def invoke(argv):
            queried.append(argv)
            if len(queried) == 1:
                message = 'bucket'
                raise RuntimeError(message)
            return 0, '{"age_seconds":60}'

        code, recorder, _, stderr = self.watch(probe=probe, invoke=invoke)
        self.assertEqual((probed, len(queried)), (list(WATCH.urls), 2))
        self.assertEqual((code, recorder.commands()), (host_checks.EXIT_FAILED, ['check_failed', 'check_failed']))
        self.assertIn('RuntimeError', stderr)

    def test_the_real_probe_gives_a_closed_reason_without_the_address(self):
        url = 'https://app.example.test/healthz?token=abc'
        cases = (
            (urllib.error.HTTPError(url, 503, 'x', {}, None), 'HTTP 503'),
            (urllib.error.URLError(ssl.SSLCertVerificationError('expired')), 'certificate did not verify'),
            (urllib.error.URLError(ConnectionRefusedError()), 'ConnectionRefusedError'),
            (TimeoutError(url), 'TimeoutError'),
            (http.client.InvalidURL(url), 'InvalidURL'),
        )
        for error, words in cases:
            with self.subTest(words=words), mock.patch.object(host_checks.OPENER, 'open', side_effect=error), \
                    self.assertRaisesRegex(host_checks.ProbeError, words) as raised:
                host_checks.probe_address(url)
            self.assertNotIn('abc', str(raised.exception))
        response = mock.MagicMock()
        response.__enter__.return_value.status = 204
        with mock.patch.object(host_checks.OPENER, 'open', return_value=response):
            host_checks.probe_address(url)

    def test_a_redirect_is_a_failure_not_a_followed_page(self):
        request = urllib.request.Request('https://app.example.test/healthz')
        with self.assertRaises(urllib.error.HTTPError) as raised:
            host_checks.RefuseRedirects().redirect_request(request, None, 302, 'Found', {}, 'http://login.example.test/')
        self.assertEqual(raised.exception.code, 302)
        with mock.patch.object(host_checks.OPENER, 'open', side_effect=raised.exception), \
                self.assertRaisesRegex(host_checks.ProbeError, 'HTTP 302'):
            host_checks.probe_address('https://app.example.test/healthz')
        self.assertTrue(any(isinstance(handler, host_checks.RefuseRedirects) for handler in host_checks.OPENER.handlers))

    def test_the_label_drops_credentials_and_the_query(self):
        self.assertEqual(host_checks.address_label('https://user:pw@app.example.test:8443/healthz?token=abc'),
                         'app.example.test:8443/healthz')

    def test_a_stale_backup_is_sent_once_then_held_back_and_forgotten_when_fresh(self):
        sent: list[str] = []

        def run_once(now, invoke):
            def dispatch(argv, gate):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    return alerts.dispatch(argv, env=WATCH_ENV, transports=alerts.Transports(telegram=sent.append),
                                           now=now, gate=gate)
            return host_checks.watch(WATCH, dispatch, host_checks.Announcements.load(self.state, now),
                                     probe=lambda url: None, invoke=invoke)

        def stale(argv):
            return (3, STALE) if 'acme' in argv else (0, '{"age_seconds":60}')

        self.assertEqual(run_once(NOW, stale), host_checks.EXIT_OK)
        self.assertEqual(len(sent), 1)
        run_once(NOW + timedelta(minutes=5), stale)
        self.assertEqual(len(sent), 1)
        run_once(NOW + timedelta(minutes=10), lambda argv: (0, '{"age_seconds":60}'))
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8'))['announced'], {})
        run_once(NOW + timedelta(minutes=15), stale)
        self.assertEqual(len(sent), 2)


class TestUnits(unittest.TestCase):
    def read(self, name: str) -> str:
        return (HERE / name).read_text(encoding='utf-8')

    def test_both_services_follow_the_tenant_backup_shape(self):
        for name, state, execution in (
                ('liwan-host-checks.service', 'liwan-host-checks', 'deploy.host_checks'),
                ('liwan-host-watch.service', 'liwan-host-watch', 'deploy.host_checks watch')):
            lines = self.read(name).splitlines()
            for line in ('Type=oneshot', 'WorkingDirectory=/opt/liwan/current',
                         f'EnvironmentFile=/etc/liwan/{name.removeprefix("liwan-").removesuffix(".service")}.env',
                         f'ExecStart=/usr/bin/python3 -B -m {execution}', f'StateDirectory={state}',
                         'NoNewPrivileges=true', 'PrivateTmp=true', 'ProtectHome=true', 'ProtectSystem=strict'):
                with self.subTest(unit=name, line=line):
                    self.assertIn(line, lines)

    def test_the_timers_have_the_fixed_names_and_start_their_services(self):
        for name in ('host-checks', 'host-watch'):
            text = self.read(f'liwan-{name}.timer')
            with self.subTest(timer=name):
                self.assertIn(f'Unit=liwan-{name}.service', text)
                self.assertIn('Persistent=true', text)
                self.assertIn('WantedBy=timers.target', text)

    def test_the_example_envs_name_every_variable_the_script_reads_and_hold_no_secret_value(self):
        wanted = {
            'host-checks.env.example': (host_checks.ENV_HOST, host_checks.ENV_TLS_HOST, host_checks.ENV_TLS_PORT,
                                        host_checks.ENV_INODES_PATH, host_checks.ENV_PSQL, host_checks.ENV_HEARTBEAT_URL,
                                        host_checks.ENV_STATE_FILE, host_checks.ENV_DEMO_REGISTRY, 'LIWAN_TENANT_REGISTRY_PATH', 'PGPASSFILE'),
            'host-watch.env.example': (host_checks.ENV_WATCH_NAME, host_checks.ENV_WATCH_URLS,
                                       host_checks.ENV_WATCH_SOURCES, host_checks.ENV_WATCH_STATE_FILE,
                                       'LIWAN_BACKUP_S3_BUCKET', 'LIWAN_BACKUP_S3_ACCESS_KEY'),
        }
        for name, variables in wanted.items():
            text = self.read(name)
            for variable in variables:
                with self.subTest(file=name, variable=variable):
                    self.assertIn(variable, text)
            self.assertNotRegex(text, r'(?m)^[A-Z_0-9]*(PASSWORD|TOKEN|SECRET_KEY|HEARTBEAT_URL)=\S')

    def test_the_example_names_the_registries_the_staging_stack_mounts(self):
        def values(path):
            return dict(line.split('=', 1) for line in path.read_text(encoding='utf-8').splitlines() if '=' in line and not line.startswith('#'))

        example, staging = values(HERE / 'host-checks.env.example'), values(HERE.parent / 'environments/staging.env.example')
        self.assertEqual(example['LIWAN_TENANT_REGISTRY_PATH'], staging['LIWAN_TENANT_REGISTRY_DIR'] + '/registry.json')
        self.assertEqual(example[host_checks.ENV_DEMO_REGISTRY], staging['LIWAN_DEMO_REGISTRY_DIR'] + '/registry.json')


if __name__ == '__main__':
    unittest.main()
