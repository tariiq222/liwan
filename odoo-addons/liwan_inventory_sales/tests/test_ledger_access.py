# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Posting a sales document reads the delivery moves behind its sale lines, whatever the poster reads in Sales."""
from unittest import SkipTest
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import InventorySalesCase
from odoo.addons.liwan_inventory_sales.models.account_move_line import (
    AccountMoveLine,
)
from odoo.addons.liwan_sales.tests.common import SAUDI_VAT

SALES_AGENT = 'liwan_sales.role_sales_agent'
FINANCE_MANAGER = 'liwan_finance.role_finance_manager'
COST = 4.0
QUANTITY = 2.0


@tagged('post_install', '-at_install', 'liwan')
class TestLedgerAccess(InventorySalesCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The bridge depends on no accounting addon: alone with its two sides there is no finance poster and no Saudi chart.
        if cls.env['ir.module.module']._get('liwan_finance').state != 'installed':
            reason = 'liwan_finance is not installed: there is no finance poster'
            raise SkipTest(reason)
        cls.company.write({'currency_id': cls.env.ref('base.SAR').id, 'vat': SAUDI_VAT, 'liwan_vat_registered': True})
        cls.env['account.chart.template'].try_loading('sa', cls.company)
        zatca = cls.env.ref('l10n_sa_edi.edi_sa_zatca')
        cls.env['account.journal'].search([('company_id', '=', cls.company.id)]).edi_format_ids = [Command.unlink(zatca.id)]
        cls.set_visibility('own')
        # The category is set to perpetual valuation directly: the tenant's own setting is not what these tests are about.
        category = cls.env['product.category'].with_company(cls.company).create({'name': 'Ledger goods', 'property_valuation': 'real_time'})
        category.with_company(cls.company).property_cost_method = 'average'
        cls.goods.categ_id = category
        cls.goods.standard_price = COST
        cls.seller = cls._member('ledger_seller', cls.company, SALES_AGENT)
        # A poster who is a salesperson too: Sales shows them their own orders only, never the seller's.
        cls.poster = cls._member('ledger_poster', cls.company, SALES_AGENT)
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.poster.id, 'role_id': cls.env.ref(FINANCE_MANAGER).id, 'company_id': cls.company.id,
        })

    def sold(self, quantity=QUANTITY):
        """A confirmed order of the seller's, made as the superuser (``set_delivery`` decides whether it is delivered)."""
        order = self.make_order(self.seller, self.company, lines=[self.goods_line(quantity)])
        order.partner_id.liwan_party = True
        order.action_confirm()
        return order

    def invoice(self, order):
        """The draft invoice of the order, made as the superuser."""
        invoice = order._create_invoices(final=True)
        self.assertEqual(invoice.invoice_line_ids.sale_line_ids, order.order_line)
        return invoice

    def post_as_poster(self, invoice):
        order = invoice.invoice_line_ids.sale_line_ids.order_id
        self.env.invalidate_all()  # a request of its own: nothing the fixtures read is cached for the poster
        self.assertFalse(self.env['sale.order'].with_user(self.poster).search([('id', '=', order.id)]), 'Sales hides the order')
        invoice.with_user(self.poster).action_post()
        self.assertEqual(invoice.state, 'posted')
        return invoice

    def cogs(self, invoice):
        return invoice.line_ids.filtered(lambda line: line.display_type == 'cogs')

    def assert_cogs(self, invoice, unit_cost):
        lines = self.cogs(invoice)
        self.assertTrue(lines, 'the invoice carries its cost of goods')
        self.assertEqual(sum(abs(line.balance) for line in lines), 2 * unit_cost * QUANTITY)

    def test_a_poster_posts_another_sellers_invoice_with_deliveries_off(self):
        invoice = self.post_as_poster(self.invoice(self.sold()))
        self.assert_cogs(invoice, COST)

    def test_a_poster_posts_another_sellers_invoice_of_a_delivered_order(self):
        self.set_delivery('picking', 'ordered')
        order = self.sold()
        self.deliver(order.picking_ids)
        self.assertEqual(order.order_line.move_ids.state, 'done')
        invoice = self.post_as_poster(self.invoice(order))
        self.assert_cogs(invoice, COST)

    def test_a_done_delivery_still_feeds_the_cost_after_deliveries_are_switched_off(self):
        self.set_delivery('picking', 'ordered')
        order = self.sold()
        self.deliver(order.picking_ids)
        self.set_delivery('none')
        # The done move holds what the goods cost when they left; the product's price today is not that.
        self.goods.standard_price = 3 * COST
        invoice = self.post_as_poster(self.invoice(order))
        self.assert_cogs(invoice, COST)

    def test_a_credit_note_finds_the_cost_booked_on_another_sellers_invoice(self):
        self.set_delivery('picking', 'ordered')
        order = self.sold()
        self.deliver(order.picking_ids)
        invoice = self.post_as_poster(self.invoice(order))
        reversal = self.env['account.move.reversal'].with_context(active_model='account.move', active_ids=invoice.ids).create({
            'journal_id': invoice.journal_id.id,
        })
        credit = self.env['account.move'].browse(reversal.refund_moves()['res_id'])
        self.env.invalidate_all()
        line = credit.invoice_line_ids.with_user(self.poster)
        originals = line._get_lines_from_original_invoice()
        self.assertEqual(originals, self.cogs(invoice).filtered(lambda cogs: cogs.price_unit >= 0))
        self.assertEqual(originals.env.uid, self.poster.id)
        self.assertEqual(line._get_cogs_value(), COST)

    def test_the_cost_already_booked_for_the_sale_line_is_read_whatever_the_poster_sees(self):
        invoice = self.post_as_poster(self.invoice(self.sold()))
        line = invoice.invoice_line_ids
        booked_value, booked_qty = line._get_posted_cogs_value(), line._get_cogs_qty()
        self.assertTrue(booked_value)
        self.assertEqual(line.with_user(self.poster)._get_posted_cogs_value(), booked_value)
        self.assertEqual(line.with_user(self.poster)._get_cogs_qty(), booked_qty)

    def test_the_moves_come_back_in_the_environment_of_the_poster(self):
        self.set_delivery('picking', 'ordered')
        order = self.sold()
        self.deliver(order.picking_ids)
        line = self.invoice(order).invoice_line_ids
        self.env.invalidate_all()
        line = line.with_user(self.poster)
        # What the poster reads first is what every environment finds cached: the ledger reads the relation afresh.
        self.assertFalse(line.sale_line_ids)
        moves = line._get_sale_stock_move()
        self.assertEqual(moves.ids, order.order_line.move_ids.ids)
        self.assertEqual(moves.env.uid, self.poster.id)
        self.assertFalse(moves.env.su)
        self.assertFalse(line._get_lines_from_original_invoice().env.su)

    def test_only_lines_with_a_sale_line_are_read_elevated(self):
        line = self.invoice(self.sold()).invoice_line_ids
        self.env.invalidate_all()
        line = line.with_user(self.poster)
        self.assertEqual(line._liwan_ledger_lines().ids, line.ids)
        self.assertTrue(line._liwan_ledger_lines().env.su)
        line.sudo().sale_line_ids = [Command.clear()]
        self.assertFalse(line._liwan_ledger_lines())
        self.assertFalse(line._get_sale_stock_move())

    def test_without_the_elevated_read_the_poster_finds_no_delivery(self):
        self.set_delivery('picking', 'ordered')
        order = self.sold()
        self.deliver(order.picking_ids)
        line = self.invoice(order).invoice_line_ids
        self.env.invalidate_all()
        line = line.with_user(self.poster)
        with patch.object(AccountMoveLine, '_liwan_ledger_lines', lambda lines: lines):
            try:
                moves = line._get_sale_stock_move()
            except AccessError:
                moves = None
        self.assertFalse(moves)
        self.assertEqual(line._get_sale_stock_move(), order.order_line.move_ids)
