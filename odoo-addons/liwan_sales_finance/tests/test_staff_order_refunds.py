# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The refund of a cancelled staff order whose invoices finance made too: its credit notes, and what the ledger holds at the end."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import INVOICES
from .test_gateway_billing import GatewayBillingCase
from odoo.addons.liwan_payments.tests.receipt_common import (
    RECEIPT_LOGGER,
    ReceiptMoves,
)


class StaffRefundCase(ReceiptMoves, GatewayBillingCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.refunder = cls.custom_user('inv_refunder', ['payments.orders.read', 'payments.refund'], company=cls.fin)

    def cancel(self, order):
        order.invalidate_recordset()
        self.env['liwan.sales.service']._liwan_move(order, 'cancel')
        self.assertEqual(order.state, 'cancel')

    def refund(self, order, amount, reference):
        service = self.env['liwan.payments.service'].with_user(self.refunder)
        refunds = self.env['payment.transaction'].browse(service._liwan_record_refund(order, amount, reference).ids)
        self.assertEqual((sum(refunds.mapped('amount')), set(refunds.payment_id.move_id.mapped('state'))), (-amount, {'posted'}))
        return refunds

    def allow_partial_refunds(self):
        self.env['liwan.payments.service']._liwan_set_refund_rules(self.item.product_variant_id, refund_amounts='any')

    def notes(self, order):
        return self.env['account.move'].search([('reversed_entry_id', 'in', order.invoice_ids.ids)])

    def assert_books(self, order, refunds, notes, still_open, cause=False):
        """``order`` ends with ``notes``, ``(total, residual, state, currency)`` each, and with the open receivable items
        ``still_open`` of its payments, refunds and documents, each in its own currency; nothing is due back and ``refunds`` keep
        ``cause``. Another run changes none of it."""
        for _run in range(2):
            self.env.invalidate_all()
            found = self.notes(order)
            self.assertEqual(
                sorted((note.amount_total, note.amount_residual, note.state, note.currency_id.name) for note in found), sorted(notes),
            )
            payments = (order.transaction_ids | order.transaction_ids.child_transaction_ids).payment_id
            items = (payments.move_id | order.invoice_ids | found).line_ids.filtered(
                lambda line: line.account_id.account_type == 'asset_receivable' and line.parent_state == 'posted' and not line.reconciled,
            )
            self.assertEqual(sorted((item.amount_residual_currency, item.currency_id.name) for item in items), sorted(still_open))
            self.assertEqual((order.liwan_refund_due_amount, set(refunds.mapped('liwan_invoice_cause'))), (0.0, {cause}))
            self.finish_due()

    def assert_needs_attention(self, order, refunds, expected):
        refunds.last_state_change = fields.Datetime.now() - timedelta(hours=2)
        self.assertEqual(self.env['liwan.payments.service']._liwan_summary(order)['needs_attention'], expected)


@tagged('post_install', '-at_install', 'liwan')
class TestStaffRefundOfADeposit(StaffRefundCase):
    """Finance posted a down payment of 80; the 100 paid online settled it and made a final invoice of 20 that deducts it."""

    def setUp(self):
        super().setUp()
        self.order = self.staff_order(percent=1.0)
        reference = self.start_checkout(self.order).reference
        self.confirm(self.order)
        deposit = self.invoice_order(self.biller, self.order, {'method': 'amount', 'amount': 80.0})['invoicing']['invoices'][0]
        self.deposit = self.env['account.move'].browse(deposit['id'])
        self.post_invoice(self.deposit.id)
        self.settle(100.0, reference)
        self.order.invalidate_recordset()
        self.final = self.order.invoice_ids - self.deposit
        self.assertEqual(
            [(move.amount_total, move.amount_residual, move.state) for move in self.deposit | self.final],
            [(80.0, 0.0, 'posted'), (20.0, 0.0, 'posted')],
        )

    def test_a_refund_of_the_whole_credits_the_final_then_the_deposit(self):
        self.cancel(self.order)
        refund = self.refund(self.order, 100.0, 'WHOLE-1')
        self.assert_books(self.order, refund, [(20.0, 0.0, 'posted', 'SAR'), (80.0, 0.0, 'posted', 'SAR')], [])
        self.assertEqual(self.notes(self.order).transaction_ids, refund)
        self.assertEqual(refund.payment_id.reconciled_invoice_ids, self.notes(self.order))

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refusal_of_the_last_note_leaves_none_until_it_is_allowed(self):
        refusal = self.refuse('account.move', 'action_post', lambda moves: self.deposit in moves.reversed_entry_id)
        self.cancel(self.order)
        refund = self.refund(self.order, 100.0, 'WHOLE-2')
        self.assert_books(self.order, refund, [], [(100.0, 'SAR')], cause='other')
        refusal['on'] = False
        self.finish_due()
        self.assert_books(self.order, refund, [(20.0, 0.0, 'posted', 'SAR'), (80.0, 0.0, 'posted', 'SAR')], [])

    def test_refunds_in_parts_credit_the_final_before_the_deposit(self):
        self.allow_partial_refunds()
        self.cancel(self.order)
        first = self.refund(self.order, 10.0, 'PART-1')
        self.assertEqual(self.notes(self.order).reversed_entry_id, self.final)
        second = self.refund(self.order, 90.0, 'PART-2')
        self.assert_books(self.order, first | second, [
            (10.0, 0.0, 'posted', 'SAR'), (10.0, 0.0, 'posted', 'SAR'), (80.0, 0.0, 'posted', 'SAR'),
        ], [])

    def test_refunds_in_odd_parts_give_the_whole_deposit_back(self):
        """No part is a round share of the final: its last note takes what is left of each line, the deducted deposit whole."""
        self.allow_partial_refunds()
        self.cancel(self.order)
        refunds = self.env['payment.transaction']
        for number, amount in enumerate((6.67, 6.67, 86.66)):
            refunds |= self.refund(self.order, amount, f'ODD-{number}')
        self.assert_books(self.order, refunds, [
            (6.66, 0.0, 'posted', 'SAR'), (6.67, 0.0, 'posted', 'SAR'), (6.67, 0.0, 'posted', 'SAR'), (80.0, 0.0, 'posted', 'SAR'),
        ], [])
        notes = self.notes(self.order).filtered(lambda note: note.reversed_entry_id == self.final)
        for line in self.final.invoice_line_ids:
            given_back = notes.invoice_line_ids.filtered(lambda copy, line=line: copy.sale_line_ids == line.sale_line_ids)
            self.assertAlmostEqual(sum(given_back.mapped('price_subtotal')), line.price_subtotal)
            self.assertAlmostEqual(sum(given_back.mapped('price_total')), line.price_total)
        self.assertAlmostEqual(sum(notes.mapped('amount_tax')), self.final.amount_tax)

    def test_the_electronic_document_of_a_part_of_the_final_states_the_deposit_whole_or_not_at_all(self):
        """The payable amount is the one the books carry: the first note deducts no deposit, the last one all of it."""
        rest = self.final.browse()
        for amount, prepaid in ((6.67, 0.0), (13.33, 80.0)):
            note = self.final._liwan_reversal(amount, rest)
            note.action_post()
            rest |= note
            document = self.env['account.edi.xml.ubl_21.zatca']._get_invoice_node({'invoice': note})
            totals = {name: float(node['_text']) for name, node in document['cac:LegalMonetaryTotal'].items() if node and node['_text'] is not None}
            tax = float(document['cac:TaxTotal'][0]['cbc:TaxAmount']['_text'])
            self.assertEqual((totals['cbc:PrepaidAmount'], note.amount_total), (prepaid, amount))
            self.assertAlmostEqual(totals['cbc:PayableAmount'], amount)
            self.assertAlmostEqual(totals['cbc:TaxInclusiveAmount'], amount + prepaid)
            self.assertAlmostEqual(totals['cbc:TaxExclusiveAmount'] + tax, totals['cbc:TaxInclusiveAmount'])
            self.assertAlmostEqual(totals['cbc:TaxExclusiveAmount'] * 0.15, tax, delta=0.006)


@tagged('post_install', '-at_install', 'liwan')
class TestStaffRefundBesideAnUnpaidFinal(StaffRefundCase):
    """The deposit of 30 was paid online; finance posted the final of 70, which nobody paid."""

    def setUp(self):
        super().setUp()
        self.order = self.staff_order()
        self.settle(30.0, self.start_checkout(self.order).reference)
        self.deposit = self.order.invoice_ids
        final = self.invoice_order(self.biller, self.order)['invoicing']['invoices'][0]['id']
        self.final = self.env['account.move'].browse(final)
        self.post_invoice(final)

    def said(self, order, text):
        return len(order.message_ids.filtered(lambda message: text in message.body))

    def assert_unpaid_part(self, amount, refunds):
        """One note of ``amount`` credits what nobody paid of the final; it is linked to no refund, and every other note is."""
        notes = self.notes(self.order)
        unpaid = notes.filtered(lambda note: not note.transaction_ids)
        self.assertEqual((unpaid.amount_total, unpaid.reversed_entry_id, unpaid.ref), (amount, self.final, f'Unpaid part of {self.final.name}'))
        self.assertEqual((notes - unpaid).transaction_ids, refunds)

    def test_the_unpaid_final_is_credited_before_the_deposit_that_was_paid(self):
        self.cancel(self.order)
        refund = self.refund(self.order, 30.0, 'UNPAID-1')
        self.assert_books(self.order, refund, [(30.0, 0.0, 'posted', 'SAR'), (70.0, 0.0, 'posted', 'SAR')], [])
        self.assert_unpaid_part(70.0, refund)
        self.assert_needs_attention(self.order, refund, False)
        self.assertEqual((self.said(self.order, 'was never paid'), self.said(self.order, 'review them')), (1, 0))

    def test_the_unpaid_part_of_a_partly_paid_final_is_credited_first(self):
        self.captured(self.order, 20.0)
        self.assertEqual(self.final.amount_residual, 50.0)
        self.cancel(self.order)
        refund = self.refund(self.order, 50.0, 'PARTLY-1')
        self.assert_books(self.order, refund, [
            (20.0, 0.0, 'posted', 'SAR'), (30.0, 0.0, 'posted', 'SAR'), (50.0, 0.0, 'posted', 'SAR'),
        ], [])
        self.assert_unpaid_part(50.0, refund)

    def test_a_partly_paid_final_refunded_in_two_parts(self):
        self.allow_partial_refunds()
        self.captured(self.order, 20.0)
        self.cancel(self.order)
        first = self.refund(self.order, 15.0, 'PARTLY-2')
        self.assertEqual(sorted(self.notes(self.order).mapped('amount_total')), [15.0, 50.0])
        self.assertEqual(self.notes(self.order).reversed_entry_id, self.final)
        second = self.refund(self.order, 35.0, 'PARTLY-3')
        self.assert_books(self.order, first | second, [
            (5.0, 0.0, 'posted', 'SAR'), (15.0, 0.0, 'posted', 'SAR'), (30.0, 0.0, 'posted', 'SAR'), (50.0, 0.0, 'posted', 'SAR'),
        ], [])
        self.assert_unpaid_part(50.0, first | second)
        self.assertEqual(self.said(self.order, 'was never paid'), 1)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refusal_of_the_last_note_leaves_the_unpaid_part_uncredited_too(self):
        refusal = self.refuse('account.move', 'action_post', lambda moves: self.deposit in moves.reversed_entry_id)
        self.cancel(self.order)
        refund = self.refund(self.order, 30.0, 'UNPAID-3')
        self.assert_books(self.order, refund, [], [(30.0, 'SAR'), (70.0, 'SAR')], cause='other')
        self.assertEqual(self.said(self.order, 'was never paid'), 0)
        refusal['on'] = False
        self.finish_due()
        self.assert_books(self.order, refund, [(30.0, 0.0, 'posted', 'SAR'), (70.0, 0.0, 'posted', 'SAR')], [])
        self.assert_unpaid_part(70.0, refund)
        self.assertEqual(self.said(self.order, 'was never paid'), 1)

    @mute_logger(RECEIPT_LOGGER)
    def test_two_refunds_that_wait_together_credit_the_unpaid_part_once(self):
        self.allow_partial_refunds()
        refusal = self.refuse('account.move', 'action_post', lambda moves: 'out_refund' in moves.mapped('move_type'))
        self.cancel(self.order)
        refunds = self.refund(self.order, 10.0, 'BOTH-1') | self.refund(self.order, 20.0, 'BOTH-2')
        self.assert_books(self.order, refunds, [], [(10.0, 'SAR'), (20.0, 'SAR'), (70.0, 'SAR')], cause='other')
        refusal['on'] = False
        self.finish_due()
        self.assert_books(self.order, refunds, [
            (10.0, 0.0, 'posted', 'SAR'), (20.0, 0.0, 'posted', 'SAR'), (70.0, 0.0, 'posted', 'SAR'),
        ], [])
        self.assert_unpaid_part(70.0, refunds)


@tagged('post_install', '-at_install', 'liwan')
class TestStaffRefundInAnotherCurrency(StaffRefundCase):
    """Finance changed the currency of the order's draft invoice before posting it: 1 USD is 4 SAR."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usd = cls.env.ref('base.USD')
        cls.usd.active = True
        cls.env['res.currency.rate'].create({'currency_id': cls.usd.id, 'name': '2026-01-01', 'rate': 0.25, 'company_id': cls.fin.id})

    def repriced_invoice(self, order, currency):
        """The posted invoice of the whole ``order``, whose draft finance changed to ``currency``."""
        invoice = self.invoice_order(self.biller, order)['invoicing']['invoices'][0]
        patched = self.api_as(self.finance_manager, 'PATCH', f"{INVOICES}/{invoice['id']}", {'currency': currency})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.post_invoice(invoice['id'])
        return self.env['account.move'].browse(invoice['id'])

    def usd_order(self):
        pricelist = self.env['product.pricelist'].create({'name': 'USD list', 'currency_id': self.usd.id})
        return self.confirmed(lines=[self.line(self.item, price=60.0)], pricelist_id=pricelist.id)

    def pay_usd(self, order, amount):
        """A payment of ``amount`` USD the gateway captured (its page takes SAR only here)."""
        transaction = self.paymob_transaction(
            amount, sale_order_ids=order.ids, partner_id=order.partner_id.id, currency_id=self.usd.id,
        )
        transaction._set_done()
        transaction._post_process()
        return transaction

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refund_in_riyals_credits_no_invoice_in_dollars(self):
        order = self.staff_order(percent=1.0)
        reference = self.start_checkout(order).reference
        self.confirm(order)
        invoice = self.repriced_invoice(order, 'USD')
        self.settle(100.0, reference)
        self.cancel(order)
        refund = self.refund(order, 100.0, 'CURRENCY-1')
        self.assertEqual((order.invoice_ids, invoice.amount_total, invoice.currency_id), (invoice, 100.0, self.usd))
        self.assert_books(order, refund, [], [(-100.0, 'SAR'), (100.0, 'SAR'), (100.0, 'USD')], cause='other')
        self.assert_needs_attention(order, refund, True)

        # Finance credits the invoice in its own currency: the refund then has nothing to credit and meets its payment.
        invoice._reverse_moves([invoice._liwan_reversal_values()], cancel=True)
        self.finish_due()
        self.assert_books(order, refund, [(100.0, 0.0, 'posted', 'USD')], [])
        self.assert_needs_attention(order, refund, False)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refund_in_dollars_credits_no_invoice_in_riyals(self):
        self.env['ir.config_parameter'].sudo().set_param('sale.automatic_invoice', 'False')
        order = self.usd_order()
        invoice = self.repriced_invoice(order, 'SAR')
        self.pay_usd(order, 60.0)
        self.cancel(order)
        refund = self.refund(order, 60.0, 'CURRENCY-2')
        self.assertEqual((order.currency_id, order.invoice_ids, invoice.amount_total), (self.usd, invoice, 60.0))
        self.assert_books(order, refund, [], [(-60.0, 'USD'), (60.0, 'SAR'), (60.0, 'USD')], cause='other')
        self.assert_needs_attention(order, refund, True)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refund_that_reaches_an_invoice_in_another_currency_makes_no_note_at_all(self):
        """The invoice of 60 SAR bills 15 USD of the order, and the payment made a deposit invoice of the other 45."""
        self.allow_partial_refunds()
        order = self.usd_order()
        self.repriced_invoice(order, 'SAR')
        self.pay_usd(order, 60.0)
        self.assertEqual(
            sorted((move.amount_total, move.amount_residual, move.currency_id.name) for move in order.invoice_ids),
            [(45.0, 0.0, 'USD'), (60.0, 60.0, 'SAR')],
        )
        self.cancel(order)
        first = self.refund(order, 40.0, 'CURRENCY-3')
        self.assertEqual((self.notes(order).amount_total, first.liwan_invoice_cause), (40.0, False))
        second = self.refund(order, 20.0, 'CURRENCY-4')
        self.assert_books(order, second, [(40.0, 0.0, 'posted', 'USD')], [(-15.0, 'USD'), (20.0, 'USD'), (60.0, 'SAR')], cause='other')

    def test_a_credit_note_of_staff_in_another_currency_is_not_matched_with_the_refund(self):
        """The customer paid the invoice in dollars too, so the credit note of finance stays open."""
        order = self.staff_order(percent=1.0)
        reference = self.start_checkout(order).reference
        self.confirm(order)
        invoice = self.repriced_invoice(order, 'USD')
        self.pay_invoice(invoice.id)
        self.settle(100.0, reference)
        self.cancel(order)
        invoice._reverse_moves([invoice._liwan_reversal_values()]).action_post()
        refund = self.refund(order, 100.0, 'CURRENCY-5')
        self.assert_books(order, refund, [(100.0, 100.0, 'posted', 'USD')], [(-100.0, 'USD')])
