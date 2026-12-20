# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The product key ``invoice_policy`` (``ordered`` or ``delivered``; stock's ``order`` or ``delivery``) through the product service."""
from odoo import Command
from odoo.tests import tagged

from .common import InventorySalesCase

PRODUCTS = '/api/v1/products'


@tagged('post_install', '-at_install', 'liwan')
class TestProductInvoicePolicy(InventorySalesCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.catalog = cls.custom_user('is_catalog', ['products.read', 'products.manage'])

    def setUp(self):
        super().setUp()
        self.set_delivery('picking', 'delivered')

    def send(self, method, path='', expect=200, **values):
        response = self.api_as(self.catalog, method, PRODUCTS + path, values or None)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def create(self, expect=201, **values):
        return self.send('POST', expect=expect, **{'name': 'Policy goods', 'type': 'goods', **values})

    def patch_product(self, product_id, expect=200, **values):
        return self.send('PATCH', f'/{product_id}', expect=expect, **values)

    def stored(self, product_id):
        return self.env['product.template'].browse(product_id).invoice_policy

    @staticmethod
    def line_of(template):
        return Command.create({'product_id': template.product_variant_id.id, 'product_uom_qty': 4, 'price_unit': 5.0})

    def bill_partly(self, product_id, company=None):
        """A confirmed order line of the product, one of four units invoiced."""
        template = self.env['product.template'].browse(product_id)
        order = self.make_order(None, company, lines=[self.line_of(template)])
        order.action_confirm()
        order.order_line.write({'qty_invoiced': 1.0})
        self.assertEqual(order.order_line.invoice_status, 'to invoice')
        return order

    def test_new_goods_take_the_sales_default(self):
        body = self.create()
        self.assertEqual((body['invoice_policy'], self.stored(body['id'])), ('delivered', 'delivery'))
        self.set_delivery('picking', 'ordered')
        body = self.create()
        self.assertEqual((body['invoice_policy'], self.stored(body['id'])), ('ordered', 'order'))

    def test_a_value_given_on_create_wins_over_the_default(self):
        body = self.create(invoice_policy='ordered')
        self.assertEqual((body['invoice_policy'], self.stored(body['id'])), ('ordered', 'order'))

    def test_the_key_is_read_in_the_list_and_the_detail(self):
        product_id = self.create()['id']
        self.assertEqual(self.send('GET', f'/{product_id}')['invoice_policy'], 'delivered')
        listed = next(row for row in self.send('GET')['items'] if row['id'] == product_id)
        self.assertEqual(listed['invoice_policy'], 'delivered')

    def test_the_policy_is_changed_both_ways_on_a_clean_product(self):
        product_id = self.create()['id']
        self.assertEqual(self.patch_product(product_id, invoice_policy='ordered')['invoice_policy'], 'ordered')
        self.assertEqual(self.stored(product_id), 'order')
        self.assertEqual(self.patch_product(product_id, invoice_policy='delivered')['invoice_policy'], 'delivered')
        self.assertEqual(self.stored(product_id), 'delivery')

    def test_a_value_outside_the_two_is_a_422(self):
        product_id = self.create()['id']
        for value in ('order', 'delivery', 'other', None, 1, [], {}):
            with self.subTest(value=value):
                refused = self.patch_product(product_id, expect=422, invoice_policy=value)
                self.assertEqual((refused['code'], refused['field']), ('invalid', 'invoice_policy'))

    def test_the_key_is_unknown_while_deliveries_are_off(self):
        self.set_delivery('none')
        self.assertNotIn('invoice_policy', self.create())
        refused = self.create(expect=422, invoice_policy='ordered')
        self.assertEqual((refused['code'], refused['field']), ('invalid', 'invoice_policy'))
        self.feature('inventory.enabled', False)
        self.set_delivery('picking', 'delivered')
        self.assertNotIn('invoice_policy', self.create())

    def test_a_service_has_no_policy_to_set(self):
        service = self.create(type='service', name='Policy service')
        self.assertEqual(self.stored(service['id']), 'order')
        refused = self.create(expect=422, type='service', invoice_policy='delivered')
        self.assertEqual((refused['code'], refused['field']), ('invalid', 'invoice_policy'))
        refused = self.patch_product(service['id'], expect=422, invoice_policy='ordered')
        self.assertEqual((refused['code'], refused['field']), ('invalid', 'invoice_policy'))

    def make_goods(self, service_id, **vals):
        """The type write of the service (stock's ``sale_project`` adds keys to it that the product API's guard refuses)."""
        self.env['product.template'].browse(service_id).write({'type': 'consu', **vals})

    def test_a_service_made_goods_takes_the_default(self):
        service_id = self.create(type='service', name='Policy service')['id']
        self.make_goods(service_id)
        self.assertEqual((self.send('GET', f'/{service_id}')['invoice_policy'], self.stored(service_id)), ('delivered', 'delivery'))

    def test_a_service_made_goods_keeps_the_value_written_with_the_type(self):
        service_id = self.create(type='service', name='Policy service')['id']
        self.make_goods(service_id, invoice_policy='order')
        self.assertEqual(self.stored(service_id), 'order')

    def test_a_service_made_goods_while_deliveries_are_off_is_invoiced_on_order(self):
        self.set_delivery('none')
        service_id = self.create(type='service', name='Policy service')['id']
        self.make_goods(service_id)
        self.assertEqual(self.stored(service_id), 'order')

    def test_changing_the_policy_is_refused_while_a_confirmed_line_is_partly_invoiced(self):
        product_id = self.create(invoice_policy='ordered')['id']
        self.bill_partly(product_id)
        refused = self.patch_product(product_id, expect=422, invoice_policy='delivered')
        self.assertEqual((refused['code'], refused['field']), ('policy_in_use', 'invoice_policy'))
        self.assertEqual(self.stored(product_id), 'order')

    def test_the_refusal_counts_the_lines_of_every_branch(self):
        product_id = self.create(invoice_policy='ordered')['id']
        self.bill_partly(product_id, self.branch)
        refused = self.patch_product(product_id, expect=422, invoice_policy='delivered')
        self.assertEqual(refused['code'], 'policy_in_use')

    def test_the_refusal_carries_no_order(self):
        product_id = self.create(invoice_policy='ordered')['id']
        self.bill_partly(product_id)
        refused = self.patch_product(product_id, expect=422, invoice_policy='delivered')
        self.assertNotIn('details', refused)

    def test_the_same_value_passes_while_a_line_is_partly_invoiced(self):
        product_id = self.create(invoice_policy='ordered')['id']
        self.bill_partly(product_id)
        self.assertEqual(self.patch_product(product_id, invoice_policy='ordered')['invoice_policy'], 'ordered')

    def test_a_draft_order_a_cancelled_order_and_a_billed_line_do_not_block(self):
        product_id = self.create(invoice_policy='ordered')['id']
        template = self.env['product.template'].browse(product_id)
        draft = self.make_order(None, None, lines=[self.line_of(template)])
        draft.order_line.write({'qty_invoiced': 1.0})
        cancelled = self.bill_partly(product_id)
        cancelled._action_cancel()
        full = self.bill_partly(product_id)
        full.order_line.write({'qty_invoiced': 4.0})
        self.assertEqual(full.order_line.invoice_status, 'invoiced')
        self.assertEqual(self.patch_product(product_id, invoice_policy='delivered')['invoice_policy'], 'delivered')

    def test_the_refusal_is_the_same_in_both_directions(self):
        """Of 10 ordered, the pair (invoiced, delivered) and whether the delivery is closed: a change is refused when the
        two policies bill the line differently, now or after the rest is delivered."""
        cases = [
            (4.0, 0.0, False, True), (4.0, 4.0, False, True), (4.0, 4.0, True, True), (4.0, 10.0, True, False),
            (10.0, 0.0, False, False), (10.0, 4.0, False, False), (10.0, 4.0, True, True), (10.0, 0.0, True, True),
            (10.0, 10.0, True, False), (10.0, 12.0, False, True), (12.0, 4.0, False, False), (9.999999, 4.0, False, False),
            (0.0, 4.0, False, False), (0.0, 4.0, True, False),
        ]
        for current, other in (('ordered', 'delivered'), ('delivered', 'ordered')):
            for number, (invoiced, delivered, closed, refused) in enumerate(cases):
                with self.subTest(current=current, invoiced=invoiced, delivered=delivered, closed=closed):
                    product_id = self.create(invoice_policy=current, name=f'Policy {current} {number}')['id']
                    template = self.env['product.template'].browse(product_id)
                    # The line sits in a branch the catalog manager reads nothing of.
                    line = Command.create({'product_id': template.product_variant_id.id, 'product_uom_qty': 10, 'price_unit': 5.0})
                    order = self.make_order(None, self.branch, lines=[line])
                    order.action_confirm()
                    if closed:
                        order.picking_ids.action_cancel()
                    order.order_line.write({'qty_invoiced': invoiced, 'qty_delivered': delivered})
                    self.env.flush_all()
                    body = self.patch_product(product_id, expect=422 if refused else 200, invoice_policy=other)
                    self.assertEqual(body.get('code'), 'policy_in_use' if refused else None)

    def test_a_line_without_an_invoice_does_not_block(self):
        product_id = self.create(invoice_policy='ordered')['id']
        template = self.env['product.template'].browse(product_id)
        order = self.make_order(None, None, lines=[self.line_of(template)])
        order.action_confirm()
        self.assertEqual(self.patch_product(product_id, invoice_policy='delivered')['invoice_policy'], 'delivered')

    def test_a_catalog_manager_who_reads_no_order_line_still_gets_the_count(self):
        product_id = self.create(invoice_policy='ordered')['id']
        self.bill_partly(product_id)
        template = self.env['product.template'].browse(product_id).with_user(self.catalog)
        self.assertEqual(template._liwan_count_billing_lines(), 1)
