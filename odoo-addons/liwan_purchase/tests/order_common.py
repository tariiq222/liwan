# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Fixtures of the order tests: a vendor, goods and service products of the product service, and the order routes."""
from odoo import Command

from .common import LiwanPurchaseCase

ORDERS = '/api/v1/purchase/orders'
ORDER_KEYS = {
    'id', 'number', 'state', 'vendor', 'currency', 'order_date', 'expected_date', 'vendor_reference', 'amount_untaxed',
    'amount_total', 'receipt_status', 'billing_status', 'note', 'lines', 'receipts', 'approval', 'actions', 'revision',
}
LIST_KEYS = ORDER_KEYS - {'note', 'lines', 'receipts', 'approval', 'actions', 'revision'}
LINE_KEYS = {
    'id', 'product', 'description', 'quantity', 'unit', 'unit_price', 'subtotal', 'received_quantity', 'billed_quantity',
}
ACTION_KEYS = {'edit', 'submit_approval', 'withdraw_approval', 'approve', 'reject', 'confirm', 'cancel', 'receive'}


class LiwanPurchaseOrderCase(LiwanPurchaseCase):
    """The purchase fixture plus a vendor and products every order test builds on."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor = cls.env['liwan.customers.service']._liwan_create({'name': 'Order vendor'})
        cls.goods = cls.product('Order goods', 'consu', cost=5.0)
        cls.goods_two = cls.product('Order goods two', 'consu', cost=7.0)
        cls.service = cls.product('Order service', 'service', cost=20.0)

    @classmethod
    def product(cls, name, kind, cost=1.0, **values):
        """A product of the product service, made as the superuser."""
        return cls.env['product.template'].create({
            'name': name, 'type': kind, 'purchase_ok': True, 'standard_price': cost, 'liwan_product': True, **values,
        })

    @staticmethod
    def line(product, quantity=1.0, **extra):
        return {'product_id': product.id, 'quantity': quantity, **extra}

    def body(self, *lines, **extra):
        return {'vendor_id': self.vendor.id, 'lines': list(lines or [self.line(self.goods, 10.0)]), **extra}

    def create_order(self, user=None, body=None, expect=200):
        response = self.api_as(user or self.buyer, 'POST', ORDERS, body or self.body())
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def act(self, order, action, user=None, expect=200, **extra):
        """POST ``action`` on the order dict read, echoing its revision; the answer's body."""
        body = {'revision': order['revision'], **extra}
        response = self.api_as(user or self.buyer, 'POST', f"{ORDERS}/{order['id']}/{action}", body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def confirmed_order(self, body=None):
        return self.act(self.create_order(body=body), 'confirm')

    def receive(self, order, quantities, user=None, expect=200):
        """Receive ``quantities`` (``{line_id: quantity}``) of the order dict read."""
        lines = [{'line_id': line_id, 'quantity': quantity} for line_id, quantity in quantities.items()]
        return self.act(order, 'receive', user=user or self.receiver, expect=expect, lines=lines)

    def get_order(self, order, user=None):
        response = self.api_as(user or self.buyer, 'GET', f"{ORDERS}/{order['id']}")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def record(self, order):
        return self.env['purchase.order'].browse(order['id'])

    def assert_refused(self, response, status, code, field=None):
        body = response.json()
        self.assertEqual((response.status_code, body['code']), (status, code), response.text)
        if field:
            self.assertEqual(body.get('field'), field, response.text)

    def set_approval(self, mode, threshold=0.0):
        self.settings().write({'order_approval': mode, 'order_threshold': threshold})

    @classmethod
    def combo_product(cls):
        combo = cls.env['product.combo'].create({
            'name': 'Order combo', 'combo_item_ids': [Command.create({'product_id': cls.goods.product_variant_id.id})],
        })
        return cls.env['product.template'].create({
            'name': 'Order combo product', 'type': 'combo', 'combo_ids': [Command.set(combo.ids)], 'liwan_product': True,
        })
