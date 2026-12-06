# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.models import BaseModel
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_notify.models.stock_mail_cleanup import (
    PLATFORM_NAME,
    clean_stock_mail_identity,
)


@tagged('post_install', '-at_install', 'liwan')
class TestStockMailCleanup(TransactionCase):
    """The stock Odoo mail identity is gone after install and a second run changes nothing."""

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@liwanos.example')
        self.partner = self.env.ref('base.partner_root')
        self.partner.write({'name': 'OdooBot', 'email': 'odoobot@example.com'})
        cron = self.env.ref('digest.ir_cron_digest_scheduler_action', raise_if_not_found=False)
        if cron:
            cron.active = True

    def _assert_clean(self):
        for xmlid in ('digest.ir_cron_digest_scheduler_action',
                      'auth_signup.ir_cron_auth_signup_send_pending_user_reminder'):
            cron = self.env.ref(xmlid, raise_if_not_found=False)
            self.assertFalse(cron and cron.active, xmlid)
        if 'digest.digest' in self.env:
            active = self.env['digest.digest'].with_context(active_test=False).search_count(
                [('state', '!=', 'deactivated')])
            self.assertFalse(active)
        self.assertEqual(self.partner.name, PLATFORM_NAME)
        self.assertNotIn('odoo', (self.partner.name or '').lower())
        self.assertNotIn('odoo', (self.partner.email or '').lower())
        self.assertFalse(self.partner.image_1920)
        if 'odoobot_state' in self.env['res.users']._fields:
            self.assertFalse(self.env['res.users'].with_context(active_test=False).search_count(
                [('odoobot_state', '!=', 'disabled')]))

    def test_cleanup_removes_stock_identity(self):
        clean_stock_mail_identity(self.env)
        self._assert_clean()
        self.assertEqual(self.partner.email, 'no-reply@liwanos.example')

    def test_second_run_changes_nothing(self):
        clean_stock_mail_identity(self.env)
        with mock.patch.object(BaseModel, 'write', autospec=True, side_effect=BaseModel.write) as write:
            clean_stock_mail_identity(self.env)
        self.assertEqual(write.call_args_list, [])
        self._assert_clean()

    def test_sender_naming_odoo_is_not_used(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', 'bot@odoo.example')
        clean_stock_mail_identity(self.env)
        self.assertFalse(self.partner.email)


@tagged('post_install', '-at_install', 'liwan')
class TestStockMailCleanupAfterInstall(TransactionCase):
    """The state the installation itself leaves: nothing here calls the cleanup."""

    def test_install_leaves_no_stock_identity(self):
        for xmlid in ('digest.ir_cron_digest_scheduler_action',
                      'auth_signup.ir_cron_auth_signup_send_pending_user_reminder'):
            cron = self.env.ref(xmlid, raise_if_not_found=False)
            self.assertFalse(cron and cron.active, xmlid)
        if 'digest.digest' in self.env:
            self.assertFalse(self.env['digest.digest'].with_context(active_test=False).search_count(
                [('state', '!=', 'deactivated')]))
        partner = self.env.ref('base.partner_root')
        self.assertNotIn('odoo', (partner.name or '').lower())
        self.assertNotIn('odoo', (partner.email or '').lower())
        self.assertFalse(partner.image_1920)
