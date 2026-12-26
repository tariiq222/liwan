# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Edge proxy recovery watcher: label lookup, health states, bounded restarts, alerts, state and systemd units.

Nothing here calls Docker or opens a network socket: Docker commands go through a fake runner and alerts go through
injected transports.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deploy import alerts, edge_recover
from deploy.edge_recover import DockerError, Incident, State

HERE = Path(__file__).resolve().parent / 'control-plane'
PROJECT = 'liwan-shared-staging'
CONTAINER_ID = 'abc123def456'
CONTAINER_NAME = 'liwan-shared-staging-proxy-1'
NOW = 1_735_171_200.0
NOW_TEXT = '2024-12-26T00:00:00+00:00'
ENV = {
    'LIWAN_RELEASE_PROJECT': PROJECT,
    alerts.ENV_SMTP_HOST: 'smtp.example.test',
    alerts.ENV_SMTP_FROM: 'alerts@example.test',
    alerts.ENV_SMTP_TO: 'owner@example.test',
    alerts.ENV_TELEGRAM_BOT_TOKEN: 'test-only-bot-token',
    alerts.ENV_TELEGRAM_CHAT_ID: '42',
}


class FakeDocker:
    """Fake Docker CLI: answers ps, inspect and restart from configured state and records every command."""

    def __init__(self, containers=None, health='healthy', ps_error=None, inspect_error=None,
                 restart_error=None, inspect_raw=None):
        self.containers = [(CONTAINER_ID, CONTAINER_NAME)] if containers is None else list(containers)
        self.health = health
        self.ps_error = ps_error
        self.inspect_error = inspect_error
        self.restart_error = restart_error
        self.inspect_raw = inspect_raw
        self.commands = []
        self.timeouts = []
        self.restarts = []

    def __call__(self, command, timeout=edge_recover.LOOKUP_TIMEOUT_SECONDS):
        argv = list(command)
        self.commands.append(argv)
        subcommand = argv[1]
        self.timeouts.append((subcommand, timeout))
        if subcommand == 'ps':
            if self.ps_error is not None:
                raise self.ps_error
            return ''.join('%s\n' % cid for cid, _ in self.containers)
        if subcommand == 'inspect':
            if self.inspect_error is not None:
                raise self.inspect_error
            if self.inspect_raw is not None:
                return self.inspect_raw
            cid = argv[-1]
            name = dict(self.containers)[cid]
            return '/%s\t%s\n' % (name, self.health)
        if subcommand == 'restart':
            if self.restart_error is not None:
                raise self.restart_error
            self.restarts.append(argv[-1])
            return '%s\n' % argv[-1]
        raise AssertionError('unexpected docker command: %r' % (argv,))


class Harness:
    """Runs edge_recover.main() against a temporary state directory with fake Docker and alert transports."""

    def __init__(self, test, docker=None, env=None, argv=(), email_error=None, telegram_error=None):
        self.dir = tempfile.TemporaryDirectory()
        test.addCleanup(self.dir.cleanup)
        self.state = Path(self.dir.name) / edge_recover.STATE_FILE_NAME
        self.docker = docker if docker is not None else FakeDocker()
        self.env = dict(ENV if env is None else env, STATE_DIRECTORY=self.dir.name)
        self.argv = list(argv)
        self.email_error = email_error
        self.telegram_error = telegram_error
        self.emails = []
        self.telegrams = []
        self.state_at_delivery = None
        self.now = NOW
        self.out = ''
        self.err = ''

    def _email(self, message):
        if self.email_error is not None:
            raise self.email_error
        self.emails.append(message)

    def _telegram(self, text):
        if self.telegram_error is not None:
            raise self.telegram_error
        self.state_at_delivery = self.state.read_text(encoding='utf-8')
        self.telegrams.append(text)

    def channels(self, *, up):
        self.email_error = None if up else OSError('smtp down')
        self.telegram_error = None if up else OSError('bot api down')

    def saved(self):
        return edge_recover.read_state(self.state)

    def go(self, *, at=None, health=None, docker=None):
        if at is not None:
            self.now = at
        active_docker = docker if docker is not None else self.docker
        if health is not None:
            active_docker.health = health
        out, err = io.StringIO(), io.StringIO()
        transports = alerts.Transports(email=self._email, telegram=self._telegram)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = edge_recover.main(
                self.argv, self.env, runner=active_docker, clock=lambda: self.now, transports=transports)
        self.out, self.err = out.getvalue(), err.getvalue()
        return code


class ConfigTests(unittest.TestCase):
    def test_defaults_and_custom_values(self):
        self.assertEqual(edge_recover.load_config(ENV), edge_recover.Config(PROJECT, 3, 1800))
        custom = edge_recover.load_config(dict(
            ENV, LIWAN_EDGE_RECOVER_MAX_RESTARTS='5', LIWAN_EDGE_RECOVER_WINDOW_SECONDS='900'))
        self.assertEqual(custom, edge_recover.Config(PROJECT, 5, 900))

    def test_invalid_config_exits_two_and_runs_nothing(self):
        bad_envs = (
            {k: v for k, v in ENV.items() if k != 'LIWAN_RELEASE_PROJECT'},
            dict(ENV, LIWAN_RELEASE_PROJECT=' '),
            dict(ENV, LIWAN_RELEASE_PROJECT='Bad Project'),
            dict(ENV, LIWAN_EDGE_RECOVER_MAX_RESTARTS='0'),
            dict(ENV, LIWAN_EDGE_RECOVER_MAX_RESTARTS='-2'),
            dict(ENV, LIWAN_EDGE_RECOVER_MAX_RESTARTS='three'),
            dict(ENV, LIWAN_EDGE_RECOVER_WINDOW_SECONDS='0'),
            dict(ENV, LIWAN_EDGE_RECOVER_WINDOW_SECONDS='-10'),
            dict(ENV, LIWAN_EDGE_RECOVER_WINDOW_SECONDS='half-hour'),
        )
        for env in bad_envs:
            with self.subTest(env=env):
                run = Harness(self, env=env)
                self.assertEqual(run.go(), edge_recover.EXIT_REFUSED)
                self.assertIn('refused', run.err)
                self.assertEqual(run.docker.commands, [])
                self.assertEqual((run.emails, run.telegrams), ([], []))

    def test_missing_or_partial_alert_channels_exit_two_before_docker(self):
        no_alerts = {'LIWAN_RELEASE_PROJECT': PROJECT}
        partial_telegram = {'LIWAN_RELEASE_PROJECT': PROJECT, alerts.ENV_TELEGRAM_BOT_TOKEN: 'test-only-bot-token'}
        for env in (no_alerts, partial_telegram):
            with self.subTest(env=env):
                run = Harness(self, docker=FakeDocker(health='unhealthy'), env=env)
                self.assertEqual(run.go(), edge_recover.EXIT_REFUSED)
                self.assertIn('refused', run.err)
                self.assertEqual(run.docker.commands, [])

    def test_state_path_resolution(self):
        self.assertEqual(edge_recover.resolve_state_path({'LIWAN_EDGE_RECOVER_STATE_FILE': '/tmp/custom.json'}),
                         Path('/tmp/custom.json'))
        self.assertEqual(edge_recover.resolve_state_path({'STATE_DIRECTORY': '/var/lib/a:/var/lib/b'}),
                         Path('/var/lib/a/state.json'))
        self.assertEqual(edge_recover.resolve_state_path({}), Path('/var/lib/liwan-edge-recover/state.json'))


class NonRestartingStatesTests(unittest.TestCase):
    def test_healthy_starting_no_healthcheck_and_missing_never_restart_or_alert(self):
        cases = (
            ('healthy', FakeDocker(health='healthy')),
            ('starting', FakeDocker(health='starting')),
            ('no_healthcheck', FakeDocker(health='none')),
            ('missing', FakeDocker(containers=[])),
        )
        for label, docker in cases:
            with self.subTest(case=label):
                run = Harness(self, docker=docker)
                self.assertEqual(run.go(), edge_recover.EXIT_OK)
                self.assertEqual(docker.restarts, [])
                self.assertEqual((run.emails, run.telegrams), ([], []))
                self.assertFalse(run.state.exists())

    def test_container_lookup_uses_compose_project_and_proxy_service_labels(self):
        docker = FakeDocker(health='healthy')
        run = Harness(self, docker=docker)
        self.assertEqual(run.go(), edge_recover.EXIT_OK)
        self.assertEqual(docker.commands[0], [
            'docker', 'ps', '--quiet',
            '--filter', 'label=com.docker.compose.project=%s' % PROJECT,
            '--filter', 'label=com.docker.compose.service=proxy',
        ])
        self.assertEqual(docker.commands[1][:3], ['docker', 'inspect', '--format'])
        self.assertEqual(docker.commands[1][-1], CONTAINER_ID)

    def test_starting_missing_and_no_healthcheck_preserve_an_active_incident(self):
        for label, next_docker in (
            ('starting', FakeDocker(health='starting')),
            ('none', FakeDocker(health='none')),
            ('missing', FakeDocker(containers=[])),
        ):
            with self.subTest(case=label):
                run = Harness(self, docker=FakeDocker(health='unhealthy'))
                self.assertEqual(run.go(at=NOW), edge_recover.EXIT_OK)
                before = run.state.read_text(encoding='utf-8')
                self.assertEqual(run.go(at=NOW + 60, docker=next_docker), edge_recover.EXIT_OK)
                self.assertEqual(run.state.read_text(encoding='utf-8'), before)
                self.assertEqual(next_docker.restarts, [])
                self.assertEqual(len(run.telegrams), 1)


class RecoveryAndBoundsTests(unittest.TestCase):
    def test_unhealthy_restarts_once_and_sends_one_alert_naming_the_container_and_restart(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        self.assertEqual(run.go(), edge_recover.EXIT_OK)
        self.assertEqual(run.docker.restarts, [CONTAINER_ID])
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))
        self.assertIn(CONTAINER_NAME, run.telegrams[0])
        self.assertIn('container_unhealthy', run.telegrams[0])
        self.assertIn('restarted automatically', run.telegrams[0])
        self.assertIn('1/3 in 30 minutes', run.telegrams[0])
        self.assertEqual(stat.S_IMODE(run.state.stat().st_mode), 0o600)
        self.assertEqual(run.saved(),
                         State(restarts=(NOW,), incident=Incident.RESTARTING))

    def test_repeated_unhealthy_restarts_up_to_bound_with_one_alert_then_stops_and_alerts_needs_person(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        # Restart 1: alerts once.
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (1, 1))
        # Restarts 2 and 3 in the same incident: restarts, no second alert.
        self.assertEqual(run.go(at=NOW + 60), edge_recover.EXIT_OK)
        self.assertEqual(run.go(at=NOW + 120), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (3, 1))
        # 4th unhealthy run within 30m: bound reached, no restart, one "needs a person" alert.
        self.assertEqual(run.go(at=NOW + 180), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (3, 2))
        self.assertIn('needs a person', run.telegrams[1])
        self.assertIn('3/3 in 30 minutes', run.telegrams[1])
        # Further runs while still unhealthy (even past 30 minutes without recovering): no restart, no extra alert.
        for offset in (240, 600, 2000):
            self.assertEqual(run.go(at=NOW + offset), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (3, 2))

    def test_healthy_run_clears_incident_so_the_next_incident_alerts_again(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (1, 1))
        self.assertEqual(run.go(at=NOW + 60, health='healthy'), edge_recover.EXIT_OK)
        self.assertIn('decision=cleared', run.out)
        self.assertEqual(run.saved(), State(restarts=(NOW,)))
        # New incident 2 minutes later restarts and sends a fresh alert.
        self.assertEqual(run.go(at=NOW + 180, health='unhealthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (2, 2))
        self.assertIn('2/3 in 30 minutes', run.telegrams[1])

    def test_flapping_container_still_obeys_three_restarts_per_thirty_minutes(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        for index in range(3):
            base = NOW + index * 300
            self.assertEqual(run.go(at=base, health='unhealthy'), edge_recover.EXIT_OK)
            self.assertEqual(run.go(at=base + 60, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (3, 3))
        # 4th unhealthy within 30 minutes must NOT restart and must alert "needs a person".
        self.assertEqual(run.go(at=NOW + 1000, health='unhealthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (3, 4))
        self.assertIn('needs a person', run.telegrams[3])
        # After recovery and once 30 minutes pass, old restarts expire and recovery works again.
        self.assertEqual(run.go(at=NOW + 2500, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual(run.saved(), State())
        self.assertEqual(run.go(at=NOW + 2560, health='unhealthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (4, 5))
        self.assertIn('1/3 in 30 minutes', run.telegrams[4])

    def test_future_timestamps_after_clock_step_do_not_block_recovery(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        edge_recover.write_state(run.state, State(restarts=(NOW + 3600, NOW + 3700, NOW + 3800)))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_OK)
        self.assertEqual(run.docker.restarts, [CONTAINER_ID])
        self.assertEqual(len(run.telegrams), 1)

    def test_dry_run_changes_nothing(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'), argv=['--dry-run'])
        self.assertEqual(run.go(), edge_recover.EXIT_OK)
        self.assertIn('decision=restart (dry run)', run.out)
        self.assertEqual(run.docker.restarts, [])
        self.assertEqual((run.emails, run.telegrams), ([], []))
        self.assertFalse(run.state.exists())


class AlertDeliveryTests(unittest.TestCase):
    def test_partial_channel_failure_records_alert_and_exits_one(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'), email_error=OSError('smtp down'))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertIn('alert delivery failed', run.err)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (1, 1))
        self.assertEqual(run.saved(), State(restarts=(NOW,), incident=Incident.RESTARTING))
        # Next unhealthy run restarts again without spamming the working Telegram channel.
        run.email_error = None
        self.assertEqual(run.go(at=NOW + 60), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (2, 1))

    def test_total_delivery_failure_still_counts_restart_and_retries_alert_next_run(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'),
                      email_error=OSError('smtp down'), telegram_error=OSError('bot api down'))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertEqual(len(run.docker.restarts), 1)
        self.assertEqual(run.saved(),
                         State(restarts=(NOW,), incident=Incident.RESTARTING, alert_owed_since=NOW))
        # Channels come back; next run restarts (#2) and delivers the incident alert.
        run.email_error = None
        run.telegram_error = None
        self.assertEqual(run.go(at=NOW + 60), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (2, 1))
        self.assertEqual(run.saved(),
                         State(restarts=(NOW, NOW + 60), incident=Incident.RESTARTING))

    def test_late_alert_sent_once_on_healthy_tick_after_undelivered_restart_alert(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'),
                      email_error=OSError('smtp down'), telegram_error=OSError('bot api down'))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertEqual((len(run.docker.restarts), len(run.emails), len(run.telegrams)), (1, 0, 0))
        self.assertEqual(run.saved().alert_owed_since, NOW)
        # Channels recover and the proxy is healthy on the next tick: late alert is delivered once, then incident clears.
        run.email_error = None
        run.telegram_error = None
        self.assertEqual(run.go(at=NOW + 60, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.emails), len(run.telegrams)), (1, 1, 1))
        self.assertIn(CONTAINER_NAME, run.telegrams[0])
        self.assertIn('container_unhealthy', run.telegrams[0])
        self.assertIn('was unhealthy and is healthy again (1/3 restarts in 30 minutes)', run.telegrams[0])
        self.assertIn(NOW_TEXT, run.telegrams[0])
        self.assertIn('decision=cleared', run.out)
        self.assertEqual(run.saved(),
                         State(restarts=(NOW,)))
        # No second late alert on subsequent healthy ticks.
        self.assertEqual(run.go(at=NOW + 120, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))
        self.assertIn('decision=noop', run.out)

    def test_late_alert_delivery_failure_keeps_pending_and_exits_one_until_delivered(self):
        run = Harness(self, docker=FakeDocker(health='healthy'),
                      email_error=OSError('smtp down'), telegram_error=OSError('bot api down'))
        # Simulate a run killed after recording the restart attempt and before alerting.
        edge_recover.write_state(run.state, State(
            restarts=(NOW - 60,), incident=Incident.RESTARTING, alert_owed_since=NOW - 60))
        self.assertEqual(run.go(at=NOW, health='healthy'), edge_recover.EXIT_FAILED)
        self.assertIn('alert delivery failed:', run.err)
        self.assertIn('decision=alert_owed', run.out)
        self.assertEqual((len(run.emails), len(run.telegrams)), (0, 0))
        self.assertEqual(run.saved(), State(restarts=(NOW - 60,), alert_owed_since=NOW - 60))
        # Next healthy tick delivers the pending alert once and clears it.
        run.email_error = None
        run.telegram_error = None
        self.assertEqual(run.go(at=NOW + 60, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))
        self.assertIn('was unhealthy and is healthy again', run.telegrams[0])
        self.assertEqual(run.saved(), State(restarts=(NOW - 60,)))
        # Next healthy tick sends nothing.
        self.assertEqual(run.go(at=NOW + 120, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))

    def test_exhausted_alert_retries_when_all_channels_fail_without_restarting(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'),
                      email_error=OSError('smtp down'), telegram_error=OSError('bot api down'))
        edge_recover.write_state(run.state, State(
            restarts=(NOW - 120, NOW - 60, NOW - 10), incident=Incident.RESTARTING))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertEqual(run.docker.restarts, [])
        self.assertEqual((run.saved().incident, run.saved().alert_owed_since), (Incident.EXHAUSTED, NOW))
        run.email_error = None
        run.telegram_error = None
        self.assertEqual(run.go(at=NOW + 60), edge_recover.EXIT_OK)
        self.assertEqual((run.docker.restarts, len(run.telegrams)), ([], 1))
        self.assertIn('needs a person', run.telegrams[0])
        self.assertEqual((run.saved().incident, run.saved().alert_owed_since), (Incident.EXHAUSTED, None))


class TransitionTableTests(unittest.TestCase):
    """Every row of the transition table above ``edge_recover.State``, one run from each saved state."""

    OLD = NOW - 60
    ONE = (NOW - 60,)
    FULL = (NOW - 180, NOW - 120, NOW - 60)
    IDLE = State(restarts=ONE)
    IDLE_OWED = State(restarts=ONE, alert_owed_since=OLD)
    ALERTED = State(restarts=ONE, incident=Incident.RESTARTING)
    PENDING = State(restarts=ONE, incident=Incident.RESTARTING, alert_owed_since=OLD)
    EXHAUSTED = State(restarts=FULL, incident=Incident.EXHAUSTED)
    EXHAUSTED_PENDING = State(restarts=FULL, incident=Incident.EXHAUSTED, alert_owed_since=OLD)
    ALL = (IDLE, IDLE_OWED, ALERTED, PENDING, EXHAUSTED, EXHAUSTED_PENDING)

    LATE = 'is healthy again'
    RESTARTED = 'restarted automatically'
    RESTART_FAILED = 'restart failed or timed out'
    NEEDS_PERSON = 'needs a person'

    def check(self, before, health, *, after, restarts=0, alert=None, code=edge_recover.EXIT_OK, up=True, docker=None):
        with self.subTest(before=before, health=health, up=up):
            run = Harness(self, docker=docker or FakeDocker(health=health))
            run.channels(up=up)
            edge_recover.write_state(run.state, before)
            self.assertEqual(run.go(at=NOW), code)
            self.assertEqual(run.saved(), after)
            self.assertEqual([command[1] for command in run.docker.commands].count('restart'), restarts)
            self.assertEqual(len(run.telegrams), 0 if alert is None else 1)
            if alert is not None:
                self.assertIn(alert, run.telegrams[0])
                self.assertEqual('was not confirmed delivered' in run.telegrams[0], before.alert_owed_since is not None)
            return run

    def test_healthy_always_ends_the_incident_and_pays_only_an_owed_alert(self):
        for before in self.ALL:
            owed = before.alert_owed_since
            self.check(before, 'healthy', after=State(restarts=before.restarts), alert=self.LATE if owed else None)
            self.check(before, 'healthy', up=False, after=State(restarts=before.restarts, alert_owed_since=owed),
                       code=edge_recover.EXIT_FAILED if owed else edge_recover.EXIT_OK)

    def test_starting_no_healthcheck_missing_and_docker_failure_change_nothing(self):
        for before in self.ALL:
            for health in ('starting', 'none'):
                self.check(before, health, after=before)
            self.check(before, 'missing', docker=FakeDocker(containers=[]), after=before)
            self.check(before, 'lookup failure', docker=FakeDocker(ps_error=DockerError('daemon unreachable')),
                       after=before, code=edge_recover.EXIT_FAILED)

    def test_unhealthy_under_the_bound_restarts_and_alerts_unless_the_incident_already_did(self):
        attempts = self.ONE + (NOW,)
        alerted = State(restarts=attempts, incident=Incident.RESTARTING)
        for before, owed in ((self.IDLE, NOW), (self.IDLE_OWED, self.OLD), (self.PENDING, self.OLD)):
            pending = State(restarts=attempts, incident=Incident.RESTARTING, alert_owed_since=owed)
            self.check(before, 'unhealthy', after=alerted, restarts=1, alert=self.RESTARTED)
            self.check(before, 'unhealthy', up=False, after=pending, restarts=1, code=edge_recover.EXIT_FAILED)
            self.check(before, 'unhealthy', docker=FakeDocker(health='unhealthy', restart_error=DockerError('hung')),
                       after=alerted, restarts=1, alert=self.RESTART_FAILED, code=edge_recover.EXIT_FAILED)
        self.check(self.ALERTED, 'unhealthy', after=alerted, restarts=1)
        self.check(self.ALERTED, 'unhealthy', docker=FakeDocker(health='unhealthy', restart_error=DockerError('hung')),
                   after=alerted, restarts=1, code=edge_recover.EXIT_FAILED)

    def test_unhealthy_at_the_bound_never_restarts_and_asks_for_a_person_once(self):
        for before, owed in (
            (State(restarts=self.FULL), NOW),
            (State(restarts=self.FULL, alert_owed_since=self.OLD), self.OLD),
            (State(restarts=self.FULL, incident=Incident.RESTARTING), NOW),
            (State(restarts=self.FULL, incident=Incident.RESTARTING, alert_owed_since=self.OLD), self.OLD),
            (self.EXHAUSTED_PENDING, self.OLD),
        ):
            pending = State(restarts=self.FULL, incident=Incident.EXHAUSTED, alert_owed_since=owed)
            self.check(before, 'unhealthy', after=self.EXHAUSTED, alert=self.NEEDS_PERSON)
            self.check(before, 'unhealthy', up=False, after=pending, code=edge_recover.EXIT_FAILED)
        self.check(self.EXHAUSTED, 'unhealthy', after=self.EXHAUSTED)
        # An exhausted incident stays exhausted when its restarts leave the window.
        self.check(State(incident=Incident.EXHAUSTED), 'unhealthy', after=State(incident=Incident.EXHAUSTED))

    def test_no_alert_and_no_restart_while_the_state_file_cannot_be_written(self):
        for before, health in ((self.IDLE, 'unhealthy'), (self.IDLE_OWED, 'healthy'), (self.PENDING, 'healthy'),
                               (self.PENDING, 'unhealthy'), (self.EXHAUSTED_PENDING, 'healthy'),
                               (self.EXHAUSTED_PENDING, 'unhealthy')):
            with mock.patch.object(edge_recover.common, 'write_json', side_effect=OSError('No space left on device')):
                with self.subTest(before=before, health=health):
                    run = Harness(self, docker=FakeDocker(health=health))
                    with mock.patch.object(edge_recover, 'read_state', return_value=before):
                        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
                    self.assertEqual((run.docker.restarts, run.telegrams), ([], []))


class IncidentSequenceTests(unittest.TestCase):
    def test_channel_down_through_an_exhausted_incident_folds_the_owed_alert_into_the_next_incident(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        run.channels(up=False)
        for offset in (0, 60, 120, 180):
            self.assertEqual(run.go(at=NOW + offset), edge_recover.EXIT_FAILED)
        self.assertEqual(len(run.docker.restarts), 3)
        self.assertEqual(run.saved().incident, Incident.EXHAUSTED)
        self.assertEqual(run.go(at=NOW + 240, health='healthy'), edge_recover.EXIT_FAILED)
        self.assertEqual((run.saved().incident, run.saved().alert_owed_since), (Incident.NONE, NOW))
        # An hour later the channel is back: the new incident restarts, and its one alert names the undelivered one.
        run.channels(up=True)
        self.assertEqual(run.go(at=NOW + 3840, health='unhealthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (4, 1))
        self.assertIn('restarted automatically (1/3 in 30 minutes)', run.telegrams[0])
        self.assertIn('an alert due since %s was not confirmed delivered' % NOW_TEXT, run.telegrams[0])
        self.assertEqual(run.go(at=NOW + 3900, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual(run.go(at=NOW + 3960), edge_recover.EXIT_OK)
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))

    def test_owed_alert_is_sent_late_once_when_the_channel_returns_before_a_new_incident(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        run.channels(up=False)
        for offset in (0, 60, 120, 180):
            self.assertEqual(run.go(at=NOW + offset), edge_recover.EXIT_FAILED)
        self.assertEqual(run.go(at=NOW + 240, health='healthy'), edge_recover.EXIT_FAILED)
        run.channels(up=True)
        self.assertEqual(run.go(at=NOW + 300), edge_recover.EXIT_OK)
        self.assertEqual(run.go(at=NOW + 360), edge_recover.EXIT_OK)
        self.assertEqual(len(run.telegrams), 1)
        self.assertIn(NOW_TEXT, run.telegrams[0])
        # The next incident owes nothing: a normal alert without the note.
        self.assertEqual(run.go(at=NOW + 3840, health='unhealthy'), edge_recover.EXIT_OK)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (4, 2))
        self.assertNotIn('not confirmed delivered', run.telegrams[1])

    def test_delivered_restart_alert_leaves_nothing_to_send_when_healthy(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_OK)
        self.assertEqual(run.go(at=NOW + 60, health='healthy'), edge_recover.EXIT_OK)
        self.assertEqual(run.go(at=NOW + 120), edge_recover.EXIT_OK)
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))

    def test_run_killed_after_delivery_and_before_the_state_write_sends_one_extra_alert_at_most(self):
        full = (NOW - 180, NOW - 120, NOW - 60)
        for before, health, next_health in (
            (State(), 'unhealthy', 'healthy'),
            (State(), 'unhealthy', 'unhealthy'),
            (State(restarts=full, incident=Incident.RESTARTING), 'unhealthy', 'healthy'),
            (State(restarts=full, incident=Incident.RESTARTING), 'unhealthy', 'unhealthy'),
            (State(alert_owed_since=NOW - 60), 'healthy', 'healthy'),
            (State(alert_owed_since=NOW - 60), 'healthy', 'unhealthy'),
        ):
            with self.subTest(before=before, health=health, next_health=next_health):
                run = Harness(self, docker=FakeDocker(health=health))
                edge_recover.write_state(run.state, before)
                self.assertEqual(run.go(at=NOW), edge_recover.EXIT_OK)
                self.assertEqual(len(run.telegrams), 1)
                # Replay from the state the killed run left on disk.
                run.state.write_text(run.state_at_delivery, encoding='utf-8')
                self.assertEqual(run.go(at=NOW + 60, health=next_health), edge_recover.EXIT_OK)
                self.assertEqual(len(run.telegrams), 2)
                self.assertEqual(run.go(at=NOW + 120), edge_recover.EXIT_OK)
                self.assertEqual(len(run.telegrams), 2)

    def test_state_write_failure_after_delivery_exits_one_and_keeps_the_alert_owed(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        write_json = edge_recover.common.write_json
        with mock.patch.object(edge_recover.common, 'write_json',
                               side_effect=[mock.DEFAULT, OSError('No space left on device')], wraps=write_json):
            self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertEqual((len(run.docker.restarts), len(run.telegrams)), (1, 1))
        self.assertEqual(run.saved(), State(restarts=(NOW,), incident=Incident.RESTARTING, alert_owed_since=NOW))


class DockerAndStateFailureTests(unittest.TestCase):
    def test_docker_ps_or_inspect_failure_exits_one_and_preserves_state(self):
        saved = State(restarts=(NOW - 60,), incident=Incident.RESTARTING, alert_owed_since=NOW - 60)
        cases = (
            ('ps_error', FakeDocker(ps_error=DockerError('docker exited 1: daemon unreachable'))),
            ('ps_multiple', FakeDocker(containers=[('c1', 'p1'), ('c2', 'p2')])),
            ('inspect_error', FakeDocker(inspect_error=DockerError('docker: timed out'))),
            ('inspect_malformed', FakeDocker(inspect_raw='bad-output\n')),
            ('inspect_unknown_health', FakeDocker(inspect_raw='/proxy\tunknown\n')),
        )
        for label, docker in cases:
            with self.subTest(case=label):
                run = Harness(self, docker=docker)
                edge_recover.write_state(run.state, saved)
                before = run.state.read_text(encoding='utf-8')
                self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
                self.assertIn('failed:', run.err)
                self.assertEqual(docker.restarts, [])
                self.assertEqual((run.emails, run.telegrams), ([], []))
                self.assertEqual(run.state.read_text(encoding='utf-8'), before)

    def test_restart_failure_counts_attempt_alerts_once_and_exits_one(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy',
                                              restart_error=DockerError('docker exited 1: timeout')))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertIn('restart failed:', run.err)
        self.assertIn('decision=restart_failed', run.out)
        self.assertEqual(run.docker.restarts, [])
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))
        self.assertIn(CONTAINER_NAME, run.telegrams[0])
        self.assertIn('container_unhealthy', run.telegrams[0])
        self.assertIn('failed or timed out', run.telegrams[0])
        self.assertNotIn('restarted automatically', run.telegrams[0])
        self.assertIn('1/3 in 30 minutes', run.telegrams[0])
        self.assertEqual(run.saved(),
                         State(restarts=(NOW,), incident=Incident.RESTARTING))

    def test_restart_failure_with_alert_delivery_failure_still_counts_attempt_and_retries_alert(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy',
                                              restart_error=DockerError('docker: timed out')),
                      email_error=OSError('smtp down'), telegram_error=OSError('bot api down'))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertIn('restart failed:', run.err)
        self.assertIn('alert delivery failed:', run.err)
        self.assertEqual(run.saved(),
                         State(restarts=(NOW,), incident=Incident.RESTARTING, alert_owed_since=NOW))
        run.email_error = None
        run.telegram_error = None
        self.assertEqual(run.go(at=NOW + 60), edge_recover.EXIT_FAILED)
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))
        self.assertIn('failed or timed out', run.telegrams[0])
        self.assertIn('2/3 in 30 minutes', run.telegrams[0])
        self.assertEqual(run.saved(),
                         State(restarts=(NOW, NOW + 60), incident=Incident.RESTARTING))

    def test_restart_failure_three_times_reaches_bound_and_alerts_needs_person(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy',
                                              restart_error=DockerError('docker exited 1: hung')))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertEqual(run.go(at=NOW + 60), edge_recover.EXIT_FAILED)
        self.assertEqual(run.go(at=NOW + 120), edge_recover.EXIT_FAILED)
        restart_commands = [cmd for cmd in run.docker.commands if cmd[1] == 'restart']
        self.assertEqual(len(restart_commands), 3)
        self.assertEqual((len(run.emails), len(run.telegrams)), (1, 1))
        self.assertIn('failed or timed out', run.telegrams[0])
        # 4th unhealthy run within the window: bound reached, no restart attempted, one "needs a person" alert.
        self.assertEqual(run.go(at=NOW + 180), edge_recover.EXIT_OK)
        restart_commands = [cmd for cmd in run.docker.commands if cmd[1] == 'restart']
        self.assertEqual(len(restart_commands), 3)
        self.assertEqual((len(run.emails), len(run.telegrams)), (2, 2))
        self.assertIn('needs a person', run.telegrams[1])
        self.assertIn('3/3 in 30 minutes', run.telegrams[1])
        self.assertEqual(run.saved(),
                         State(restarts=(NOW, NOW + 60, NOW + 120), incident=Incident.EXHAUSTED))

    def test_state_write_failure_before_restart_issues_no_restart_and_exits_one(self):
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        with mock.patch.object(edge_recover.common, 'write_json', side_effect=OSError('No space left on device')):
            self.assertEqual(run.go(at=NOW), edge_recover.EXIT_FAILED)
        self.assertIn('failed:', run.err)
        self.assertEqual(run.docker.restarts, [])
        self.assertNotIn('restart', [cmd[1] for cmd in run.docker.commands])
        self.assertEqual((run.emails, run.telegrams), ([], []))
        self.assertFalse(run.state.exists())

    def test_restart_uses_longer_timeout_and_other_docker_commands_keep_short_timeout(self):
        self.assertEqual(edge_recover.LOOKUP_TIMEOUT_SECONDS, 10)
        self.assertEqual(edge_recover.RESTART_TIMEOUT_SECONDS, 45)
        self.assertGreater(edge_recover.RESTART_TIMEOUT_SECONDS, edge_recover.LOOKUP_TIMEOUT_SECONDS)
        run = Harness(self, docker=FakeDocker(health='unhealthy'))
        self.assertEqual(run.go(at=NOW), edge_recover.EXIT_OK)
        self.assertEqual(run.docker.timeouts, [
            ('ps', edge_recover.LOOKUP_TIMEOUT_SECONDS),
            ('inspect', edge_recover.LOOKUP_TIMEOUT_SECONDS),
            ('restart', edge_recover.RESTART_TIMEOUT_SECONDS),
        ])
        ok = subprocess.CompletedProcess(['docker'], 0, '%s\n' % CONTAINER_ID, '')
        inspect_ok = subprocess.CompletedProcess(['docker'], 0, '/%s\tunhealthy\n' % CONTAINER_NAME, '')
        with mock.patch.object(edge_recover.subprocess, 'run', side_effect=[ok, inspect_ok, ok]) as mocked:
            found = edge_recover.find_proxy_container(PROJECT, edge_recover.run_docker)
            self.assertIsNotNone(found)
            edge_recover.restart_container(CONTAINER_ID, edge_recover.run_docker)
        self.assertEqual(
            [call.kwargs['timeout'] for call in mocked.call_args_list],
            [edge_recover.LOOKUP_TIMEOUT_SECONDS, edge_recover.LOOKUP_TIMEOUT_SECONDS, edge_recover.RESTART_TIMEOUT_SECONDS],
        )

    def test_real_run_docker_wraps_nonzero_oserror_and_timeout(self):
        failed = subprocess.CompletedProcess(['docker', 'ps'], 1, '', 'Cannot connect to the Docker daemon')
        for patch_kwargs in (
            {'return_value': failed},
            {'side_effect': FileNotFoundError('docker')},
            {'side_effect': subprocess.TimeoutExpired(['docker', 'ps'], 30)},
        ):
            with self.subTest(patch=patch_kwargs), \
                    mock.patch.object(edge_recover.subprocess, 'run', **patch_kwargs), \
                    self.assertRaises(DockerError):
                edge_recover.run_docker(['docker', 'ps'])

    def test_corrupt_state_file_exits_two_without_touching_docker(self):
        valid = {'version': 1, 'restarts': [], 'incident': 'none', 'alert_owed_since': None}
        bad_contents = [
            '{not json',
            '[]',
            '{}',
            json.dumps(dict(valid, extra=False)),
            json.dumps(dict(valid, version=2)),
            json.dumps(dict(valid, restarts=None)),
            json.dumps(dict(valid, restarts=[True])),
            json.dumps(dict(valid, restarts=[-1])),
            json.dumps(dict(valid, restarts=[float('nan')])),
            json.dumps(dict(valid, incident='open')),
            json.dumps(dict(valid, incident=None)),
            json.dumps(dict(valid, alert_owed_since=False)),
            json.dumps(dict(valid, alert_owed_since='yes')),
            json.dumps(dict(valid, alert_owed_since=1e300)),
        ]
        bad_contents += [json.dumps({key: value for key, value in valid.items() if key != missing}) for missing in valid]
        for content in bad_contents:
            with self.subTest(content=content):
                run = Harness(self, docker=FakeDocker(health='unhealthy'))
                run.state.write_text(content, encoding='utf-8')
                self.assertEqual(run.go(), edge_recover.EXIT_REFUSED)
                self.assertIn('refused:', run.err)
                self.assertEqual(run.docker.commands, [])
                self.assertEqual((run.emails, run.telegrams), ([], []))

    def test_state_write_is_atomic_and_leaves_no_temporary_file(self):
        run = Harness(self)
        first = State(restarts=(NOW,), incident=Incident.RESTARTING)
        second = State(restarts=(NOW, NOW + 60), incident=Incident.EXHAUSTED, alert_owed_since=NOW)
        edge_recover.write_state(run.state, first)
        edge_recover.write_state(run.state, second)
        self.assertEqual(run.saved(), second)
        self.assertEqual([path.name for path in run.state.parent.iterdir()], [edge_recover.STATE_FILE_NAME])


class UnitsTests(unittest.TestCase):
    SERVICE = (HERE / 'liwan-edge-recover.service').read_text(encoding='utf-8')
    TIMER = (HERE / 'liwan-edge-recover.timer').read_text(encoding='utf-8')
    EXAMPLE = (HERE / 'edge-recover.env.example').read_text(encoding='utf-8')

    def test_service_unit_runs_oneshot_from_checkout_with_state_and_hardening(self):
        lines = self.SERVICE.splitlines()
        for expected in (
            'Type=oneshot',
            'WorkingDirectory=/opt/liwan/current',
            'EnvironmentFile=/etc/liwan/edge-recover.env',
            'ExecStart=/usr/bin/python3 -B -m deploy.edge_recover',
            'StateDirectory=liwan-edge-recover',
            'NoNewPrivileges=true',
            'PrivateTmp=true',
            'ProtectSystem=strict',
            'ProtectHome=true',
        ):
            with self.subTest(line=expected):
                self.assertIn(expected, lines)

    def test_service_timeout_covers_all_docker_and_alert_timeouts(self):
        matched = re.search(r'(?m)^TimeoutStartSec=(\d+)\s*$', self.SERVICE)
        self.assertIsNotNone(matched, 'TimeoutStartSec missing from liwan-edge-recover.service')
        timeout_start_sec = int(matched.group(1))
        declared_max = (
            2 * edge_recover.LOOKUP_TIMEOUT_SECONDS
            + edge_recover.RESTART_TIMEOUT_SECONDS
            + alerts.SMTP_TIMEOUT_SECONDS
            + alerts.TELEGRAM_TIMEOUT_SECONDS
        )
        self.assertLess(declared_max, timeout_start_sec)

    def test_timer_fires_every_minute_and_starts_the_service(self):
        self.assertIn('OnCalendar=minutely', self.TIMER)
        self.assertIn('Persistent=false', self.TIMER)
        self.assertIn('Unit=liwan-edge-recover.service', self.TIMER)
        self.assertIn('WantedBy=timers.target', self.TIMER)

    def test_example_env_lists_every_variable_the_script_reads_and_has_no_secrets(self):
        source = (Path(edge_recover.__file__)).read_text(encoding='utf-8')
        for name in sorted(set(re.findall(r"'(LIWAN_[A-Z_]+|STATE_DIRECTORY)'", source))):
            with self.subTest(name=name):
                self.assertIn(name, self.EXAMPLE)
        for text in (self.SERVICE, self.TIMER, self.EXAMPLE):
            self.assertNotRegex(text, r'(?m)^(?:Environment=)?[A-Z_]*(?:KEY|SECRET|PASSWORD|TOKEN)=[^\s<#]')


if __name__ == '__main__':
    unittest.main()
