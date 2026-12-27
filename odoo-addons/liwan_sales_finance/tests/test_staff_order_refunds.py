# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The refund of a cancelled staff order whose invoices finance made too: its credit notes, and what the ledger holds at the end."""
from datetime import timedelta

from odoo import Command, fields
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

    def billed(self, order, body=None):
        """The invoice finance posts of ``order``: the final one, or what ``body`` asks."""
        invoice = self.invoice_order(self.biller, order, body)['invoicing']['invoices'][0]['id']
        self.post_invoice(invoice)
        return self.env['account.move'].browse(invoice)

    def credit_in_finance(self, invoice, *lines):
        """The credit note finance makes of ``invoice``, whose lines it replaces with ``lines``, and posts."""
        made = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{invoice.id}/credit-note', {})
        self.assertEqual(made.status_code, 201, made.text)
        patched = self.api_as(self.finance_manager, 'PATCH', f"{INVOICES}/{made.json()['id']}", {'lines': list(lines)})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.post_invoice(made.json()['id'])
        return self.env['account.move'].browse(made.json()['id'])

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
        self.final = self.billed(self.order)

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
        self.assertEqual((self.said(self.order, 'is still open'), self.said(self.order, 'review them')), (1, 0))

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
        self.assertEqual(self.said(self.order, 'is still open'), 1)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refusal_of_the_last_note_leaves_the_unpaid_part_uncredited_too(self):
        refusal = self.refuse('account.move', 'action_post', lambda moves: self.deposit in moves.reversed_entry_id)
        self.cancel(self.order)
        refund = self.refund(self.order, 30.0, 'UNPAID-3')
        self.assert_books(self.order, refund, [], [(30.0, 'SAR'), (70.0, 'SAR')], cause='other')
        self.assertEqual(self.said(self.order, 'is still open'), 0)
        refusal['on'] = False
        self.finish_due()
        self.assert_books(self.order, refund, [(30.0, 0.0, 'posted', 'SAR'), (70.0, 0.0, 'posted', 'SAR')], [])
        self.assert_unpaid_part(70.0, refund)
        self.assertEqual(self.said(self.order, 'is still open'), 1)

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

    def final_paid_without_entry(self):
        """The final is paid on its own link and that payment gets no journal entry, nor does what is recorded until the accounts come
        back: they are returned. The ledger still shows the 70 open."""
        self.patch(type(self.env['account.move']), '_get_invoice_in_payment_state', lambda move: 'in_payment')
        lines = self.paymob.sudo().journal_id.inbound_payment_method_line_ids
        accounts = {line: line.payment_account_id for line in lines}
        lines.payment_account_id = False
        paid = self.paymob_transaction(70.0, invoice_ids=[Command.set(self.final.ids)], partner_id=self.order.partner_id.id)
        paid._set_done()
        paid._post_process()
        self.assertEqual((paid.payment_id.move_id.ids, self.final.amount_residual), ([], 70.0))
        self.cancel(self.order)
        return accounts

    def assert_one_note(self, refund, cause):
        """One posted note of 30, the refund's own, and ``cause`` on the refund; another run changes neither."""
        for _run in range(2):
            self.assertEqual([(note.amount_total, note.state, note.transaction_ids) for note in self.notes(self.order)], [(30.0, 'posted', refund)])
            self.assertEqual(refund.liwan_invoice_cause, cause)
            self.finish_due()

    def test_a_final_paid_on_its_own_link_without_a_journal_entry_is_not_credited_as_unpaid(self):
        """The refund's own note settles part of what the ledger shows open of the final, so the refund stays open and waits with
        ``other`` for staff. Credit of the whole final would settle its payment, which ``liwan_finance`` refuses: no note at all."""
        for line, account in self.final_paid_without_entry().items():
            line.payment_account_id = account
        refund = self.refund(self.order, 30.0, 'LINK-NO-ENTRY')
        self.assert_one_note(refund, 'other')
        self.assertEqual(refund.payment_id._liwan_open_receivables().amount_residual, 30.0)

    def test_a_refund_without_a_journal_entry_beside_such_a_final_is_finished_by_its_note(self):
        self.final_paid_without_entry()
        service = self.env['liwan.payments.service'].with_user(self.refunder)
        refund = self.env['payment.transaction'].browse(service._liwan_record_refund(self.order, 30.0, 'NO-ENTRY-EITHER').ids)
        self.assertEqual((refund.payment_id.amount, refund.payment_id.move_id.ids), (30.0, []))
        self.assert_one_note(refund, False)

    def test_what_a_bank_transfer_may_have_paid_is_not_credited_as_unpaid(self):
        """Finance recorded the 70 of the final and did not match them with it. They stay open beside it for staff to match."""
        payment = self.env['account.payment'].with_company(self.fin).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.order.partner_id.id, 'amount': 70.0,
            'journal_id': self.paymob.sudo().journal_id.id,
        })
        payment.action_post()
        self.assertEqual((payment.move_id.state, self.final.amount_residual), ('posted', 70.0))
        self.cancel(self.order)
        refund = self.refund(self.order, 30.0, 'BANK-UNMATCHED')
        self.assertEqual([(note.amount_total, note.transaction_ids) for note in self.notes(self.order)], [(30.0, refund)])
        self.assertEqual(payment.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').amount_residual, -70.0)

    def test_a_part_of_the_final_that_finance_credited_by_hand_is_not_credited_again(self):
        """Their note names no order line. The last note of the final still gives its deducted deposit back, so the deposit is credited."""
        self.captured(self.order, 70.0)
        self.credit_in_finance(self.final, {'name': 'Price reduction', 'quantity': 1, 'price_unit': 10.0, 'tax_ids': self.vat.ids})
        self.cancel(self.order)
        refunds = self.refund(self.order, 100.0, 'BY-HAND-1')
        self.assert_books(self.order, refunds, [
            (10.0, 0.0, 'posted', 'SAR'), (30.0, 0.0, 'posted', 'SAR'), (60.0, 0.0, 'posted', 'SAR'),
        ], [])
        self.assertAlmostEqual(sum(self.notes(self.order).mapped('amount_tax')), sum((self.deposit | self.final).mapped('amount_tax')))
        rest = self.notes(self.order).filtered(lambda note: note.reversed_entry_id == self.final and note.transaction_ids and len(note.invoice_line_ids) > 1)
        sold = rest.invoice_line_ids.filtered(lambda line: line.display_type == 'product' and not line.is_downpayment)
        self.assertEqual((sold.quantity, sold.price_unit), (0.9, 100.0))

    def test_a_negative_line_finance_wrote_by_hand_is_not_the_deducted_deposit(self):
        self.captured(self.order, 70.0)
        self.credit_in_finance(
            self.final, {'name': 'Price reduction', 'quantity': 1, 'price_unit': 15.0, 'tax_ids': self.vat.ids},
            {'name': 'Correction', 'quantity': 1, 'price_unit': -5.0, 'tax_ids': self.vat.ids},
        )
        self.cancel(self.order)
        refunds = self.refund(self.order, 100.0, 'BY-HAND-2')
        self.assert_books(self.order, refunds, [
            (10.0, 0.0, 'posted', 'SAR'), (30.0, 0.0, 'posted', 'SAR'), (60.0, 0.0, 'posted', 'SAR'),
        ], [])

    def test_a_final_finance_credited_as_its_lines_less_another_is_credited_to_the_end(self):
        """They wrote the 100, the deducted 30 and 20 more they keep as lines of their own: 50 of the sold line are left, and the last note
        of the final gives its deducted deposit back whole."""
        self.captured(self.order, 70.0)
        by_hand = self.credit_in_finance(self.final, *(
            {'name': name, 'quantity': 1, 'price_unit': price, 'tax_ids': self.vat.ids}
            for name, price in (('Sold', 100.0), ('Deposit', -30.0), ('Cancellation fee', -20.0))
        ))
        self.cancel(self.order)
        refunds = self.refund(self.order, 100.0, 'BY-HAND-3')
        self.assert_books(self.order, refunds, [
            (20.0, 0.0, 'posted', 'SAR'), (30.0, 0.0, 'posted', 'SAR'), (50.0, 0.0, 'posted', 'SAR'),
        ], [])
        rest = self.notes(self.order).filtered(lambda note: note.reversed_entry_id == self.final) - by_hand
        self.assertEqual(
            sorted((line.is_downpayment, line.price_total) for line in rest.invoice_line_ids.filtered(lambda line: line.display_type == 'product')),
            [(False, 50.0), (True, -30.0)],
        )
        self.assertAlmostEqual(sum(self.notes(self.order).mapped('amount_tax')), sum((self.deposit | self.final).mapped('amount_tax')))


@tagged('post_install', '-at_install', 'liwan')
class TestStaffRefundOfAPaidInvoice(StaffRefundCase):

    def test_a_note_of_finance_less_a_negative_line_leaves_the_rest_of_the_line(self):
        order = self.confirm(self.staff_order(percent=1.0))
        invoice = self.billed(order)
        self.captured(order, 100.0)
        self.assertEqual((invoice.amount_total, invoice.amount_residual), (100.0, 0.0))
        by_hand = self.credit_in_finance(
            invoice, {'name': invoice.invoice_line_ids.name, 'quantity': 1, 'price_unit': 100.0, 'tax_ids': self.vat.ids},
            {'name': 'Cancellation fee', 'quantity': 1, 'price_unit': -40.0, 'tax_ids': self.vat.ids},
        )
        self.cancel(order)
        refund = self.refund(order, 100.0, 'LESS-1')
        self.assert_books(order, refund, [(40.0, 0.0, 'posted', 'SAR'), (60.0, 0.0, 'posted', 'SAR')], [])
        rest = self.notes(order) - by_hand
        # 13.04 less the 7.83 of their note leave 5.21 of VAT, a cent less than 40 hold: 0.4 x 100.00 would state a charge of that cent.
        self.assertEqual((rest.amount_tax, rest.invoice_line_ids.quantity, rest.invoice_line_ids.price_unit), (5.21, 0.4, 100.02))
        self.assert_no_line_allowance(rest)

    def assert_no_line_allowance(self, note):
        document = self.env['account.edi.xml.ubl_21.zatca']._get_invoice_node({'invoice': note})
        self.assertEqual([line['cac:AllowanceCharge'] for line in document['cac:InvoiceLine']], [[]] * len(note.invoice_line_ids))

    def test_the_electronic_document_of_a_partial_note_states_no_discount(self):
        self.allow_partial_refunds()
        for amount in (35.0, 60.0, 85.0):
            with self.subTest(amount=amount):
                order = self.confirm(self.staff_order(percent=1.0))
                self.billed(order)
                self.captured(order, 100.0)
                self.cancel(order)
                self.refund(order, amount, f'PART-OF-A-LINE-{amount}')
                note = self.notes(order)
                self.assertEqual((note.amount_total, note.state), (amount, 'posted'))
                self.assert_no_line_allowance(note)


@tagged('post_install', '-at_install', 'liwan')
class TestStaffRefundOfTwoRates(StaffRefundCase):

    def test_the_vat_finance_credited_by_hand_is_not_credited_again(self):
        """50 at 15% and 50 without VAT: finance credited the first line, so the refund credits the second alone."""
        order = self.make_order(self.biller, self.fin, lines=[
            self.line(self.item, 1, 57.5), self.line(self.free_item, 1, 50.0, tax_ids=[Command.clear()]),
        ])
        order.partner_id.email = 'gateway_buyer@example.test'
        order.write({'require_payment': True, 'prepayment_percent': 1.0})
        self.set_answer('none', False)
        self.send_via_api(self.biller, order.id)
        self.settle(107.5, self.start_checkout(order).reference)
        invoice = order.invoice_ids
        self.assertEqual((invoice.amount_total, invoice.amount_tax, invoice.amount_residual), (107.5, 7.5, 0.0))
        taxed, free = invoice.invoice_line_ids.sorted('id')
        self.credit_in_finance(invoice, {'name': taxed.name, 'quantity': 1, 'price_unit': 57.5, 'tax_ids': self.vat.ids})
        self.cancel(order)
        refund = self.refund(order, 107.5, 'RATES-1')
        self.assert_books(order, refund, [(50.0, 0.0, 'posted', 'SAR'), (57.5, 0.0, 'posted', 'SAR')], [])
        rest = self.notes(order).filtered('transaction_ids').sorted('id')[-1:]
        self.assertEqual((rest.amount_tax, rest.invoice_line_ids.sale_line_ids), (0.0, free.sale_line_ids))


@tagged('post_install', '-at_install', 'liwan')
class TestStaffRefundOverAnUnpaidDeposit(StaffRefundCase):

    def test_an_invoice_that_also_bills_a_confirmed_order_gives_no_unpaid_part(self):
        """Two orders of 100 on one invoice, which the product never makes: 60 are paid on one, which is cancelled and gives them back."""
        one, two = self.confirm(self.staff_order()), self.confirm(self.staff_order())
        two.partner_id = two.partner_invoice_id = one.partner_id
        both = (one | two)._create_invoices(final=True)
        both.action_post()
        self.captured(one, 60.0)
        self.assertEqual((both.amount_total, both.amount_residual, both.invoice_line_ids.sale_line_ids.order_id), (200.0, 140.0, one | two))
        self.cancel(one)
        refund = self.refund(one, 60.0, 'SHARED-1')
        self.assertEqual([(note.amount_total, note.transaction_ids) for note in self.notes(one)], [(60.0, refund)])
        self.assertEqual((both.amount_residual, two.state), (80.0, 'sale'))

    def test_the_unpaid_deposit_waits_for_the_last_note_of_the_final_that_deducts_it(self):
        """The final of 70 is paid, the deposit of 30 it deducts is not, and the 70 go back in two parts."""
        order = self.confirm(self.staff_order())
        self.allow_partial_refunds()
        deposit = self.billed(order, {'method': 'amount', 'amount': 30.0})
        final = self.billed(order)
        self.captured(order, 70.0)
        items = (deposit | final | order.transaction_ids.payment_id.move_id).line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable',
        )
        items.remove_move_reconcile()
        items.filtered(lambda line: line.move_id != deposit).reconcile()
        self.assertEqual((deposit.amount_residual, final.amount_total, final.amount_residual), (30.0, 70.0, 0.0))
        self.cancel(order)
        first = self.refund(order, 20.0, 'OVER-DEPOSIT-1')
        self.assertEqual((self.notes(order).amount_total, self.notes(order).reversed_entry_id), (20.0, final))
        self.assertEqual((deposit.amount_residual, first.liwan_invoice_cause), (30.0, False))
        second = self.refund(order, 50.0, 'OVER-DEPOSIT-2')
        self.assert_books(order, first | second, [
            (20.0, 0.0, 'posted', 'SAR'), (30.0, 0.0, 'posted', 'SAR'), (50.0, 0.0, 'posted', 'SAR'),
        ], [])
        self.assertEqual(self.notes(order).filtered(lambda note: not note.transaction_ids).reversed_entry_id, deposit)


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

    def test_an_unpaid_deposit_in_dollars_does_not_hold_the_refund_of_the_final_back(self):
        order = self.confirm(self.staff_order())
        deposit = self.invoice_order(self.biller, order, {'method': 'amount', 'amount': 30.0})['invoicing']['invoices'][0]['id']
        patched = self.api_as(self.finance_manager, 'PATCH', f'{INVOICES}/{deposit}', {'currency': 'USD'})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.post_invoice(deposit)
        final = self.billed(order)
        self.captured(order, 70.0)
        self.assertEqual((final.amount_total, final.amount_residual, final.currency_id.name), (70.0, 0.0, 'SAR'))
        self.cancel(order)
        refund = self.refund(order, 70.0, 'CURRENCY-6')
        self.assert_books(order, refund, [(70.0, 0.0, 'posted', 'SAR')], [(30.0, 'USD')])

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
