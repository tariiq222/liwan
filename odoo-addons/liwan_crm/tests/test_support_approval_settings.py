# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import LiwanCrmCase
from odoo.addons.liwan_api.tests.support_settings import PASSWORD, SupportSettingsMixin


@tagged('post_install', '-at_install', 'liwan')
class TestCrmApprovalSettings(SupportSettingsMixin, LiwanCrmCase):
    """The price policy, who sees which opportunity and who is given one belong to the customer."""

    settings_path = '/api/v1/crm/settings'
    settings_model = 'liwan.crm.settings'
    manage_capability = 'crm.settings.manage'
    protected_settings = {
        'discount_allowed': True, 'discount_max_percent': 10, 'price_above_list': 'everyone', 'visibility': 'all',
        'view_log_enabled': True, 'view_log_retention_months': 6,
    }
    open_settings = {'followup_attempts': 5, 'recycle_after_days': 45}

    def settings_body(self, values, state):
        return {'values': values, 'revision': state['revision']}

    def assert_setting_closed(self, name):
        record = self.stored_settings()
        before = record[name]
        value = self.protected_settings[name]
        self.assert_approval_refused(self.save_settings(self.settings_support, {name: value}))
        self.assert_approval_refused_in_orm(lambda: record.with_user(self.settings_support).sudo().write({name: value}))
        self.env.invalidate_all()
        self.assertEqual(record[name], before)

    def test_support_allows_no_discount(self):
        self.assert_setting_closed('discount_allowed')

    def test_support_raises_no_discount_maximum(self):
        self.assert_setting_closed('discount_max_percent')

    def test_support_opens_no_price_above_the_list(self):
        self.assert_setting_closed('price_above_list')

    def test_support_widens_no_visibility(self):
        self.assert_setting_closed('visibility')

    def test_support_switches_no_view_log(self):
        self.assert_setting_closed('view_log_enabled')

    def test_support_moves_no_view_log_retention(self):
        self.assert_setting_closed('view_log_retention_months')

    def test_support_names_nobody_in_the_distribution_pool(self):
        record = self.stored_settings()
        self.assert_approval_refused(self.save_settings(self.settings_support, {'distribution_user_ids': self.agent.ids}))
        self.assert_approval_refused_in_orm(lambda: record.with_user(self.settings_support).sudo().write({
            'distribution_user_ids': [Command.set(self.agent.ids)],
        }))
        self.env.invalidate_all()
        self.assertFalse(record.distribution_user_ids)

    def test_support_applies_no_preset_that_changes_the_price_policy(self):
        record = self.stored_settings()
        self.authenticate(self.settings_support.login, PASSWORD)
        self.assert_approval_refused(self.api('PATCH', self.settings_path, {
            'revision': self.settings_state()['revision'], 'preset': 'professional_services',
        }))
        self.env.invalidate_all()
        self.assertEqual((record.preset, record.discount_allowed), ('phone_packages', False))
