# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'sales_orders',
    'sales_order_lines',
    'sales_settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestSalesTenantExport(TransactionCase):

    def test_quotations_orders_and_lines_are_exported_across_companies(self):
        branch = self.env['res.company'].create({'name': 'Export Sales branch'})
        partner = self.env['res.partner'].create({'name': 'Export Sales Customer'})
        product = self.env['product.product'].create({'name': 'Export Sales Item', 'type': 'service', 'list_price': 50.0})
        order = self.env['sale.order'].with_company(branch).create({
            'partner_id': partner.id,
            'company_id': branch.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_uom_qty': 2.0, 'price_unit': 50.0})],
        })
        datasets = assert_contribution(self, KEYS, required={
            'sales_orders': ('id', 'name', 'company_id', 'partner_id', 'state', 'amount_total'),
            'sales_order_lines': ('id', 'order_id', 'product_id', 'product_uom_qty', 'price_unit', 'price_total'),
            'sales_settings': ('id', 'visibility', 'validity_days', 'customer_answer'),
        })
        self.assertIn(order.id, column(datasets['sales_orders'], rows_of(datasets['sales_orders']), 'id'))
        self.assertIn(order.order_line.id, column(datasets['sales_order_lines'], rows_of(datasets['sales_order_lines']), 'id'))
        self.assertTrue(datasets['sales_orders']['files'])

    def test_portal_tokens_and_signatures_are_never_exported(self):
        datasets = assert_contribution(self, KEYS)
        order_header = set(datasets['sales_orders']['header'])
        for forbidden in ('access_token', 'signature', 'require_signature', 'liwan_signature_method', 'liwan_signature_methods'):
            self.assertNotIn(forbidden, order_header)
        self.assertNotIn('signature_methods', datasets['sales_settings']['header'])
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        self.assertEqual(technical['liwan.sales.billing.guard'], 'runtime_state')
