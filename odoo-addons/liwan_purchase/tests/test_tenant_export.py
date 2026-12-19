# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'purchase_orders',
    'purchase_order_lines',
    'purchase_settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseTenantExport(TransactionCase):

    def test_orders_lines_and_settings_are_exported_across_companies(self):
        branch = self.env['res.company'].create({'name': 'Export Purchase branch'})
        vendor = self.env['res.partner'].create({'name': 'Export Purchase Vendor'})
        product = self.env['product.product'].create({'name': 'Export Purchase Item', 'type': 'service', 'purchase_ok': True})
        order = self.env['purchase.order'].with_company(branch).create({
            'partner_id': vendor.id, 'company_id': branch.id,
            'order_line': [Command.create({'product_id': product.id, 'product_qty': 2.0, 'price_unit': 50.0})],
        })
        datasets = assert_contribution(self, KEYS, required={
            'purchase_orders': ('id', 'name', 'company_id', 'partner_id', 'state', 'amount_total', 'receipt_status'),
            'purchase_order_lines': ('id', 'order_id', 'product_id', 'product_qty', 'price_unit', 'price_total', 'qty_received'),
            'purchase_settings': ('id', 'order_approval', 'order_threshold', 'receipt_mode', 'revision'),
        })
        self.assertIn(order.id, column(datasets['purchase_orders'], rows_of(datasets['purchase_orders']), 'id'))
        self.assertIn(order.order_line.id, column(datasets['purchase_order_lines'], rows_of(datasets['purchase_order_lines']), 'id'))
        self.assertTrue(datasets['purchase_orders']['files'])

    def test_the_vendor_portal_and_access_tokens_are_never_exported(self):
        datasets = assert_contribution(self, KEYS)
        for forbidden in ('access_token', 'acknowledged', 'tax_totals'):
            self.assertNotIn(forbidden, datasets['purchase_orders']['header'])
