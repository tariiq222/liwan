# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hourly run finishes a refund whose credit note was refused, in one line with the receipts, and staff see it until then."""
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import LockError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .receipt_common import LOGGER, RECEIPT_LOGGER
from .test_receipt_always_recorded import (
    TestFinishOnRealCursors,
    TestReceiptAlwaysRecorded,
)
from .test_refunds import TestRefundAlwaysRecorded

FINISH_LOGGER = 'odoo.addons.liwan_payments.models.order_finish'


@tagged('post_install', '-at_install', 'liwan')
class TestRefundRetry(TestRefundAlwaysRecorded):

    cron_runs = TestReceiptAlwaysRecorded.cron_runs
    refund_on_another_account = TestReceiptAlwaysRecorded.refund_on_another_account

    def assert_credited_once(self, order, refunds, amount):
        """``refunds`` are recorded, credited for ``amount`` by one posted note and matched: nothing is left open."""
        note = self.credit_notes(order)
        self.assertEqual((len(note), note.state, note.amount_total, note.transaction_ids), (1, 'posted', amount, refunds))
        self.assertIn(note.reversed_entry_id.name, note.ref)
        if 'l10n_sa_reason' in note._fields:
            self.assertEqual(note.l10n_sa_reason, 'BR-KSA-17-reason-1')
        self.assertEqual((set(refunds.mapped('is_post_processed')), set(refunds.mapped('liwan_invoice_cause'))), ({True}, {False}))
        self.assertEqual((self.still_open(order), order.liwan_refund_due_amount), ([], 0.0))

    @mute_logger(RECEIPT_LOGGER)
    def test_the_run_credits_a_waiting_refund_once_it_may(self):
        order = self.cancelled(115.0)
        refusal = self.refuse_notes()
        refund = self.refund(order, 115.0, 'RETRY-1')
        for _run in range(2):
            self.finish_due()
            self.assert_waits(order, refund, 115.0)
        refusal['on'] = False
        for _run in range(2):
            self.finish_due()
            self.assert_credited_once(order, refund, 115.0)

    @mute_logger(RECEIPT_LOGGER)
    def test_the_run_finishes_a_refund_over_two_payments_as_one(self):
        order = self.cancelled(50.0, 65.0)
        refusal = self.refuse_notes()
        refunds = self.refund(order, 115.0, 'RETRY-2')
        self.assertEqual(len(refunds), 2)
        self.finish_due()
        self.assert_waits(order, refunds, 115.0)
        refusal['on'] = False
        self.finish_due()
        notes = self.credit_notes(order)
        self.assertEqual((sum(notes.mapped('amount_total')), set(refunds.mapped('liwan_invoice_cause'))), (115.0, {False}))
        self.assertEqual(self.still_open(order), [])
        self.finish_due()
        self.assertEqual(self.credit_notes(order), notes)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_refunds_that_only_fail_wait_in_line_with_receipts_and_let_the_run_end(self):
        orders = [self.cancelled(115.0) for _ in range(3)]
        refusal = self.refuse_invoices()
        refunds = [self.refund(order, 115.0, f'LINE-{order.id}') for order in orders]
        receipts = [self.captured(self.online_order(), 115.0) for _ in range(2)]
        line = [refunds[2], receipts[1], refunds[0], receipts[0], refunds[1]]
        for hours, tx in zip(range(6, 1, -1), line, strict=True):
            tx.liwan_invoice_tried_at = fields.Datetime.now() - timedelta(hours=hours)
        self.assertEqual(self.cron_runs(budget=2), (3, 0, [tx.id for tx in line]))
        self.assertEqual(self.cron_runs(budget=2), (1, 0, []), 'tried a moment ago: the next hour tries them')

        refusal['on'] = False
        for order, refund in zip(orders, refunds, strict=True):
            refund.liwan_invoice_tried_at = fields.Datetime.now() - timedelta(days=3)
            self.finish_due()
            self.assert_credited_once(order, refund, 115.0)

    def test_a_refund_without_its_entry_is_recorded_on_the_account_of_its_payment_and_finished(self):
        order = self.cancelled(115.0)
        tx = order.transaction_ids
        refund = self.gateway_refund(tx, 115.0, recorded=False)
        with self.another_receivable(self.customer):
            self.finish_due()
        self.assertEqual(refund.payment_id.destination_account_id, tx.payment_id.destination_account_id)
        self.assert_credited_once(order, refund, 115.0)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refund_the_run_recorded_waits_too_when_its_credit_note_is_refused(self):
        order = self.cancelled(115.0)
        refusal = self.refuse_notes()
        refund = self.gateway_refund(order.transaction_ids, 115.0, recorded=False)
        self.finish_due()
        self.assert_waits(order, refund, 115.0)
        refusal['on'] = False
        self.finish_due()
        self.assert_credited_once(order, refund, 115.0)

    # ---- a credit note that staff draft, reset or take away ----

    def books(self, order, refunds):
        """What the ledger holds of ``order`` and what waits: notes, open items, causes, and what staff see."""
        self.env.invalidate_all()
        self.age(refunds, hours=2)
        return (
            sorted((note.state, note.amount_total) for note in self.credit_notes(order)), self.still_open(order),
            order.liwan_refund_due_amount, set(refunds.mapped('liwan_invoice_cause')),
            self.service_api._liwan_summary(order)['needs_attention'],
        )

    def assert_settles(self, order, refunds, notes, still_open=(), cause=False):
        """The next run leaves ``order`` with ``notes`` and ``refunds`` with ``cause``; two more change nothing."""
        for _run in range(3):
            self.finish_due()
            self.assertEqual(self.books(order, refunds), (sorted(notes), list(still_open), 0.0, {cause}, bool(cause)))
        # A finished refund is not searched for again.
        self.assertFalse(refunds & self.service_api._liwan_lost_refunds())

    def credited(self, by_staff, reference):
        """``(order, refund, note)`` of a whole refund whose one note the flow made, or staff while the refund waited."""
        order = self.cancelled(115.0)
        refusal = self.refuse_notes()
        refusal['on'] = by_staff
        refund = self.refund(order, 115.0, reference)
        refusal['on'] = False
        if by_staff:
            self.staff_note(order.invoice_ids, 115.0)
        self.assert_settles(order, refund, [('posted', 115.0)])
        note = self.credit_notes(order)
        self.assertEqual(refund.invoice_ids, note)
        return order, refund, note

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refund_waits_again_while_its_note_is_a_draft_and_gets_one_new_note_once_it_is_gone(self):
        for by_staff in (False, True):
            for end in ('action_post', 'button_cancel', 'unlink'):
                with self.subTest(by_staff=by_staff, end=end):
                    order, refund, note = self.credited(by_staff, f'RESET-{by_staff}-{end}')
                    note.button_draft()
                    self.assert_settles(order, refund, [('draft', 115.0)], cause='other')
                    getattr(note, end)()
                    cancelled = [('cancel', 115.0)] if end == 'button_cancel' else []
                    self.assert_settles(order, refund, [*cancelled, ('posted', 115.0)])

    @mute_logger(RECEIPT_LOGGER)
    def test_a_note_taken_away_between_two_runs_is_made_again_by_the_next(self):
        for end in ('button_cancel', 'unlink'):
            with self.subTest(end=end):
                order, refund, note = self.credited(False, f'GONE-{end}')
                note.button_draft()
                getattr(note, end)()
                cancelled = [('cancel', 115.0)] if end == 'button_cancel' else []
                self.assertEqual(self.books(order, refund), (sorted([*cancelled]), [115.0], 0.0, {False}, False))
                self.assert_settles(order, refund, [*cancelled, ('posted', 115.0)])

    @mute_logger(RECEIPT_LOGGER)
    def test_a_reset_note_that_staff_lower_is_completed(self):
        order, refund, note = self.credited(False, 'LOWER-1')
        note.button_draft()
        note.invoice_line_ids.filtered(lambda line: line.display_type == 'product').price_unit = 100.0
        note.action_post()
        self.assert_settles(order, refund, [('posted', 15.0), ('posted', 100.0)])

    @mute_logger(RECEIPT_LOGGER)
    def test_a_reset_note_that_staff_lower_by_a_cent_is_still_the_note_of_the_refund(self):
        order, refund, note = self.credited(False, 'CENT-1')
        note.button_draft()
        note.invoice_line_ids.filtered(lambda line: line.display_type == 'product').price_unit = 114.99
        note.action_post()
        self.assert_settles(order, refund, [('posted', 114.99)], [0.01], cause='other')
        self.assertEqual(refund.payment_id._liwan_open_receivables().mapped('amount_residual'), [0.01])

    @mute_logger(RECEIPT_LOGGER)
    def test_nothing_is_posted_beside_a_draft_note_of_staff(self):
        for end in ('action_post', 'unlink'):
            with self.subTest(end=end):
                order = self.cancelled(115.0)
                invoice = order.invoice_ids
                draft = invoice._reverse_moves([invoice._liwan_reversal_values()])
                refund = self.refund(order, 115.0, f'DRAFT-{end}')
                self.assert_settles(order, refund, [('draft', 115.0)], [115.0], cause='other')
                self.assertFalse(draft.transaction_ids)
                getattr(draft, end)()
                self.assert_settles(order, refund, [('posted', 115.0)])

    @mute_logger(RECEIPT_LOGGER)
    def test_a_later_refund_waits_beside_the_reset_note_of_an_earlier_one(self):
        order = self.cancelled(115.0)
        first = self.refund(order, 50.0, 'FIRST-1')
        note = self.credit_notes(order)
        note.button_draft()
        second = self.refund(order, 65.0, 'SECOND-1')
        self.assert_settles(order, first | second, [('draft', 50.0)], [65.0], cause='other')
        note.action_post()
        self.assert_settles(order, first | second, [('posted', 50.0), ('posted', 65.0)])

    @mute_logger(RECEIPT_LOGGER)
    def test_a_note_of_staff_for_less_or_more_than_the_refund_is_completed_or_shared(self):
        order = self.cancelled(115.0)
        refusal = self.refuse_notes()
        refund = self.refund(order, 115.0, 'LESS-1')
        refusal['on'] = False
        by_hand = self.staff_note(order.invoice_ids, 50.0)
        self.assert_settles(order, refund, [('posted', 50.0), ('posted', 65.0)])
        self.assertIn(by_hand, refund.invoice_ids)
        by_hand.button_draft()
        by_hand.unlink()
        self.assert_settles(order, refund, [('posted', 50.0), ('posted', 65.0)])

        order = self.cancelled(115.0)
        refusal['on'] = True
        first = self.refund(order, 50.0, 'MORE-1')
        refusal['on'] = False
        by_hand = self.staff_note(order.invoice_ids, 115.0)
        self.finish_due()
        second = self.refund(order, 65.0, 'MORE-2')
        self.assert_settles(order, first | second, [('posted', 115.0)])
        self.assertEqual(by_hand.transaction_ids, first | second)

    def test_a_note_of_a_refund_without_a_journal_entry_is_made_again_once_it_is_gone(self):
        self.patch(type(self.env['account.move']), '_get_invoice_in_payment_state', lambda move: 'in_payment')
        for end in ('button_cancel', 'unlink'):
            with self.subTest(end=end):
                order = self.cancelled(115.0)
                self.paymob.sudo().journal_id.inbound_payment_method_line_ids.payment_account_id = False
                refund = self.refund(order, 115.0, f'NO-ENTRY-{end}')
                self.assertFalse(refund.payment_id.move_id)
                note = self.credit_notes(order)
                self.assert_settles(order, refund, [('posted', 115.0)], [-115.0])
                note.button_draft()
                self.assert_settles(order, refund, [('draft', 115.0)], cause='other')
                getattr(note, end)()
                self.finish_due()
                made = self.credit_notes(order).filtered(lambda move: move.state == 'posted')
                self.assertEqual((made.amount_total, refund.invoice_ids, refund.liwan_invoice_cause), (115.0, made, False))
                self.finish_due()
                self.assertEqual((refund.invoice_ids, refund & self.service_api._liwan_lost_refunds()), (made, refund.browse()))
                self.paymob.sudo().journal_id.inbound_payment_method_line_ids.payment_account_id = (
                    self.env['account.payment']._get_outstanding_account('inbound')
                )

    @mute_logger(RECEIPT_LOGGER)
    def test_a_note_of_staff_over_the_refund_waits_while_nobody_is_due_the_rest(self):
        order = self.cancelled(115.0, refund_policy='notice', refund_tiers=[{'notice_hours': 24, 'percent': 50}])
        refusal = self.refuse_notes()
        refund = self.refund(order, 57.5, 'OVER-1')
        refusal['on'] = False
        self.staff_note(order.invoice_ids, 60.0)
        self.assert_settles(order, refund, [('posted', 60.0)], [-2.5], cause='other')

    def without_entry(self, order, amount, reference):
        """A refund the gateway account records without a journal entry."""
        self.patch(type(self.env['account.move']), '_get_invoice_in_payment_state', lambda move: 'in_payment')
        self.paymob.sudo().journal_id.inbound_payment_method_line_ids.payment_account_id = False
        refund = self.refund(order, amount, reference)
        self.assertFalse(refund.payment_id.move_id)
        return refund

    @mute_logger(RECEIPT_LOGGER)
    def test_a_note_of_staff_is_the_one_of_a_refund_without_a_journal_entry(self):
        order = self.cancelled(115.0)
        refusal = self.refuse_notes()
        refund = self.without_entry(order, 50.0, 'NO-ENTRY-STAFF')
        refusal['on'] = False
        note = self.staff_note(order.invoice_ids, 50.0)
        for _run in range(2):
            self.finish_due()
            self.assertEqual((self.credit_notes(order), refund.invoice_ids, refund.payment_id.invoice_ids), (note, note, note))
            self.assertEqual((refund.liwan_invoice_cause, order.liwan_refund_due_amount), (False, 65.0))

    def test_the_lowered_note_of_a_refund_without_a_journal_entry_is_completed(self):
        order = self.cancelled(115.0)
        refund = self.without_entry(order, 115.0, 'NO-ENTRY-LOWER')
        note = self.credit_notes(order)
        note.button_draft()
        note.invoice_line_ids.filtered(lambda line: line.display_type == 'product').price_unit = 100.0
        note.action_post()
        self.assertEqual(self.service_api._liwan_lost_refunds() & refund, refund)
        self.finish_due()
        self.assertEqual(sorted(self.credit_notes(order).mapped('amount_total')), [15.0, 100.0])

    def test_a_lost_refund_that_cannot_be_read_does_not_stop_the_run(self):
        lost, _refund, note = self.credited(False, 'SCAN-1')
        note.button_draft()
        note.unlink()
        refusal = self.refuse('liwan.payments.service', '_liwan_is_lost')
        waiting = self.cancelled(115.0)
        refund = self.gateway_refund(waiting.transaction_ids, 115.0, recorded=False)
        with self.assertLogs(FINISH_LOGGER, 'WARNING') as said, self.assertNoLogs(RECEIPT_LOGGER, 'WARNING'):
            self.finish_due()
        self.assertEqual(len(said.output), 1)
        self.assertIn('could not be checked (UserError)', said.output[0])
        self.assert_credited_once(waiting, refund, 115.0)
        self.assertFalse(self.credit_notes(lost))
        conflict = self.refuse('liwan.payments.service', '_liwan_is_lost', error=LockError)
        with self.assertRaises(LockError):
            self.service_api._liwan_lost_refunds()
        refusal['on'] = conflict['on'] = False
        self.finish_due()
        self.assertEqual(self.credit_notes(lost).amount_total, 115.0)

    # ---- an invoice nobody paid ----

    def beside_an_unpaid_invoice(self, capture, **rules):
        """A cancelled order of 115 whose deposit of 30 ``capture`` took, and whose invoice of the other 85 nobody paid."""
        self.rules(refund_amounts='any', **rules)
        order = self.online_order()
        order.action_confirm()
        deposit = capture(order, 30.0)
        order._force_lines_to_invoice_policy_order()
        final = order._create_invoices(final=True)
        final.transaction_ids = False
        final.action_post()
        self.assertEqual((deposit.invoice_ids.amount_total, final.amount_total, final.amount_residual), (30.0, 85.0, 85.0))
        self.cancel_by_customer(order, hours_before=30)
        return order, final

    def test_what_the_merchant_keeps_stays_invoiced_beside_an_unpaid_invoice(self):
        order, final = self.beside_an_unpaid_invoice(
            self.captured, refund_policy='notice', refund_tiers=[{'notice_hours': 24, 'percent': 50}],
        )
        self.assertEqual((order.liwan_retained_amount, order.liwan_refund_due_amount), (15.0, 15.0))
        refund = self.refund(order, 15.0, 'KEEP-UNPAID')
        self.assert_settles(order, refund, [('posted', 15.0), ('posted', 85.0)])
        self.assertEqual(self.credit_notes(order).filtered(lambda note: not note.transaction_ids).reversed_entry_id, final)
        self.assertEqual(order._liwan_open_invoiced(), 15.0)

    def test_the_note_of_the_unpaid_part_is_left_to_staff_once_it_is_posted(self):
        """It gives no money back: the refund is finished without it, and the next refund credits what nobody paid again."""
        order, final = self.beside_an_unpaid_invoice(self.captured)
        first = self.refund(order, 10.0, 'STAFF-UNDO-1')
        self.assertEqual(self.books(order, first)[:2], ([('posted', 10.0), ('posted', 85.0)], []))
        unpaid = self.credit_notes(order).filtered(lambda note: not note.transaction_ids)
        unpaid.button_draft()
        unpaid.unlink()
        for _run in range(2):
            self.finish_due()
            self.assertEqual((self.credit_notes(order).transaction_ids, first.liwan_invoice_cause), (first, False))
            self.assertEqual(final.amount_residual, 85.0)
        second = self.refund(order, 20.0, 'STAFF-UNDO-2')
        self.assert_settles(order, first | second, [('posted', 10.0), ('posted', 20.0), ('posted', 85.0)])

    @mute_logger(RECEIPT_LOGGER)
    def test_the_deposit_paid_without_a_journal_entry_is_not_taken_for_unpaid(self):
        """The ledger shows both invoices open. The notes are not posted: ``liwan_finance`` refuses to settle such a payment."""
        order, final = self.beside_an_unpaid_invoice(self.captured_without_entry)
        deposit = order.invoice_ids - final
        self.refuse_notes()
        refund = self.refund(order, 30.0, 'NO-ENTRY-PAID')
        self.assertEqual((deposit | final).mapped('amount_residual'), [30.0, 85.0])
        self.assertEqual(self.service_api._liwan_unpaid_to_credit(order, refund, 30.0), {final: 85.0})
        unpaid, given_back = order._liwan_credit_notes(30.0, {final: 85.0}, refund)
        self.assertEqual((unpaid.reversed_entry_id, unpaid.amount_total, unpaid.transaction_ids), (final, 85.0, refund.browse()))
        self.assertEqual((given_back.reversed_entry_id, given_back.amount_total, given_back.transaction_ids), (deposit, 30.0, refund))

    @mute_logger(RECEIPT_LOGGER)
    def test_an_open_payment_beside_an_invoice_that_looks_unpaid_credits_it_once(self):
        """The order was cancelled before a run matched the two. What was received is no unpaid part, also while it is not given back."""
        for parts in ((115.0,), (50.0, 65.0)):
            with self.subTest(parts=parts):
                self.rules(refund_amounts='any')
                order = self.online_order()
                refusal = self.refuse('liwan.payments.service', '_liwan_post_order_documents')
                self.captured(order, 115.0)
                refusal['on'] = False
                order._force_lines_to_invoice_policy_order()
                invoice = order._create_invoices(final=True)
                invoice.transaction_ids = False
                invoice.action_post()
                self.cancel_by_customer(order)
                self.assertEqual(self.still_open(order), [-115.0, 115.0])
                refunds = self.env['payment.transaction']
                for part in parts:
                    refunds |= self.refund(order, part, f'OPEN-{len(parts)}-{part}')
                self.assert_settles(order, refunds, [('posted', part) for part in parts])

    def test_a_payment_that_is_not_recorded_yet_is_no_unpaid_part(self):
        order, final = self.beside_an_unpaid_invoice(self.captured)
        late = self.paymob_transaction(85.0, sale_order_ids=[Command.set(order.ids)])
        late._set_done()
        first = order.transaction_ids - late
        refund = self.gateway_refund(first, 30.0)
        self.finish(refund)
        self.assertEqual((self.credit_notes(order).mapped('amount_total'), final.amount_residual), ([30.0], 55.0))

    def pay_by_its_own_link(self, invoice, amount):
        """A payment the gateway captured on the pay link of ``invoice``: it names no order, and it is not recorded yet."""
        tx = self.paymob_transaction(amount, invoice_ids=[Command.set(invoice.ids)])
        tx._set_done()
        return tx

    @mute_logger(RECEIPT_LOGGER)
    def test_money_captured_on_the_link_of_the_invoice_is_no_unpaid_part(self):
        order, final = self.beside_an_unpaid_invoice(self.captured)
        self.pay_by_its_own_link(final, 85.0)
        self.assertEqual(final.amount_residual, 85.0)
        refund = self.refund(order, 30.0, 'LINK-1')
        self.assertEqual((self.credit_notes(order).transaction_ids, sum(self.credit_notes(order).mapped('amount_total'))), (refund, 30.0))

    @mute_logger(RECEIPT_LOGGER)
    def test_what_the_link_of_an_invoice_paid_is_counted_once_in_every_state(self):
        """40 of the 85 were paid on it, whether the ledger shows them or not: 45 are open."""
        def without_entry(tx):
            self.patch(type(self.env['account.move']), '_get_invoice_in_payment_state', lambda move: 'in_payment')
            self.paymob.sudo().journal_id.inbound_payment_method_line_ids.payment_account_id = False
            tx._post_process()
            self.assertFalse(tx.payment_id.move_id)
        states = (('captured', lambda tx: None, 85.0), ('matched', lambda tx: tx._post_process(), 45.0), ('no entry', without_entry, 85.0))
        for state, record, residual in states:
            with self.subTest(state=state):
                order, final = self.beside_an_unpaid_invoice(self.captured)
                record(self.pay_by_its_own_link(final, 40.0))
                self.assertEqual(final.amount_residual, residual)
                refund = self.refund(order, 30.0, f'LINK-{state}')
                notes = self.credit_notes(order)
                self.assertEqual(
                    sorted((note.amount_total, note.transaction_ids.ids) for note in notes), [(30.0, refund.ids), (45.0, [])],
                )

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_the_open_gateway_money_of_another_order_did_not_pay_this_one(self):
        refusal = self.refuse_invoices()
        other = self.online_order()
        self.captured(other, 115.0)
        self.service_api._liwan_request_cancel(other)
        refusal['on'] = False
        self.assertEqual((self.still_open(other), other.liwan_refund_due_amount), ([-115.0], 115.0))
        order, final = self.beside_an_unpaid_invoice(self.captured)
        refund = self.refund(order, 30.0, 'OTHER-ORDER')
        self.assert_settles(order, refund, [('posted', 30.0), ('posted', 85.0)])
        self.assertEqual(self.credit_notes(order).filtered(lambda note: not note.transaction_ids).reversed_entry_id, final)
        self.assertEqual(self.still_open(other), [-115.0])

    def test_one_payment_of_a_cancelled_and_a_kept_order_leaves_the_kept_one_paid(self):
        """200 paid the 115 of the kept order and 85 of the cancelled one: 85 go back, and the other 30 were never paid."""
        kept, cancelled = self.online_order(), self.online_order()
        (kept | cancelled).action_confirm()
        invoices = self.env['account.move']
        for order in (kept, cancelled):
            order._force_lines_to_invoice_policy_order()
            invoice = order._create_invoices(final=True)
            invoice.action_post()
            invoices |= invoice
        tx = self.captured(kept | cancelled, 200.0)
        for invoice in invoices:
            line = tx.payment_id._liwan_open_receivables()
            if line:
                invoice.js_assign_outstanding_line(line.id)
        self.assertEqual(invoices.mapped('amount_residual'), [0.0, 30.0])
        self.service_api._liwan_request_cancel(cancelled)
        refund = self.gateway_refund(tx, 85.0)
        self.finish(refund)
        notes = self.credit_notes(cancelled)
        self.assertEqual(sorted((note.amount_total, note.transaction_ids.ids) for note in notes), [(30.0, []), (85.0, refund.ids)])
        self.assertEqual((notes.reversed_entry_id, invoices.mapped('amount_residual')), (invoices[1], [0.0, 0.0]))
        self.assertEqual((kept.state, refund.liwan_invoice_cause), ('sale', False))

    def test_one_payment_of_two_orders_credits_what_each_did_not_receive(self):
        orders = self.online_order() | self.online_order()
        orders.action_confirm()
        self.captured(orders, 230.0)
        self.assertEqual(sum(orders.invoice_ids.mapped('amount_total')), 230.0)
        self.service_api._liwan_request_cancel(orders)
        refund = self.gateway_refund(orders.transaction_ids, 100.0)
        self.finish(refund)
        notes = self.env['account.move'].search([('reversed_entry_id', 'in', orders.invoice_ids.ids)])
        self.assertEqual((sum(notes.mapped('amount_total')), notes.transaction_ids), (100.0, refund))

    # ---- a refund that another path records ----

    def record_by_stock(self):
        """One run of stock's post-processing cron; its commits are no-ops inside the test transaction."""
        with patch.object(self.env.cr, 'commit'):
            self.env['payment.transaction']._cron_post_process()
        self.env.invalidate_all()

    def test_a_refund_stock_records_is_credited_once_by_the_run(self):
        for customer_account in (nullcontext(), self.another_receivable(self.customer)):
            order = self.cancelled(115.0)
            tx = order.transaction_ids
            refund = self.gateway_refund(tx, 115.0, recorded=False)
            with customer_account:
                self.record_by_stock()
                self.assertEqual((refund.is_post_processed, refund.payment_id.amount, refund.liwan_invoice_cause), (True, 115.0, 'pending'))
                self.assertEqual(refund.payment_id.destination_account_id, tx.payment_id.destination_account_id)
                self.assertFalse(self.credit_notes(order))
                for _run in range(2):
                    self.finish_due()
                    self.assert_credited_once(order, refund, 115.0)

    def test_a_refund_stock_records_of_a_standing_order_keeps_no_cause(self):
        order = self.online_order()
        self.captured(order, 115.0)
        twice = self.captured(order, 115.0)
        refund = self.gateway_refund(twice, 115.0, recorded=False)
        self.record_by_stock()
        self.finish_due()
        self.assertEqual((order.state, refund.is_post_processed, refund.liwan_invoice_cause), ('sale', True, False))
        self.assertEqual((self.still_open(order), self.credit_notes(order).ids), ([], []))

    def test_a_refund_of_an_invoice_without_an_order_gets_no_cause(self):
        for record in (self.record_by_stock, self.finish_due):
            with self.subTest(record=record.__name__):
                tx = self.paymob_transaction(115.0, invoice_ids=[Command.set(self.customer_invoice().ids)])
                self.notify(tx)
                refund = self.gateway_refund(tx, 115.0, recorded=False)
                record()
                self.assertEqual((refund.is_post_processed, refund.payment_id.amount, refund.liwan_invoice_cause), (True, 115.0, False))

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refund_staff_record_is_finished_at_once_and_wakes_the_run_only_to_mail_its_note(self):
        refusal = self.refuse_notes()
        for refused in (False, True):
            with self.subTest(refused=refused):
                order = self.cancelled(115.0)
                refusal['on'] = refused
                with patch.object(type(self.service_api), '_liwan_finish_soon') as woken:
                    refund = self.refund(order, 115.0, 'AT-ONCE-1')
                self.assertEqual(woken.call_count, 0 if refused else 1)
                if refused:
                    self.assert_waits(order, refund, 115.0)
                else:
                    self.assert_credited_once(order, refund, 115.0)

    def test_the_account_the_caller_names_for_a_refund_wins(self):
        tx = self.captured(self.online_order(), 115.0)
        refund = self.refund_on_another_account(tx, 15.0)
        self.assertNotEqual(refund.payment_id.destination_account_id, tx.payment_id.destination_account_id)
        self.assertEqual(refund.payment_id.partner_id, tx.payment_id.partner_id)

    def test_a_refund_of_a_standing_order_without_its_entry_leaves_nothing_open(self):
        order = self.online_order()
        first = self.captured(order, 40.0)
        refund = self.gateway_refund(first, 10.0, recorded=False)
        self.captured(order, 85.0)
        for _run in range(2):
            self.finish_due()
        self.assertEqual((refund.is_post_processed, refund.payment_id.amount, refund.liwan_invoice_cause), (True, 10.0, False))
        self.assertEqual((order.state, self.still_open(order), self.credit_notes(order).ids), ('sale', [], []))

    @mute_logger(FINISH_LOGGER)
    def test_a_conflict_undoes_the_whole_try_and_the_next_run_repeats_it(self):
        order = self.cancelled(115.0)
        conflict = self.refuse('liwan.payments.service', '_liwan_post_order_documents', error=LockError)
        refund = self.gateway_refund(order.transaction_ids, 115.0, recorded=False)
        self.finish_due()
        self.assertEqual((refund.is_post_processed, refund.payment_id.ids, self.credit_notes(order).ids), (False, [], []))
        self.assertTrue(refund.liwan_invoice_tried_at, 'it rests until the next hour')
        conflict['on'] = False
        self.finish_due()
        self.assert_credited_once(order, refund, 115.0)

    # ---- what staff read ----

    def attention(self, order):
        """Whether each of the two lists, the one that needs attention and the other, names ``order``, and what its row says."""
        found = []
        for value in ('true', 'false'):
            items = self.api('GET', f'/api/v1/payments/orders?needs_attention={value}').json()['items']
            found.append({item['id']: item['needs_attention'] for item in items}.get(order.id))
        return tuple(found)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_staff_find_an_order_whose_refund_waits_until_it_is_credited(self):
        self.login_admin()
        for recorded in (True, False):
            with self.subTest(recorded=recorded):
                order = self.cancelled(115.0)
                if recorded:
                    refusal = self.refuse_notes()
                    refund = self.refund(order, 115.0, 'ATTENTION-1')
                else:
                    refusal = self.refuse('payment.transaction', '_create_payment')
                    refund = self.gateway_refund(order.transaction_ids, 115.0, recorded=False)
                self.finish_due()
                self.assertEqual((refund.is_post_processed, self.attention(order)), (recorded, (None, False)))
                self.age(refund, hours=2)
                self.assertEqual(self.attention(order), (True, None))
                refusal['on'] = False
                self.finish_due()
                self.assert_credited_once(order, refund, 115.0)
                self.assertEqual(self.attention(order), (None, False))


@tagged('post_install', '-at_install', 'liwan')
class TestRefundRetryOnRealCursors(TestFinishOnRealCursors):
    """Two runs on one waiting refund at once: the second waits for the order row and, on a fresh read, makes nothing."""

    def order_with_a_waiting_refund(self, world):
        """Commit in ``world`` a cancelled order whose invoiced deposit was given back and still waits for its credit note."""
        self.order_with_a_waiting_receipt(world)
        with self.registry.cursor() as cursor:
            self.finish(cursor, world)
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            service, tx = env['liwan.payments.service'], env['payment.transaction'].browse(world.tx_id)
            service._liwan_request_cancel(tx.sale_order_ids)
            refund = tx._create_child_transaction(tx.amount, is_refund=True)
            refund._set_done()
            refund._post_process()
            refusal = self.refuse('liwan.payments.service', '_liwan_post_order_documents')
            service._liwan_finish_refund(refund)
            refusal['on'] = False
            self.assertEqual((refund.liwan_invoice_cause, bool(refund.payment_id)), ('other', True))
            world.refund_id = refund.id

    def try_refund(self, cursor, world):
        env = api.Environment(cursor, SUPERUSER_ID, world.context)
        env['liwan.payments.service']._liwan_finish_receipt(env['payment.transaction'].browse(world.refund_id))

    def discard(self, world):
        if hasattr(world, 'refund_id'):
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                refund = env['payment.transaction'].browse(world.refund_id)
                notes = env['account.move'].search([('partner_id', '=', world.partner_id), ('move_type', '=', 'out_refund')])
                env['account.move.line'].search([('partner_id', '=', world.partner_id)]).remove_move_reconcile()
                payment = refund.payment_id
                payment.action_draft()
                payment.move_id.with_context(force_delete=True).unlink()
                payment.exists().unlink()
                notes.button_draft()
                notes.with_context(force_delete=True).unlink()
                refund.unlink()
        super().discard(world)

    @mute_logger('odoo.sql_db', LOGGER, RECEIPT_LOGGER)
    def test_two_runs_at_once_make_one_credit_note(self):
        world = self.committed_world()
        try:
            self.order_with_a_waiting_refund(world)
            with self.registry.cursor() as first, self.registry.cursor() as second:
                late = api.Environment(second, SUPERUSER_ID, world.context)['payment.transaction'].browse(world.refund_id)
                self.assertEqual(late.liwan_invoice_cause, 'other')
                self.try_refund(first, world)
                second.execute("SET LOCAL lock_timeout = '500ms'")
                with self.assertLogs(FINISH_LOGGER, 'WARNING') as waits:
                    self.try_refund(second, world)
                first.commit()
                with self.assertLogs(FINISH_LOGGER, 'WARNING') as stale:
                    self.try_refund(second, world)
                self.assertIn('LockNotAvailable', waits.output[0])
                self.assertIn('SerializationFailure', stale.output[0])
                second.rollback()
                self.try_refund(second, world)
                second.commit()
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                refund = env['payment.transaction'].browse(world.refund_id)
                note = env['account.move'].search([('partner_id', '=', world.partner_id), ('move_type', '=', 'out_refund')])
                self.assertEqual((len(note), note.state, note.transaction_ids), (1, 'posted', refund))
                self.assertEqual((note.amount_total, note.amount_residual, refund.liwan_invoice_cause), (-refund.amount, 0.0, False))
        finally:
            self.discard(world)
