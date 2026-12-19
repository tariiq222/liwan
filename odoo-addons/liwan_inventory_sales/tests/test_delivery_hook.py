# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The I1 hook answers per company of the order line: from the Sales delivery mode, never from the session's company."""
from unittest.mock import patch

from odoo.tests import tagged

from .common import InventorySalesCase


@tagged('post_install', '-at_install', 'liwan')
class TestDeliveryHook(InventorySalesCase):

    def enabled(self, company):
        return self.env['liwan.inventory.settings']._liwan_delivery_pickings_enabled(company)

    def test_the_hook_follows_the_delivery_mode_for_every_company(self):
        for company in (self.company, self.branch):
            self.assertFalse(self.enabled(company))
        self.set_delivery('picking')
        for company in (self.company, self.branch):
            with self.subTest(company=company.name):
                self.assertTrue(self.enabled(company))
        self.feature('inventory.enabled', False)
        for company in (self.company, self.branch):
            self.assertFalse(self.enabled(company))

    def test_the_hook_is_asked_with_the_company_of_the_line_not_the_session(self):
        self.set_delivery('picking')
        asked = []
        original = type(self.env['liwan.inventory.settings'])._liwan_delivery_pickings_enabled

        def spy(settings, company):
            asked.append(company)
            return original(settings, company)

        with patch.object(type(self.env['liwan.inventory.settings']), '_liwan_delivery_pickings_enabled', autospec=True, side_effect=spy):
            root_order = self.goods_order(confirm=False).with_company(self.branch)
            root_order.action_confirm()
            branch_order = self.goods_order(self.branch, confirm=False).with_company(self.company)
            branch_order.action_confirm()
        self.assertTrue(asked)
        self.assertEqual({company.id for company in asked}, {self.company.id, self.branch.id})
        self.assertEqual(len(root_order.picking_ids), 1)
        self.assertEqual(len(branch_order.picking_ids), 1)
        self.assertEqual(root_order.picking_ids.company_id, self.company)
        self.assertEqual(branch_order.picking_ids.company_id, self.branch)

    def test_each_company_follows_the_hook_in_a_session_of_the_other(self):
        self.set_delivery('picking')

        def branch_only(settings, company):
            return company == self.branch

        with patch.object(type(self.env['liwan.inventory.settings']), '_liwan_delivery_pickings_enabled', branch_only):
            root_order = self.goods_order(confirm=False).with_company(self.branch)
            root_order.action_confirm()
            branch_order = self.goods_order(self.branch, confirm=False).with_company(self.company)
            branch_order.action_confirm()
        self.assertFalse(root_order.picking_ids)
        self.assertEqual(len(branch_order.picking_ids), 1)

    def test_a_sales_user_without_stock_rights_confirms_an_order_and_the_delivery_is_made(self):
        self.set_delivery('picking')
        order = self.make_order(self.manager, self.company, lines=[self.goods_line()])
        self.act(self.manager, order.id, 'confirm')
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')
        self.assertEqual(len(order.picking_ids), 1)

    def test_with_deliveries_off_confirming_creates_no_delivery(self):
        order = self.goods_order()
        self.assertFalse(order.picking_ids)
        self.assertEqual(order.order_line.qty_delivered, 0)
