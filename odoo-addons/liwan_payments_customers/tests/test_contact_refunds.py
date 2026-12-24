# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A refund recorded after the payer left its customer is booked where the payment it gives back was booked."""
from odoo.tests import tagged

from .test_contact_orders import ContactOrdersCase
from odoo.addons.liwan_payments.tests.test_refunds import LiwanRefundCase
from odoo.addons.liwan_payments_customers.models import payment_transaction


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

    def refund_after_move(self, reference):
        order = self.online_order()
        self.service_api._liwan_request_cancel(order)
        payment = self.pay(order, 115.0)
        self.leave()
        return order, payment, reference

    def test_a_refund_whose_source_has_no_recorded_payment_is_stocks(self):
        order, payment, reference = self.refund_after_move('MOVED-R-3')
        payment.payment_id = False
        self.assertEqual(self.record(order, 115.0, reference).payment_id.partner_id, self.new)

    def test_canary_stock_still_books_the_present_customer(self):
        """Fails once stock or ``liwan_payments`` books the refund right: remove the override and its section 9 entry."""
        Override = payment_transaction.PaymentTransaction
        self.patch(Override, '_create_payment', lambda tx, **values: super(Override, tx)._create_payment(**values))
        order, _payment, reference = self.refund_after_move('MOVED-R-4')
        self.assertEqual(self.record(order, 115.0, reference).payment_id.partner_id, self.new)
