# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stock's sale_stock makes a delivery for every goods sale; Inventory switches that off until a delivery setting turns it on."""
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import put_stock, storable_product, validate
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.sale_stock.models.account_move import (
    AccountMoveLine as SaleStockMoveLine,
)


@tagged('post_install', '-at_install', 'liwan')
class TestSaleGuard(LiwanInventoryCase):

    def setUp(self):
        super().setUp()
        self.product = storable_product(self.env, 'Sold bolt', list_price=10.0)
        self.partner = self.env['res.partner'].create({'name': 'Sale guard customer'})

    def order(self, quantity=2, product=None):
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id,
            'order_line': [Command.create({'product_id': (product or self.product).id, 'product_uom_qty': quantity, 'price_unit': 10.0})],
        })
        order.action_confirm()
        return order

    def delivery_enabled(self):
        return patch.object(
            type(self.env['liwan.inventory.settings']), '_liwan_delivery_pickings_enabled', return_value=True,
        )

    def invoice_lines_of(self, order):
        """The line of a draft invoice of ``order``, made as the superuser, with the sale line read once as a ledger read does."""
        journal = self.env['account.journal'].search([('type', '=', 'sale'), ('company_id', '=', self.env.company.id)], limit=1)
        journal = journal or self.env['account.journal'].create({
            'name': 'Sale guard sales', 'code': 'SGS', 'type': 'sale', 'company_id': self.env.company.id,
        })
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'journal_id': journal.id,
            'invoice_line_ids': [Command.create({
                'product_id': order.order_line.product_id.id, 'quantity': 2, 'price_unit': 10.0, 'sale_line_ids': [Command.link(order.order_line.id)],
            })],
        })
        self.assertEqual(invoice.invoice_line_ids.sale_line_ids, order.order_line)
        return invoice.invoice_line_ids

    def test_confirming_a_sale_of_goods_creates_no_delivery_and_delivers_nothing(self):
        order = self.order()
        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.picking_ids)
        self.assertFalse(order.order_line.move_ids)
        self.assertEqual(order.order_line.qty_delivered, 0)

    def test_raising_the_quantity_of_a_confirmed_line_creates_no_delivery_either(self):
        order = self.order()
        order.order_line.product_uom_qty = 5
        self.assertFalse(order.picking_ids)

    def test_a_line_added_to_a_confirmed_order_creates_no_delivery(self):
        order = self.order()
        order.write({'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': 10.0})]})
        self.assertFalse(order.picking_ids)

    def test_a_service_sale_is_unaffected(self):
        service = self.env['product.product'].create({'name': 'Sold service', 'type': 'service', 'list_price': 10.0})
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id,
            'order_line': [Command.create({'product_id': service.id, 'product_uom_qty': 1, 'price_unit': 10.0})],
        })
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.picking_ids)

    def test_with_the_hook_on_confirming_creates_the_delivery(self):
        with self.delivery_enabled():
            order = self.order()
        delivery = order.picking_ids
        self.assertEqual(len(delivery), 1)
        self.assertEqual(delivery.move_ids.product_id, self.product)
        self.assertEqual(delivery.move_ids.product_uom_qty, 2)

    def test_each_line_follows_the_hook_of_its_own_company(self):
        branch = self.in_branch.company
        root_order = self.order()
        branch_order = self.env['sale.order'].with_company(branch).create({
            'partner_id': self.partner.id, 'company_id': branch.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': 2, 'price_unit': 10.0})],
        })
        branch_order.action_confirm()
        lines = root_order.order_line | branch_order.order_line

        def only_branch(settings, company):
            return company == branch

        with patch.object(type(self.env['liwan.inventory.settings']), '_liwan_delivery_pickings_enabled', only_branch):
            lines._action_launch_stock_rule()
        self.assertFalse(root_order.order_line.move_ids)
        self.assertTrue(branch_order.order_line.move_ids)

    def test_a_delivery_beyond_the_stock_leaves_the_delivered_quantity_untouched(self):
        with self.delivery_enabled():
            order = self.order(quantity=4)
        delivery = order.picking_ids
        put_stock(self.env, self.product, delivery.location_id, 1)
        delivery.action_assign()
        delivery.move_ids.quantity = 4
        delivery.move_ids.picked = True
        with self.assertRaises(LiwanAccessRule) as refusal:
            validate(delivery)
        self.assertEqual(refusal.exception.code, 'negative_stock')
        self.env.invalidate_all()
        self.assertEqual(order.order_line.qty_delivered, 0)

    def test_a_delivery_within_the_stock_counts_as_delivered(self):
        with self.delivery_enabled():
            order = self.order(quantity=2)
        delivery = order.picking_ids
        put_stock(self.env, self.product, delivery.location_id, 2)
        delivery.action_assign()
        delivery.move_ids.picked = True
        validate(delivery)
        self.assertEqual(order.order_line.qty_delivered, 2)

    def test_with_deliveries_off_an_invoice_line_reads_no_sale_line_of_its_order(self):
        # `stock_account` asks every posted sale document for its stock moves; sale_stock answers by reading the order lines,
        # which a poster whose Sales visibility hides the order may not do.
        service = self.env['product.product'].create({'name': 'Sold service', 'type': 'service', 'list_price': 10.0})
        lines = self.invoice_lines_of(self.order(product=service))
        with patch.object(SaleStockMoveLine, '_get_sale_stock_move', side_effect=AssertionError('read the sale lines')):
            self.assertFalse(lines._get_stock_moves())

    def test_with_the_hook_on_an_invoice_line_finds_the_delivery_moves_of_its_sale_line(self):
        with self.delivery_enabled():
            order = self.order()
            lines = self.invoice_lines_of(order)
            self.assertTrue(order.order_line.move_ids)
            self.assertEqual(lines._get_stock_moves(), order.order_line.move_ids)
