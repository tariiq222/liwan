# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Recording a captured payment of an order: the payment entry always, whatever becomes of the confirmation and the invoice."""
import logging
from collections import defaultdict

from psycopg2 import OperationalError
from psycopg2.errors import SerializationFailure

from odoo import Command, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, LockError

from .order_service import FINISHED_BY_CALLER, OPEN_STATES
from .sale_order import FOLLOW_UP, MAIL_AFTER_CONFIRMATION
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

_logger = logging.getLogger(__name__)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    # Why what this recorded receipt is owed was not done yet: the confirmation of its order, its invoice, or what listens to it.
    # On a refund: why its credit note was not made yet.
    # Empty when nothing waits. ``pending`` was not tried yet, or could not be tried where the payment arrived. Other addons add theirs.
    liwan_invoice_cause = fields.Selection(
        [
            ('pending', "Not tried yet"), ('order_refused', "The order could not be confirmed"),
            (FOLLOW_UP, "What follows the payment was refused"), ('other', "Refused"),
        ],
        copy=False, readonly=True, index='btree_not_null',
    )
    # When a run last tried to finish this receipt: each run takes the longest untried first. Empty while nobody tried.
    liwan_invoice_tried_at = fields.Datetime(copy=False, readonly=True)

    def _post_process(self):
        """Record these payments and tell who listens. Only the call that records a payment tells; a repeated one does not.

        A refund of an order that is recorded here waits for the cron, unless the caller finishes it (``FINISHED_BY_CALLER``)."""
        fresh = self.filtered(lambda tx: tx._liwan_is_receipt() and not tx.is_post_processed)
        refunds = self.filtered(lambda tx: tx.state == 'done' and tx.operation == 'refund' and not tx.is_post_processed)
        # The order rows first, then the transactions: the order every finish takes them in.
        (fresh | refunds.source_transaction_id).sale_order_ids._liwan_take()
        super()._post_process()
        for tx in fresh:
            for order in tx.sale_order_ids:
                order._liwan_due_receipts().filtered(lambda due: not due.liwan_invoice_cause)._liwan_wait(tx.liwan_invoice_cause or 'pending')
            tx._liwan_tell_recorded()
        if not self.env.context.get(FINISHED_BY_CALLER):
            refunds.filtered('source_transaction_id.sale_order_ids')._liwan_wait('pending')

    # ---- the steps of recording ----

    def _liwan_is_receipt(self):
        """Whether this is money the gateway captured: no refund and no check of a card."""
        self.ensure_one()
        return self.state == 'done' and self.operation not in ('refund', 'validation')

    def _check_amount_and_confirm_order(self):
        """Confirm the order of each payment, without ever losing a captured payment to a confirmation that is refused.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9): stock confirms and invoices before it
        creates the payment entry, so a refusal of either rolls the entry back. Remove it, with ``_invoice_sale_orders``, when
        ``test_canary_stock_still_loses_the_payment_when_the_invoice_fails`` fails.
        """
        confirmed = self.env['sale.order']
        for tx in self:
            if not tx._liwan_is_receipt():
                orders, error = tx._liwan_confirm_paid_order(), None
            else:
                orders, error = tx._liwan_attempt(tx._liwan_confirm_paid_order)
            if error:
                tx._liwan_wait(self.env['liwan.payments.service']._liwan_invoice_cause_of(error, 'order_refused'))
            elif orders:
                tx._liwan_mail_confirmation(orders)
                confirmed |= orders
        return confirmed

    def _invoice_sale_orders(self):
        """Invoice the order of each payment, without ever losing a captured payment to an invoice that is refused.

        The same local workaround as ``_check_amount_and_confirm_order``. A payment that is recorded already is left to
        ``liwan.payments.service._liwan_finish_order``: stock would invoice it a second time.
        """
        for tx in self.filtered(lambda tx: tx.sale_order_ids and not tx.payment_id):
            _made, error = tx._liwan_attempt(tx._liwan_make_order_invoices)
            if isinstance(error, AccessError) and not isinstance(error, LiwanAccessRule):
                # Whoever brought the payment may not post here; the cron may.
                tx._liwan_wait('pending')
            elif error:
                tx._liwan_wait(self.env['liwan.payments.service']._liwan_invoice_cause_of(error))

    def _liwan_attempt(self, step):
        """Run ``step`` in a savepoint of its own: ``(its result, None)``, or ``(None, the refusal)`` once it is undone.

        A conflict with another transaction is no refusal: it is raised, and the whole recording runs again later. Nothing
        that outlives a rollback (a mail, a post-commit hook) belongs in a step.
        """
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                return step(), None
        except (LockError, ConcurrencyError, OperationalError):
            raise
        except Exception as error:  # noqa: BLE001 - whatever was refused, the payment entry stays
            if getattr(error, 'status', None) == 409:
                raise
            # The class only: a message can name the customer. What was refused before is known: it is no new error.
            level = logging.WARNING if self.liwan_invoice_cause not in (False, 'pending') else logging.ERROR
            _logger.log(level, 'A step after the capture of payment transaction %s was refused (%s); the payment stays', self.reference, type(error).__name__)
            return None, error

    def _liwan_wait(self, cause):
        """Leave ``cause`` on these receipts: they wait for the finishing cron, which runs now for a ``pending`` one."""
        if not self:
            return
        pending = cause == 'pending'
        self.write({'liwan_invoice_cause': cause, 'liwan_invoice_tried_at': False if pending else fields.Datetime.now()})
        if pending:
            self.env['liwan.payments.service']._liwan_finish_soon()

    def _liwan_stop_waiting(self):
        """Nothing is owed to these receipts any more. The moment is kept: the late invoices of a finished receipt are mailed by it."""
        self.write({'liwan_invoice_cause': False, 'liwan_invoice_tried_at': fields.Datetime.now()})

    def _liwan_confirm_paid_order(self):
        """Confirm the order this payment paid for; the orders it confirmed. An application takes its own orders over."""
        self.ensure_one()
        quiet = self.with_context(**{MAIL_AFTER_CONFIRMATION: True})
        return super(PaymentTransaction, quiet)._check_amount_and_confirm_order().with_env(self.env)

    def _liwan_mail_confirmation(self, orders):
        """Tell the customer that this payment confirmed ``orders``, once the confirmation can no longer be undone."""
        orders._send_order_confirmation_mail()

    def _liwan_make_order_invoices(self):
        """Make and post what the order owes this payment, at the capture and in the cron alike: the final invoice once the
        payments up to this one pay the order whole, else a deposit invoice. An application takes its own orders over.

        A deposit is for no more than the order owes and than this payment has open, less what the posted invoices it may still
        pay ask for: they come first. Nothing is made of an order that owes nothing (``sale.order._liwan_invoice_owed``), nor
        beside a draft of it, which is someone's work in progress.
        """
        self.ensure_one()
        orders = self.sale_order_ids
        if any(order.state != 'sale' for order in orders) or orders._liwan_draft_invoices():
            return
        claimed = sum(self._liwan_payable_invoices().mapped('amount_residual'))
        amount = min(self._liwan_open_amount() - claimed, *(order._liwan_invoice_owed() for order in orders))
        if self.currency_id.compare_amounts(amount, 0.0) <= 0:
            return
        known = self.invoice_ids
        if len(orders) > 1 or self._liwan_pays_the_rest():
            super()._invoice_sale_orders()
        else:
            self._liwan_draft_deposit(amount)
        self._liwan_post_made_invoices(known)

    def _liwan_pays_the_rest(self):
        """Whether the payments of the order up to this one, less their refunds, pay it whole. One recorded later is not counted:
        it gets an invoice of its own."""
        order = self.sale_order_ids
        paid = order.transaction_ids.filtered(lambda tx: tx._liwan_is_receipt() and (tx.id <= self.id or not tx.payment_id))
        return self.currency_id.compare_amounts(sum(tx._liwan_net_amount() for tx in paid), order.amount_total) >= 0

    def _liwan_draft_deposit(self, amount):
        """Draft the deposit invoice of ``amount`` for this payment."""
        order = self.sale_order_ids.with_company(self.sale_order_ids.company_id)
        deposit = order.with_context(downpayment_fixed_amount=amount)._generate_downpayment_invoices()
        deposit._portal_ensure_token()
        self.invoice_ids |= deposit

    def _liwan_post_made_invoices(self, known):
        """Post the drafts just made for this payment, each linked to the receipts it is for and to no other. A draft it was
        linked to before (``known``) is someone's and stays one.

        Stock links an invoice to every open receipt of the order and matches it with all of them as it posts. A deposit
        invoice is for its one receipt; a final one is for this receipt and those before it. It would match what went back of
        them too, so their refunds are taken off first. A receipt the ledger still holds more open of, because a refund is not
        recorded yet or stands on another account, is not linked: ``_liwan_match_open_invoices`` gives the invoice its share
        later. Stock also forgets the invoices this payment was linked to before.
        """
        made = (self.invoice_ids - known).filtered(lambda move: move.state == 'draft')
        self.invoice_ids |= known
        for invoice in made:
            deposit = invoice._is_downpayment()
            receipts = self if deposit else self | invoice.transaction_ids.filtered(lambda tx: tx.id < self.id)
            receipts._liwan_reconcile_own_refunds()
            invoice.transaction_ids = receipts if deposit else receipts.filtered(
                lambda tx: tx.currency_id.compare_amounts(tx._liwan_ledger_open(), tx._liwan_open_amount()) <= 0,
            )
            self.env['liwan.payments.service']._liwan_post_order_documents(self.sale_order_ids, invoice)

    def _liwan_after_receipt(self):
        """Extension point: this payment is recorded. It runs again: after a refusal, and when the order is confirmed or finished."""

    def _liwan_tell_recorded(self):
        """Run what listens to this recorded payment. A refusal is retried while the payment holds money, also once the order is
        cancelled; an order that is still open is told again with its confirmation."""
        _told, error = self._liwan_attempt(self._liwan_after_receipt)
        holds_money = self.currency_id.compare_amounts(self._liwan_net_amount(), 0.0) > 0
        if error and holds_money and self.sale_order_ids.filtered(lambda order: order.state not in OPEN_STATES):
            self._liwan_wait(FOLLOW_UP)
        elif self.liwan_invoice_cause == FOLLOW_UP:
            self._liwan_stop_waiting()

    # ---- finishing a recorded receipt ----

    def _liwan_net_amount(self):
        """What this payment still holds: its amount less its done refunds."""
        self.ensure_one()
        return self.amount + sum(self._liwan_done_refunds().mapped('amount'))

    def _liwan_done_refunds(self):
        """The done refunds of this payment: negative child transactions."""
        return self.child_transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation == 'refund')

    def _liwan_credit_notes_in(self, state):
        """The credit notes in ``state`` that are linked to these refunds."""
        return self.invoice_ids.filtered(lambda move: move.move_type == 'out_refund' and move.state == state)

    def _liwan_forget_cancelled_notes(self):
        """Unlink the cancelled credit notes from these refunds: they credit nothing, and each refund needs another."""
        cancelled = self._liwan_credit_notes_in('cancel')
        if cancelled:
            self.invoice_ids -= cancelled
            self.payment_id.invoice_ids -= cancelled

    def _liwan_lacks_entry(self):
        """Whether this payment is recorded without a journal entry: the ledger can match it with nothing."""
        self.ensure_one()
        return bool(self.payment_id and not self.payment_id.move_id and self.payment_id.state not in ('canceled', 'rejected'))

    def _liwan_open_amount(self):
        """What of this payment nothing took yet: its residual on the customer's account, less its refunds that are not matched
        there. One that is not recorded yet is open for all it holds; one without a journal entry for what its posted invoices
        leave of it."""
        self.ensure_one()
        if not self.payment_id:
            return self._liwan_net_amount()
        if self._liwan_lacks_entry():
            billed = self._liwan_billed_without_entry()
            return self.currency_id.round(self._liwan_net_amount() - sum(part for (tx, _invoice), part in billed.items() if tx == self))
        refunds = self._liwan_done_refunds()
        lines = (self.payment_id | refunds.payment_id)._liwan_open_receivables()
        unrecorded = refunds.filtered(lambda tx: not tx.payment_id)
        return self.currency_id.round(sum(unrecorded.mapped('amount')) - sum(lines.mapped('amount_residual_currency')))

    def _liwan_ledger_open(self):
        """What the ledger holds open of this payment, and stock would match, whatever went back of it."""
        self.ensure_one()
        return self.currency_id.round(-sum(self.payment_id._liwan_open_receivables().mapped('amount_residual_currency')))

    def _liwan_billed_without_entry(self):
        """``{(receipt, invoice): amount}``: what the posted invoices bill of each payment without a journal entry, among those of
        the orders of this payment.

        The ledger cannot tell: the invoice looks open until a bank line settles it, and nothing names the payment then. So an
        invoice counts for its total, less its credit notes and what its receipts with an entry paid of it, and is shared among
        its receipts without one, the oldest first, each for no more than the older invoices left of it.
        """
        orders = self.sale_order_ids
        receipts = (self | orders.transaction_ids | orders.invoice_ids.transaction_ids).filtered(
            lambda tx: tx._liwan_is_receipt() and tx._liwan_lacks_entry(),
        ).sorted('id')
        left = {tx: tx._liwan_net_amount() for tx in receipts}
        billed = defaultdict(float)
        for invoice in receipts.invoice_ids.filtered(lambda move: move.state == 'posted' and move.move_type == 'out_invoice').sorted('id'):
            credited = invoice.reversal_move_ids.filtered(lambda move: move.state == 'posted')
            entries = invoice.transaction_ids.payment_id.move_id
            matched = invoice.line_ids.matched_credit_ids.filtered(lambda partial, entries=entries: partial.credit_move_id.move_id in entries)
            share = invoice.amount_total - sum(credited.mapped('amount_total')) - sum(matched.mapped('debit_amount_currency'))
            for tx in receipts.filtered(lambda tx, invoice=invoice: invoice in tx.invoice_ids):
                part = max(min(left[tx], share), 0.0)
                billed[tx, invoice] = part
                left[tx] -= part
                share -= part
        return billed

    def _liwan_payable_invoices(self):
        """The open posted invoices of the order that this payment may still pay, the oldest first. One that bills other payments
        without a journal entry is settled, although the ledger shows it open, and such a payment pays none itself."""
        self.ensure_one()
        unpaid = self.env['account.move'].union(*(order._liwan_unpaid_invoices() for order in self.sale_order_ids))
        if self._liwan_lacks_entry():
            return unpaid.browse()
        billed = self._liwan_billed_without_entry()

        def settled(invoice):
            paid = sum(part for (_tx, move), part in billed.items() if move == invoice)
            return invoice.currency_id.compare_amounts(paid, invoice.amount_residual) >= 0
        return unpaid.filtered(lambda invoice: not settled(invoice))

    def _liwan_reconcile_own_refunds(self):
        """Reconcile each of these payments with its own recorded refunds, so what went back of it can pay nothing. It needs no
        invoice, and a second call finds nothing to do."""
        for tx in self:
            held = tx.payment_id._liwan_open_receivables()
            refunded = tx._liwan_done_refunds().payment_id._liwan_open_receivables()
            refunded = refunded.filtered(lambda line, held=held: line.account_id in held.account_id)
            if refunded:
                (held | refunded).reconcile()

    def _liwan_match_open_invoices(self):
        """Match the open money of this receipt with the open invoices of its order, the oldest first.

        Stock matches all that a payment has left on the account. An invoice that would take more than is open, because a refund
        is not recorded yet or stands on another account, is left for a later run.
        """
        if self.currency_id.compare_amounts(self._liwan_open_amount(), 0.0) <= 0:
            return
        invoices = self._liwan_payable_invoices()
        if invoices:
            self._liwan_reconcile_own_refunds()
        for invoice in invoices:
            accounts = invoice.line_ids.filtered(lambda line: line.display_type == 'payment_term').account_id
            for line in self.payment_id._liwan_open_receivables().filtered(lambda line, accounts=accounts: line.account_id in accounts):
                taken = min(invoice.amount_residual, -line.amount_residual_currency)
                if self.currency_id.compare_amounts(taken, self._liwan_open_amount()) <= 0:
                    invoice.transaction_ids = [Command.link(self.id)]
                    invoice.js_assign_outstanding_line(line.id)

    def _liwan_make_due_invoice(self):
        """Make and post the invoice this recorded receipt waits for; nothing beside a draft of its order, which may be it."""
        if not self.sale_order_ids._liwan_draft_invoices():
            self._liwan_make_order_invoices()

    def _liwan_stamp_try(self):
        """Stamp the start of a try of this receipt; False when another transaction holds it, which leaves it to that one."""
        try:
            with self.env.cr.savepoint():
                if not self.try_lock_for_update(allow_referencing=True):
                    return False
                self.liwan_invoice_tried_at = fields.Datetime.now()
        except SerializationFailure:
            return False
        return True
