# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Deliveries, invoices and stock valuation together, with the real bridges and no patched hook."""
from odoo.tests import tagged

from .common import INVENTORY_MANAGER
from .finance_common import FinanceDeliveryCase
from odoo.addons.liwan_inventory.tests.stock_support import make_receipt, validate
from odoo.addons.liwan_sales_finance.tests.common import FINANCE_MANAGER, SALES_AGENT

VALUATION = '/api/v1/inventory/valuation'
COST = 4.0
RECEIVED = 20.0


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceSeams(FinanceDeliveryCase):

    needs = ('liwan_sales_finance', 'liwan_inventory_finance')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_visibility('own')
        cls.set_delivery('picking', 'ordered')
        cls.company.write({'inventory_valuation': 'real_time', 'cost_method': 'average'})
        cls.env['res.company'].search([('id', 'child_of', cls.company.id)])._liwan_align_categories()
        cls.goods.write({'invoice_policy': 'order', 'standard_price': COST})
        # A salesperson who posts: Sales shows them their own orders only, never the biller's.
        cls.poster = cls.member('seam_poster', cls.fin, SALES_AGENT, FINANCE_MANAGER)
        cls.closer = cls.member('seam_closer', cls.fin, INVENTORY_MANAGER, FINANCE_MANAGER)
        cls.valuation_account = cls.company.account_stock_valuation_id

    def setUp(self):
        super().setUp()
        validate(make_receipt(self.env, self.warehouse, [(self.goods, RECEIVED)]))

    def deliver_whole(self, order):
        [picking] = order.picking_ids
        picking.action_assign()
        for move in picking.move_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        validate(picking)
        self.assertEqual(picking.state, 'done')
        order.invalidate_recordset()

    def post_as_poster(self, invoice):
        order = invoice.invoice_line_ids.sale_line_ids.order_id
        self.env.invalidate_all()
        self.assertFalse(self.env['sale.order'].with_user(self.poster).search([('id', 'in', order.ids)]), 'Sales hides the order')
        self.post_invoice(invoice.id, user=self.poster)
        self.env.invalidate_all()
        self.assertEqual(invoice.state, 'posted')

    def closing(self):
        """``(digest, {account id: debit less credit})`` of the closing preview."""
        response = self.api_as(self.closer, 'GET', f'{VALUATION}/closing-preview')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        return body['digest'], {line['account']['id']: line['debit'] - line['credit'] for line in body['lines']}

    def close(self):
        response = self.api_as(self.closer, 'POST', f'{VALUATION}/closing', {'digest': self.closing()[0]})
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()

    def booked_stock(self):
        lines = self.env['account.move.line'].search([('account_id', '=', self.valuation_account.id), ('parent_state', '=', 'posted')])
        return sum(lines.mapped('balance'))

    def test_the_cost_of_another_sellers_delivery_is_booked_once(self):
        order = self.sale(5.0)
        self.deliver_whole(order)
        invoice = self.bill(order)
        self.post_as_poster(invoice)
        cogs = invoice.line_ids.filtered(lambda line: line.display_type == 'cogs')
        self.assertEqual(sorted(cogs.mapped('balance')), [-5 * COST, 5 * COST])

    def test_goods_delivered_before_their_invoice_are_closed_once(self):
        self.close()
        self.assertEqual(self.booked_stock(), RECEIVED * COST)
        order = self.sale(5.0)
        self.deliver_whole(order)
        # The goods left and no entry says so yet: the preview takes their cost out of the stock account once.
        self.assertEqual(self.closing()[1].get(self.valuation_account.id), -5 * COST)
        self.post_as_poster(self.bill(order))
        # The invoice booked it: nothing is left for the closing to take.
        self.assertFalse(self.closing()[1].get(self.valuation_account.id))
        self.assertEqual(self.booked_stock(), (RECEIVED - 5) * COST)

    def test_goods_closed_before_their_invoice_end_at_the_same_stock(self):
        self.close()
        order = self.sale(5.0)
        self.deliver_whole(order)
        self.close()
        self.assertEqual(self.booked_stock(), (RECEIVED - 5) * COST)
        self.post_as_poster(self.bill(order))
        # The invoice took the cost a second time, and the next closing gives exactly that back.
        self.assertEqual(self.closing()[1].get(self.valuation_account.id), 5 * COST)
        self.close()
        self.assertEqual(self.booked_stock(), (RECEIVED - 5) * COST)

    def test_the_valuation_state_says_deliveries_are_on_to_a_reader_without_sales(self):
        reader = self.custom_user('seam_reader', ['inventory.stock.read', 'finance.closing.read'])
        response = self.api_as(reader, 'GET', VALUATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['deliveries_enabled'])
