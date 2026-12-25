# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Recording a captured payment of an order: the payment entry always, whatever becomes of the confirmation and the invoice."""
import logging

from psycopg2 import OperationalError
from psycopg2.errors import SerializationFailure

from odoo import Command, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, LockError

from .order_service import OPEN_STATES
from .sale_order import MAIL_AFTER_CONFIRMATION
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

_logger = logging.getLogger(__name__)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    # Why what this recorded receipt is owed was not made yet: the confirmation of its order or its invoice. Empty when
    # nothing waits. ``pending`` was not tried yet, or could not be tried where the payment arrived. Other addons add theirs.
    liwan_invoice_cause = fields.Selection(
        [('pending', "Not tried yet"), ('order_refused', "The order could not be confirmed"), ('other', "Refused")],
        copy=False, readonly=True, index='btree_not_null',
    )
    # When a run last tried to finish this receipt: each run takes the longest untried first.
    liwan_invoice_tried_at = fields.Datetime(copy=False, readonly=True)

    def _post_process(self):
        """Record these payments and tell who listens. Only the call that records a payment tells; a repeated one does not."""
        fresh = self.filtered(lambda tx: tx._liwan_is_receipt() and not tx.is_post_processed)
        # The order rows first, then the transactions: the order every finish takes them in.
        fresh.sale_order_ids._liwan_take()
        unconfirmed = fresh.sale_order_ids.filtered(lambda order: order.state in OPEN_STATES)
        super()._post_process()
        for tx in fresh:
            for order in tx.sale_order_ids:
                order._liwan_due_receipts()._liwan_wait(tx.liwan_invoice_cause or 'pending')
            tx._liwan_tell_recorded((tx.sale_order_ids & unconfirmed).filtered(lambda order: order.state == 'sale'))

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
            # The class only: a message can name the customer.
            _logger.error('A step after the capture of payment transaction %s was refused (%s); the payment stays', self.reference, type(error).__name__)
            return None, error

    def _liwan_wait(self, cause):
        """Leave ``cause`` on these receipts: they wait for the finishing cron, which runs now for a ``pending`` one."""
        if not self:
            return
        self.write({'liwan_invoice_cause': cause, 'liwan_invoice_tried_at': fields.Datetime.now()})
        if cause == 'pending':
            self.env['liwan.payments.service']._liwan_retry_due_invoices()

    def _liwan_confirm_paid_order(self):
        """Confirm the order this payment paid for; the orders it confirmed. An application takes its own orders over."""
        self.ensure_one()
        quiet = self.with_context(**{MAIL_AFTER_CONFIRMATION: True})
        return super(PaymentTransaction, quiet)._check_amount_and_confirm_order().with_env(self.env)

    def _liwan_mail_confirmation(self, orders):
        """Tell the customer that this payment confirmed ``orders``, once the confirmation can no longer be undone."""
        orders._send_order_confirmation_mail()

    def _liwan_make_order_invoices(self):
        """Make and post what the order owes this payment. An application takes its own orders over."""
        self.ensure_one()
        known = self.invoice_ids
        super()._invoice_sale_orders()
        self._liwan_post_made_invoices(known)

    def _liwan_post_made_invoices(self, known):
        """Post the drafts just made for this payment, each linked to the receipts it is for and to no other. A draft it was
        linked to before (``known``) is someone's and stays one.

        Stock links an invoice to every open receipt of the order and matches it with all of them as it posts. A deposit
        invoice is for its one receipt; a final one is for this receipt and those before it.
        """
        for invoice in (self.invoice_ids - known).filtered(lambda move: move.state == 'draft'):
            earlier = invoice.transaction_ids.filtered(lambda tx: tx.id < self.id)
            invoice.transaction_ids = self if invoice._is_downpayment() else self | earlier
            self.env['liwan.payments.service']._liwan_post_order_documents(self.sale_order_ids, invoice)

    def _liwan_after_receipt(self, confirmed):
        """Extension point: this payment is recorded, and it just confirmed the orders ``confirmed``. It may run again."""

    def _liwan_tell_recorded(self, confirmed):
        """Run what listens to a recorded payment. A refusal while the money is still open on a confirmed order is retried."""
        _told, error = self._liwan_attempt(lambda: self._liwan_after_receipt(confirmed))
        if error and self._liwan_awaits_invoice() and 'sale' in self.sale_order_ids.mapped('state'):
            self._liwan_wait(self.env['liwan.payments.service']._liwan_invoice_cause_of(error))

    # ---- finishing a recorded receipt ----

    def _liwan_net_amount(self):
        """What this payment still holds: its amount less its done refunds."""
        self.ensure_one()
        refunds = self.child_transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation == 'refund')
        return self.amount + sum(refunds.mapped('amount'))

    def _liwan_awaits_invoice(self):
        """Whether the money of this recorded receipt is open and no posted invoice took any of it."""
        self.ensure_one()
        return bool(
            self.currency_id.compare_amounts(self._liwan_net_amount(), 0.0) > 0
            and self.payment_id._liwan_open_receivables()
            and not self.invoice_ids.filtered(lambda move: move.state == 'posted'),
        )

    def _liwan_match_open_invoices(self):
        """Match the open money of this receipt with the open invoices of its order, the oldest first."""
        if self.currency_id.compare_amounts(self._liwan_net_amount(), 0.0) <= 0:
            return
        for invoice in self.sale_order_ids._liwan_unpaid_invoices():
            accounts = invoice.line_ids.filtered(lambda line: line.display_type == 'payment_term').account_id
            for line in self.payment_id._liwan_open_receivables().filtered(lambda line, accounts=accounts: line.account_id in accounts):
                invoice.transaction_ids = [Command.link(self.id)]
                invoice.js_assign_outstanding_line(line.id)

    def _liwan_make_due_invoice(self):
        """Make and post the invoice this recorded receipt waits for: a deposit invoice, or the final one when the receipts
        up to this one pay the order whole. A draft of the order is someone's work in progress: nothing is made beside it."""
        self.ensure_one()
        order = self.sale_order_ids.with_company(self.sale_order_ids.company_id)
        if order.invoice_ids.filtered(lambda move: move.state == 'draft'):
            return
        paid = sum(receipt._liwan_net_amount() for receipt in order._liwan_receipts() if receipt.id <= self.id)
        if self.currency_id.compare_amounts(paid, order.amount_total) >= 0:
            self._liwan_make_order_invoices()
            return
        amount = min(self._liwan_net_amount(), order._liwan_invoice_owed())
        if self.currency_id.compare_amounts(amount, 0.0) <= 0:
            return
        known = self.invoice_ids
        deposit = order.with_context(downpayment_fixed_amount=amount)._generate_downpayment_invoices()
        deposit._portal_ensure_token()
        self.invoice_ids |= deposit
        self._liwan_post_made_invoices(known)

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
