# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanSalesCase
from odoo.addons.liwan_api.tests.support_settings import SupportSettingsMixin


@tagged('post_install', '-at_install', 'liwan')
class TestSalesApprovalSettings(SupportSettingsMixin, LiwanSalesCase):
    """The discount limit and who sees which document belong to the customer."""

    settings_path = '/api/v1/sales/settings'
    settings_model = 'liwan.sales.settings'
    manage_capability = 'sales.settings.manage'
    protected_settings = {'discount_limit_percent': 15, 'visibility': 'all'}
    open_settings = {'validity_days': 45, 'acceptance_confirms': True}

    def test_a_preset_that_changes_a_protected_setting_is_refused_as_a_whole(self):
        self.stored_settings().write({'validity_days': 7})
        self.authenticate(self.settings_support.login, 'support_settings_pass_123')
        presets = self.api('GET', f'{self.settings_path}/presets').json()['items']
        current = self.settings_state()
        preset = next(
            item['values'] for item in presets
            if any(name in item['values'] and item['values'][name] != current[name] for name in self.protected_settings)
        )
        before = self.stored_values(preset)
        self.assert_approval_refused(self.save_settings(self.settings_support, preset))
        self.assertEqual(self.stored_values(preset), before)
