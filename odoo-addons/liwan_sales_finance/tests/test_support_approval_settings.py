# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import SETTINGS, SalesFinanceCase
from odoo.addons.liwan_api.tests.support_settings import SupportSettingsMixin


@tagged('post_install', '-at_install', 'liwan')
class TestSalesFinanceApprovalSettings(SupportSettingsMixin, SalesFinanceCase):
    """Who may invoice an order that is not theirs belongs to the customer."""

    settings_path = SETTINGS
    settings_model = 'liwan.sales.settings'
    manage_capability = 'sales.settings.manage'
    protected_settings = {'invoice_actor': 'any_biller'}
    open_settings = {'invoice_down_payment': 'refuse'}

    def test_the_declarations_of_sales_and_of_the_bridge_add_up(self):
        self.assertLessEqual(
            {'invoice_actor', 'discount_limit_percent', 'visibility'}, self.env[self.settings_model]._liwan_approval_declared(),
        )
