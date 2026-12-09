# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading
from datetime import UTC, datetime

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import config

from odoo.addons.liwan_core.models.mail_layout import Heading, Text

SENDER = 'LiwanOS <no-reply@liwanos.com>'
KICKER = ('اختبار', 'Test')
BLOCKS = (Text('أ', 'a'),)


@tagged('post_install', '-at_install', 'liwan')
class TestOutboundMail(TransactionCase):

    def setUp(self):
        super().setUp()
        self.mail = self.env['liwan.outbound.mail']
        self.sent = []
        self.patch(
            type(self.env['ir.mail_server']), 'send_email',
            lambda server, message, *args, **kwargs: self.sent.append((server.env.uid, message)),
        )

    def _run_postcommit(self):
        """Run the postcommit hooks, then the delivery threads they started (captured, not spawned)."""
        started = []

        class CapturedThread:
            def __init__(thread, target=None, args=(), name=None, daemon=None):
                thread.target, thread.args, thread.daemon = target, args, daemon

            def start(thread):
                started.append(thread)

        self.patch(threading, 'Thread', CapturedThread)
        self.env.flush_all()
        with self.enter_registry_test_mode():
            self.env.cr.postcommit.run()
            for thread in started:
                thread.target(*thread.args)
        return started

    def test_sender_is_the_configured_no_reply_address(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        self.assertEqual(self.mail._liwan_sender(), SENDER)

    def test_sender_falls_back_to_the_server_config_then_none(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', '')
        self.patch(config, 'get', lambda key, *args: 'fallback@liwanos.com' if key == 'email_from' else None)
        self.assertEqual(self.mail._liwan_sender(), 'fallback@liwanos.com')
        self.patch(config, 'get', lambda *args: 'not-an-address')
        self.assertIsNone(self.mail._liwan_sender())
        self.patch(config, 'get', lambda *args: None)
        self.assertIsNone(self.mail._liwan_sender())

    def test_message_has_a_plain_part_and_an_escaped_html_part(self):
        message = self.mail._liwan_compose(
            SENDER, 'to@example.com', 'موضوع · Subject', KICKER,
            (Heading('مرحبًا <b>', 'Hello <b>'),), 'https://acme.example.com',
        )
        self.assertEqual((message['From'], message['To'], message['Subject']), (SENDER, 'to@example.com', 'موضوع · Subject'))
        text = message.get_body(('plain',)).get_content()
        html = message.get_body(('html',)).get_content()
        self.assertIn('مرحبًا <b>', text)
        self.assertIn('Hello <b>', text)
        self.assertIn('Hello &lt;b&gt;', html)
        self.assertNotIn('Hello <b>', html)

    def test_workspace_is_named_by_the_company_and_by_the_first_label_of_the_host(self):
        self.env['ir.config_parameter'].set_param('web.base.url', 'https://acme.liwanos.com/')
        self.assertEqual(self.mail._liwan_base_url(), 'https://acme.liwanos.com')
        self.assertEqual(self.mail._liwan_workspace(), (self.env.company.root_id.name, 'acme'))
        for base in ('', 'https://app.liwan.sa', 'http://localhost:8069', 'https://www.acme.com', 'not a url'):
            self.env['ir.config_parameter'].set_param('web.base.url', base)
            self.assertEqual(self.mail._liwan_workspace()[1], self.env.company.root_id.name, base)
        self.env['ir.config_parameter'].set_param('web.base.url', 'http://bad host')
        self.assertEqual(self.mail._liwan_base_url(), '')

    def test_a_sign_in_code_is_composed_whatever_the_base_url_is(self):
        self.env['ir.config_parameter'].set_param('web.base.url', 'http://[bad')
        self.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        self.env['liwan.account.mail']._liwan_send_code('to@example.com', '123456')
        self._run_postcommit()
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn('<img', self.sent[0][1].get_body(('html',)).get_content())

    def test_send_waits_for_the_commit_and_runs_in_a_daemon_thread_as_the_given_user(self):
        user = new_test_user(self.env, login='outbound_user', groups='base.group_user')
        message = self.mail._liwan_compose(SENDER, 'to@example.com', 'Subject', KICKER, BLOCKS)
        self.mail.with_user(user)._liwan_send_after_commit('test mail', user.id, lambda env: message)
        self.assertEqual(self.sent, [])
        started = self._run_postcommit()
        self.assertEqual(len(started), 1)
        self.assertTrue(started[0].daemon)
        self.assertEqual(self.sent, [(user.id, message)])

    def test_on_sent_runs_on_the_threads_environment_after_the_send(self):
        message = self.mail._liwan_compose(SENDER, 'to@example.com', 'Subject', KICKER, BLOCKS)
        seen = []
        self.mail._liwan_send_after_commit(
            'test mail', self.env.uid, lambda env: message,
            on_sent=lambda env: seen.append((env.uid, len(self.sent))),
            on_failed=lambda registry: seen.append('failed'),
        )
        self._run_postcommit()
        self.assertEqual(seen, [(self.env.uid, 1)])

    def test_a_failure_is_logged_by_class_only_and_reported_to_on_failed(self):
        def failing(server, message, *args, **kwargs):
            msg = 'secret@example.com smtp is down'
            raise OSError(msg)

        self.patch(type(self.env['ir.mail_server']), 'send_email', failing)
        failed = []
        self.mail._liwan_send_after_commit(
            'test mail', self.env.uid, lambda env: 'ignored',
            on_sent=lambda env: failed.append('sent'), on_failed=failed.append,
        )
        with self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING') as logs:
            self._run_postcommit()
        self.assertEqual(logs.output[0].split(':', 2)[2], 'test mail not delivered: OSError')
        self.assertNotIn('secret', ''.join(logs.output))
        self.assertEqual(failed, [self.env.registry])

    def test_a_failure_without_on_failed_never_raises(self):
        def failing_build(env):
            msg = 'no message'
            raise ValueError(msg)

        self.mail._liwan_send_after_commit('test mail', self.env.uid, failing_build)
        with self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING'):
            self._run_postcommit()
        self.assertEqual(self.sent, [])

    def test_a_missing_sender_is_logged_as_the_reason_without_the_address_or_the_code(self):
        self.patch(type(self.mail), '_liwan_sender', lambda model: None)
        self.env['liwan.account.mail']._liwan_send_code('to@example.com', '123456')
        with self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING') as logs:
            self._run_postcommit()
        self.assertEqual(
            logs.output[0].split(':', 2)[2],
            'login code mail not delivered: no sender address is configured (mail.default.from)',
        )
        self.assertNotIn('to@example.com', ''.join(logs.output))
        self.assertNotIn('123456', ''.join(logs.output))
        self.assertEqual(self.sent, [])

    def test_sign_in_code_mail_goes_through_the_shared_send(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        self.env['liwan.account.mail']._liwan_send_code('to@example.com', '123456')
        self.assertEqual(self.sent, [])
        self._run_postcommit()
        self.assertEqual(len(self.sent), 1)
        message = self.sent[0][1]
        self.assertEqual((message['To'], message['From']), ('to@example.com', SENDER))
        self.assertTrue(message['Subject'].startswith('123456 · '))
        self.assertIn('123456', message.get_body(('plain',)).get_content())
        self.assertIn('user-select:all', message.get_body(('html',)).get_content())

    def test_new_connection_notice_goes_through_the_shared_send(self):
        self.env['ir.config_parameter'].set_param('web.base.url', 'https://acme.liwanos.com')
        self.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        when = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
        self.env['liwan.account.mail']._liwan_send_notice(
            'to@example.com', 'Layla', 'new_connection', when=when, device='Chrome · Macos',
        )
        self.assertEqual(self.sent, [])
        self._run_postcommit()
        self.assertEqual(len(self.sent), 1)
        message = self.sent[0][1]
        self.assertEqual((message['To'], message['From']), ('to@example.com', SENDER))
        self.assertIn('New sign-in to your account', message['Subject'])
        plain = message.get_body(('plain',)).get_content()
        html = message.get_body(('html',)).get_content()
        for part in (plain, html):
            self.assertIn('Layla', part)
            self.assertIn('Chrome · Macos', part)
            self.assertIn('2026-12-04 21:30', part)
            self.assertIn('https://acme.liwanos.com/forgot-password', part)

    def test_new_connection_notice_without_base_url_logs_and_never_raises(self):
        self.env['ir.config_parameter'].set_param('web.base.url', '')
        self.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        when = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
        self.env['liwan.account.mail']._liwan_send_notice(
            'to@example.com', 'Layla', 'new_connection', when=when, device='Chrome · Macos',
        )
        with self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING') as logs:
            self._run_postcommit()
        self.assertEqual(
            logs.output[0].split(':', 2)[2],
            'new_connection mail not delivered: web.base.url is not configured',
        )
        self.assertEqual(self.sent, [])
