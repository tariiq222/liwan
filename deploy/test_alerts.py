# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The eighteen owner alerts: which events exist, who receives them, and what a failure must show.

Every assertion here fails when the rule it defends is removed from
``deploy/alerts.py``: dropping an event from the enum, letting an unknown name
through, skipping the second channel after the first one failed, hiding a disabled
channel, or flipping the RPO comparison. The transports and probes are always injected,
so no test opens a socket, reaches a database or needs a credential.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import ssl
import subprocess
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from deploy import alerts
from deploy.alerts import (
    AlertConfig,
    AlertEvent,
    AlertMessage,
    EmailSender,
    Probes,
    TelegramSender,
    Transports,
)

NOW = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
SMTP_SECRET = 'smtp-password-9f3c1a'
BOT_SECRET = '123456:bot-token-7bd2e4'
TENANT_DATABASE = 'tenant_acme_scratch'
DEFECT = 'a bug in this repository, not a transport failure'

ARABIC_LETTERS = tuple(chr(code) for code in range(0x0621, 0x064B))


class FakeTransport:
    """One injected transport: records every call and fails on demand."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[object] = []
        self.error = error

    def __call__(self, payload) -> None:
        self.calls.append(payload)
        if self.error is not None:
            raise self.error


class FakeNotifier:
    """A channel that is not email or Telegram, so the fan-out can be checked alone."""

    channel = 'fake'

    def __init__(self, error: Exception | None = None) -> None:
        self.messages: list[AlertMessage] = []
        self.error = error

    def send(self, message: AlertMessage) -> None:
        self.messages.append(message)
        if self.error is not None:
            raise self.error


def full_environment(**overrides: str) -> dict[str, str]:
    env = {
        alerts.ENV_SMTP_HOST: 'smtp.example.test',
        alerts.ENV_SMTP_PORT: '2525',
        alerts.ENV_SMTP_FROM: 'alerts@example.test',
        alerts.ENV_SMTP_TO: 'owner@example.test',
        alerts.ENV_SMTP_USER: 'alerts@example.test',
        alerts.ENV_SMTP_PASSWORD: SMTP_SECRET,
        alerts.ENV_TELEGRAM_BOT_TOKEN: BOT_SECRET,
        alerts.ENV_TELEGRAM_CHAT_ID: '424242',
    }
    for name, value in overrides.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return env


def without_channel(env: dict[str, str], names: tuple[str, ...]) -> dict[str, str]:
    """The same environment with one whole channel left unconfigured."""
    return {name: value for name, value in env.items() if name not in names}


def fake_probes(*, days_left: float = 90, inodes: tuple[int, int] = (1000, 900),
                disk: tuple[int, int] = (1000, 900),
                answers: dict[str, str] | None = None, error: str | None = None) -> Probes:
    """Healthy by default; ``answers`` maps a fragment of the SQL to what psql prints."""
    replies = {'pg_stat_activity': '10|100', 'to_regclass': '1', 'ai_knowledge_queue WHERE': '0',
               'liwan_tenant_export': '0', 'ir_cron': '0', 'payment_provider': '0', 'liwan_login_code_alert': '',
               **(answers or {})}

    def probe(value):
        if error is not None:
            raise alerts.CheckError(error)
        return value

    return Probes(
        tls_expiry=lambda *args: probe(NOW + timedelta(days=days_left)),
        inodes=lambda path: probe(inodes),
        disk=lambda path: probe(disk),
        query=lambda psql, database, sql: probe(next(reply for key, reply in replies.items() if key in sql)),
    )


CHECK_COMMANDS = (
    ['tls_expiring', '--host', 'app.example.test'],
    ['inodes_high', '--host', 'app-1', '--path', '/'],
    ['db_connections_high', '--host', 'db-1'],
    ['queue_stuck', '--database', TENANT_DATABASE],
    ['cron_stuck', '--database', TENANT_DATABASE],
    ['checkout_unresolved', '--database', TENANT_DATABASE],
    ['sms_budget_high', '--database', TENANT_DATABASE, '--purpose', 'signin'],
)


def one_message(event: AlertEvent) -> AlertMessage:
    """A message of the named event, built the way the module builds it for real."""
    if event is AlertEvent.BACKUP_FAILED:
        return alerts.backup_failed_message(database=TENANT_DATABASE, reason='pg_dump exited 1',
                                            timestamp=NOW)
    if event is AlertEvent.BACKUP_STALE:
        return alerts.evaluate_backup_age(database=TENANT_DATABASE, age_seconds=7200,
                                          timestamp=NOW)
    if event is AlertEvent.DISK_HIGH:
        return alerts.evaluate_disk_usage(host='app-1', used_percent=91.5, timestamp=NOW)
    if event is AlertEvent.CONTAINER_UNHEALTHY:
        return alerts.evaluate_container_health(container='liwan-odoo', health='unhealthy',
                                                timestamp=NOW)
    if event is AlertEvent.DEPLOY_FAILED:
        return alerts.deploy_message(event, environment='staging', release='19.0.1.0.6',
                                     phase='upgrading', reason='upgrade_failed', timestamp=NOW)
    if event is AlertEvent.DEPLOY_ROLLBACK_FAILED:
        return alerts.deploy_message(event, environment='production', release='19.0.1.0.6',
                                     phase='rolling_back', reason='restore_failed', timestamp=NOW)
    if event is AlertEvent.SERVICE_DOWN:
        return alerts.service_message(event, component='shared_worker', state='stale', timestamp=NOW)
    if event is AlertEvent.SERVICE_RECOVERED:
        return alerts.service_message(event, component='shared_worker', timestamp=NOW)
    if event is AlertEvent.TLS_EXPIRING:
        return alerts.evaluate_tls_expiry(endpoint='app.example.test:443',
                                          not_after=NOW + timedelta(days=3), timestamp=NOW)
    if event is AlertEvent.INODES_HIGH:
        return alerts.check_inodes(fake_probes(inodes=(100, 5)), host='app-1', path='/', timestamp=NOW)
    if event is AlertEvent.DB_CONNECTIONS_HIGH:
        return alerts.check_db_connections(fake_probes(answers={'pg_stat_activity': '95|100'}),
                                           host='db-1', psql='psql', database='postgres', timestamp=NOW)
    if event is AlertEvent.QUEUE_STUCK:
        return alerts.check_queues(fake_probes(answers={'liwan_tenant_export': '1'}), psql='psql',
                                   database=TENANT_DATABASE, timestamp=NOW)
    if event is AlertEvent.CRON_STUCK:
        return alerts.check_crons(fake_probes(answers={'ir_cron': '2'}), psql='psql',
                                  database=TENANT_DATABASE, timestamp=NOW)
    if event is AlertEvent.CHECKOUT_UNRESOLVED:
        return alerts.check_checkouts(fake_probes(answers={'payment_provider': '3'}), psql='psql',
                                      database=TENANT_DATABASE, timestamp=NOW)
    if event is AlertEvent.SMS_BUDGET_HIGH:
        return alerts.check_sms_budget(fake_probes(answers={'liwan_login_code_alert': '2026-11-08 near'}), psql='psql',
                                       database=TENANT_DATABASE, purpose='signin', timestamp=NOW)
    if event is AlertEvent.DATABASE_UNBOUND:
        return alerts.database_unbound_message(host='app-1', databases=['cap_tpl', 'old_db'], timestamp=NOW)
    if event is AlertEvent.CHECK_FAILED:
        return alerts.check_failed_message(check='cron_stuck', target=TENANT_DATABASE,
                                           reason='psql exited 2', timestamp=NOW)
    return alerts.restore_drill_failed_message(database=TENANT_DATABASE, reason='verify exited 1',
                                               timestamp=NOW)


def has_arabic(text: str) -> bool:
    return any(letter in text for letter in ARABIC_LETTERS)


class TestTheEighteenEvents(unittest.TestCase):
    def test_exactly_the_eighteen_decided_events_exist_and_no_other(self):
        self.assertEqual(
            sorted(event.value.name for event in AlertEvent),
            ['backup_failed', 'backup_stale', 'check_failed', 'checkout_unresolved',
             'container_unhealthy', 'cron_stuck',
             'database_unbound', 'db_connections_high', 'deploy_failed', 'deploy_rollback_failed', 'disk_high',
             'inodes_high', 'queue_stuck', 'restore_drill_failed', 'service_down',
             'service_recovered', 'sms_budget_high', 'tls_expiring'],
        )

    def test_each_event_has_a_stable_name_an_arabic_title_and_a_severity(self):
        for event in AlertEvent:
            with self.subTest(event=event.value.name):
                self.assertRegex(event.value.name, r'^[a-z]+(_[a-z]+)*$')
                self.assertTrue(has_arabic(event.value.title), event.value.title)
                self.assertIsInstance(event.value.severity, alerts.Severity)
                self.assertTrue(has_arabic(event.value.first_action), event.value.first_action)

    def test_an_unknown_event_name_is_refused_rather_than_sent(self):
        for name in ('', 'whatsapp_message', 'backup_failed ', 'disk'):
            with self.subTest(name=name), self.assertRaises(alerts.AlertError):
                AlertEvent.by_name(name)

    def test_a_message_cannot_carry_an_event_outside_the_enum(self):
        with self.assertRaises(alerts.AlertError):
            AlertMessage(event='backup_failed', target=TENANT_DATABASE, observed='x', timestamp=NOW)

    def test_every_event_renders_an_arabic_subject_and_a_body_naming_its_target(self):
        for event in AlertEvent:
            message = one_message(event)
            with self.subTest(event=event.value.name):
                self.assertTrue(has_arabic(message.subject), message.subject)
                self.assertIn(message.target, message.subject)
                self.assertIn(message.target, message.body)
                self.assertTrue(has_arabic(message.body))
                self.assertIn(event.value.name, message.body)
                self.assertIn(event.value.severity.label, message.body)
                self.assertIn(event.value.first_action, message.body)
                self.assertIn(NOW.isoformat(), message.body)

    def test_each_message_states_what_was_observed_and_the_threshold_when_it_has_one(self):
        for event in AlertEvent:
            message = one_message(event)
            with self.subTest(event=event.value.name):
                self.assertIn(message.observed, message.body)
                if event in (AlertEvent.BACKUP_STALE, AlertEvent.DISK_HIGH,
                             AlertEvent.CONTAINER_UNHEALTHY, AlertEvent.TLS_EXPIRING,
                             AlertEvent.INODES_HIGH, AlertEvent.DB_CONNECTIONS_HIGH,
                             AlertEvent.QUEUE_STUCK, AlertEvent.CRON_STUCK,
                             AlertEvent.CHECKOUT_UNRESOLVED):
                    self.assertIsNotNone(message.threshold)
                    self.assertIn(message.threshold, message.body)
                else:
                    self.assertIsNone(message.threshold)

    def test_a_message_incomplete_in_any_field_is_refused(self):
        for field, value in (('target', '  '), ('observed', ''),
                             ('timestamp', datetime(2026, 11, 8))):
            complete = {'event': AlertEvent.BACKUP_FAILED, 'target': TENANT_DATABASE,
                        'observed': 'pg_dump exited 1', 'timestamp': NOW}
            with self.subTest(field=field), self.assertRaises(alerts.AlertError):
                AlertMessage(**{**complete, field: value})


class TestEachChannelGetsTheMessageOnce(unittest.TestCase):
    def setUp(self):
        self.email = FakeTransport()
        self.telegram = FakeTransport()
        self.notifiers = AlertConfig.from_environment(full_environment()).build_notifier_set(
            Transports(email=self.email, telegram=self.telegram),
        )

    def test_every_event_reaches_both_channels_exactly_once(self):
        for event in AlertEvent:
            with self.subTest(event=event.value.name):
                self.email.calls.clear()
                self.telegram.calls.clear()
                message = one_message(event)
                report = self.notifiers.notify(message)
                self.assertEqual([delivery.channel for delivery in report.deliveries],
                                 ['email', 'telegram'])
                self.assertEqual(report.failed_channels, ())
                self.assertEqual(len(self.email.calls), 1)
                self.assertEqual(len(self.telegram.calls), 1)
                email = self.email.calls[0]
                self.assertIsInstance(email, EmailMessage)
                self.assertEqual(email['Subject'], message.subject)
                self.assertEqual(email['To'], 'owner@example.test')
                self.assertEqual(self.telegram.calls[0], TelegramSender.render(message))
                self.assertIn(message.target, self.telegram.calls[0])

    def test_a_disabled_channel_is_not_built_and_the_other_still_sends(self):
        env = without_channel(full_environment(), alerts.TELEGRAM_VARIABLES)
        notifiers = AlertConfig.from_environment(env).build_notifier_set(
            Transports(email=self.email, telegram=self.telegram),
        )
        report = notifiers.notify(one_message(AlertEvent.BACKUP_FAILED))
        self.assertEqual([delivery.channel for delivery in report.deliveries], ['email'])
        self.assertEqual(self.telegram.calls, [])


class TestRealTransportsAddressTheRightEndpoint(unittest.TestCase):
    def test_telegram_posts_to_the_bot_api_with_the_configured_chat_id(self):
        seen = {}

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(request, timeout):
            seen['url'] = request.full_url
            seen['body'] = request.data
            seen['method'] = request.get_method()
            seen['timeout'] = timeout
            return Response()

        env = without_channel(full_environment(), alerts.EMAIL_VARIABLES)
        settings = AlertConfig.from_environment(env).telegram
        TelegramSender(settings, opener=opener).send(one_message(AlertEvent.DISK_HIGH))
        self.assertEqual(seen['url'], f'{alerts.TELEGRAM_API_BASE}/bot{BOT_SECRET}/sendMessage')
        self.assertEqual(seen['method'], 'POST')
        self.assertEqual(seen['timeout'], alerts.TELEGRAM_TIMEOUT_SECONDS)
        body = seen['body'].decode('ascii')
        self.assertEqual(urllib.parse.parse_qs(body)['chat_id'], ['424242'])
        self.assertNotIn(BOT_SECRET, urllib.parse.parse_qs(body)['text'][0])

    def test_email_opens_the_configured_smtp_host_and_starts_tls_before_sending(self):
        calls = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                calls.append(('connect', host, port, timeout))

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def ehlo(self):
                calls.append(('ehlo',))

            def starttls(self, *, context):
                calls.append(('starttls', context.verify_mode, context.check_hostname))

            def login(self, user, password):
                calls.append(('login', user, password))

            def send_message(self, message):
                calls.append(('send_message', message['Subject']))

        settings = AlertConfig.from_environment(full_environment()).email
        EmailSender(settings, smtp_factory=FakeSMTP).send(one_message(AlertEvent.BACKUP_STALE))
        self.assertEqual(calls[0], ('connect', 'smtp.example.test', 2525,
                                    alerts.SMTP_TIMEOUT_SECONDS))
        self.assertLess(calls.index(('starttls', ssl.CERT_REQUIRED, True)), calls.index(
            ('send_message', one_message(AlertEvent.BACKUP_STALE).subject)))
        self.assertIn(('login', 'alerts@example.test', SMTP_SECRET), calls)

    def test_starttls_is_on_by_default_and_can_be_switched_off_explicitly(self):
        calls = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def ehlo(self):
                pass

            def starttls(self, *, context):
                calls.append('starttls')

            def login(self, user, password):
                pass

            def send_message(self, message):
                calls.append('send')

        plain = AlertConfig.from_environment(full_environment()).email
        self.assertTrue(plain.starttls)
        EmailSender(plain, smtp_factory=FakeSMTP).send(one_message(AlertEvent.BACKUP_FAILED))
        self.assertEqual(calls, ['starttls', 'send'])

        calls.clear()
        no_tls = AlertConfig.from_environment(
            full_environment(**{alerts.ENV_SMTP_STARTTLS: 'false'}),
        ).email
        self.assertFalse(no_tls.starttls)
        EmailSender(no_tls, smtp_factory=FakeSMTP).send(one_message(AlertEvent.BACKUP_FAILED))
        self.assertEqual(calls, ['send'])


class TestOneFailingChannelNeverSilencesTheOther(unittest.TestCase):
    def notify(self, *, email_error=None, telegram_error=None):
        config = AlertConfig.from_environment(full_environment())
        transports = Transports(email=FakeTransport(email_error),
                                telegram=FakeTransport(telegram_error))
        return config.build_notifier_set(transports), transports

    def test_a_failing_email_still_lets_telegram_deliver_and_the_report_names_email(self):
        notifiers, transports = self.notify(email_error=OSError('relay refused the connection'))
        report = notifiers.notify(one_message(AlertEvent.CONTAINER_UNHEALTHY))
        self.assertEqual(report.failed_channels, ('email',))
        self.assertEqual(len(transports.telegram.calls), 1)
        failure = next(delivery for delivery in report.deliveries if delivery.channel == 'email')
        self.assertIn('relay refused the connection', failure.error)

    def test_a_failing_telegram_still_lets_email_deliver_and_the_report_names_telegram(self):
        notifiers, transports = self.notify(telegram_error=OSError('the Bot API answered 502'))
        report = notifiers.notify(one_message(AlertEvent.CONTAINER_UNHEALTHY))
        self.assertEqual(report.failed_channels, ('telegram',))
        self.assertEqual(len(transports.email.calls), 1)
        failure = next(delivery for delivery in report.deliveries if delivery.channel == 'telegram')
        self.assertIn('the Bot API answered 502', failure.error)

    def test_a_failed_delivery_raises_rather_than_returning_quietly(self):
        notifiers, _ = self.notify(email_error=OSError('no route to host'))
        report = notifiers.notify(one_message(AlertEvent.DISK_HIGH))
        with self.assertRaises(alerts.AlertDeliveryError) as raised:
            report.raise_for_failures()
        self.assertIn('email', str(raised.exception))
        self.assertNotIn('telegram', str(raised.exception))

    def test_both_channels_failing_names_both(self):
        notifiers, _ = self.notify(email_error=OSError('relay down'),
                                   telegram_error=urllib.error.URLError('no dns'))
        report = notifiers.notify(one_message(AlertEvent.BACKUP_FAILED))
        self.assertEqual(set(report.failed_channels), {'email', 'telegram'})
        with self.assertRaises(alerts.AlertDeliveryError) as raised:
            report.raise_for_failures()
        for channel in ('email', 'telegram'):
            self.assertIn(channel, str(raised.exception))

    def test_a_successful_report_raises_nothing(self):
        notifiers, _ = self.notify()
        notifiers.notify(one_message(AlertEvent.BACKUP_FAILED)).raise_for_failures()

    def test_an_empty_notifier_set_is_refused_instead_of_dropping_the_alert(self):
        with self.assertRaises(alerts.AlertError):
            alerts.NotifierSet(()).notify(one_message(AlertEvent.BACKUP_FAILED))

    def test_a_defect_that_is_not_a_transport_failure_propagates(self):
        with self.assertRaises(RuntimeError):
            alerts.NotifierSet((FakeNotifier(RuntimeError(DEFECT)),)).notify(
                one_message(AlertEvent.BACKUP_FAILED))

    def test_every_channel_of_a_set_receives_the_same_message(self):
        notifiers = (FakeNotifier(), FakeNotifier())
        message = one_message(AlertEvent.RESTORE_DRILL_FAILED)
        report = alerts.NotifierSet(notifiers).notify(message)
        self.assertEqual(report.failed_channels, ())
        for notifier in notifiers:
            self.assertEqual(notifier.messages, [message])


class TestConfigurationDisablesOnlyWhatTheOperatorDidNotAskFor(unittest.TestCase):
    def test_an_entirely_unset_environment_disables_both_channels_with_a_reason(self):
        config = AlertConfig.from_environment({})
        self.assertIsNone(config.email)
        self.assertIsNone(config.telegram)
        for channel in (alerts.EMAIL_CHANNEL, alerts.TELEGRAM_CHANNEL):
            with self.subTest(channel=channel):
                state = config.state(channel)
                self.assertFalse(state.enabled)
                self.assertTrue(state.reason)
                self.assertIn('LIWAN_ALERT_', state.reason)

    def test_a_configured_channel_is_enabled_with_no_reason(self):
        config = AlertConfig.from_environment(full_environment())
        for channel in (alerts.EMAIL_CHANNEL, alerts.TELEGRAM_CHANNEL):
            with self.subTest(channel=channel):
                self.assertTrue(config.state(channel).enabled)
                self.assertIsNone(config.state(channel).reason)

    def test_a_half_configured_telegram_is_refused_not_disabled(self):
        for missing in (alerts.ENV_TELEGRAM_CHAT_ID, alerts.ENV_TELEGRAM_BOT_TOKEN):
            with self.subTest(missing=missing), self.assertRaises(alerts.AlertConfigError) as raised:
                AlertConfig.from_environment(full_environment(**{missing: None}))
            self.assertIn(alerts.TELEGRAM_CHANNEL, str(raised.exception))
            self.assertIn(missing, str(raised.exception))

    def test_a_half_configured_email_is_refused_not_disabled(self):
        for missing in (alerts.ENV_SMTP_HOST, alerts.ENV_SMTP_FROM, alerts.ENV_SMTP_TO):
            with self.subTest(missing=missing), self.assertRaises(alerts.AlertConfigError) as raised:
                AlertConfig.from_environment(full_environment(**{missing: None}))
            self.assertIn(alerts.EMAIL_CHANNEL, str(raised.exception))
            self.assertIn(missing, str(raised.exception))

    def test_an_smtp_user_without_a_password_is_refused(self):
        env = full_environment(**{alerts.ENV_SMTP_PASSWORD: None})
        with self.assertRaises(alerts.AlertConfigError) as raised:
            AlertConfig.from_environment(env)
        self.assertIn(alerts.ENV_SMTP_PASSWORD, str(raised.exception))

    def test_a_malformed_port_or_tls_flag_is_refused(self):
        for name, value in ((alerts.ENV_SMTP_PORT, 'smtp'),
                            (alerts.ENV_SMTP_PORT, '0'),
                            (alerts.ENV_SMTP_PORT, '70000'),
                            (alerts.ENV_SMTP_STARTTLS, 'maybe')):
            with self.subTest(name=name, value=value), self.assertRaises(
                    alerts.AlertConfigError) as raised:
                AlertConfig.from_environment(full_environment(**{name: value}))
            self.assertIn(name, str(raised.exception))

    def test_a_configuration_with_no_channel_at_all_refuses_to_build_a_notifier_set(self):
        with self.assertRaises(alerts.AlertConfigError):
            AlertConfig.from_environment({}).build_notifier_set()


class TestBackupAgeEvaluator(unittest.TestCase):
    def evaluate(self, age_seconds, **kwargs):
        return alerts.evaluate_backup_age(database=TENANT_DATABASE, age_seconds=age_seconds,
                                          timestamp=NOW, **kwargs)

    def test_the_rpo_default_is_one_hour(self):
        self.assertEqual(alerts.DEFAULT_BACKUP_RPO_SECONDS, 3600)

    def test_a_backup_older_than_the_rpo_alerts(self):
        for age in (3601, 7200, 86400):
            with self.subTest(age=age):
                message = self.evaluate(age)
                self.assertIsNotNone(message)
                self.assertIs(message.event, AlertEvent.BACKUP_STALE)
                self.assertIn('3600', message.threshold)

    def test_a_backup_within_the_rpo_stays_silent(self):
        for age in (0, 1, 1800, 3599, 3600):
            with self.subTest(age=age):
                self.assertIsNone(self.evaluate(age))

    def test_the_rpo_is_an_argument_not_a_literal_in_the_comparison(self):
        self.assertIsNone(self.evaluate(60, rpo_seconds=120))
        self.assertIsNotNone(self.evaluate(60, rpo_seconds=30))
        self.assertIsNotNone(self.evaluate(30 * 60, rpo_seconds=10 * 60))

    def test_a_nonsense_rpo_or_age_is_refused(self):
        for kwargs in ({'rpo_seconds': 0}, {'rpo_seconds': -60}):
            with self.subTest(**kwargs), self.assertRaises(alerts.AlertError):
                self.evaluate(10, **kwargs)
        with self.assertRaises(alerts.AlertError):
            self.evaluate(-1)


class TestDiskEvaluator(unittest.TestCase):
    def test_the_threshold_is_a_parameter_with_a_named_default(self):
        self.assertEqual(alerts.DEFAULT_DISK_USAGE_PERCENT, 85)
        at_default = alerts.evaluate_disk_usage(host='app-1', used_percent=85, timestamp=NOW)
        self.assertIsNotNone(at_default)
        self.assertIn('85.0%', at_default.threshold)

    def test_usage_below_the_threshold_stays_silent_and_at_or_above_alerts(self):
        for percent, expected in ((10, False), (84.9, False), (85, True), (99.5, True), (100, True)):
            with self.subTest(percent=percent):
                message = alerts.evaluate_disk_usage(host='app-1', used_percent=percent,
                                                     timestamp=NOW)
                self.assertEqual(message is not None, expected)

    def test_a_custom_threshold_moves_the_boundary(self):
        self.assertIsNone(alerts.evaluate_disk_usage(host='app-1', used_percent=70,
                                                     timestamp=NOW, threshold_percent=90))
        self.assertIsNotNone(alerts.evaluate_disk_usage(host='app-1', used_percent=90,
                                                        timestamp=NOW, threshold_percent=90))

    def test_an_impossible_threshold_or_usage_is_refused(self):
        for kwargs in ({'threshold_percent': 0}, {'threshold_percent': 101},
                       {'used_percent': -1}, {'used_percent': 120}):
            params = {'host': 'app-1', 'used_percent': 50, 'timestamp': NOW, **kwargs}
            with self.subTest(**kwargs), self.assertRaises(alerts.AlertError):
                alerts.evaluate_disk_usage(**params)


class TestContainerEvaluator(unittest.TestCase):
    def test_only_an_unhealthy_container_alerts(self):
        for health, expected in (('unhealthy', True), ('healthy', False), ('starting', False)):
            with self.subTest(health=health):
                message = alerts.evaluate_container_health(container='liwan-odoo', health=health,
                                                           timestamp=NOW)
                self.assertEqual(message is not None, expected)

    def test_an_unknown_health_state_is_refused_not_read_as_healthy(self):
        for health in ('', 'unknown', 'dead', 'Healthy'):
            with self.subTest(health=health), self.assertRaises(alerts.AlertError):
                alerts.evaluate_container_health(container='liwan-odoo', health=health,
                                                 timestamp=NOW)

    def test_the_unhealthy_message_names_the_container(self):
        message = alerts.evaluate_container_health(container='liwan-odoo', health='unhealthy',
                                                   timestamp=NOW)
        self.assertIn('liwan-odoo', message.subject)
        self.assertIn('liwan-odoo', message.body)


class TestSelfMeasuringChecks(unittest.TestCase):
    def run_check(self, argv, probes, telegram_error=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        telegram = FakeTransport(telegram_error)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = alerts.main(argv, env=without_channel(full_environment(), alerts.EMAIL_VARIABLES),
                               transports=Transports(telegram=telegram), now=NOW, probes=probes)
        return code, stdout.getvalue(), stderr.getvalue(), telegram.calls

    def assert_alerts(self, argv, probes, expected):
        code, stdout, _, calls = self.run_check(argv, probes)
        payload = json.loads(stdout)
        self.assertEqual((code, payload['alerted'], len(calls)), (alerts.EXIT_OK, expected, int(expected)))
        if expected:
            self.assertEqual(payload['event'], argv[0])

    def test_a_healthy_target_sends_nothing(self):
        for argv in CHECK_COMMANDS:
            with self.subTest(command=argv[0]):
                self.assert_alerts(argv, fake_probes(), False)

    def test_a_certificate_alerts_only_under_fourteen_days(self):
        for days, expected in ((15, False), (14, False), (13.9, True), (0, True), (-1, True)):
            with self.subTest(days=days):
                self.assert_alerts(CHECK_COMMANDS[0], fake_probes(days_left=days), expected)

    def test_inodes_alert_at_eighty_percent(self):
        for free, expected in ((21, False), (20, True), (0, True)):
            with self.subTest(free=free):
                self.assert_alerts(CHECK_COMMANDS[1], fake_probes(inodes=(100, free)), expected)

    def test_the_measured_disk_alerts_at_eighty_five_percent_and_not_below(self):
        argv = ['disk_high', '--host', 'app-1', '--path', '/']
        for free, expected in ((151, False), (150, True), (0, True)):
            with self.subTest(free=free):
                self.assert_alerts(argv, fake_probes(disk=(1000, free)), expected)

    def test_a_disk_that_cannot_be_measured_is_a_failed_check(self):
        argv = ['disk_high', '--host', 'app-1', '--path', '/']
        for probes in (fake_probes(error='probe broke'), fake_probes(disk=(0, 0))):
            code, stdout, _, _ = self.run_check(argv, probes)
            self.assertEqual((code, json.loads(stdout)['event']), (alerts.EXIT_CHECK_FAILED, 'check_failed'))

    def test_connections_alert_at_eighty_percent_of_the_available_ones(self):
        for used, expected in (('79', False), ('80', True), ('100', True)):
            with self.subTest(used=used):
                probes = fake_probes(answers={'pg_stat_activity': f'{used}|100'})
                self.assert_alerts(CHECK_COMMANDS[2], probes, expected)

    def test_the_connection_count_needs_no_statistics_privilege(self):
        for name in ('pg_read_all_stats', 'backend_type'):
            with self.subTest(name=name):
                self.assertNotIn(name, alerts.SQL_CONNECTIONS)

    def test_tenant_queries_read_only_the_named_table_itself(self):
        tables = {
            'SQL_STUCK_KNOWLEDGE': ['liwan_ai.ai_knowledge_queue'],
            'SQL_STUCK_EXPORTS': ['public.liwan_tenant_export'],
            'SQL_STUCK_CRONS': ['public.ir_cron'],
            'SQL_UNRESOLVED_CHECKOUTS': ['public.payment_transaction', 'public.payment_provider'],
            'SQL_SMS_BUDGET': ['public.liwan_login_code_alert'],
        }
        for constant, expected in tables.items():
            with self.subTest(constant=constant):
                sources = re.findall(r'\b(?:FROM|JOIN)\s+(ONLY\s+)?([\w.]+)', getattr(alerts, constant))
                self.assertEqual(sources, [('ONLY ', table) for table in expected])

    def test_an_optional_table_is_looked_up_with_its_schema(self):
        for constant, table in (('SQL_HAS_KNOWLEDGE_QUEUE', 'liwan_ai.ai_knowledge_queue'),
                                ('SQL_HAS_PAYMENT_TRANSACTIONS', 'public.payment_transaction')):
            with self.subTest(constant=constant):
                self.assertEqual(re.findall(r"to_regclass\('([^']*)'\)", getattr(alerts, constant)), [table])

    def test_an_unreadable_knowledge_queue_still_reports_the_stuck_exports(self):
        probes = fake_probes(answers={'liwan_tenant_export': '2', 'ai_knowledge_queue WHERE': 'denied'})
        code, stdout, _, _ = self.run_check(CHECK_COMMANDS[3], probes)
        payload = json.loads(stdout)
        self.assertEqual((code, payload['event']), (alerts.EXIT_CHECK_FAILED, 'check_failed'))
        for part in ('ai_knowledge_queue:', 'tenant_export: 2'):
            self.assertIn(part, payload['body'])

    def test_either_stuck_queue_alerts_and_is_named(self):
        for key, name in (('ai_knowledge_queue WHERE', 'ai_knowledge_queue'),
                          ('liwan_tenant_export', 'tenant_export')):
            with self.subTest(queue=name):
                _, stdout, _, _ = self.run_check(CHECK_COMMANDS[3], fake_probes(answers={key: '4'}))
                self.assertIn(f'{name}: 4', json.loads(stdout)['body'])

    def test_a_database_without_the_ai_schema_still_checks_its_exports(self):
        probes = fake_probes(answers={'to_regclass': '0', 'ai_knowledge_queue WHERE': 'not queried'})
        self.assert_alerts(CHECK_COMMANDS[3], probes, False)

    def test_a_stuck_cron_alerts(self):
        self.assert_alerts(CHECK_COMMANDS[4], fake_probes(answers={'ir_cron': '1'}), True)

    def test_unresolved_gateway_checkouts_alert_and_are_counted(self):
        code, stdout, _, _ = self.run_check(CHECK_COMMANDS[5], fake_probes(answers={'payment_provider': '3'}))
        payload = json.loads(stdout)
        self.assertEqual((code, payload['event']), (alerts.EXIT_OK, 'checkout_unresolved'))
        self.assertIn('gateway_checkout: 3', payload['body'])
        self.assertIn(f'{alerts.DEFAULT_CHECKOUT_UNRESOLVED_SECONDS} ثانية', payload['body'])

    def test_a_database_without_payment_transactions_has_no_checkout_to_report(self):
        probes = fake_probes(answers={'to_regclass': '0', 'payment_provider': 'not queried'})
        self.assert_alerts(CHECK_COMMANDS[5], probes, False)

    def test_the_checkout_query_matches_what_the_reconciliation_still_asks(self):
        sql = alerts.SQL_UNRESOLVED_CHECKOUTS
        for part in ("provider.code IN ('paymob', 'moyasar')", "tx.operation = 'online_redirect'",
                     'tx.source_transaction_id IS NULL', 'tx.provider_reference IS NOT NULL',
                     "tx.state IN ('draft', 'pending', 'error')", 'tx.create_date <'):
            with self.subTest(part=part):
                self.assertIn(part, sql)

    def test_a_daily_sms_budget_alert_names_the_budget_its_level_and_its_day(self):
        for purpose, level in (('signin', 'near'), ('verify_mobile', 'reached')):
            with self.subTest(purpose=purpose, level=level):
                probes = fake_probes(answers={'liwan_login_code_alert': f'2026-11-08 {level}'})
                argv = ['sms_budget_high', '--database', TENANT_DATABASE, '--purpose', purpose]
                code, stdout, _, calls = self.run_check(argv, probes)
                payload = json.loads(stdout)
                self.assertEqual((code, payload['event'], len(calls)), (alerts.EXIT_OK, 'sms_budget_high', 1))
                for part in (alerts.SMS_BUDGET_TEXT[purpose], alerts.SMS_LEVEL_TEXT[level], '2026-11-08'):
                    self.assertIn(part, payload['body'])

    def test_each_budget_is_asked_for_by_its_own_purpose(self):
        asked: list[str] = []
        probes = Probes(query=lambda psql, database, sql: asked.append(sql) or '')
        for purpose in alerts.SMS_BUDGET_TEXT:
            self.run_check(['sms_budget_high', '--database', TENANT_DATABASE, '--purpose', purpose], probes)
        self.assertEqual([re.search(r"purpose = '(\w+)'", sql).group(1) for sql in asked], ['signin', 'verify_mobile'])

    def test_the_budgets_and_levels_are_the_ones_the_core_addon_records(self):
        models = Path(__file__).resolve().parents[1] / 'odoo-addons' / 'liwan_core' / 'models'
        source = (models / 'login_code.py').read_text(encoding='utf-8')
        purposes = re.findall(r"'(\w+)'", re.search(r'^PURPOSES = \((.*)\)$', source, re.M).group(1))
        levels = re.findall(r"^(?:NEAR|REACHED) = '(\w+)'$",
                            (models / 'login_code_alert.py').read_text(encoding='utf-8'), re.M)
        self.assertEqual((list(alerts.SMS_BUDGET_TEXT), list(alerts.SMS_LEVEL_TEXT)), (purposes, levels))

    def test_a_check_that_cannot_run_alerts_and_does_not_exit_zero(self):
        for argv in CHECK_COMMANDS:
            with self.subTest(command=argv[0]):
                code, stdout, stderr, calls = self.run_check(argv, fake_probes(error='probe broke'))
                payload = json.loads(stdout)
                self.assertEqual((code, payload['event'], len(calls)),
                                 (alerts.EXIT_CHECK_FAILED, 'check_failed', 1))
                check = f'{argv[0]}.signin' if argv[0] == 'sms_budget_high' else argv[0]
                self.assertIn(f'{check}: probe broke', payload['body'])
                self.assertIn('could not run', stderr)

    def test_an_unusable_measurement_is_a_failed_check_not_a_pass(self):
        for argv, probes in (
                (CHECK_COMMANDS[1], fake_probes(inodes=(0, 0))),
                (CHECK_COMMANDS[2], fake_probes(answers={'pg_stat_activity': '5|0'})),
                (CHECK_COMMANDS[3], fake_probes(answers={'to_regclass': ''})),
                (CHECK_COMMANDS[4], fake_probes(answers={'ir_cron': 'ERROR'})),
                (CHECK_COMMANDS[5], fake_probes(answers={'payment_provider': 'ERROR'})),
                (CHECK_COMMANDS[6], fake_probes(answers={'liwan_login_code_alert': '2026-11-08 full'}))):
            with self.subTest(command=argv[0]):
                code, stdout, _, _ = self.run_check(argv, probes)
                self.assertEqual((code, json.loads(stdout)['event']), (alerts.EXIT_CHECK_FAILED, 'check_failed'))

    def test_an_undelivered_check_failure_reports_the_delivery(self):
        code, _, _, _ = self.run_check(CHECK_COMMANDS[4], fake_probes(error='probe broke'), OSError('down'))
        self.assertEqual(code, alerts.EXIT_DELIVERY_FAILED)

    def test_a_connection_string_is_refused_as_a_database_name(self):
        code, _, _, calls = self.run_check(['cron_stuck', '--database', 'host=other dbname=x'], fake_probes())
        self.assertEqual((code, calls), (alerts.EXIT_REFUSED, []))


class TestRealProbesFailLoudly(unittest.TestCase):
    def test_psql_gets_the_pinned_session_options_whatever_the_environment_says(self):
        options = ('-c search_path=pg_catalog,pg_temp -c row_security=off'
                   ' -c restrict_nonsystem_relation_kind=view,foreign-table -c default_transaction_read_only=on')
        done = subprocess.CompletedProcess([], 0, '1\n', '')
        for inherited in ({}, {'PGOPTIONS': '-c row_security=on'}):
            with self.subTest(inherited=inherited), \
                    mock.patch.dict(os.environ, {'PGHOST': 'db.example.test', **inherited}), \
                    mock.patch.object(alerts.subprocess, 'run', return_value=done) as run:
                if not inherited:
                    os.environ.pop('PGOPTIONS', None)
                self.assertEqual(Probes().query('psql', TENANT_DATABASE, 'SELECT 1'), '1')
                self.assertEqual(run.call_args.kwargs['env'], {**os.environ, 'PGOPTIONS': options})

    def test_psql_failures_raise_without_repeating_its_output(self):
        failed = subprocess.CompletedProcess([], 2, '', 'password=hunter2')
        for effect in ({'return_value': failed}, {'side_effect': FileNotFoundError('psql')},
                       {'side_effect': subprocess.TimeoutExpired('psql', 30)}):
            with self.subTest(effect=effect), mock.patch.object(alerts.subprocess, 'run', **effect), \
                    self.assertRaises(alerts.CheckError) as raised:
                Probes().query('psql', TENANT_DATABASE, 'SELECT 1')
            self.assertNotIn('hunter2', str(raised.exception))

    def test_an_unreachable_or_unverified_certificate_raises(self):
        unverified = ssl.SSLCertVerificationError()
        unverified.verify_message = 'certificate has expired'
        for error, words in ((ConnectionRefusedError(), 'no TLS handshake'), (unverified, 'has expired')):
            with self.subTest(words=words), \
                    mock.patch.object(alerts.socket, 'create_connection', side_effect=error), \
                    self.assertRaisesRegex(alerts.CheckError, words):
                Probes().tls_expiry('app.example.test', 443, 'app.example.test', None)

    def test_a_missing_path_raises(self):
        with self.assertRaises(alerts.CheckError):
            Probes().inodes('/no/such/liwan/path')
        with self.assertRaises(alerts.CheckError):
            Probes().disk('/no/such/liwan/path')


class TestNoSecretIsEverRendered(unittest.TestCase):
    def test_no_configured_secret_appears_in_a_subject_a_body_or_a_report(self):
        for secret in (SMTP_SECRET, BOT_SECRET):
            for event in AlertEvent:
                message = one_message(event)
                with self.subTest(secret=secret, event=event.value.name):
                    self.assertNotIn(secret, message.subject)
                    self.assertNotIn(secret, message.body)
                    self.assertNotIn(secret, TelegramSender.render(message))

    def test_a_secret_echoed_by_a_transport_error_is_scrubbed_from_the_report(self):
        config = AlertConfig.from_environment(full_environment())
        transports = Transports(
            email=FakeTransport(OSError(f'login rejected for password {SMTP_SECRET}')),
            telegram=FakeTransport(urllib.error.HTTPError(
                f'{alerts.TELEGRAM_API_BASE}/bot{BOT_SECRET}/sendMessage', 401, 'Unauthorized',
                {}, None)),
        )
        report = config.build_notifier_set(transports).notify(one_message(AlertEvent.BACKUP_FAILED))
        self.assertEqual(set(report.failed_channels), {'email', 'telegram'})
        with self.assertRaises(alerts.AlertDeliveryError) as raised:
            report.raise_for_failures()
        self.assertNotIn(SMTP_SECRET, str(raised.exception))
        self.assertNotIn(BOT_SECRET, str(raised.exception))
        self.assertIn(alerts.REDACTED, str(raised.exception))

    def test_a_settings_repr_carries_no_secret(self):
        config = AlertConfig.from_environment(full_environment())
        for settings in (config.email, config.telegram):
            with self.subTest(settings=type(settings).__name__):
                self.assertNotIn(SMTP_SECRET, repr(settings))
                self.assertNotIn(BOT_SECRET, repr(settings))

    def test_a_message_that_would_carry_a_credential_is_withheld_from_every_channel(self):
        """The guard is loud: the alert is reported undelivered, never delivered with a secret."""
        for secret in (SMTP_SECRET, BOT_SECRET):
            with self.subTest(secret=secret[:6]):
                config = AlertConfig.from_environment(full_environment())
                leaked = AlertMessage(event=AlertEvent.BACKUP_FAILED, target=TENANT_DATABASE,
                                      observed=f'pg_dump failed: secret={secret}', timestamp=NOW)
                channels = {alerts.EMAIL_CHANNEL: FakeTransport(),
                            alerts.TELEGRAM_CHANNEL: FakeTransport()}
                report = config.build_notifier_set(
                    Transports(email=channels[alerts.EMAIL_CHANNEL],
                               telegram=channels[alerts.TELEGRAM_CHANNEL]),
                ).notify(leaked)
                self.assertEqual(set(report.failed_channels), set(channels))
                for transport in channels.values():
                    self.assertEqual(transport.calls, [])
                with self.assertRaises(alerts.AlertDeliveryError) as raised:
                    report.raise_for_failures()
                self.assertIn('credential', str(raised.exception))
                self.assertNotIn(secret, str(raised.exception))


class TestCommandLine(unittest.TestCase):
    def run_main(self, argv, env=None, transports=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = alerts.main(argv, env=env if env is not None else {}, transports=transports,
                               now=NOW)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_every_event_has_a_subcommand(self):
        choices = alerts.build_parser()._subparsers._group_actions[0].choices
        self.assertEqual(sorted(choices), sorted(event.value.name for event in AlertEvent))

    def test_no_configured_channel_is_a_refusal_exit_code_and_sends_nothing(self):
        email, telegram = FakeTransport(), FakeTransport()
        code, stdout, stderr = self.run_main(
            ['backup_failed', '--database', TENANT_DATABASE, '--reason', 'pg_dump exited 1'],
            env={}, transports=Transports(email=email, telegram=telegram),
        )
        self.assertEqual(code, alerts.EXIT_REFUSED)
        self.assertEqual(stdout, '')
        self.assertIn('no alert channel is configured', stderr)
        self.assertEqual((email.calls, telegram.calls), ([], []))

    def test_a_half_configured_environment_is_refused_before_any_send(self):
        email = FakeTransport()
        code, stdout, stderr = self.run_main(
            ['disk_high', '--host', 'app-1', '--used-percent', '99'],
            env=full_environment(**{alerts.ENV_TELEGRAM_CHAT_ID: None}),
            transports=Transports(email=email, telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_REFUSED)
        self.assertEqual(stdout, '')
        self.assertIn(alerts.ENV_TELEGRAM_CHAT_ID, stderr)
        self.assertEqual(email.calls, [])

    def test_a_delivered_alert_prints_json_and_exits_zero(self):
        code, stdout, stderr = self.run_main(
            ['container_unhealthy', '--container', 'liwan-odoo'],
            env=full_environment(),
            transports=Transports(email=FakeTransport(), telegram=FakeTransport()),
        )
        self.assertEqual((code, stderr), (0, ''))
        payload = json.loads(stdout)
        self.assertEqual(payload['event'], 'container_unhealthy')
        self.assertEqual(payload['target'], 'liwan-odoo')
        self.assertTrue(payload['alerted'])
        self.assertEqual(set(payload['channels']), {'email', 'telegram'})
        for channel in payload['channels'].values():
            self.assertTrue(channel['delivered'])
        self.assertNotIn(SMTP_SECRET, stdout)
        self.assertNotIn(BOT_SECRET, stdout)

    def test_the_report_of_a_delivered_alert_survives_an_output_that_is_not_utf8(self):
        for encoding in ('ascii', 'iso8859-1'):
            with self.subTest(encoding):
                printed = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
                with contextlib.redirect_stdout(printed):
                    code = alerts.main(['check_failed', '--check', 'kept_copies', '--target', 'staging', '--reason', 'r'], env=full_environment(),
                                       transports=Transports(email=FakeTransport(), telegram=FakeTransport()), now=NOW)
                printed.flush()
                report = printed.buffer.getvalue().decode(encoding)
                self.assertEqual((code, report.count('"delivered": true')), (alerts.EXIT_OK, 2))
                self.assertIn(AlertEvent.CHECK_FAILED.value.title, json.loads(report)['subject'])

    def test_an_undelivered_alert_exits_non_zero_and_names_the_channel(self):
        code, stdout, stderr = self.run_main(
            ['restore_drill_failed', '--database', TENANT_DATABASE, '--reason', 'verify exited 1'],
            env=full_environment(),
            transports=Transports(email=FakeTransport(OSError('relay down')),
                                  telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_DELIVERY_FAILED)
        self.assertIn('email', stderr)
        payload = json.loads(stdout)
        self.assertFalse(payload['channels']['email']['delivered'])
        self.assertTrue(payload['channels']['telegram']['delivered'])

    def test_dispatch_says_whether_any_channel_delivered_while_main_still_exits_one(self):
        def outcome(email, telegram):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return alerts.dispatch(['service_down', '--component', 'shared_worker', '--state', 'stale'], env=full_environment(),
                                       transports=Transports(email=FakeTransport(email), telegram=FakeTransport(telegram)), now=NOW)

        self.assertEqual(outcome(OSError('down'), None), alerts.Outcome(alerts.EXIT_DELIVERY_FAILED, delivered=True))
        self.assertEqual(outcome(OSError('down'), OSError('down')), alerts.Outcome(alerts.EXIT_DELIVERY_FAILED, delivered=False))
        self.assertEqual(outcome(None, None), alerts.Outcome(alerts.EXIT_OK, delivered=True))

    def test_a_deploy_event_names_environment_release_phase_and_reason(self):
        for command in ('deploy_failed', 'deploy_rollback_failed'):
            with self.subTest(command=command):
                code, stdout, stderr = self.run_main(
                    [command, '--environment', 'staging', '--release', '19.0.1.0.6',
                     '--phase', 'upgrading', '--reason', 'upgrade_failed'],
                    env=full_environment(),
                    transports=Transports(email=FakeTransport(), telegram=FakeTransport()),
                )
                self.assertEqual((code, stderr), (0, ''))
                payload = json.loads(stdout)
                self.assertEqual(payload['event'], command)
                self.assertEqual(payload['severity'], 'critical')
                self.assertEqual(payload['target'], 'staging')
                for part in ('19.0.1.0.6', 'upgrading', 'upgrade_failed'):
                    self.assertIn(part, payload['body'])

    def test_a_service_going_down_names_the_component_and_its_state(self):
        for state, words in (('stale', 'متوقفة عن الإبلاغ'), ('unavailable', 'غير متاحة')):
            with self.subTest(state=state):
                code, stdout, stderr = self.run_main(
                    ['service_down', '--component', 'shared_worker', '--state', state],
                    env=full_environment(),
                    transports=Transports(email=FakeTransport(), telegram=FakeTransport()),
                )
                self.assertEqual((code, stderr), (0, ''))
                payload = json.loads(stdout)
                self.assertEqual((payload['event'], payload['severity'], payload['target']),
                                 ('service_down', 'critical', 'shared_worker'))
                self.assertIn(words, payload['body'])

    def test_a_recovered_service_is_a_warning_naming_the_component(self):
        code, stdout, stderr = self.run_main(
            ['service_recovered', '--component', 'mail_adapter'], env=full_environment(),
            transports=Transports(email=FakeTransport(), telegram=FakeTransport()))
        self.assertEqual((code, stderr), (0, ''))
        payload = json.loads(stdout)
        self.assertEqual((payload['event'], payload['severity'], payload['target']),
                         ('service_recovered', 'warning', 'mail_adapter'))

    def test_a_service_event_with_free_text_or_the_wrong_event_fields_is_refused(self):
        email = FakeTransport()
        transports = Transports(email=email, telegram=FakeTransport())
        for argv in (['service_down', '--component', 'Shared worker', '--state', 'stale'],
                     ['service_down', '--component', 'https://u:p@host/x', '--state', 'stale'],
                     ['service_recovered', '--component', 'a' * 65]):
            with self.subTest(argv=argv):
                code, _, stderr = self.run_main(argv, env=full_environment(), transports=transports)
                self.assertEqual(code, alerts.EXIT_REFUSED)
                self.assertIn('alerts:', stderr)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_main(['service_down', '--component', 'shared_worker', '--state', 'ok'],
                          env=full_environment(), transports=transports)
        with self.assertRaises(alerts.AlertError):
            alerts.service_message(AlertEvent.SERVICE_DOWN, component='shared_worker', timestamp=NOW)
        with self.assertRaises(alerts.AlertError):
            alerts.service_message(AlertEvent.DISK_HIGH, component='shared_worker', timestamp=NOW)
        self.assertEqual(email.calls, [])

    def test_a_deploy_event_with_a_free_text_field_is_refused_and_sends_nothing(self):
        good = {'--environment': 'staging', '--release': '19.0.1.0.6', '--phase': 'upgrading',
                '--reason': 'upgrade_failed'}
        bad = {'--environment': 'Stag ing', '--release': '/etc/shadow', '--phase': 'Up grading',
               '--reason': 'a' * 65}
        for flag, value in (*bad.items(), ('--reason', 'Upgrade failed'), ('--reason', '1x')):
            argv = ['deploy_failed']
            for name, default in {**good, flag: value}.items():
                argv += [name, default]
            email = FakeTransport()
            with self.subTest(flag=flag, value=value):
                code, _, stderr = self.run_main(argv, env=full_environment(),
                                                transports=Transports(email=email,
                                                                      telegram=FakeTransport()))
                self.assertEqual(code, alerts.EXIT_REFUSED)
                self.assertIn('alerts:', stderr)
                self.assertEqual(email.calls, [])

    def test_an_event_whose_threshold_was_not_crossed_sends_nothing(self):
        for argv in (['backup_stale', '--database', TENANT_DATABASE, '--age-seconds', '600'],
                     ['disk_high', '--host', 'app-1', '--used-percent', '10']):
            email, telegram = FakeTransport(), FakeTransport()
            with self.subTest(argv=argv):
                code, stdout, _ = self.run_main(argv, env=full_environment(),
                                                transports=Transports(email=email,
                                                                      telegram=telegram))
                self.assertEqual(code, alerts.EXIT_OK)
                self.assertFalse(json.loads(stdout)['alerted'])
                self.assertEqual((email.calls, telegram.calls), ([], []))

    def test_the_default_rpo_reaches_the_command_line_unchanged(self):
        code, stdout, _ = self.run_main(
            ['backup_stale', '--database', TENANT_DATABASE, '--age-seconds', '3601'],
            env=full_environment(),
            transports=Transports(email=FakeTransport(), telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_OK)
        self.assertIn('RPO 3600', json.loads(stdout)['body'])

    def test_a_withheld_message_prints_no_body_and_no_secret(self):
        code, stdout, stderr = self.run_main(
            ['backup_failed', '--database', TENANT_DATABASE,
             '--reason', f'pg_dump failed with {SMTP_SECRET}'],
            env=full_environment(),
            transports=Transports(email=FakeTransport(), telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_DELIVERY_FAILED)
        self.assertNotIn(SMTP_SECRET, stdout)
        payload = json.loads(stdout)
        self.assertNotIn('body', payload)
        self.assertNotIn('subject', payload)
        self.assertIn('credential', payload['withheld'])
        self.assertIn('credential', stderr)

    def test_a_withheld_message_omits_a_credential_used_as_the_target(self):
        code, stdout, stderr = self.run_main(
            ['backup_failed', '--database', BOT_SECRET, '--reason', 'pg_dump failed'],
            env=full_environment(),
            transports=Transports(email=FakeTransport(), telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_DELIVERY_FAILED)
        self.assertNotIn(BOT_SECRET, stdout + stderr)
        self.assertNotIn('target', json.loads(stdout))

    def test_the_container_probe_reports_the_state_it_actually_read(self):
        email = FakeTransport()
        code, stdout, _ = self.run_main(
            ['container_unhealthy', '--container', 'liwan-odoo', '--health', 'healthy'],
            env=full_environment(),
            transports=Transports(email=email, telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_OK)
        self.assertFalse(json.loads(stdout)['alerted'])
        self.assertEqual(email.calls, [])

    def test_an_unknown_container_state_is_refused_by_the_command_line_too(self):
        email = FakeTransport()
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
            self.run_main(['container_unhealthy', '--container', 'liwan-odoo', '--health', 'dead'],
                          env=full_environment(),
                          transports=Transports(email=email, telegram=FakeTransport()))
        self.assertEqual(raised.exception.code, alerts.EXIT_REFUSED)
        self.assertEqual(email.calls, [])

    def test_an_out_of_range_measurement_is_refused_before_any_send(self):
        email = FakeTransport()
        code, stdout, stderr = self.run_main(
            ['disk_high', '--host', 'app-1', '--used-percent', '120'],
            env=full_environment(),
            transports=Transports(email=email, telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_REFUSED)
        self.assertEqual(stdout, '')
        self.assertIn('percentage', stderr)
        self.assertEqual(email.calls, [])
        for measurement in (['--path', '/var/lib/docker', '--used-percent', '90'], []):
            with self.subTest(measurement=measurement):
                with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
                    self.run_main(['disk_high', '--host', 'app-1', *measurement], env=full_environment(),
                                  transports=Transports(email=email, telegram=FakeTransport()))
                self.assertEqual(raised.exception.code, alerts.EXIT_REFUSED)
                self.assertEqual(email.calls, [])

    def test_a_disabled_channel_is_reported_in_the_payload_with_its_reason(self):
        code, stdout, _ = self.run_main(
            ['backup_failed', '--database', TENANT_DATABASE, '--reason', 'pg_dump exited 1'],
            env=without_channel(full_environment(), alerts.TELEGRAM_VARIABLES),
            transports=Transports(email=FakeTransport(), telegram=FakeTransport()),
        )
        self.assertEqual(code, alerts.EXIT_OK)
        disabled = json.loads(stdout)['disabled']
        self.assertEqual(list(disabled), [alerts.TELEGRAM_CHANNEL])
        self.assertIn('LIWAN_ALERT_', disabled[alerts.TELEGRAM_CHANNEL])


class TestRepeatedChecks(unittest.TestCase):
    def dispatch(self, argv, probes, gate=None):
        telegram = FakeTransport()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            outcome = alerts.dispatch(argv, env=without_channel(full_environment(), alerts.EMAIL_VARIABLES),
                                      transports=Transports(telegram=telegram), now=NOW, probes=probes, gate=gate)
        return outcome, telegram.calls

    def test_a_database_named_as_the_registry_spells_it_is_checked(self):
        for name in ('Acme_Prod', 'tenant_acme'):
            with self.subTest(name=name):
                outcome, _ = self.dispatch(['cron_stuck', '--database', name], fake_probes())
                self.assertEqual(outcome.code, alerts.EXIT_OK)

    def test_the_gate_sees_the_check_and_target_and_can_hold_the_message_back(self):
        seen = []

        def hold(check, message):
            seen.append((check, message.event))
            return False

        outcome, calls = self.dispatch(['cron_stuck', '--database', TENANT_DATABASE],
                                       fake_probes(answers={'ir_cron': '2'}), hold)
        self.assertEqual(seen, [(('cron_stuck', TENANT_DATABASE), AlertEvent.CRON_STUCK)])
        self.assertEqual((outcome.code, outcome.suppressed, calls), (alerts.EXIT_OK, True, []))
        self.assertEqual(outcome.message.event, AlertEvent.CRON_STUCK)

    def test_a_cleared_condition_reports_its_check_and_no_message(self):
        outcome, calls = self.dispatch(['cron_stuck', '--database', TENANT_DATABASE], fake_probes())
        self.assertEqual((outcome.check, outcome.message, calls), (('cron_stuck', TENANT_DATABASE), None, []))

    def test_a_check_that_cannot_measure_is_gated_under_its_own_check_and_never_exits_zero_when_held(self):
        outcome, calls = self.dispatch(['cron_stuck', '--database', TENANT_DATABASE], fake_probes(error='probe broke'),
                                       lambda check, message: False)
        self.assertEqual((outcome.code, outcome.check, outcome.message.event, calls),
                         (alerts.EXIT_CHECK_FAILED, ('cron_stuck', TENANT_DATABASE), AlertEvent.CHECK_FAILED, []))

    def test_backup_and_check_failed_commands_are_keyed_by_their_target(self):
        outcome, _ = self.dispatch(['backup_stale', '--database', 'acme', '--age-seconds', '7200'], fake_probes())
        self.assertEqual(outcome.check, ('backup_stale', 'acme'))
        outcome, _ = self.dispatch(['check_failed', '--check', 'https_probe', '--target', 'prod', '--reason', 'down'],
                                   fake_probes())
        self.assertEqual(outcome.check, ('check_failed.https_probe', 'prod'))
        outcome, _ = self.dispatch(['disk_high', '--host', 'h', '--used-percent', '99'], fake_probes())
        self.assertIsNone(outcome.check)
        outcome, _ = self.dispatch(['disk_high', '--host', 'h', '--path', '/'], fake_probes())
        self.assertEqual(outcome.check, ('disk_high', 'h'))

    def test_unbound_databases_are_named_in_the_alert_and_keyed_by_the_host(self):
        seen = []

        def hold(check, message):
            seen.append((check, message.event, message.observed))
            return True

        outcome, calls = self.dispatch(['database_unbound', '--host', 'app-1', '--databases', 'cap_tpl,old_db'],
                                       fake_probes(), hold)
        self.assertEqual(seen, [(('database_unbound', 'app-1'), AlertEvent.DATABASE_UNBOUND, 'cap_tpl، old_db')])
        self.assertEqual((outcome.code, len(calls)), (alerts.EXIT_OK, 1))
        self.assertIn('cap_tpl', calls[0])
        self.assertIn('old_db', calls[0])

    def test_unbound_databases_that_are_not_identifiers_or_not_named_are_refused(self):
        for value in ('', ',', "x'; drop", 'host=other dbname=x'):
            with self.subTest(value=value):
                outcome, calls = self.dispatch(['database_unbound', '--host', 'app-1', '--databases', value], fake_probes())
                self.assertEqual((outcome.code, calls), (alerts.EXIT_REFUSED, []))

    def test_only_a_database_that_did_not_answer_in_time_is_a_timeout(self):
        timeout = fake_probes()
        timeout = Probes(tls_expiry=timeout.tls_expiry, inodes=timeout.inodes,
                         query=lambda *args: (_ for _ in ()).throw(alerts.CheckTimeout('slow')))
        outcome, _ = self.dispatch(['cron_stuck', '--database', TENANT_DATABASE], timeout)
        self.assertEqual((outcome.code, outcome.timed_out), (alerts.EXIT_CHECK_FAILED, True))
        outcome, _ = self.dispatch(['cron_stuck', '--database', TENANT_DATABASE], fake_probes(error='probe broke'))
        self.assertFalse(outcome.timed_out)

    def test_an_abandoned_checkout_is_counted_only_inside_its_first_week(self):
        seen: list[str] = []
        base = fake_probes(answers={'payment_provider': '1'})
        probes = Probes(tls_expiry=base.tls_expiry, inodes=base.inodes,
                        query=lambda psql, database, sql: (seen.append(sql), base.query(psql, database, sql))[1])
        self.dispatch(['checkout_unresolved', '--database', TENANT_DATABASE], probes)
        sql = seen[-1]
        self.assertIn(f'make_interval(secs => {alerts.DEFAULT_CHECKOUT_UNRESOLVED_SECONDS})', sql)
        self.assertIn(f'>= (now() AT TIME ZONE \'utc\') - make_interval(secs => {7 * 86400})', sql)
        self.dispatch(['checkout_unresolved', '--database', TENANT_DATABASE, '--window-seconds', '1000000'], probes)
        self.assertIn('secs => 1000000)', seen[-1])

    def test_a_window_not_longer_than_the_age_is_refused(self):
        outcome, calls = self.dispatch(['checkout_unresolved', '--database', TENANT_DATABASE, '--max-age-seconds', '100',
                                        '--window-seconds', '100'], fake_probes())
        self.assertEqual((outcome.code, calls), (alerts.EXIT_REFUSED, []))

    def test_the_real_psql_timeout_is_a_timeout_error(self):
        with mock.patch.object(alerts.subprocess, 'run', side_effect=subprocess.TimeoutExpired('psql', 30)), \
                self.assertRaises(alerts.CheckTimeout):
            Probes().query('psql', TENANT_DATABASE, 'SELECT 1')


if __name__ == '__main__':
    unittest.main()
