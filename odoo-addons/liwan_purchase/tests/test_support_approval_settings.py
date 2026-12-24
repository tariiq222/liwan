# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .approval_common import LiwanPurchaseApprovalCase
from odoo.addons.liwan_api.tests.support_settings import (
    SupportSettingsMixin,
    allow_support_approvals,
)

DEFAULT_PROCESS = '/api/v1/purchase/settings/approval/default-process'


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseApprovalSettings(SupportSettingsMixin, LiwanPurchaseApprovalCase):
    """When an order needs approval, and the process that approves it, belong to the customer."""

    settings_path = '/api/v1/purchase/settings'
    settings_model = 'liwan.purchase.settings'
    manage_capability = 'purchase.settings.manage'
    protected_settings = {'order_approval': 'above_threshold', 'order_threshold': 900.0}
    open_settings = {'receipt_mode': 'manual'}

    def test_support_publishes_the_default_process_only_while_the_switch_is_on(self):
        self.archive_process()
        self.authenticate(self.settings_support.login, 'support_settings_pass_123')
        self.assert_approval_refused(self.api('POST', DEFAULT_PROCESS, {}))
        settings = self.stored_settings()
        self.assertFalse(settings._liwan_governing_process())
        allow_support_approvals(self.env)
        created = self.api('POST', DEFAULT_PROCESS, {})
        self.assertIn(created.status_code, (200, 201), created.text)
        self.assertTrue(self.stored_settings()._liwan_governing_process())
