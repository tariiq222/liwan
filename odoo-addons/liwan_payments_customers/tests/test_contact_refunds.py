# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A payment or a refund recorded after the payer left its customer is booked on the customer it settles or gives back for."""
from odoo import Command
from odoo.tests import tagged

from .test_contact_orders import ContactOrdersCase
from odoo.addons.liwan_payments.tests.test_refunds import LiwanRefundCase


@tagged('post_install', '-at_install', 'liwan')
class TestContactRefunds(ContactOrdersCase, LiwanRefundCase):

    def record(self, order, amount, reference):
        """The refund transaction staff record, in the superuser environment."""
        return super().record(order, amount, reference).with_env(self.env)

    def assert_booked_on_old(self, order, refund):
        """The payment and its refund are both on the former customer, which owes and is owed nothing; the new customer has
        no entry at all."""
        self.assertEqual(refund.partner_id, self.contact)
        self.assertEqual((order.transaction_ids.payment_id | refund.payment_id).partner_id, self.old)
        self.assertEqual((refund.payment_id.payment_type, refund.payment_id.amount), ('outbound', -refund.amount))
        self.env.flush_all()
        items = self.env['account.move.line'].search([('parent_state', '=', 'posted')])
        self.assertFalse(items.filtered(lambda item: item.partner_id.commercial_partner_id == self.new))
        owed = items.filtered(lambda item: item.partner_id == self.old and item.account_id.account_type == 'asset_receivable')
        self.assertTrue(owed)
        self.assertEqual(sum(owed.mapped('balance')), 0.0)
        return owed

    def test_a_refund_with_a_credit_note_settles_the_former_customer(self):
        if 'liwan.finance.settings' not in self.env:
            self.skipTest('liwan_finance, which keeps the invoice with the former customer, is not installed')
        order = self.paid_order()
        self.assertEqual(order.invoice_ids.commercial_partner_id, self.old)
        self.leave()
        self.cancel_by_customer(order)
        refund = self.record(order, 115.0, 'MOVED-R-1')
        note = self.credit_notes(order)
        self.assertEqual((note.commercial_partner_id, note.state, note.amount_residual), (self.old, 'posted', 0.0))
        owed = self.assert_booked_on_old(order, refund)
        self.assertTrue(all(owed.mapped('reconciled')))
        self.assertEqual(
            note.line_ids.filtered(lambda item: item.account_id.account_type == 'asset_receivable').full_reconcile_id,
            refund.payment_id.move_id.line_ids.full_reconcile_id,
        )

    def test_a_refund_without_a_credit_note_settles_the_former_customer(self):
        order = self.online_order()
        self.service_api._liwan_request_cancel(order)
        self.pay(order, 115.0)
        self.leave()
        refund = self.record(order, 115.0, 'MOVED-R-2')
        self.assertFalse(self.credit_notes(order))
        self.assert_booked_on_old(order, refund)

    def confirmed_after_move(self, orders):
        """The payment of ``orders``, none invoiced, that the contact started before it left and the gateway confirms after."""
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'False')
        amount = sum(orders.mapped('amount_total'))
        payment = self.paymob_transaction(amount, sale_order_ids=[Command.set(orders.ids)])
        self.leave()
        payment._process('paymob', self.paymob_notification(payment, round(amount * 100)))
        payment._post_process()
        self.assertFalse(orders.invoice_ids)
        self.assertEqual((payment.partner_id, self.contact.commercial_partner_id), (self.contact, self.new))
        return payment

    def on_statements(self):
        """The payments the statement portal lists for the former and for the new customer."""
        return tuple(
            self.service_api._liwan_statement_payments(self.statement_link(customer)[0], None, 0)[0]
            for customer in (self.old, self.new)
        )

    def test_a_payment_confirmed_after_the_move_and_its_refund_are_the_former_customers(self):
        order, nothing = self.online_order(), self.env['account.payment']
        paid = self.confirmed_after_move(order).payment_id
        self.assertEqual((order.partner_id, order.state), (self.old, 'sale'))
        self.assertEqual((paid.partner_id, paid.move_id.partner_id, paid.move_id.line_ids.partner_id), (self.old,) * 3)
        self.assertEqual(self.on_statements(), (paid, nothing))
        self.service_api._liwan_request_cancel(order)
        refund = self.record(order, 115.0, 'LATE-R-1')
        self.assert_booked_on_old(order, refund)
        self.assertEqual(self.on_statements(), (paid | refund.payment_id, nothing))

    def test_a_payment_of_two_customers_orders_is_stocks(self):
        other = self.service_api._liwan_new_order(self.env.company, self.elsewhere)
        self.service_api._liwan_add_line(other, self.service)
        orders = self.online_order() | self.env['sale.order'].browse(other.id)
        payment = self.confirmed_after_move(orders)
        self.assertEqual(orders.partner_id, self.old | self.elsewhere)
        self.assertEqual(payment.payment_id.partner_id, self.new)

    def refund_after_move(self, reference):
        order = self.online_order()
        self.service_api._liwan_request_cancel(order)
        payment = self.pay(order, 115.0)
        self.leave()
        return order, payment, reference

    def test_a_refund_follows_the_receivable_of_a_payer_that_joined_a_company(self):
        """The payer paid as a customer of its own; stock moved the items of its payment to the company it joined, not the
        payment. Leaving that company again moves neither. Only data written before the refusal holds it."""
        for detached in (False, True):
            with self.subTest(detached=detached), self.env.cr.savepoint() as savepoint:
                self.leave(parent_id=False)
                with self.join_before_the_refusal():
                    order, payment, reference = self.refund_after_move(f'JOINED-R-{detached}')
                paid = payment.payment_id
                self.assertEqual((paid.partner_id, paid.move_id.line_ids.partner_id), (self.contact, self.new))
                if detached:
                    self.leave(parent_id=False)
                refund = self.record(order, 115.0, reference).payment_id
                items = (paid | refund).move_id.line_ids
                self.assertEqual((refund.partner_id, items.partner_id), (self.new, self.new))
                owed = items.filtered(lambda item: item.account_id.account_type == 'asset_receivable')
                self.assertEqual((len(owed), sum(owed.mapped('balance'))), (2, 0.0))
                savepoint.rollback()
                self.env.invalidate_all()

    def test_a_refund_of_a_payment_without_an_entry_is_booked_on_the_company_of_its_customer(self):
        self.leave(parent_id=False)
        with self.join_before_the_refusal():
            order, payment, reference = self.refund_after_move('JOINED-R-NO-ENTRY')
        # Community posts an entry with every payment, and the ORM refuses to unlink it from one.
        self.env.cr.execute('UPDATE account_payment SET move_id = NULL WHERE id = %s', [payment.payment_id.id])
        self.env.invalidate_all()
        self.assertEqual((payment.payment_id.partner_id, payment.payment_id.move_id.ids), (self.contact, []))
        self.assertEqual(self.record(order, 115.0, reference).payment_id.partner_id, self.new)

    def test_a_refund_whose_source_has_no_recorded_payment_is_the_customers_of_its_order(self):
        order, payment, reference = self.refund_after_move('MOVED-R-3')
        payment.payment_id = False
        self.assertEqual(self.record(order, 115.0, reference).payment_id.partner_id, self.old)
