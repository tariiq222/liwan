# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Switching the delivery mode: what stays, what is created and when turning deliveries off is refused."""
from odoo import Command
from odoo.tests import tagged

from .common import InventorySalesCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inventory.tests.stock_support import put_stock, validate


@tagged('post_install', '-at_install', 'liwan')
class TestDeliverySwitch(InventorySalesCase):

    def turn_off(self, expect=200):
        response = self.api_as(self.owner, 'PATCH', '/api/v1/sales/settings', {
            'revision': self.settings().revision, 'delivery_mode': 'none', 'goods_invoice_policy_default': 'ordered',
        })
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def test_turning_deliveries_on_leaves_confirmed_orders_without_deliveries(self):
        order = self.goods_order()
        self.patch_settings(self.owner, delivery_mode='picking', goods_invoice_policy_default='delivered')
        self.assertFalse(order.picking_ids)
        self.assertEqual(self.settings()._liwan_effective_delivery_mode(), 'picking')

    def test_an_order_confirmed_after_the_switch_is_delivered(self):
        self.patch_settings(self.owner, delivery_mode='picking', goods_invoice_policy_default='delivered')
        order = self.goods_order()
        self.assertEqual(len(order.picking_ids), 1)
        self.assertEqual(order.picking_ids.move_ids.product_uom_qty, 2)

    def test_an_open_delivery_refuses_turning_deliveries_off_and_lists_it(self):
        self.set_delivery('picking')
        order = self.goods_order()
        refused = self.turn_off(expect=422)
        self.assertEqual((refused['code'], refused['field']), ('open_deliveries', 'delivery_mode'))
        self.assertEqual(refused['details']['hidden'], 0)
        self.assertEqual(
            [item['picking'] for item in refused['details']['items']], [{'id': order.picking_ids.id, 'name': order.picking_ids.name}],
        )
        self.assertEqual(self.settings().delivery_mode, 'picking')

    def test_a_delivery_of_a_branch_the_caller_does_not_read_is_only_counted(self):
        self.set_delivery('picking')
        self.goods_order(self.branch)
        refused = self.turn_off(expect=422)
        self.assertEqual((refused['code'], refused['details']), ('open_deliveries', {'items': [], 'hidden': 1}))

    def test_a_validated_or_cancelled_delivery_no_longer_holds_the_switch(self):
        self.set_delivery('picking')
        done, cancelled = self.goods_order(), self.goods_order()
        self.deliver(done.picking_ids)
        self.turn_off(expect=422)
        cancelled.picking_ids.action_cancel()
        body = self.turn_off()
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('none', 'ordered'))
        # The delivered quantity of the validated delivery survives the switch.
        self.assertEqual(done.order_line.qty_delivered, 2)

    def test_goods_invoiced_on_delivery_refuse_turning_deliveries_off(self):
        self.set_delivery('picking')
        self.goods.product_tmpl_id.invoice_policy = 'delivery'
        refused = self.turn_off(expect=422)
        self.assertEqual((refused['code'], refused['field'], refused['details']), ('delivered_products_exist', 'delivery_mode', {'count': 1}))
        self.goods.product_tmpl_id.active = False
        self.turn_off(expect=422)
        self.goods.product_tmpl_id.invoice_policy = 'order'
        self.assertEqual(self.turn_off()['delivery_mode'], 'none')

    def test_goods_of_a_branch_the_caller_does_not_read_refuse_it_too(self):
        self.set_delivery('picking')
        self.env['product.template'].create({
            'name': 'Branch goods', 'type': 'consu', 'invoice_policy': 'delivery', 'company_id': self.branch.id,
        })
        refused = self.turn_off(expect=422)
        self.assertEqual((refused['code'], refused['details']), ('delivered_products_exist', {'count': 1}))

    def test_a_service_does_not_count_as_goods_invoiced_on_delivery(self):
        self.set_delivery('picking')
        self.assertEqual(self.product.type, 'service')
        self.assertEqual(self.turn_off()['delivery_mode'], 'none')

    def test_after_the_downgrade_of_inventory_new_orders_create_no_delivery_and_old_ones_keep_theirs(self):
        self.set_delivery('picking')
        before = self.goods_order()
        self.feature('inventory.enabled', False)
        after = self.goods_order()
        self.assertEqual(len(before.picking_ids), 1)
        self.assertFalse(after.picking_ids)
        self.assertEqual(self.settings().delivery_mode, 'picking')

    def test_a_service_sale_creates_no_delivery_in_picking_mode(self):
        self.set_delivery('picking')
        order = self.make_order(None, self.company, lines=[Command.create({'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': 50.0})])
        order.action_confirm()
        self.assertFalse(order.picking_ids)

    def test_a_delivery_beyond_the_stock_leaves_the_order_untouched(self):
        """The I1 guard holds at the delivery of a sale too: the refusal names ``negative_stock`` and the order,
        its delivered quantity and its invoicing stay as they were."""
        self.set_delivery('picking')
        order = self.goods_order(quantity=4)
        picking = order.picking_ids
        put_stock(self.env, self.goods, picking.location_id, 1)
        picking.action_assign()
        picking.move_ids.quantity = 4
        picking.move_ids.picked = True
        with self.assertRaises(LiwanAccessRule) as refusal:
            validate(picking)
        self.assertEqual(refusal.exception.code, 'negative_stock')
        self.env.invalidate_all()
        self.assertEqual((order.state, order.order_line.qty_delivered, order.invoice_status), ('sale', 0.0, 'to invoice'))
