# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from .approval_common import LiwanPurchaseApprovalCase
from .common import LiwanPurchaseCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_purchase.models.access_service import PERMISSIONS

SUPPORT_PASSWORD = 'purchase_support_pass_123'
SUPPORT_GROUPS = {
    'liwan_purchase.group_cap_purchase_orders_read',
    'liwan_purchase.group_cap_purchase_orders_manage',
    'liwan_purchase.group_cap_purchase_orders_approve',
    'liwan_purchase.group_cap_purchase_receipts_manage',
    'liwan_purchase.group_cap_purchase_settings_manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseVendorSupport(LiwanPurchaseCase):
    """Vendor support administers Purchase while the tenant keeps support access enabled."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='purchase_support_live', password=SUPPORT_PASSWORD,
            groups='liwan_core.group_vendor_support', company_id=cls.env.company.id,
            company_ids=[Command.set(cls.env.company.ids)],
        )

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def test_the_role_holds_exactly_the_purchase_keys(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_purchase'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, set(PERMISSIONS))
        # The customers grant is the manager's alone: no addon gives support either right.
        self.assertFalse(service._liwan_capability_keys(self.support) & {'customers.read', 'customers.manage'})

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_purchase.group_cap_purchase_')}, SUPPORT_GROUPS)

    def test_support_writes_an_order_of_its_company(self):
        order = self.purchase_order()
        order.with_user(self.support).with_company(self.company).write({'partner_ref': 'support'})
        self.assertEqual(order.partner_ref, 'support')
        self.assertFalse(self.support.has_group('purchase.group_purchase_manager'))

    def test_the_switch_recomputes_the_company_sets_of_the_record_rules_at_once(self):
        for enabled in (True, False, True):
            self.set_support_access(enabled)
            expected = self.company if enabled else self.env['res.company']
            self.assertEqual(self.support.liwan_purchase_read_company_ids, expected, enabled)
            self.assertEqual(self.support.liwan_purchase_write_company_ids, expected, enabled)

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.authenticate(self.support.login, SUPPORT_PASSWORD)


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseSupportDecidesNothing(LiwanPurchaseApprovalCase):
    """Vendor support holds the approval capability, and the customer's own approver alone decides an order."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        cls.support = new_test_user(
            cls.env, login='purchase_support_decides', password='purchase_support_decides_pass_123',
            groups='liwan_core.group_vendor_support', company_id=cls.env.company.id,
            company_ids=[Command.set(cls.env.company.ids)],
        )

    def test_support_reads_a_sent_order_and_neither_approves_nor_rejects_it(self):
        sent = self.sent_order()
        seen = self.get_order(sent, user=self.support)
        self.assertEqual((seen['state'], seen['actions']['approve'], seen['actions']['reject']), ('pending_approval', False, False))
        self.refused(sent, 'approval/approve', self.support, 403, 'support_cannot_decide')
        self.refused(sent, 'approval/reject', self.support, 403, 'support_cannot_decide', comment='No')
        # The generic actions of the request, which nobody may call directly, give support the same reason.
        request = self.request_of(sent)
        as_support = request.with_user(self.support).with_company(self.company)
        for action in ('action_approve', 'action_reject', 'action_return'):
            with self.subTest(action=action), self.assertRaises(LiwanAccessRule) as caught:
                getattr(as_support, action)(request.revision, 'No')
            self.assertEqual((caught.exception.code, caught.exception.status), ('support_cannot_decide', 403))
        self.assertEqual(self.request_of(sent).state, 'pending')
        self.assertTrue(self.get_order(sent, user=self.approver)['actions']['approve'])
        self.assertEqual(self.approve(sent)['state'], 'approved')
