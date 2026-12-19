# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ORM holds the capabilities per company: no elevation (R7) stands behind these, so a failure is fixed with an ACL row
or a rule, never with ``sudo()``."""
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import LiwanPurchaseCase


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseRecordRules(LiwanPurchaseCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.order = cls.purchase_order()
        cls.branch_order = cls.purchase_order(cls.branch)
        # A LiwanOS product carries no purchase tax (liwan_products_account clears it). Stock's default would give it the
        # root company's tax, which a branch session cannot read under the company fence, and the order service never
        # writes taxes, so the fixture must not carry one either.
        cls.goods = cls.env['product.product'].create({
            'name': 'Rule goods', 'type': 'consu', 'purchase_ok': True, 'standard_price': 5.0, 'liwan_product': True,
            'supplier_taxes_id': [Command.clear()],
        })

    def as_orm(self, user, record):
        return record.with_user(user).with_company(user.company_id)

    def test_every_capability_holder_reads_the_orders_of_its_company_and_nobody_else_does(self):
        for user in (self.reader, self.buyer, self.receiver, self.approver, self.manager):
            with self.subTest(user=user.login):
                self.assertEqual(self.as_orm(user, self.env['purchase.order']).search([('id', '=', self.order.id)]), self.order)
                self.assertEqual(self.as_orm(user, self.env['purchase.order.line']).search_count([('order_id', '=', self.order.id)]), 1)
        self.assertFalse(self.as_orm(self.outsider, self.env['purchase.order']).has_access('read'))
        self.assertFalse(self.as_orm(self.buyer, self.env['purchase.order']).search([('id', '=', self.branch_order.id)]))

    def test_a_reader_changes_nothing(self):
        order = self.as_orm(self.reader, self.order)
        with self.assertRaises(AccessError):
            order.write({'partner_ref': 'x'})
        with self.assertRaises(AccessError):
            order.order_line.write({'price_unit': 99.0})
        with self.assertRaises(AccessError):
            order.unlink()
        with self.assertRaises(AccessError):
            self.as_orm(self.reader, self.env['purchase.order']).create({'partner_id': self.order.partner_id.id})

    def test_a_buyer_writes_creates_and_deletes_in_its_company(self):
        order = self.as_orm(self.buyer, self.order)
        order.write({'partner_ref': 'ref'})
        order.order_line.write({'price_unit': 11.0})
        created = self.as_orm(self.buyer, self.env['purchase.order']).create({'partner_id': self.order.partner_id.id})
        # Stock deletes only a cancelled order.
        created.button_cancel()
        created.unlink()
        self.assertEqual(self.order.partner_ref, 'ref')

    def test_a_receiver_and_an_approver_write_the_order_but_never_create_or_delete_it(self):
        for user in (self.receiver, self.approver):
            with self.subTest(user=user.login):
                order = self.as_orm(user, self.order)
                order.write({'partner_ref': user.login})
                with self.assertRaises(AccessError):
                    order.unlink()
                with self.assertRaises(AccessError):
                    self.as_orm(user, self.env['purchase.order']).create({'partner_id': self.order.partner_id.id})
        with self.assertRaises(AccessError):
            self.as_orm(self.approver, self.order).order_line.write({'price_unit': 99.0})

    def test_a_branch_session_edits_the_lines_of_its_branch_order_and_nothing_of_the_root(self):
        line = self.as_orm(self.branch_buyer, self.branch_order).order_line
        line.write({'product_qty': 5.0, 'price_unit': 12.0})
        self.assertEqual((self.branch_order.order_line.product_qty, self.branch_order.order_line.price_unit), (5.0, 12.0))
        added = self.as_orm(self.branch_buyer, self.env['purchase.order.line']).create({
            'order_id': self.branch_order.id, 'product_id': self.goods.id, 'product_qty': 1.0, 'price_unit': 5.0,
        })
        added.unlink()
        self.assertFalse(self.as_orm(self.branch_buyer, self.env['purchase.order']).search([('id', '=', self.order.id)]))

    def test_the_company_where_the_capability_is_held_decides_for_a_user_of_two_companies(self):
        self.join_branch(self.reader, ['purchase.orders.read', 'purchase.orders.manage'], self.branch)
        # The session company decides what a session may touch (the pin of the API does the same): the reader works in
        # the branch where it buys, and in the root company where it only reads.
        reader = self.reader.with_context(allowed_company_ids=[self.company.id, self.branch.id])
        in_branch = self.branch_order.with_user(reader).with_company(self.branch)
        in_branch.write({'partner_ref': 'branch'})
        self.assertEqual(self.branch_order.partner_ref, 'branch')
        in_root = self.order.with_user(reader).with_company(self.company)
        with self.assertRaises(AccessError):
            in_root.write({'partner_ref': 'root'})

    def test_a_receipts_only_user_validates_the_receipt_of_a_confirmed_order_as_itself(self):
        vendor = self.order.partner_id
        order = self.env['purchase.order'].create({
            'partner_id': vendor.id,
            'order_line': [Command.create({'product_id': self.goods.id, 'product_qty': 4.0, 'price_unit': 5.0})],
        })
        order.button_confirm()
        picking = order.picking_ids
        self.assertEqual(len(picking), 1)
        keeper = self.as_orm(self.receiver, picking)
        self.assertTrue(self.receiver.has_group('stock.group_stock_user'))
        self.assertEqual(keeper.move_ids.product_id, self.goods)
        keeper.move_ids.write({'quantity': 4.0, 'picked': True})
        keeper.with_context(skip_backorder=True).button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(order.order_line.qty_received, 4.0)

    def test_the_vendor_support_account_cannot_write_an_order(self):
        with self.assertRaises(AccessError):
            self.as_orm(self.env.ref('base.user_admin'), self.order).write({'partner_ref': 'x'})
