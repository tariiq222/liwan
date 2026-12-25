# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a recorded receipt of an order may still wait for: the confirmation, the invoice, the match of the two.

The payment entry is posted first and nothing here undoes it. A step that is refused leaves its cause on the receipt
(``payment.transaction.liwan_invoice_cause``) and the hourly cron tries it again, for as long as it takes."""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.fields import Domain

from .order_service import OPEN_STATES

_logger = logging.getLogger(__name__)

FINISH_BATCH = 50
FINISH_ORDER = 'liwan_invoice_tried_at asc nulls first, id'
# A captured payment without its entry, or a recorded one whose order still owes it something.
TO_FINISH = Domain('state', '=', 'done') & (
    Domain('is_post_processed', '=', False)
    | Domain('liwan_invoice_cause', '!=', False) & Domain('sale_order_ids', 'any', [('state', '!=', 'cancel')])
)
# How long after its last try a finished receipt's invoice is still offered to the mail: ZATCA may clear it later, and
# stock mails an invoice only within two days of the payment.
LATE_INVOICE_MAIL = timedelta(days=2)


class LiwanPaymentsService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    # ---- one order ----

    @api.model
    def _liwan_finish_order(self, order):
        """Do what the recorded receipts of ``order`` still wait for; running it again changes nothing.

        The open receipts are matched with the open invoices of the order, the order is confirmed if it is still open, and
        each receipt gets its invoice, the oldest first. The first refusal stops the rest and is the cause of all of them.
        """
        order = self._liwan_elevated(order).with_company(order.company_id)
        order._liwan_take()
        order.invalidate_recordset()
        for step in (self._liwan_match_receipts, self._liwan_confirm_received, self._liwan_issue_invoices):
            cause = step(order)
            if cause:
                order._liwan_receipts().filtered(lambda tx: tx.liwan_invoice_cause or tx._liwan_awaits_invoice())._liwan_wait(cause)
                return

    @api.model
    def _liwan_match_receipts(self, order):
        """Match every open receipt with the open invoices of the order; the cause of the first refusal, if any."""
        for receipt in order._liwan_receipts() if order._liwan_unpaid_invoices() else ():
            _matched, error = receipt._liwan_attempt(receipt._liwan_match_open_invoices)
            if error:
                return self._liwan_invoice_cause_of(error)
        return None

    @api.model
    def _liwan_confirm_received(self, order):
        """Confirm the order if it is still open and received what it asks; the cause of the refusal, if any.

        A held order is not tried while it is held: a person releases it. It is tried once more past its deadline.
        """
        receipts = order._liwan_receipts()
        if order.state not in OPEN_STATES or not receipts or not order._is_confirmation_amount_reached():
            return None
        if order._liwan_confirmation_held() and not order._liwan_past_deadline():
            return receipts.filtered('liwan_invoice_cause')[-1:].liwan_invoice_cause
        receipts.liwan_invoice_cause = False
        receipt = receipts[-1]
        confirmed = receipt._check_amount_and_confirm_order()
        if not confirmed:
            return receipt.liwan_invoice_cause
        receipt._liwan_tell_recorded(confirmed)
        receipts.filtered(lambda tx: tx._liwan_awaits_invoice()).liwan_invoice_cause = 'pending'
        return None

    @api.model
    def _liwan_issue_invoices(self, order):
        """Give each receipt that waits its invoice, the oldest first; the cause of the first refusal, if any."""
        if order.state != 'sale':
            return None
        invoicing = self.env['liwan.payments.settings']._liwan_invoices_when_paid()
        for receipt in order._liwan_receipts().filtered('liwan_invoice_cause') | order._liwan_due_receipts():
            if invoicing and receipt._liwan_awaits_invoice():
                _made, error = receipt._liwan_attempt(receipt._liwan_make_due_invoice)
                if error:
                    return self._liwan_invoice_cause_of(error)
            receipt.liwan_invoice_cause = False
            receipt._liwan_tell_recorded(order.browse())
        return None

    @api.model
    def _liwan_post_order_documents(self, order, moves):
        """Post the drafts the payment flow made of ``order``: the one place that does."""
        moves.with_company(order.company_id).action_post()

    # ---- causes ----

    @api.model
    def _liwan_invoice_cause_of(self, error, default='other'):
        """The stored cause of a step that ``error`` refused; an addon that raises an error of its own names it."""
        return default

    @api.model
    def _liwan_causes_outliving_cancel(self):
        """The causes a cancelled order keeps until nothing of its money is due back; the others end with the order."""
        return ()

    # ---- the hourly run ----

    @api.model
    def _liwan_retry_due_invoices(self):
        """Run the finishing cron now: a receipt waits that nobody tried yet, or what refused the others was put right."""
        self.env.ref('liwan_payments.ir_cron_finish_due_invoices')._trigger()

    @api.model
    def _liwan_cron_finish_due_invoices(self):
        """Record every captured payment that has no entry yet and finish every order that owes a receipt something.

        Each receipt is tried once a run, the longest untried first, and in a transaction of its own that starts by stamping
        it, so one that never succeeds holds nothing back. There is no age limit.
        """
        Transaction = self.env['payment.transaction']
        Cron = self.env['ir.cron']
        time_left = Cron._commit_progress(remaining=Transaction.search_count(TO_FINISH))
        tried = []
        while time_left and (batch := Transaction.search(TO_FINISH & Domain('id', 'not in', tried), order=FINISH_ORDER, limit=FINISH_BATCH)):
            for tx in batch:
                tried.append(tx.id)
                if tx._liwan_stamp_try():
                    Cron._commit_progress()
                    self._liwan_finish_receipt(tx)
                time_left = Cron._commit_progress(1)
                if not time_left:
                    break
        self._liwan_mail_late_invoices()

    @api.model
    def _liwan_finish_receipt(self, tx):
        """Record this captured payment if it has no entry yet, then finish its orders. A conflict leaves it to the next run."""
        try:
            with self.env.cr.savepoint():
                tx._liwan_post_process_now()
                if tx.is_post_processed and tx.liwan_invoice_cause:
                    for order in tx.sale_order_ids.filtered(lambda order: order.state != 'cancel'):
                        self._liwan_finish_order(order)
        except Exception as error:  # noqa: BLE001 - one receipt must not stop the run, whatever it was
            # The class only: a message can name the customer.
            _logger.warning('Payment transaction %s was not finished (%s); the next run tries it again', tx.reference, type(error).__name__)

    @api.model
    def _liwan_mail_late_invoices(self):
        """Mail the invoices this cron issued, once they may be sent: stock's own run looks only at recent payments."""
        for tx in self.env['payment.transaction'].search([
            ('state', '=', 'done'), ('liwan_invoice_cause', '=', False),
            ('liwan_invoice_tried_at', '>=', fields.Datetime.now() - LATE_INVOICE_MAIL),
            ('invoice_ids', 'any', [('state', '=', 'posted'), ('is_move_sent', '=', False)]),
            ('sale_order_ids', 'any', [('state', '=', 'sale')]),
        ]):
            try:
                with self.env.cr.savepoint():
                    tx._send_invoice()
            except Exception as error:  # noqa: BLE001 - one invoice that cannot be rendered must not hold the others back
                _logger.warning('The invoice of payment transaction %s was not mailed (%s)', tx.reference, type(error).__name__)
            self.env['ir.cron']._commit_progress()
