# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A customer put under a company by mistake and detached again: what moves at each step, of every document it had before."""
from odoo import Command
from odoo.tests import tagged

from .test_contact_orders import ADDRESSES, STOCK_TABLES, ContactDeliveriesCase

TABLES = (
    'sale_order', 'sale_order_line', *STOCK_TABLES, 'account_move', 'account_move_line', 'account_payment',
    'account_partial_reconcile',
)
# What any write on a draft or an entry stamps, whatever it writes.
STAMPS = {'is_manually_modified', 'liwan_control_revision'}


def each(records, change):
    """``{id: change}`` for every one of ``records``."""
    return {record.id: change for record in records}


@tagged('post_install', '-at_install', 'liwan')
class TestMistakenCompany(ContactDeliveriesCase):
    """A known limit (liwan_finance README, "A contact that leaves its customer"): stock re-books the journal items and the
    entries of the customer on the company at the join. At the detachment its orders, deliveries and invoices go there too."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'liwan.finance.settings' not in cls.env:
            cls.skipTest(cls, 'liwan_finance, which owns the invoices of a contact that leaves, is not installed')
        cls.customer = cls.erin = cls.parties._liwan_create({'name': 'Erin', 'email': 'erin@example.test'})

    def moves_of(self, **values):
        """``{table: {id: {column: (before, after)}}}`` of writing ``values`` on Erin, without the stamps."""
        before = {table: self.rows(table) for table in TABLES}
        self.erin.write(values)
        self.env.flush_all()
        self.env.invalidate_all()
        moved = {}
        for table, rows in before.items():
            changed = {
                row_id: {column: change for column, change in columns.items() if column not in STAMPS}
                for row_id, columns in self.changes(rows, self.rows(table)).items()
            }
            if changed:
                moved[table] = changed
        return moved

    def test_what_moves_when_a_customer_joins_a_company_and_when_it_is_detached(self):
        erin, company = self.erin, self.new
        self.assertFalse(erin.vat or company.vat)  # stock refuses to join parties of different VAT numbers
        quotation = self.order_of(erin)
        order = self.order_of(
            erin, warehouse_id=self.warehouse.id,
            order_line=[Command.create({'product_id': self.goods.id, 'product_uom_qty': 5})],
        )
        order.action_confirm()
        invoice, draft = self.customer_invoice(), self.customer_invoice(post=False)
        payment = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': erin.id, 'amount': 40.0,
            'journal_id': self.paymob.journal_id.id,
        })
        payment.action_post()
        invoices, orders, entries = invoice | draft, quotation | order, invoice | draft | payment.move_id
        self.assertTrue(payment.move_id and order.picking_ids and order.picking_ids.state != 'done')
        self.assertEqual(entries.line_ids.partner_id, erin)
        self.assertEqual(invoice._liwan_reminder_email(), 'erin@example.test')

        to_company = (erin.id, company.id)
        name, both, company_name = 'Erin', 'New customer, Erin', 'New customer'
        # Stock: the items and headers of every entry, the payment's included. Nothing names the company as customer yet:
        # the invoices, the payment, the orders and the delivery are still addressed to Erin.
        self.assertEqual(self.moves_of(parent_id=company.id), {
            'account_move': each(entries, {'commercial_partner_id': to_company, 'invoice_partner_display_name': (name, both)}),
            'account_move_line': each(entries.line_ids, {'partner_id': to_company}),
        })
        self.assertEqual(invoice._liwan_reminder_email(), 'erin@example.test')

        # LiwanOS: what is still addressed to Erin is addressed to the company. The payment alone still names Erin, while
        # its items stay on the company.
        self.assertEqual(self.moves_of(parent_id=False), {
            'account_move': {
                **each(invoices, {
                    'partner_id': to_company, 'partner_shipping_id': to_company,
                    'invoice_partner_display_name': (both, company_name),
                }),
                payment.move_id.id: {'invoice_partner_display_name': (both, name)},
            },
            'sale_order': each(orders, dict.fromkeys(ADDRESSES, to_company)),
            'sale_order_line': each(orders.order_line, {'order_partner_id': to_company}),
            'stock_picking': each(order.picking_ids, {'partner_id': to_company}),
            'stock_move': each(order.picking_ids.move_ids, {'partner_id': to_company}),
        })
        self.assertEqual((payment.partner_id, payment.move_id.line_ids.partner_id), (erin, company))
        self.assertEqual(invoice._liwan_reminder_email(), 'new@example.test')
