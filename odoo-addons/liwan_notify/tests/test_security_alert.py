# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.res_users import USER_WRITE_MARKER
from odoo.addons.liwan_notify.models.mail_mail import BLOCKED_REASON


@tagged('post_install', '-at_install', 'liwan')
class TestSecurityAlert(TransactionCase):
    """``mail``'s credential alert is skipped for the protected account operations, and only for them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls.env['res.users'].create({
            'name': 'Alert User', 'login': 'alert_user@example.test', 'email': 'alert_user@example.test',
        })
        cls.env.company.partner_id.email = 'no-reply@example.test'

    def test_the_override_is_reached_before_the_stock_method(self):
        owners = [k.__module__ for k in type(self.env['res.users']).__mro__ if '_notify_security_setting_update' in vars(k)]
        self.assertEqual(owners[0], 'odoo.addons.liwan_notify.models.res_users', owners)

    def test_a_protected_credential_change_sends_no_stock_alert(self):
        self.env.cr.precommit.data[USER_WRITE_MARKER] = {self.user.id: {'password'}}
        before = self.env['mail.mail'].search_count([])
        sent = self.user._notify_security_setting_update('Security Update', 'Your password has been changed')
        self.assertFalse(sent)
        self.assertEqual(self.env['mail.mail'].search_count([]), before)

    def test_another_change_still_delegates_to_the_stock_alert(self):
        before = self.env['mail.mail'].search_count([])
        mail = self.user._notify_security_setting_update('Security Update', 'Your password has been changed')
        self.assertEqual(len(mail), 1)
        self.assertEqual(self.env['mail.mail'].search_count([]), before + 1)
        # Stock mail without a ``liwan_kind`` is cancelled by ``LiwanMailMail.send`` rather than leaving the server.
        self.assertEqual(mail.state, 'cancel')
        self.assertEqual(mail.failure_reason, BLOCKED_REASON)

    def test_a_non_credential_protected_write_still_delegates_to_the_stock_alert(self):
        self.env.cr.precommit.data[USER_WRITE_MARKER] = {self.user.id: {'active'}}
        before = self.env['mail.mail'].search_count([])
        mail = self.user._notify_security_setting_update('Security Update', 'Your password has been changed')
        self.assertEqual(len(mail), 1)
        self.assertEqual(self.env['mail.mail'].search_count([]), before + 1)
        self.assertEqual(mail.state, 'cancel')
        self.assertEqual(mail.failure_reason, BLOCKED_REASON)
