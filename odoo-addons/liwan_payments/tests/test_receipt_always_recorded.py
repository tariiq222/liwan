# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A captured amount always ends as one posted payment entry; the invoice that could not be made is retried without a limit."""
import importlib.util
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from psycopg2.errors import LockNotAvailable, SerializationFailure

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import AccessError, LockError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanOrderCase
from .receipt_common import LOGGER, RECEIPT_LOGGER, ReceiptMoves, ReceiptTable, Row
from .test_refunds import LiwanRefundCase
from .test_saved_cards import CommittedChargeCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.sale.models.payment_transaction import (
    PaymentTransaction as StockSaleTransaction,
)

SETTINGS = '/api/v1/payments/settings'
AUTOMATIC_INVOICE = 'sale.automatic_invoice'
MIGRATION = '19.0.1.12.0/post-receipts-that-owe-an-invoice.py'


@tagged('post_install', '-at_install', 'liwan')
class TestReceiptAlwaysRecorded(ReceiptMoves, LiwanOrderCase):

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].sudo().set_param(AUTOMATIC_INVOICE, 'True')

    def payer(self, order):
        return self.api('GET', self.order_url(order, f'?access_token={order._portal_ensure_token()}')).json()

    def assert_due(self, order, tx, amount, cause='other'):
        """``tx`` is recorded and open, its order confirmed, and its invoice waits for ``cause``."""
        self.assert_recorded(tx, amount)
        self.assertEqual((order.state, tx.liwan_invoice_cause, self.left_open(tx)), ('sale', cause, amount))
        self.assertFalse(tx.invoice_ids | order.invoice_ids)

    def assert_settled(self, order, tx, amount):
        """``tx`` has one posted invoice of ``amount``, matched with its payment."""
        invoice = tx.invoice_ids
        self.assertEqual((len(invoice), invoice.state, invoice.amount_total, invoice.amount_residual), (1, 'posted', amount, 0.0))
        self.assertEqual((invoice._get_reconciled_payments(), invoice in order.invoice_ids), (tx.payment_id, True))
        self.assertFalse(tx.liwan_invoice_cause)
        return invoice

    def test_canary_stock_still_loses_the_payment_when_the_invoice_fails(self):
        """Fails once stock isolates the invoice step from the payment entry: then remove the local steps and follow stock."""
        self.refuse_invoices()
        self.patch(type(self.env['payment.transaction']), '_invoice_sale_orders', StockSaleTransaction._invoice_sale_orders)
        order = self.online_order()
        tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
        tx._process('paymob', self.paymob_notification(tx, 11500))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            tx._post_process()
        self.assertEqual((tx.is_post_processed, tx.payment_id.id, order.state), (False, False, 'draft'))

    @mute_logger(LOGGER)
    def test_a_refused_invoice_leaves_the_payment_recorded_and_is_made_once_it_may_be(self):
        refusal = self.refuse_invoices()
        for percent, amount in ((1.0, 115.0), (0.3, 34.5)):
            with self.subTest(amount=amount):
                refusal['on'] = True
                order = self.online_order(prepayment_percent=percent)
                tx = self.captured(order, amount)
                self.assert_due(order, tx, amount)
                body = self.payer(order)
                self.assertEqual((body['status'], body['invoice'], body['amount_paid']), ('paid', 'preparing', amount))
                self.assertNotIn('cause', str(body))
                self.finish_due()
                self.assert_due(order, tx, amount)
                self.assertFalse(self.mailed)

                refusal['on'] = False
                self.finish_due()
                invoice = self.assert_settled(order, tx, amount)
                self.assertEqual(self.payer(order)['invoice'], 'issued')
                self.finish_due()
                self.notify(tx)
                self.assertEqual(order.invoice_ids, invoice)
                self.assert_recorded(tx, amount)
                self.mailed.clear()

    @mute_logger(LOGGER)
    def test_a_late_invoice_is_mailed_whatever_the_age_of_its_receipt(self):
        self.patch(type(self.env['account.move']), '_is_ready_to_be_sent', lambda move: True)
        refusal = self.refuse_invoices()
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.age(tx, days=9)
        refusal['on'] = False
        self.finish_due()
        self.finish_due()
        self.assertEqual(self.mailed, order.invoice_ids.ids)

    @mute_logger(LOGGER)
    def test_a_paid_order_whose_invoice_waits_is_never_cancelled(self):
        self.refuse_invoices()
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.past_deadline(order)
        self.age(tx, days=30)
        self.expire()
        self.finish_due()
        self.assert_due(order, tx, 115.0)

    @mute_logger(LOGGER)
    def test_a_payment_that_cannot_be_recorded_holds_its_order_and_is_recorded_whenever_it_can(self):
        refusal = self.refuse('payment.transaction', '_create_payment')
        order = self.past_deadline(self.online_order())
        tx = self.captured(order, 115.0)
        self.age(tx, days=30)
        self.assertEqual((tx.state, tx.is_post_processed, bool(tx.payment_id)), ('done', False, False))
        self.expire()
        self.finish_due()
        self.assertEqual((order.state, self.payer(order)['status']), ('draft', 'processing'))
        self.assertTrue(self.env['liwan.payments.service']._liwan_summary(order)['needs_attention'])
        refusal['on'] = False
        self.finish_due()
        self.assert_recorded(tx, 115.0)
        self.assertEqual(order.state, 'sale')
        self.assert_settled(order, tx, 115.0)

    @mute_logger(LOGGER)
    def test_a_refused_confirmation_is_retried_until_the_deadline_and_then_the_money_is_due_back(self):
        refusal = self.refuse('sale.order', 'action_confirm')
        for allowed in (True, False):
            with self.subTest(allowed=allowed):
                refusal['on'] = True
                order = self.online_order()
                tx = self.captured(order, 115.0)
                self.assert_recorded(tx, 115.0)
                self.assertEqual((order.state, tx.liwan_invoice_cause, tx.invoice_ids.ids), ('draft', 'order_refused', []))
                body = self.payer(order)
                self.assertEqual((body['status'], body['invoice'], body['amount_due']), ('under_review', None, 0.0))
                self.assertEqual(body['receipt']['amount'], 115.0)
                self.finish_due()
                self.assertEqual((order.state, tx.liwan_invoice_cause), ('draft', 'order_refused'))
                refusal['on'] = not allowed
                self.past_deadline(order)
                self.expire()
                if allowed:
                    self.assertEqual(order.state, 'sale')
                    self.assert_settled(order, tx, 115.0)
                else:
                    summary = self.env['liwan.payments.service']._liwan_summary(order)
                    self.assertEqual((order.state, summary['status'], summary['amount_to_refund']), ('cancel', 'cancelled', 115.0))
                    self.assertFalse(tx.liwan_invoice_cause)

    @mute_logger(LOGGER)
    def test_what_runs_after_a_receipt_never_undoes_it(self):
        self.refuse('payment.transaction', '_liwan_after_receipt')
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.assert_recorded(tx, 115.0)
        self.assertEqual((order.state, order.invoice_ids.amount_residual, tx.liwan_invoice_cause), ('sale', 0.0, 'follow_up'))
        self.assertEqual(self.payer(order)['invoice'], 'issued')

    @mute_logger(LOGGER)
    def test_a_conflict_is_no_refusal_and_undoes_the_whole_recording(self):
        def busy(error):
            def raising(transactions, *args):
                raise error
            return raising
        for error in (LockError('held'), LiwanAccessRule('conflict', 'held', status=409)):
            for step in ('_liwan_confirm_paid_order', '_liwan_make_order_invoices', '_liwan_after_receipt'):
                with self.subTest(step=step, error=type(error).__name__):
                    order = self.online_order()
                    tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
                    tx._process('paymob', self.paymob_notification(tx, 11500))
                    self.patch(type(tx), step, busy(error))
                    with self.assertRaises(type(error)), self.env.cr.savepoint():
                        tx._post_process()
                    self.assertEqual((tx.is_post_processed, tx.payment_id.id, tx.liwan_invoice_cause), (False, False, False))

    @mute_logger(LOGGER)
    def test_an_invoice_the_visitor_may_not_post_is_left_to_the_cron(self):
        """The gateway's notification runs as a visitor; the cron holds the right, so nothing is wrong with the document."""
        refusal = self.refuse('payment.transaction', '_liwan_make_order_invoices', error=AccessError)
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.assert_due(order, tx, 115.0, cause='pending')
        refusal['on'] = False
        self.finish_due()
        self.assert_settled(order, tx, 115.0)

    @mute_logger(LOGGER)
    def test_two_waiting_receipts_each_get_their_own_invoice(self):
        """Stock links a deposit invoice to every open receipt, so the 34.50 would take part of the 40.00."""
        refusal = self.refuse_invoices()
        order = self.online_order(prepayment_percent=0.3)
        first, second = self.captured(order, 34.5), self.captured(order, 40.0)
        self.assert_due(order, first, 34.5)
        self.assert_due(order, second, 40.0)
        refusal['on'] = False
        self.finish_due()
        self.assertNotEqual(self.assert_settled(order, first, 34.5), self.assert_settled(order, second, 40.0))

    @mute_logger(LOGGER)
    def test_a_waiting_deposit_is_invoiced_before_the_receipt_that_pays_the_rest(self):
        refusal = self.refuse_invoices()
        order = self.online_order(prepayment_percent=0.3)
        first, second = self.captured(order, 34.5), self.captured(order, 80.5)
        refusal['on'] = False
        self.finish_due()
        deposit, final = self.assert_settled(order, first, 34.5), self.assert_settled(order, second, 80.5)
        self.assertEqual((deposit._is_downpayment(), final._is_downpayment()), (True, False))
        self.assertEqual(sum(order.invoice_ids.mapped('amount_total')), 115.0)

    @mute_logger(LOGGER)
    def test_the_same_order_paid_twice_gives_one_invoice_and_the_second_receipt_back(self):
        refusal = self.refuse_invoices()
        order = self.online_order()
        first, second = self.captured(order, 115.0), self.captured(order, 115.0)
        refusal['on'] = False
        self.finish_due()
        self.assert_settled(order, first, 115.0)
        self.assertEqual((len(order.invoice_ids), self.left_open(second), second.liwan_invoice_cause), (1, 115.0, False))
        self.assertEqual(order.liwan_refund_due_amount, 115.0)

    def test_an_earlier_part_payment_of_a_deposit_is_invoiced_too(self):
        """Stock invoices only the receipt that confirms the order; the one before it waited for that."""
        order = self.online_order(prepayment_percent=0.5)
        first = self.captured(order, 20.0)
        self.assertEqual((order.state, first.liwan_invoice_cause), ('draft', False))
        second = self.captured(order, 37.5)
        self.assert_settled(order, second, 37.5)
        self.assertEqual((order.state, first.liwan_invoice_cause, self.left_open(first)), ('sale', 'pending', 20.0))
        self.finish_due()
        self.assert_settled(order, first, 20.0)

    def test_no_second_deposit_invoice_is_made_beside_a_draft_one(self):
        order = self.online_order(prepayment_percent=0.3)
        order.action_confirm()
        draft = order.with_context(downpayment_fixed_amount=34.5)._generate_downpayment_invoices()
        tx = self.captured(order, 34.5)
        self.assertEqual((order.invoice_ids, draft.state, tx.liwan_invoice_cause), (draft, 'draft', 'pending'))
        self.finish_due()
        self.assertEqual((order.invoice_ids, draft.state, tx.liwan_invoice_cause), (draft, 'draft', 'pending'))
        draft.action_post()
        self.finish_due()
        self.assertEqual((order.invoice_ids, draft.amount_residual, self.left_open(tx), tx.liwan_invoice_cause), (draft, 0.0, 0.0, False))

    def test_an_open_receipt_is_matched_with_an_open_invoice_of_its_order(self):
        """The invoice was posted while the money was on its way, so stock linked the two nowhere."""
        order = self.online_order(prepayment_percent=0.3)
        self.captured(order, 34.5)
        order._force_lines_to_invoice_policy_order()
        final = order._create_invoices(final=True)
        final.transaction_ids = False
        final.action_post()
        late = self.captured(order, 80.5)
        late.invoice_ids = False
        self.assertEqual((self.left_open(late), final.amount_residual), (80.5, 80.5))
        self.env['liwan.payments.service']._liwan_finish_order(order)
        self.assertEqual((self.left_open(late), final.amount_residual, late.invoice_ids), (0.0, 0.0, final))
        self.assertEqual(len(order.invoice_ids), 2)

    @mute_logger(LOGGER)
    def test_a_staff_draft_of_the_order_is_never_posted_nor_doubled_and_the_receipt_waits_for_its_end(self):
        for ending in ('cancel', 'delete', 'post'):
            with self.subTest(ending=ending):
                order = self.online_order()
                refusal = self.refuse_invoices()
                tx = self.captured(order, 115.0)
                order._force_lines_to_invoice_policy_order()
                draft = order._create_invoices(final=True)
                refusal['on'] = False
                self.finish_due()
                self.assertEqual((order.invoice_ids, draft.state, tx.liwan_invoice_cause, self.left_open(tx)), (draft, 'draft', 'other', 115.0))
                self.assertEqual(self.cron_runs(budget=5)[1:], (0, []))
                if ending == 'cancel':
                    draft.button_cancel()
                elif ending == 'delete':
                    draft.unlink()
                else:
                    draft.action_post()
                self.finish_due()
                invoice = order.invoice_ids.filtered(lambda move: move.state == 'posted')
                self.assertEqual((len(invoice), invoice.amount_total, invoice.amount_residual), (1, 115.0, 0.0))
                self.assertEqual((invoice == draft, tx.liwan_invoice_cause, self.left_open(tx)), (ending == 'post', False, 0.0))

    def test_a_payment_that_arrives_beside_a_draft_waits_for_its_end(self):
        order = self.online_order()
        order.action_confirm()
        order._force_lines_to_invoice_policy_order()
        draft = order._create_invoices(final=True)
        tx = self.captured(order, 115.0)
        self.finish_due()
        self.assertEqual((draft.state, tx.liwan_invoice_cause, self.left_open(tx)), ('draft', 'pending', 115.0))
        draft.unlink()
        self.finish_due()
        self.assertEqual((order.invoice_ids.state, self.left_open(tx), tx.liwan_invoice_cause), ('posted', 0.0, False))

    @mute_logger(LOGGER)
    def test_every_finish_changes_the_order_row(self):
        order = self.online_order()
        before = order.liwan_finish_revision
        self.captured(order, 115.0)
        recorded = order.liwan_finish_revision
        self.env['liwan.payments.service']._liwan_finish_order(order)
        self.assertGreater(recorded, before)
        self.assertGreater(order.liwan_finish_revision, recorded)
        self.assertEqual(len(order.invoice_ids), 1)

    @mute_logger(LOGGER)
    def test_one_run_tries_every_waiting_receipt_once_the_longest_untried_first(self):
        self.refuse_invoices()
        orders = [self.online_order() for _ in range(3)]
        receipts = [self.captured(order, 115.0) for order in orders]
        now = fields.Datetime.now()
        for hours, tx in zip((1, 3, 2), receipts, strict=True):
            tx.liwan_invoice_tried_at = now - timedelta(hours=hours)
        tried = []
        Service = type(self.env['liwan.payments.service'])
        self.patch(Service, '_liwan_finish_receipt', lambda service, tx: tried.append(tx.id))
        self.patch(importlib.import_module('odoo.addons.liwan_payments.models.order_finish'), 'FINISH_BATCH', 2)
        self.finish_due()
        self.assertEqual([tx for tx in tried if tx in [receipt.id for receipt in receipts]],
                         [receipts[1].id, receipts[2].id, receipts[0].id])
        self.assertTrue(all(tx.liwan_invoice_tried_at >= now for tx in receipts))

    # ---- the time budget of Odoo ----

    def cron_runs(self, budget):
        """Call the cron as ``ir.cron._run_job`` does, again while receipts remain and ``budget`` receipts a call:
        ``(calls, what remains at the end, the receipts tried in order)``."""
        progress = {'remaining': 0, 'left': 0}
        tried = []

        def commit(_cron, processed=0, remaining=None, **_):
            progress['remaining'] = max(progress['remaining'] - processed, 0) if remaining is None else remaining
            progress['left'] -= processed
            return max(progress['left'], 0)

        Service = type(self.env['liwan.payments.service'])
        finish = Service._liwan_finish_receipt
        with (
            patch.object(type(self.env['ir.cron']), '_commit_progress', commit),
            patch.object(Service, '_liwan_finish_receipt', lambda service, tx: tried.append(tx.id) or finish(service, tx)),
        ):
            for calls in range(1, 11):
                progress['left'] = budget
                self.env['liwan.payments.service']._liwan_cron_finish_due_invoices()
                if not progress['remaining']:
                    break
        self.env.invalidate_all()
        return calls, progress['remaining'], tried

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_backlog_that_only_fails_lets_the_run_end_and_a_new_receipt_goes_first(self):
        refusal = self.refuse_invoices()
        backlog = [self.captured(self.online_order(), 115.0) for _ in range(5)]
        for tx in backlog:
            tx.liwan_invoice_tried_at = fields.Datetime.now() - timedelta(hours=1)
        calls, remaining, tried = self.cron_runs(budget=2)
        self.assertEqual((calls, remaining, sorted(tried)), (3, 0, sorted(tx.id for tx in backlog)))
        self.assertEqual(self.cron_runs(budget=2), (1, 0, []), 'tried a moment ago: the next hour tries them')

        refusal['on'] = False
        self.refuse('payment.transaction', '_liwan_make_order_invoices', error=AccessError)
        new = self.captured(self.online_order(), 115.0)
        self.assertEqual((new.liwan_invoice_cause, new.liwan_invoice_tried_at), ('pending', False))
        for tx in backlog:
            tx.liwan_invoice_tried_at = fields.Datetime.now() - timedelta(days=3)
        self.assertEqual(self.cron_runs(budget=2)[2][0], new.id)

    def test_only_the_first_refusal_is_logged_as_an_error(self):
        self.refuse_invoices()
        order = self.online_order()
        with self.assertLogs(RECEIPT_LOGGER, 'WARNING') as first:
            self.captured(order, 115.0)
        with self.assertLogs(RECEIPT_LOGGER, 'WARNING') as again:
            self.finish_due()
        self.assertEqual(([line.levelname for line in first.records], [line.levelname for line in again.records]), (['ERROR'], ['WARNING']))

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_the_late_invoice_of_a_receipt_finished_with_another_one_is_mailed(self):
        """The run finishes the order of the first receipt, which gives the second its invoice too."""
        self.patch(type(self.env['account.move']), '_is_ready_to_be_sent', lambda move: True)
        refusal = self.refuse_invoices()
        order = self.online_order(prepayment_percent=0.3)
        first, second = self.captured(order, 34.5), self.captured(order, 40.0)
        for tx in (first, second):
            self.age(tx, days=9)
        second.write({'liwan_invoice_cause': 'pending', 'liwan_invoice_tried_at': False})
        refusal['on'] = False
        self.env['liwan.payments.service']._liwan_finish_order(order)
        self.finish_due()
        self.assertEqual(sorted(self.mailed), sorted(order.invoice_ids.ids))

    # ---- refunds, listeners and payments without a journal entry ----

    def open_lines(self, *transactions):
        return self.env['payment.transaction'].union(*transactions).payment_id._liwan_open_receivables()

    def test_what_went_back_of_an_earlier_receipt_is_taken_off_before_the_final_invoice_posts(self):
        order = self.online_order()
        first = self.captured(order, 40.0)
        refund = self.gateway_refund(first, 10.0)
        second = self.captured(order, 85.0)
        invoice = order.invoice_ids
        self.assertEqual((invoice.amount_total, invoice.amount_residual, invoice.transaction_ids), (115.0, 0.0, first | second))
        self.assertFalse(self.open_lines(first, second, refund))

    def test_a_final_invoice_leaves_a_receipt_whose_refund_is_not_recorded_yet(self):
        """The ledger still holds all 40 of the first receipt: the invoice may take 30 of it, once the refund is recorded."""
        order = self.online_order()
        first = self.captured(order, 40.0)
        refund = self.gateway_refund(first, 10.0, recorded=False)
        second = self.captured(order, 85.0)
        invoice = order.invoice_ids
        self.assertEqual((invoice.amount_total, invoice.amount_residual, invoice.transaction_ids), (115.0, 30.0, second))
        self.assertEqual((self.left_open(first), self.left_open(second), first.liwan_invoice_cause), (40.0, 0.0, 'pending'))
        refund._post_process()
        self.finish_due()
        self.assertEqual((order.invoice_ids, invoice.amount_residual, invoice.transaction_ids), (invoice, 0.0, first | second))
        self.assertEqual((first.liwan_invoice_cause, self.open_lines(first, second, refund).ids), (False, []))

    def refund_on_another_account(self, tx, amount):
        """A refund of ``tx`` whose payment stands on another receivable account: only who names the account to ``_create_payment``
        does that. It is recorded as always, for ``liwan_finance`` lets nothing else create a payment."""
        refund = self.gateway_refund(tx, amount, recorded=False)
        other = tx.payment_id.destination_account_id.copy({'code': 'LW.OTHER.RECEIVABLE'})
        Transaction = type(refund)
        create = Transaction._create_payment
        named = {'destination_account_id': other.id}
        with patch.object(Transaction, '_create_payment', lambda tx, **values: create(tx, **{**values, **named})):
            refund._post_process()
        payment = self.env['account.payment'].search([('payment_transaction_id', '=', refund.id)])
        self.assertEqual((payment, payment.destination_account_id), (refund.payment_id, other))
        return refund

    def test_a_final_invoice_leaves_a_receipt_whose_refund_stands_on_another_account(self):
        order = self.online_order()
        first = self.captured(order, 40.0)
        refund = self.refund_on_another_account(first, 10.0)
        second = self.captured(order, 85.0)
        invoice = order.invoice_ids
        self.assertEqual((invoice.amount_residual, invoice.transaction_ids, first.liwan_invoice_cause), (30.0, second, 'pending'))
        self.finish_due()
        self.assertEqual((order.invoice_ids, invoice.amount_residual, invoice.transaction_ids), (invoice, 0.0, first | second))
        self.assertEqual((self.left_open(first), self.left_open(second), self.left_open(refund)), (10.0, 0.0, -10.0))
        self.assertFalse(first.liwan_invoice_cause)

    def test_a_receipt_is_reconciled_with_its_own_refunds_once(self):
        tx = self.captured(self.online_order(), 40.0)
        refund = self.gateway_refund(tx, 10.0)
        tx._liwan_reconcile_own_refunds()
        lines = (tx | refund).payment_id.move_id.line_ids
        partials = lines.matched_debit_ids | lines.matched_credit_ids
        self.assertEqual((partials.amount, self.left_open(tx), self.open_lines(refund).ids), (10.0, 30.0, []))
        tx._liwan_reconcile_own_refunds()
        self.env.invalidate_all()
        self.assertEqual((lines.matched_debit_ids | lines.matched_credit_ids, self.left_open(tx)), (partials, 30.0))

    @mute_logger(LOGGER)
    def test_no_more_than_what_is_open_of_a_receipt_is_matched(self):
        """The refund is done at the gateway and not recorded yet: the 30 of it still stand on the payment."""
        order = self.online_order()
        order.action_confirm()
        order._force_lines_to_invoice_policy_order()
        invoice = order._create_invoices(final=True)
        invoice.action_post()
        tx = self.captured(order, 115.0)
        self.gateway_refund(tx, 30.0, recorded=False)
        self.env['liwan.payments.service']._liwan_finish_order(order)
        self.assertEqual((invoice.amount_residual, self.left_open(tx), tx.liwan_invoice_cause), (115.0, 115.0, 'other'))
        self.finish_due()
        self.assertEqual((invoice.amount_residual, self.left_open(tx), tx.liwan_invoice_cause), (30.0, 0.0, False))

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_who_listens_is_told_although_the_invoice_is_still_refused(self):
        self.refuse_invoices()
        deaf = self.refuse('payment.transaction', '_liwan_after_receipt')
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.assertEqual(tx.liwan_invoice_cause, 'follow_up')
        self.finish_due()
        self.assertEqual(tx.liwan_invoice_cause, 'follow_up')
        deaf['on'] = False
        self.finish_due()
        self.assert_due(order, tx, 115.0)

    def test_an_invoice_paid_without_a_journal_entry_claims_no_other_receipt(self):
        """What the ledger cannot match is settled all the same: it neither waits for ever nor takes the next payment."""
        order = self.online_order(prepayment_percent=0.3)
        first, second = self.captured_without_entry(order, 34.5), self.captured(order, 40.0)
        self.finish_due()
        self.assertEqual([(tx.invoice_ids.amount_total, tx.liwan_invoice_cause) for tx in (first, second)], [(34.5, False), (40.0, False)])
        self.assertEqual((len(order.invoice_ids), self.left_open(second), second.invoice_ids.amount_residual), (2, 0.0, 0.0))

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_receipt_without_a_journal_entry_is_not_billed_again_once_a_bank_line_settles_its_invoice(self):
        order = self.online_order(prepayment_percent=0.3)
        first = self.captured_without_entry(order, 40.0)
        deposit = first.invoice_ids
        self.settle_by_bank(deposit)
        refusal = self.refuse_invoices()
        second = self.captured(order, 75.0)
        self.assertEqual((first._liwan_open_amount(), first.liwan_invoice_cause, second.liwan_invoice_cause), (0.0, False, 'other'))
        refusal['on'] = False
        self.finish_due()
        final = self.assert_settled(order, second, 75.0)
        self.assertEqual((order.invoice_ids, deposit.amount_total, self.left_open(second)), (deposit | final, 40.0, 0.0))

    def test_a_credit_note_opens_a_receipt_without_a_journal_entry_again(self):
        order = self.online_order(prepayment_percent=0.3)
        tx = self.captured_without_entry(order, 40.0)
        deposit = tx.invoice_ids
        self.settle_by_bank(deposit)
        deposit._liwan_reversal(10.0, deposit.browse()).action_post()
        self.assertEqual(tx._liwan_open_amount(), 10.0)

    def test_an_invoice_of_two_receipts_bills_each_without_a_journal_entry_for_its_share(self):
        """Received 130 for an invoice of 115: the 30 with an entry is matched, so 85 of the 100 is billed and 15 is open."""
        order = self.online_order()
        first, second = self.captured_without_entry(order, 100.0), self.captured(order, 30.0)
        invoice = order.invoice_ids
        self.assertEqual((invoice.transaction_ids, invoice.amount_residual, first._liwan_open_amount()), (first | second, 85.0, 15.0))
        self.settle_by_bank(invoice)
        self.assertEqual((first._liwan_open_amount(), second._liwan_open_amount()), (15.0, 0.0))

    def test_two_receipts_without_a_journal_entry_are_each_billed_once(self):
        """The final invoice names the first receipt too, whose money its deposit invoice bills already."""
        order = self.online_order(prepayment_percent=0.3)
        first, second = self.captured_without_entry(order, 40.0), self.captured_without_entry(order, 75.0)
        self.assertEqual(sorted(order.invoice_ids.mapped('amount_total')), [40.0, 75.0])
        for invoice in order.invoice_ids:
            self.settle_by_bank(invoice)
        self.assertEqual((first._liwan_open_amount(), second._liwan_open_amount()), (0.0, 0.0))

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_receipt_without_a_journal_entry_pays_only_what_is_left_of_it(self):
        """The first receipt is billed by its deposit invoice, so it does not settle the 30 of the final one that wait for the second."""
        order = self.online_order(prepayment_percent=0.3)
        deposit = self.captured_without_entry(order, 40.0).invoice_ids
        refusal = self.refuse_invoices()
        second = self.captured(order, 40.0)
        self.refund_on_another_account(second, 10.0)
        refusal['on'] = False
        third = self.captured(order, 45.0)
        final = order.invoice_ids - deposit
        self.assertEqual((final.amount_total, final.amount_residual, second in final.transaction_ids), (75.0, 30.0, False))
        self.finish_due()
        self.assertEqual((final.amount_residual, self.left_open(second), self.left_open(third)), (0.0, 10.0, 0.0))
        self.assertEqual((second.liwan_invoice_cause, len(order.invoice_ids)), (False, 2))

    # ---- what staff and the payer read ----

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_staff_find_a_receipt_that_waits_for_an_hour(self):
        refusal = self.refuse_invoices()
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.login_admin()

        def listed(value):
            items = self.api('GET', f'/api/v1/payments/orders?needs_attention={value}').json()['items']
            return {item['id']: item['needs_attention'] for item in items}.get(order.id)
        self.assertEqual((listed('true'), listed('false')), (None, False))
        self.age(tx, hours=2)
        self.assertEqual((listed('true'), listed('false')), (True, None))
        refusal['on'] = False
        self.finish_due()
        self.assertEqual((listed('true'), listed('false')), (None, False))

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_no_invoice_is_announced_that_is_not_owed(self):
        self.refuse_invoices()
        order = self.online_order()
        self.captured(order, 115.0)
        self.assertEqual(self.payer(order)['invoice'], 'preparing')
        self.owe_nothing()
        self.assertIsNone(self.payer(order)['invoice'])

    # ---- an order whose money this service does not invoice ----

    def assert_not_invoiced(self, order, tx, amount):
        """``tx`` is recorded and open, its order confirmed, and nothing was made of it, waits for it or tries it again."""
        self.assert_recorded(tx, amount)
        self.assertEqual((order.state, tx.liwan_invoice_cause, self.left_open(tx)), ('sale', False, amount))
        self.assertFalse(tx.invoice_ids | order.invoice_ids)
        tried = tx.liwan_invoice_tried_at
        self.finish_due()
        self.assertEqual((tx.liwan_invoice_tried_at, order.invoice_ids.ids, self.left_open(tx)), (tried, [], amount))
        self.assertIsNone(self.payer(order)['invoice'])

    def owe_nothing(self):
        """The answer of an addon that invoices these orders itself."""
        self.patch(type(self.env['sale.order']), '_liwan_invoice_owed', lambda order: 0.0)

    def test_an_order_that_owes_no_invoice_gets_none_when_it_is_paid(self):
        self.owe_nothing()
        for percent, amount in ((0.3, 34.5), (1.0, 115.0)):
            with self.subTest(amount=amount):
                order = self.online_order(prepayment_percent=percent)
                self.assert_not_invoiced(order, self.captured(order, amount), amount)

    @mute_logger(LOGGER)
    def test_an_order_that_owes_no_invoice_gets_none_from_the_cron(self):
        self.owe_nothing()
        for percent, amount in ((0.3, 34.5), (1.0, 115.0)):
            with self.subTest(amount=amount):
                refusal = self.refuse('sale.order', 'action_confirm')
                order = self.online_order(prepayment_percent=percent)
                tx = self.captured(order, amount)
                self.assertEqual((order.state, tx.liwan_invoice_cause), ('draft', 'order_refused'))
                refusal['on'] = False
                self.finish_due()
                self.assert_not_invoiced(order, tx, amount)

    @mute_logger(LOGGER)
    def test_a_receipt_stops_waiting_once_its_order_owes_no_invoice(self):
        refusal = self.refuse_invoices()
        waiting = []
        for percent, amount in ((0.3, 34.5), (1.0, 115.0)):
            order = self.online_order(prepayment_percent=percent)
            waiting.append((order, self.captured(order, amount), amount))
            self.assert_due(*waiting[-1])
        refusal['on'] = False
        self.owe_nothing()
        self.finish_due()
        for order, tx, amount in waiting:
            with self.subTest(amount=amount):
                self.assert_not_invoiced(order, tx, amount)

    # ---- invoice when paid ----

    def registered(self, value=True):
        self.env.company.write({'vat': '300000000000003', 'liwan_vat_registered': value})
        self._unlink_zatca_when_registered(self.env.company)

    def test_a_registered_company_cannot_switch_invoice_when_paid_off(self):
        self.registered()
        self.login_admin()
        revision = self.api('GET', SETTINGS).json()['revision']
        refused = self.api('PATCH', SETTINGS, json={'revision': revision, 'invoice_when_paid': False})
        self.assertEqual((refused.status_code, refused.json()['code'], refused.json()['field']),
                         (422, 'invoice_when_paid_required', 'invoice_when_paid'))
        self.assertEqual(self.api('PATCH', SETTINGS, json={'revision': revision, 'invoice_when_paid': True}).status_code, 200)
        self.assertTrue(self.api('GET', SETTINGS).json()['invoice_when_paid'])

    def test_registering_a_company_switches_invoice_when_paid_on(self):
        self.registered(False)
        parameters = self.env['ir.config_parameter'].sudo()
        parameters.set_param(AUTOMATIC_INVOICE, 'False')
        self.env.company.street = 'Olaya'
        self.assertEqual(parameters.get_param(AUTOMATIC_INVOICE), 'False')
        self.registered()
        self.assertEqual(parameters.get_param(AUTOMATIC_INVOICE), 'True')

    def test_without_invoice_when_paid_nothing_waits(self):
        self.registered(False)
        self.env['ir.config_parameter'].sudo().set_param(AUTOMATIC_INVOICE, 'False')
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.finish_due()
        self.assertEqual((order.state, tx.liwan_invoice_cause, order.invoice_ids.ids), ('sale', False, []))
        self.assertEqual((self.payer(order)['status'], self.payer(order)['invoice']), ('paid', None))

    # ---- the migration ----

    def test_the_migration_marks_the_receipts_that_still_owe_an_invoice(self):
        parameters = self.env['ir.config_parameter'].sudo()
        self.registered(False)
        parameters.set_param(AUTOMATIC_INVOICE, 'False')
        waiting = self.online_order()
        tx = self.captured(waiting, 115.0)
        cancelled = self.online_order()
        self.env['liwan.payments.service']._liwan_request_cancel(cancelled)
        late = self.captured(cancelled, 115.0)
        keeping = self.online_order()
        kept = self.captured(keeping, 115.0)
        keeping.liwan_retained_amount = 30.0
        keeping._action_cancel()
        parameters.set_param(AUTOMATIC_INVOICE, 'True')
        invoiced = self.online_order()
        done = self.captured(invoiced, 115.0)

        path = Path(__file__).parents[1] / 'migrations' / MIGRATION
        spec = importlib.util.spec_from_file_location('receipts_that_owe_an_invoice', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for _run in range(2):
            self.env.flush_all()
            module.migrate(self.env.cr, '19.0.1.11.0')
            self.env.invalidate_all()
            self.assertEqual((tx | late | kept | done).mapped('liwan_invoice_cause'), ['pending', False, 'pending', False])
        self.assertEqual((cancelled.state, cancelled.liwan_refund_due_amount), ('cancel', 115.0))
        self.finish_due()
        self.assert_settled(waiting, tx, 115.0)
        self.assertEqual((kept.liwan_invoice_cause, keeping.invoice_ids.ids), ('pending', []))


@tagged('post_install', '-at_install', 'liwan')
class TestReceiptTableOfAnOnlineOrder(ReceiptTable, LiwanOrderCase):

    TOTAL = 115.0
    BESIDE_DRAFT = 115.0

    def asked_order(self, share=1.0):
        return self.online_order(prepayment_percent=share)

    def give_back(self, tx, amount):
        self.gateway_refund(tx, amount)

    def _cancelled_keeping_a_part(self, paid):
        """An order the customer cancelled, of which the merchant keeps ``PART``."""
        order = self.asked_order()
        tx = self.captured(order, paid)
        order.liwan_retained_amount = self.PART
        order._action_cancel()
        return order, tx

    def row_cancelled_keeping_money_that_goes_back_after_all(self):
        self.unbilled['on'] = True
        _order, tx = self._cancelled_keeping_a_part(self.TOTAL)
        return Row(tx, 'other', self.TOTAL, lambda: self.give_back(tx, self.TOTAL))

    def row_cancelled_keeping_money_that_is_invoiced(self):
        self.unbilled['on'] = True
        order, tx = self._cancelled_keeping_a_part(self.TOTAL)
        return Row(tx, 'other', self.TOTAL, lambda: self.draft(order, self.PART).action_post(), (self.PART,), left=self.rest)

    def row_cancelled_keeping_money_nothing_waited_for(self):
        """The order was open and short of what it asked, so its receipt had no cause."""
        order, tx = self._cancelled_keeping_a_part(self.PART)
        return Row(tx, 'pending', self.PART, lambda: self.draft(order, self.PART).action_post(), (self.PART,))

    def row_confirmed_with_an_unpaid_invoice_on_another_account(self):
        """Nothing can match it: a person has to look, here by withdrawing the invoice."""
        order = self.confirmed()
        with self.another_receivable(order.partner_invoice_id.commercial_partner_id):
            invoice = self.draft(order)
            invoice.action_post()

        def withdraw():
            invoice.button_draft()
            invoice.button_cancel()
        return Row(self.captured(order, self.TOTAL), 'other', self.TOTAL, withdraw, (self.TOTAL,))


@tagged('post_install', '-at_install', 'liwan')
class TestCauseOfACancelledOrder(ReceiptMoves, LiwanRefundCase):

    @mute_logger(LOGGER)
    def test_a_cancelled_order_owes_no_invoice(self):
        self.refuse_invoices()
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.assertEqual(tx.liwan_invoice_cause, 'other')
        self.service_api._liwan_request_cancel(order)
        self.assertEqual((tx.liwan_invoice_cause, order.liwan_refund_due_amount), (False, 115.0))
        self.finish_due()
        self.record(order, 115.0, 'PAY1-R-1')
        self.assertEqual((order.liwan_refund_due_amount, order.invoice_ids.ids), (0.0, []))

    @mute_logger(LOGGER)
    def test_a_cancelled_order_that_keeps_money_without_an_invoice_stays_flagged(self):
        refusal = self.refuse_invoices()
        self.rules(refund_policy='none')
        order = self.online_order()
        tx = self.captured(order, 115.0)
        self.cancel_by_customer(order, hours_before=1)
        self.assertEqual((order.state, order.liwan_retained_amount, order.liwan_refund_due_amount), ('cancel', 115.0, 0.0))
        refusal['on'] = False
        self.finish_due()
        self.age(tx, hours=2)
        self.assertEqual((tx.liwan_invoice_cause, order.invoice_ids.ids), ('other', []))
        self.assertTrue(self.service_api._liwan_summary(order)['needs_attention'])
        invoiced = self.paid_order()
        self.cancel_by_customer(invoiced, hours_before=1)
        self.assertFalse(invoiced.transaction_ids.liwan_invoice_cause)

    @mute_logger(LOGGER)
    def test_the_cause_of_a_refund_is_left_alone(self):
        """A refund waits for a credit note, not for what a receipt waits for."""
        order = self.online_order()
        tx = self.captured(order, 115.0)
        refund = self.gateway_refund(tx, 15.0)
        refund.write({'sale_order_ids': [Command.set(order.ids)], 'liwan_invoice_cause': 'pending'})
        order._liwan_drop_causes()
        self.assertEqual((order.state, refund.liwan_invoice_cause), ('sale', 'pending'))
        order.liwan_retained_amount = 100.0
        order._action_cancel()
        order._liwan_drop_causes()
        self.assertEqual((order.state, refund.liwan_invoice_cause, tx.liwan_invoice_cause), ('cancel', 'pending', False))

    @mute_logger(LOGGER)
    def test_what_follows_a_payment_of_a_cancelled_order_is_retried_while_its_money_is_open(self):
        order = self.online_order()
        self.service_api._liwan_request_cancel(order)
        refusal = self.refuse('payment.transaction', '_liwan_after_receipt')
        tx = self.captured(order, 115.0)
        self.assert_recorded(tx, 115.0)
        self.assertEqual((order.state, tx.liwan_invoice_cause, order.liwan_refund_due_amount), ('cancel', 'follow_up', 115.0))
        self.finish_due()
        self.assertEqual(tx.liwan_invoice_cause, 'follow_up')
        refusal['on'] = False
        self.finish_due()
        self.assertEqual((order.state, tx.liwan_invoice_cause, order.invoice_ids.ids), ('cancel', False, []))

    @mute_logger(LOGGER)
    def test_money_given_back_ends_what_follows_the_payment(self):
        order = self.online_order()
        self.service_api._liwan_request_cancel(order)
        self.refuse('payment.transaction', '_liwan_after_receipt')
        tx = self.captured(order, 115.0)
        self.assertEqual(tx.liwan_invoice_cause, 'follow_up')
        self.record(order, 115.0, 'PAY1-R-2')
        self.assertEqual((order.liwan_refund_due_amount, tx.liwan_invoice_cause), (0.0, False))


@tagged('post_install', '-at_install', 'liwan')
class TestFinishOnRealCursors(ReceiptMoves, CommittedChargeCase):
    """Two finishes of one order at once: the second waits for the order row and, on a fresh read, makes nothing."""

    def order_with_a_waiting_receipt(self, world):
        """Commit in ``world`` a confirmed deposit order whose captured receipt still waits for its invoice."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            world.automatic = env['ir.config_parameter'].get_param(AUTOMATIC_INVOICE)
            env['ir.config_parameter'].set_param(AUTOMATIC_INVOICE, 'True')
            partner = env['res.partner'].browse(world.partner_id)
            product = env['product.product'].create({
                'name': world.label, 'type': 'service', 'list_price': 115.0, 'taxes_id': [Command.clear()],
            })
            service = env['liwan.payments.service']
            order = service._liwan_new_order(env.company, partner, 0.3)
            service._liwan_add_line(order, product)
            order = env['sale.order'].browse(order.id)
            order.action_confirm()
            tx = env['payment.transaction'].create({
                'provider_id': world.provider_id, 'payment_method_id': env.ref('payment.payment_method_card').id,
                'reference': f'{world.label} deposit', 'amount': order._get_prepayment_required_amount(),
                'currency_id': order.currency_id.id, 'partner_id': partner.id, 'operation': 'online_redirect',
                'sale_order_ids': [Command.set(order.ids)],
            })
            tx._set_done()
            refusal = self.refuse('payment.transaction', '_liwan_make_order_invoices')
            tx._post_process()
            refusal['on'] = False
            self.assertEqual((tx.liwan_invoice_cause, bool(tx.payment_id)), ('other', True))
            world.order_id, world.tx_id, world.product_id = order.id, tx.id, product.id

    def finish(self, cursor, world):
        env = api.Environment(cursor, SUPERUSER_ID, world.context)
        env['liwan.payments.service']._liwan_finish_order(env['sale.order'].browse(world.order_id))

    def invoices(self, world):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            return len(env['sale.order'].browse(world.order_id).invoice_ids)

    def discard(self, world):
        if not hasattr(world, 'order_id'):
            super().discard(world)
            return
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            order, tx = env['sale.order'].browse(world.order_id), env['payment.transaction'].browse(world.tx_id)
            env['account.move.line'].search([('partner_id', '=', world.partner_id)]).remove_move_reconcile()
            payment, invoices = tx.payment_id, order.invoice_ids
            payment.action_draft()
            payment.move_id.with_context(force_delete=True).unlink()
            payment.exists().unlink()
            invoices.button_draft()
            invoices.with_context(force_delete=True).unlink()
            tx.unlink()
            order._action_cancel()
            order.unlink()
            env['product.product'].browse(world.product_id).product_tmpl_id.unlink()
            env['ir.config_parameter'].set_param(AUTOMATIC_INVOICE, world.automatic)
        super().discard(world)

    @mute_logger('odoo.sql_db', LOGGER)
    def test_the_second_finish_waits_and_makes_nothing(self):
        world = self.committed_world()
        try:
            self.order_with_a_waiting_receipt(world)
            with self.registry.cursor() as first, self.registry.cursor() as second:
                late = api.Environment(second, SUPERUSER_ID, world.context)['payment.transaction'].browse(world.tx_id)
                self.assertEqual(late.liwan_invoice_cause, 'other')
                self.finish(first, world)
                second.execute("SET LOCAL lock_timeout = '500ms'")
                with self.assertRaises(LockNotAvailable), second.savepoint():
                    self.finish(second, world)
                first.commit()
                with self.assertRaises(SerializationFailure):
                    self.finish(second, world)
                second.rollback()
                self.finish(second, world)
                second.commit()
            self.assertEqual(self.invoices(world), 1)
        finally:
            self.discard(world)
