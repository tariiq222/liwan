# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections.abc import Callable
from contextlib import contextmanager
from datetime import timedelta
from typing import NamedTuple

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.models import BaseModel
from odoo.tools import mute_logger

LOGGER = 'odoo.addons.liwan_payments.models.payment_transaction'
# What a refused step after the capture is logged by.
RECEIPT_LOGGER = 'odoo.addons.liwan_payments.models.payment_receipt'


class ReceiptMoves:
    """What the tests of a receipt share: a step that is refused until it is allowed again, and one run of the finishing cron.
    ``self.mailed`` collects the documents ``_send_invoice`` or the hourly run would e-mail and marks them sent, instead of
    rendering and sending them: it stands in for stock's method and for those of ``liwan_payments_notify``, whichever is installed."""

    def setUp(self):
        super().setUp()
        self.mailed = []

        def mail(moves):
            ready = moves.filtered(
                lambda move: move.state == 'posted' and not move.is_move_sent and move._is_ready_to_be_sent(),
            )
            ready.is_move_sent = True
            self.mailed.extend(ready.ids)
        self.patch(type(self.env['account.move']), '_liwan_mail_online_documents', mail)
        self.patch(type(self.env['payment.transaction']), '_send_invoice', lambda transactions: mail(transactions.invoice_ids))

    def refuse(self, model, method, refuses=lambda records: True, error=UserError):
        """Make ``method`` of ``model`` raise ``error`` while ``refuses(records)`` holds; returns the switch, ``{'on': bool}``."""
        Model = type(self.env[model])
        original = getattr(Model, method)
        switch = {'on': True}

        def refused(records, *args, **kwargs):
            if switch['on'] and refuses(records):
                message = f'{method} is refused'
                raise error(message)
            return original(records, *args, **kwargs)
        self.patch(Model, method, refused)
        return switch

    def refuse_invoices(self):
        return self.refuse('account.move', 'action_post', lambda moves: any(move.is_invoice() for move in moves))

    def finish_due(self):
        """Run the cron an hour after the last run; its commits are no-ops inside the test transaction."""
        earlier = fields.Datetime.now() - timedelta(hours=1)
        self.env['payment.transaction'].search([
            ('liwan_invoice_tried_at', '>', earlier), '|', ('liwan_invoice_cause', '!=', False), ('is_post_processed', '=', False),
        ]).liwan_invoice_tried_at = earlier
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))
        self.env['liwan.payments.service']._liwan_cron_finish_due_invoices()
        self.env.invalidate_all()

    def past_deadline(self, order):
        order.liwan_payment_deadline = fields.Datetime.subtract(fields.Datetime.now(), minutes=1)
        return order

    def notify(self, tx):
        """One delivery of the gateway's successful notification of ``tx``, recorded as the relay does."""
        tx._process('paymob', self.paymob_notification(tx, round(tx.amount * 100)))
        tx._liwan_post_process_now()

    def captured(self, order, amount):
        """A checkout of ``amount`` for ``order`` that the gateway captured, recorded as the relay does."""
        tx = self.paymob_transaction(amount, sale_order_ids=[Command.set(order.ids)], partner_id=order.partner_id.id)
        self.notify(tx)
        return tx

    def captured_without_entry(self, order, amount):
        """As ``captured``, for a payment that is recorded without a journal entry: only this one, the later ones have theirs."""
        self.patch(type(self.env['account.move']), '_get_invoice_in_payment_state', lambda move: 'in_payment')
        lines = self.paymob.sudo().journal_id.inbound_payment_method_line_ids
        accounts = {line: line.payment_account_id for line in lines}
        lines.payment_account_id = False
        tx = self.captured(order, amount)
        self.assertFalse(tx.payment_id.move_id)
        for line, account in accounts.items():
            line.payment_account_id = account or self.env['account.payment']._get_outstanding_account('inbound')
        return tx

    def gateway_refund(self, tx, amount, recorded=True):
        """A refund of ``tx`` the gateway made: the service refuses one while the order is open."""
        refund = tx._create_child_transaction(amount, is_refund=True)
        refund._set_done()
        if recorded:
            refund._post_process()
        return refund

    @contextmanager
    def another_receivable(self, customer):
        """What is booked on ``customer`` inside this block stands on another receivable account than the rest."""
        usual = customer.property_account_receivable_id
        customer.property_account_receivable_id = usual.copy({'code': 'LW.OTHER.RECEIVABLE'})
        try:
            yield
        finally:
            customer.property_account_receivable_id = usual

    def settle_by_bank(self, invoice):
        """A bank statement line that brings all ``invoice`` still asks for, matched with it."""
        line = self.env['account.bank.statement.line'].create({
            'journal_id': self.paymob.sudo().journal_id.id, 'payment_ref': 'Payout', 'amount': invoice.amount_residual,
            'partner_id': invoice.commercial_partner_id.id,
        })
        _bank, received, _other = line._seek_for_lines()
        asked = invoice.line_ids.filtered(lambda item: item.display_type == 'payment_term')
        received.account_id = asked.account_id
        (received | asked).reconcile()
        self.assertEqual(invoice.amount_residual, 0.0)

    def left_open(self, tx):
        """What the ledger still holds open of the payment of ``tx``."""
        return -sum(tx.payment_id.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable',
        ).mapped('amount_residual'))

    def assert_recorded(self, tx, amount):
        self.assertEqual((tx.state, tx.is_post_processed, tx.payment_id.amount), ('done', True, amount))
        self.assertIn(tx.payment_id.state, ('in_process', 'paid'))
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)


class Row(NamedTuple):
    """One row of the table of ``liwan_payments/README.md`` ("What a receipt waits for"): the receipt ``tx`` once the cron ran,
    the cause it keeps, what is still open of it, and what ends the wait (none for a finished one). Then the posted invoices of
    the order, in order of amount, what is left open of the receipt and what they still ask for."""

    tx: BaseModel
    cause: str | bool = False
    open: float = 0.0
    ends: Callable | None = None
    billed: tuple = ()
    left: float = 0.0
    unpaid: float = 0.0


class ReceiptTable(ReceiptMoves):
    """The table itself, for one kind of order: every row ends finished without a cause, or waiting with a cause some event ends.

    The kind gives ``TOTAL``, ``ASKED_ORDER`` (an open order that asks a share of it), ``give_back``, and what a held
    confirmation raises and leaves. An order of ``TOTAL`` is paid in parts of ``PART`` and the rest."""

    allow_inherited_tests_method = True
    PART = 30.0
    HELD_CAUSE = 'order_refused'
    # What is open of a payment of the whole order that arrived beside a draft deposit of ``PART``.
    BESIDE_DRAFT = None

    def held_error(self, message):
        return UserError(message)

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].sudo().set_param('sale.automatic_invoice', 'True')
        self.rest = self.TOTAL - self.PART
        self.refused = self.refuse('sale.order', 'action_confirm')
        self.held = self.refuse('sale.order', 'action_confirm', error=self.held_error)
        self.unbilled = self.refuse('liwan.payments.service', '_liwan_post_order_documents')
        self.elsewhere = {'on': False}
        Order = type(self.env['sale.order'])
        owed, held = Order._liwan_invoice_owed, Order._liwan_confirmation_held
        self.patch(Order, '_liwan_invoice_owed', lambda order: 0.0 if self.elsewhere['on'] else owed(order))
        self.patch(Order, '_liwan_confirmation_held', lambda order: self.held['on'] or held(order))
        self.allow_all()

    def allow_all(self):
        for switch in (self.refused, self.held, self.unbilled, self.elsewhere):
            switch['on'] = False

    def confirmed(self, share=1.0):
        order = self.asked_order(share)
        order.action_confirm()
        return order

    def draft(self, order, amount=None):
        """A draft of staff: a deposit invoice of ``amount``, or the invoice of the whole order."""
        if amount:
            return order.with_context(downpayment_fixed_amount=amount)._generate_downpayment_invoices()
        order._force_lines_to_invoice_policy_order()
        return order._create_invoices(final=True)

    def still_open(self, tx):
        """What the ledger holds open of the payment of ``tx``, less what was given back of it and is matched with nothing yet."""
        payments = tx.payment_id | tx.child_transaction_ids.payment_id
        lines = payments.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        return tx.currency_id.round(-sum(lines.mapped('amount_residual_currency')))

    # ---- an open order ----

    def row_open_refused(self):
        self.refused['on'] = True
        tx = self.captured(self.asked_order(), self.TOTAL)
        return Row(tx, 'order_refused', self.TOTAL, self.allow_all, (self.TOTAL,))

    def row_open_held(self):
        self.held['on'] = True
        tx = self.captured(self.asked_order(), self.TOTAL)
        return Row(tx, self.HELD_CAUSE, self.TOTAL, self.allow_all, (self.TOTAL,))

    def row_open_held_and_given_back_whole(self):
        self.held['on'] = True
        tx = self.captured(self.asked_order(), self.TOTAL)
        self.give_back(tx, self.TOTAL)
        return Row(tx)

    def row_open_held_and_given_back_below_what_it_asks(self):
        self.held['on'] = True
        tx = self.captured(self.asked_order(), self.TOTAL)
        self.give_back(tx, self.PART)
        return Row(tx, left=self.rest)

    def row_open_held_and_given_back_down_to_what_it_asks(self):
        self.held['on'] = True
        tx = self.captured(self.asked_order(0.5), self.TOTAL)
        self.give_back(tx, self.PART)
        return Row(tx, self.HELD_CAUSE, self.rest, self.allow_all, (self.rest,))

    def row_open_and_short(self):
        return Row(self.captured(self.asked_order(), self.PART), left=self.PART)

    # ---- a confirmed order ----

    def row_confirmed_and_invoiced(self):
        return Row(self.captured(self.asked_order(), self.TOTAL), billed=(self.TOTAL,))

    def row_confirmed_owes_an_invoice(self):
        self.unbilled['on'] = True
        tx = self.captured(self.asked_order(), self.TOTAL)
        return Row(tx, 'other', self.TOTAL, self.allow_all, (self.TOTAL,))

    def row_confirmed_owes_the_rest_beside_a_deposit_posted_since(self):
        """The case of 90 with a deposit of 30: the match of the 30 is not the end of the other 60."""
        self.unbilled['on'] = True
        order = self.asked_order()
        tx = self.captured(order, self.TOTAL)
        self.draft(order, self.PART).action_post()
        return Row(tx, 'other', self.rest, self.allow_all, (self.PART, self.rest))

    def row_confirmed_owes_the_rest_beside_a_deposit_posted_before(self):
        order = self.confirmed()
        self.draft(order, self.PART).action_post()
        self.unbilled['on'] = True
        return Row(self.captured(order, self.TOTAL), 'other', self.rest, self.allow_all, (self.PART, self.rest))

    def row_confirmed_with_an_unpaid_deposit(self):
        order = self.confirmed()
        self.draft(order, self.PART).action_post()
        return Row(self.captured(order, self.TOTAL), billed=(self.PART, self.rest))

    def row_confirmed_with_an_unpaid_deposit_and_paid_in_part(self):
        order = self.confirmed(0.5)
        self.draft(order, self.PART).action_post()
        return Row(self.captured(order, self.PART + 20.0), billed=(20.0, self.PART))

    def row_confirmed_with_an_unpaid_invoice(self):
        order = self.confirmed()
        self.draft(order).action_post()
        return Row(self.captured(order, self.TOTAL), billed=(self.TOTAL,))

    def row_confirmed_with_an_unpaid_invoice_and_given_back_in_part(self):
        """What was given back pays no invoice."""
        order = self.asked_order(0.5)
        self.held['on'] = True
        tx = self.captured(order, self.TOTAL)
        self.give_back(tx, self.PART)
        self.allow_all()
        order.action_confirm()
        invoice = self.draft(order)
        invoice.transaction_ids = False
        invoice.action_post()
        return Row(tx, billed=(self.TOTAL,), unpaid=self.PART)

    def _beside_a_draft(self, end, billed):
        order = self.confirmed()
        draft = self.draft(order)
        return Row(self.captured(order, self.TOTAL), 'pending', self.TOTAL, lambda: end(draft), billed)

    def row_confirmed_with_a_draft_that_is_posted(self):
        return self._beside_a_draft(lambda draft: draft.action_post(), (self.TOTAL,))

    def row_confirmed_with_a_draft_that_is_cancelled(self):
        return self._beside_a_draft(lambda draft: draft.button_cancel(), (self.TOTAL,))

    def row_confirmed_with_a_draft_that_is_deleted(self):
        return self._beside_a_draft(lambda draft: draft.unlink(), (self.TOTAL,))

    def row_confirmed_with_a_draft_deposit(self):
        """The other case of 90 and 30: what the draft claims is matched once it is posted."""
        order = self.confirmed()
        draft = self.draft(order, self.PART)
        return Row(self.captured(order, self.TOTAL), 'pending', self.BESIDE_DRAFT, draft.action_post, (self.PART, self.rest))

    def row_confirmed_and_paid_twice(self):
        order = self.asked_order()
        self.captured(order, self.TOTAL)
        return Row(self.captured(order, self.TOTAL), left=self.TOTAL, billed=(self.TOTAL,))

    def row_confirmed_and_invoiced_elsewhere(self):
        self.elsewhere['on'] = True
        return Row(self.captured(self.asked_order(), self.TOTAL), left=self.TOTAL)

    # ---- a cancelled order ----

    def row_cancelled_before_its_invoice(self):
        self.unbilled['on'] = True
        order = self.asked_order()
        tx = self.captured(order, self.TOTAL)
        order._action_cancel()
        return Row(tx, left=self.TOTAL)

    def row_cancelled_while_refused(self):
        self.refused['on'] = True
        order = self.asked_order()
        tx = self.captured(order, self.TOTAL)
        order._action_cancel()
        return Row(tx, left=self.TOTAL)

    # ---- the test ----

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_every_row_of_the_table_is_finished_or_waits_for_an_event(self):
        for name in sorted(name for name in dir(self) if name.startswith('row_')):
            with self.subTest(row=name.removeprefix('row_')):
                self.allow_all()
                row = getattr(self, name)()
                tx, order = row.tx, row.tx.sale_order_ids
                self.assertEqual(bool(row.cause), bool(row.ends))
                for _run in range(2 if row.ends else 0):
                    self.finish_due()
                    self.assertEqual((tx.liwan_invoice_cause, self.still_open(tx)), (row.cause, row.open))
                    self.assertTrue(tx.liwan_invoice_tried_at, 'a wait that was tried rests until the next hour')
                if row.ends:
                    row.ends()
                for _run in range(2):
                    self.finish_due()
                    posted = order.invoice_ids.filtered(lambda move: move.state == 'posted')
                    self.assertEqual((tx.liwan_invoice_cause, self.still_open(tx)), (False, row.left))
                    self.assertEqual(tuple(sorted(posted.mapped('amount_total'))), row.billed)
                    self.assertEqual(sum(posted.mapped('amount_residual')), row.unpaid)
