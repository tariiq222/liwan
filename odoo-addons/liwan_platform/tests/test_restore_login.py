# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading
from datetime import timedelta
from email.message import EmailMessage
from unittest.mock import patch

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import AccessDenied, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.base.models.ir_mail_server import IrMail_Server as IrMailServer
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.restore_handover import RestoreBinding


@tagged('post_install', '-at_install', 'liwan')
class TestRestoreLogin(TransactionCase):
    """Transport refusal must survive labels, body replay and a hold begun after scheduling."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.restore_profile = cls.env.ref('liwan_platform.tenant_profile').with_user(SUPERUSER_ID)
        cls.user = new_test_user(cls.env, login='restore_login', email='restore@example.test', groups='liwan_core.group_employee')
        cls.user.write({'liwan_mobile': '+966590000099', 'liwan_mobile_verified_at': fields.Datetime.now()})
        cls.params = cls.env['ir.config_parameter']
        cls.params.set_param('mail.default.from', 'no-reply@example.test')
        cls.params.set_param('web.base.url', 'https://restore.example.test')
        cls.params.set_param('liwan.control.tenant_id', '11111111-1111-4111-8111-111111111111')
        cls.params.set_param('database.uuid', '22222222-2222-4222-8222-222222222222')

    def _hold(self):
        self.restore_profile._liwan_restore_begin_hold(RestoreBinding(
            '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222',
            '33333333-3333-4333-8333-333333333333', '44444444-4444-4444-8444-444444444444',
        ))

    def _deliver(self):
        targets = []

        class CapturedThread:
            def __init__(self, target=None, **kwargs):
                self.target = target

            def start(self):
                targets.append(self.target)

        self.env.flush_all()
        with patch.object(threading, 'Thread', CapturedThread), self.enter_registry_test_mode():
            self.cr.postcommit.run()
            for target in targets:
                target()

    @staticmethod
    def _message():
        message = EmailMessage()
        message['From'] = 'no-reply@example.test'
        message['To'] = 'restore@example.test'
        message.set_content('123456')
        return message

    def test_held_mail_refuses_body_label_and_context_replay(self):
        self._hold()
        with patch.object(IrMailServer, 'send_email') as send:
            with self.assertRaises(UserError):
                self.env['ir.mail_server'].with_context(signin=True, restore_login=True).send_email(self._message())
            self.env['liwan.account.mail']._liwan_send_code('restore@example.test', '123456')
            self.env['liwan.outbound.mail']._liwan_send_after_commit('login code mail', SUPERUSER_ID, lambda env: self._message())
            self._deliver()
        send.assert_not_called()

    def test_pending_account_and_business_mail_are_blocked_at_delivery(self):
        outbound = self.env['liwan.outbound.mail']
        outbound._liwan_send_after_commit('ordinary mail', SUPERUSER_ID, lambda env: self._message())
        self.env['liwan.account.mail']._liwan_send_notice('restore@example.test', 'Test', 'login_throttled')
        token, raw = self.env['liwan.account.token']._liwan_issue(self.user, 'reset')
        self.env['liwan.account.mail']._liwan_send(token, raw)
        self._hold()
        with patch.object(IrMailServer, 'send_email') as send, \
                self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING'):
            self._deliver()
        send.assert_not_called()

    def test_held_email_signin_delivers_once_and_captured_message_cannot_be_replayed(self):
        self._hold()
        messages = []
        with patch.object(IrMailServer, 'send_email', lambda server, message, *a, **kw: messages.append(message)):
            outcome = self.env['liwan.login.code']._liwan_issue(self.user, 'email')
            self.assertFalse(outcome.error)
            self._deliver()
            self.assertEqual(len(messages), 1)
            self.assertIn('Enter this code to finish signing in', messages[0].get_body(('plain',)).get_content())
            with self.assertRaises(UserError):
                self.env['ir.mail_server'].send_email(messages[0])
        self.assertEqual(len(messages), 1)

    def test_held_sms_signin_delivers_but_mobile_verification_and_direct_send_refuse(self):
        self._hold()
        gateway = self.env['liwan.sms.gateway']
        response = type('Response', (), {'status_code': 200, 'json': lambda self: {'success': True}, 'close': lambda self: None})()
        with patch.object(type(gateway), '_liwan_provider', return_value='authentica'), \
                patch.object(type(gateway), '_liwan_authentica_config', return_value=('test', 1)), patch('requests.post', return_value=response) as post:
            self.assertFalse(self.env['liwan.login.code']._liwan_issue(self.user, 'sms').error)
            self.assertEqual(post.call_count, 1)
            for call in (
                lambda: gateway._liwan_send('sms', self.user.liwan_mobile, '123456'),
                lambda: gateway._liwan_send_authentica(self.user.liwan_mobile, '123456'),
                lambda: gateway._liwan_send_twilio(self.user.liwan_mobile, '123456'),
            ):
                with self.assertRaises(ValidationError):
                    call()
            for channel in ('sms', 'email'):
                outcome = self.env['liwan.login.code']._liwan_issue(self.user, channel, purpose='verify_mobile')
                self.assertEqual(outcome.error, 'channel_unavailable')
            self.assertEqual(post.call_count, 1)

    def test_signin_rechecks_account_and_code_at_postcommit_boundary(self):
        self._hold()
        for change in ('revoked', 'disabled', 'expired', 'destination'):
            with self.subTest(change=change), self.cr.savepoint():
                outcome = self.env['liwan.login.code']._liwan_issue(self.user, 'email')
                self.assertFalse(outcome.error)
                if change == 'revoked':
                    outcome.record.revoked_at = fields.Datetime.now()
                elif change == 'expired':
                    outcome.record.expires_at = fields.Datetime.now() - timedelta(seconds=1)
                elif change == 'destination':
                    self.user.email = 'changed@example.test'
                else:
                    self.user.active = False
                with patch.object(IrMailServer, 'send_email') as send, \
                        self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING'):
                    self._deliver()
                send.assert_not_called()
                self.user.write({'active': True, 'email': 'restore@example.test'})
                self.env['liwan.login.code']._liwan_revoke_user(self.user)

    def test_hold_preserves_cooldown_and_refuses_disabled_account(self):
        self._hold()
        with patch.object(IrMailServer, 'send_email') as send:
            first = self.env['liwan.login.code']._liwan_issue(self.user, 'email')
            self.assertFalse(first.error)
            self.assertEqual(self.env['liwan.login.code']._liwan_issue(self.user, 'email').error, 'resend_cooldown')
            self.user.active = False
            self.assertEqual(self.env['liwan.login.code']._liwan_issue(self.user, 'sms').error, 'channel_unavailable')
            with self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING'):
                self._deliver()
        send.assert_not_called()

    def test_hold_rechecks_existing_login_permission_before_smtp(self):
        self._hold()
        self.assertFalse(self.env['liwan.login.code']._liwan_issue(self.user, 'email').error)
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_assert_login_allowed', side_effect=AccessDenied), \
                patch.object(IrMailServer, 'send_email') as send, \
                self.assertLogs('odoo.addons.liwan_core.models.outbound_mail', 'WARNING'):
            self._deliver()
        send.assert_not_called()

    def test_held_demo_has_no_signin_exception(self):
        self._hold()
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_external_comms_allowed', return_value=False), \
                patch('requests.post') as post, patch.object(IrMailServer, 'send_email') as send:
            for channel in ('sms', 'email'):
                self.assertTrue(self.env['liwan.login.code']._liwan_issue(self.user, channel).error)
            self._deliver()
        post.assert_not_called()
        send.assert_not_called()

    def test_suspended_and_expired_signin_is_preserved_with_and_without_hold(self):
        for held in (False, True):
            if held:
                self._hold()
            for values in ({'status': 'suspended', 'suspension_reason': 'non_payment'},
                           {'status': 'active', 'valid_until': fields.Date.today() - timedelta(days=2)}):
                with self.subTest(held=held, values=values), self.cr.savepoint():
                    self.restore_profile.with_context(**{OPERATOR_CONTEXT: True}).write(values)
                    with patch.object(IrMailServer, 'send_email') as send:
                        self.assertFalse(self.env['liwan.login.code']._liwan_issue(self.user, 'email').error)
                        self._deliver()
                    self.assertEqual(send.call_count, 1)
                    self.env['liwan.login.code']._liwan_revoke_user(self.user)
