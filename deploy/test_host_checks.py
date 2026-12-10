# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The host checks run: which commands run, how their outcomes add up, and its systemd units.

Nothing here opens a socket or starts a database: the dispatcher, the registry and the heartbeat are replaced by recorders,
and the one end-to-end case drives the real ``alerts.dispatch`` with injected probes and transports.
"""
from __future__ import annotations

import contextlib
import io
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from deploy import alerts, host_checks
from deploy.backup.errors import BackupError

HERE = Path(__file__).resolve().parent / 'control-plane'
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
ENV = {
    'LIWAN_HOST_CHECKS_HOST': 'app-1',
    'LIWAN_HOST_CHECKS_TLS_HOST': 'app.example.test',
    'LIWAN_HOST_CHECKS_INODES_PATH': '/var/lib/docker',
    'LIWAN_ALERT_TELEGRAM_BOT_TOKEN': '123456:bot-token-7bd2e4',
    'LIWAN_ALERT_TELEGRAM_CHAT_ID': '42',
}
HEARTBEAT = 'https://heartbeat.example.test/ping-1f3a'
CONFIG = host_checks.HostChecksConfig.from_environment({**ENV, 'LIWAN_HOST_CHECKS_HEARTBEAT_URL': HEARTBEAT})
TENANT_COMMANDS = ('queue_stuck', 'cron_stuck', 'checkout_unresolved')


class Recorder:
    """A dispatcher that records every command and answers from a script (default: delivered)."""

    def __init__(self, codes: dict[str, int] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.codes = codes or {}

    def __call__(self, argv: list[str]) -> alerts.Outcome:
        self.calls.append(argv)
        return alerts.Outcome(self.codes.get(argv[0], alerts.EXIT_OK))

    def commands(self) -> list[str]:
        return [argv[0] for argv in self.calls]


def run(dispatch, *, tenants=lambda: ['acme', 'beta'], heartbeat=None, config=CONFIG):
    heartbeats: list[str] = []
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        code = host_checks.run(
            config, dispatch, tenants=tenants,
            binding=lambda tenant: {'database': f'db_{tenant}'},
            heartbeat=heartbeat or heartbeats.append,
        )
    return code, heartbeats, stderr.getvalue()


class TestWhatRuns(unittest.TestCase):
    def test_the_host_checks_run_once_and_the_tenant_checks_per_registered_tenant(self):
        recorder = Recorder()
        code, _, _ = run(recorder)
        self.assertEqual(code, host_checks.EXIT_OK)
        self.assertEqual(recorder.commands(), ['tls_expiring', 'inodes_high', 'db_connections_high',
                                               *TENANT_COMMANDS, *TENANT_COMMANDS])
        databases = [argv[2] for argv in recorder.calls if argv[0] in TENANT_COMMANDS]
        self.assertEqual(databases, ['db_acme'] * 3 + ['db_beta'] * 3)

    def test_the_commands_name_what_the_environment_configured(self):
        config = host_checks.HostChecksConfig.from_environment(
            {**ENV, 'LIWAN_HOST_CHECKS_TLS_PORT': '8443', 'LIWAN_HOST_CHECKS_PSQL': '/opt/psql'})
        recorder = Recorder()
        run(recorder, tenants=lambda: ['acme'], config=config)
        self.assertEqual(recorder.calls[0], ['tls_expiring', '--host', 'app.example.test', '--port', '8443'])
        self.assertEqual(recorder.calls[1], ['inodes_high', '--host', 'app-1', '--path', '/var/lib/docker'])
        self.assertEqual(recorder.calls[2], ['db_connections_high', '--host', 'app-1', '--psql', '/opt/psql'])
        self.assertEqual(recorder.calls[3], ['queue_stuck', '--database', 'db_acme', '--psql', '/opt/psql'])

    def test_every_tenant_check_the_alerts_module_defines_is_run(self):
        self.assertEqual(set(TENANT_COMMANDS), alerts.TENANT_CHECK_COMMANDS)


class TestOneFailureNeverStopsTheOthers(unittest.TestCase):
    def test_a_failing_check_does_not_skip_the_rest_and_the_run_fails(self):
        for failing, code_of_it in (('tls_expiring', alerts.EXIT_DELIVERY_FAILED),
                                    ('inodes_high', alerts.EXIT_CHECK_FAILED),
                                    ('queue_stuck', alerts.EXIT_REFUSED)):
            with self.subTest(failing=failing):
                recorder = Recorder({failing: code_of_it})
                code, heartbeats, stderr = run(recorder)
                self.assertEqual(len(recorder.calls), 3 + 2 * len(TENANT_COMMANDS))
                self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))
                self.assertIn('did not end well', stderr)

    def test_an_unreadable_tenant_list_is_reported_and_the_host_checks_still_ran(self):
        def broken():
            raise BackupError('registry unavailable')

        recorder = Recorder()
        code, heartbeats, stderr = run(recorder, tenants=broken)
        self.assertEqual(recorder.commands(), ['tls_expiring', 'inodes_high', 'db_connections_high', 'check_failed'])
        self.assertIn('tenant-registry', recorder.calls[-1])
        self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))
        self.assertIn('tenant_list', stderr)

    def test_an_unreadable_binding_skips_only_that_tenant(self):
        def binding(tenant):
            if tenant == 'acme':
                raise BackupError('no binding')
            return {'database': f'db_{tenant}'}

        recorder = Recorder()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = host_checks.run(CONFIG, recorder, tenants=lambda: ['acme', 'beta'], binding=binding,
                                   heartbeat=lambda url: None)
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertEqual(recorder.commands()[3:], ['check_failed', *TENANT_COMMANDS])
        self.assertEqual(recorder.calls[3][recorder.calls[3].index('--target') + 1], 'acme')


class TestHeartbeat(unittest.TestCase):
    def test_a_clean_run_calls_the_heartbeat_once(self):
        code, heartbeats, _ = run(Recorder())
        self.assertEqual((code, heartbeats), (host_checks.EXIT_OK, [HEARTBEAT]))

    def test_without_an_address_nothing_is_called(self):
        config = host_checks.HostChecksConfig.from_environment(ENV)
        with mock.patch.object(host_checks, 'send_heartbeat') as send:
            code, _, _ = run(Recorder(), config=config, heartbeat=send)
        self.assertEqual(code, host_checks.EXIT_OK)
        send.assert_not_called()

    def test_a_failed_heartbeat_fails_the_run_without_printing_the_address(self):
        def refuse(url):
            raise host_checks.HeartbeatError('the heartbeat call failed (URLError)')

        code, _, stderr = run(Recorder(), heartbeat=refuse)
        self.assertEqual(code, host_checks.EXIT_FAILED)
        self.assertNotIn(HEARTBEAT, stderr)

    def test_the_real_call_raises_a_closed_error_that_does_not_carry_the_address(self):
        with mock.patch.object(host_checks.urllib.request, 'urlopen',
                               side_effect=urllib.error.URLError(HEARTBEAT)), \
                self.assertRaises(host_checks.HeartbeatError) as raised:
            host_checks.send_heartbeat(HEARTBEAT)
        self.assertNotIn('ping-1f3a', str(raised.exception))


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


class TestNoChannelFailsLoudly(unittest.TestCase):
    def main(self, env):
        recorder = Recorder()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = host_checks.main(env, dispatch=recorder)
        return code, recorder.calls, stderr.getvalue()

    def test_no_channel_refuses_before_any_check_runs(self):
        env = {k: v for k, v in ENV.items() if not k.startswith('LIWAN_ALERT_')}
        code, calls, stderr = self.main(env)
        self.assertEqual((code, calls), (host_checks.EXIT_REFUSED, []))
        self.assertIn('no alert channel is configured', stderr)

    def test_a_missing_measuring_value_refuses(self):
        env = {k: v for k, v in ENV.items() if k != 'LIWAN_HOST_CHECKS_HOST'}
        code, calls, stderr = self.main(env)
        self.assertEqual((code, calls), (host_checks.EXIT_REFUSED, []))
        self.assertIn('LIWAN_HOST_CHECKS_HOST', stderr)


class TestThroughTheRealAlerts(unittest.TestCase):
    def test_a_stuck_cron_is_delivered_and_the_run_still_ends_well(self):
        sent: list[str] = []
        probes = alerts.Probes(
            tls_expiry=lambda *args: NOW + timedelta(days=90),
            inodes=lambda path: (1000, 900),
            query=lambda psql, database, sql: ('10|100|1' if 'pg_stat_activity' in sql
                                               else '2' if 'ir_cron' in sql and 'to_regclass' not in sql
                                               else '1' if 'to_regclass' in sql else '0'),
        )

        def dispatch(argv):
            with contextlib.redirect_stdout(io.StringIO()):
                return alerts.dispatch(argv, env=ENV, transports=alerts.Transports(telegram=sent.append),
                                       now=NOW, probes=probes)

        code, _, _ = run(dispatch, tenants=lambda: ['acme'])
        self.assertEqual(code, host_checks.EXIT_OK)
        self.assertEqual(len(sent), 1)
        self.assertIn('cron_stuck', sent[0])

    def test_an_undelivered_alert_fails_the_run(self):
        def down(message):
            raise OSError('network down')

        probes = alerts.Probes(
            tls_expiry=lambda *args: NOW + timedelta(days=1),
            inodes=lambda path: (1000, 900),
            query=lambda psql, database, sql: '10|100|1' if 'pg_stat_activity' in sql else '0',
        )

        def dispatch(argv):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return alerts.dispatch(argv, env=ENV, transports=alerts.Transports(telegram=down),
                                       now=NOW, probes=probes)

        code, heartbeats, _ = run(dispatch, tenants=list)
        self.assertEqual((code, heartbeats), (host_checks.EXIT_FAILED, []))


class TestUnits(unittest.TestCase):
    SERVICE = (HERE / 'liwan-host-checks.service').read_text()
    TIMER = (HERE / 'liwan-host-checks.timer').read_text()

    def test_the_service_follows_the_tenant_backup_shape(self):
        for line in ('Type=oneshot', 'WorkingDirectory=/opt/liwan/current',
                     'EnvironmentFile=/etc/liwan/host-checks.env',
                     'ExecStart=/usr/bin/python3 -B -m deploy.host_checks',
                     'NoNewPrivileges=true', 'PrivateTmp=true', 'ProtectHome=true', 'ProtectSystem=strict'):
            with self.subTest(line=line):
                self.assertIn(line, self.SERVICE.splitlines())

    def test_the_timer_has_the_fixed_name_and_starts_the_service(self):
        self.assertIn('Unit=liwan-host-checks.service', self.TIMER)
        self.assertIn('Persistent=true', self.TIMER)
        self.assertIn('WantedBy=timers.target', self.TIMER)

    def test_the_example_env_names_every_variable_the_script_reads_and_holds_no_value_for_a_secret(self):
        text = (HERE / 'host-checks.env.example').read_text()
        for name in (host_checks.ENV_HOST, host_checks.ENV_TLS_HOST, host_checks.ENV_TLS_PORT,
                     host_checks.ENV_INODES_PATH, host_checks.ENV_PSQL, host_checks.ENV_HEARTBEAT_URL,
                     'LIWAN_TENANT_REGISTRY_PATH', 'PGPASSFILE'):
            with self.subTest(name=name):
                self.assertIn(name, text)
        self.assertNotRegex(text, r'(?m)^[A-Z_]*(PASSWORD|TOKEN|HEARTBEAT_URL)=\S')


if __name__ == '__main__':
    unittest.main()
