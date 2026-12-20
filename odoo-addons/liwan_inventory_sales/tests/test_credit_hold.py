# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Validating an outgoing delivery asks its order's hold; the customer's credit limit is that hold when Finance is there."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import InventorySalesCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inventory.tests.stock_support import (
    make_delivery,
    make_receipt,
    put_stock,
)


@tagged('post_install', '-at_install', 'liwan')
class TestCreditHold(InventorySalesCase):

    def setUp(self):
        super().setUp()
        self.set_delivery('picking', 'ordered')
        self.goods.invoice_policy = 'order'

    def delivery_of(self, order):
        picking = order.picking_ids
        self.assertEqual(len(picking), 1)
        return picking

    def validate(self, picking):
        """Validate ``picking`` whole as the superuser, stock put in its source first."""
        for move in picking.move_ids:
            put_stock(self.env, move.product_id, picking.location_id, move.product_uom_qty)
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.with_context(skip_backorder=True).button_validate()

    def test_validating_a_delivery_asks_the_hold_of_its_order(self):
        order = self.goods_order()
        with patch.object(type(order), '_liwan_delivery_hold', autospec=True) as hold:
            self.validate(self.delivery_of(order))
        hold.assert_called_once()
        self.assertEqual(hold.call_args.args[0], order)
        self.assertEqual(self.delivery_of(order).state, 'done')

    def test_a_hold_refuses_the_validation_and_nothing_moves(self):
        order = self.goods_order()
        picking = self.delivery_of(order)
        refusal = LiwanAccessRule('credit_limit_hold', 'held', status=422)
        with patch.object(type(order), '_liwan_delivery_hold', autospec=True, side_effect=refusal), self.assertRaises(LiwanAccessRule):
            self.validate(picking)
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(order.order_line.qty_delivered, 0)

    def test_a_receipt_and_a_delivery_without_an_order_are_not_asked(self):
        receipt = make_receipt(self.env, self.warehouse, [(self.goods, 3.0)])
        free_delivery = make_delivery(self.env, self.warehouse, [(self.goods, 1.0)])
        put_stock(self.env, self.goods, self.warehouse.lot_stock_id, 1.0)
        free_delivery.action_assign()
        with patch.object(type(self.env['sale.order']), '_liwan_delivery_hold', autospec=True) as hold:
            receipt.with_context(skip_backorder=True).button_validate()
            free_delivery.with_context(skip_backorder=True).button_validate()
        hold.assert_not_called()
        self.assertEqual((receipt.state, free_delivery.state), ('done', 'done'))

    def test_without_a_rule_nothing_holds_the_delivery(self):
        order = self.goods_order()
        self.assertIsNone(order._liwan_delivery_hold())
        self.validate(self.delivery_of(order))
        self.assertEqual(order.order_line.qty_delivered, 2.0)

    def test_a_keeper_without_sales_rights_validates_an_order_that_holds_nothing(self):
        order = self.goods_order()
        picking = self.delivery_of(order)
        for move in picking.move_ids:
            put_stock(self.env, move.product_id, picking.location_id, move.product_uom_qty)
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        try:
            picking.with_user(self.stock_manager).with_context(skip_backorder=True).button_validate()
        except UserError as error:
            self.fail(f'a keeper must not be refused by the hold: {error}')
        self.assertEqual(picking.state, 'done')
