# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from .common import LiwanSalesCase, SalesWriteCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_sales.models.access_service import PERMISSIONS

SUPPORT_PASSWORD = 'sales_support_pass_123'
SUPPORT_GROUPS = {
    'liwan_sales.group_cap_sales_read',
    'liwan_sales.group_cap_sales_quotations_manage',
    'liwan_sales.group_cap_sales_orders_confirm',
    'liwan_sales.group_cap_sales_discounts_approve',
    'liwan_sales.group_cap_sales_documents_assign',
    'liwan_sales.group_cap_sales_reports_read',
    'liwan_sales.group_cap_sales_settings_manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestSalesVendorSupport(LiwanSalesCase):
    """Vendor support administers Sales while the tenant keeps support access enabled."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='sales_support_live', password=SUPPORT_PASSWORD,
            groups='liwan_core.group_vendor_support', company_id=cls.env.company.id,
            company_ids=[Command.set(cls.env.company.ids)],
        )

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def test_the_role_holds_exactly_the_sales_keys(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_sales'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, set(PERMISSIONS))

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_sales.group_cap_sales_')}, SUPPORT_GROUPS)

    def test_support_writes_a_colleague_quotation(self):
        order = self.make_order(self.agent)
        order.with_user(self.support).with_company(self.company).write({'client_order_ref': 'support'})
        self.assertEqual(order.client_order_ref, 'support')
        self.assertFalse(self.support.has_group('sales_team.group_sale_manager'))

    def test_an_answer_rings_no_support_salesperson(self):
        # The customer's page works as the public user on an elevated order.
        public = self.env.ref('base.public_user')
        told = {}
        for seller in (self.support, self.agent):
            order = self.make_order(seller).with_user(public).sudo()
            self.env['liwan.sales.answer'].with_user(public)._liwan_decline(order, 'Too dear')
            self.assertEqual((order.state, order.liwan_answer), ('cancel', 'declined'))
            told[seller] = self.env['mail.message'].search([
                ('liwan_notification_kind', '=', 'sales.answered'), ('res_id', '=', order.id),
            ]).partner_ids
        self.assertEqual(told, {self.support: self.env['res.partner'], self.agent: self.agent.partner_id})

    def test_the_switch_recomputes_the_company_sets_of_the_record_rules_at_once(self):
        for enabled in (True, False, True):
            self.set_support_access(enabled)
            expected = self.company if enabled else self.env['res.company']
            self.assertEqual(self.support.liwan_sales_assign_company_ids, expected, enabled)
            self.assertEqual(self.support.liwan_sales_open_company_ids, expected, enabled)

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.authenticate(self.support.login, SUPPORT_PASSWORD)


@tagged('post_install', '-at_install', 'liwan')
class TestSalesSupportApprovesNoDiscount(SalesWriteCase):
    """Vendor support writes quotations and holds the discount permission, and the customer alone goes above its limit."""

    def test_a_discount_above_the_limit_is_refused_to_support(self):
        self.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        support = new_test_user(
            self.env, login='sales_support_discount', password='sales_support_discount_pass_123',
            groups='liwan_core.group_vendor_support', company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        self.set_discount_limit(10)
        above, within = (self.product_line(self.plain, discount_percent=percent) for percent in (15, 10))
        self.refused(self.api_as(support, 'POST', '/api/v1/sales/orders', self.body(above)), 403, 'support_cannot_decide')
        saved = self.post(support, self.body(within))
        line_id = saved['lines'][0]['id']
        raised = self.api_as(support, 'PATCH', f"/api/v1/sales/orders/{saved['id']}", {'lines': [{**above, 'id': line_id}]})
        self.refused(raised, 403, 'support_cannot_decide')
        approved = self.patch_order(self.manager, saved['id'], {'lines': [{**above, 'id': line_id}]})
        self.assertEqual(approved['lines'][0]['discount_percent'], 15.0)
