# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a recorded receipt of an order may still wait for: the confirmation, the invoice, the match of the two.

The payment entry is posted first and nothing here undoes it. A step that is refused leaves its cause on the receipt
(``payment.transaction.liwan_invoice_cause``) and the hourly cron tries it again, for as long as it takes. The same cron, by the
same rules, tries a refund whose credit note was refused (``_liwan_finish_refund``), then mails the invoices and credit notes
that were not mailed yet."""
import logging
import random
from datetime import timedelta

from psycopg2 import OperationalError

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError, LockError
from odoo.fields import Domain

from .order_service import FINISHED_BY_CALLER, OPEN_STATES
from .sale_order import FOLLOW_UP

_logger = logging.getLogger(__name__)

FINISH_BATCH = 50
# How long a receipt or refund that was just tried rests: less than the hour between two runs, so every run tries it, and only once.
RETRY_AFTER = timedelta(minutes=55)
FINISH_ORDER = 'liwan_invoice_tried_at asc nulls first, id'
# A captured payment or a refund without its entry, or a recorded one that waits.
TO_FINISH = Domain('state', '=', 'done') & (Domain('is_post_processed', '=', False) | Domain('liwan_invoice_cause', '!=', False))
# A finished refund of a cancelled order that may need a run again: its credit note is no longer posted, the ledger holds some of it
# open, or it stands without a journal entry although its order has an invoice. ``is_reconciled`` is stored, so
# no journal item is read.
LOST_REFUND = (
    Domain('operation', '=', 'refund') & Domain('state', '=', 'done') & Domain('is_post_processed', '=', True)
    & Domain('liwan_invoice_cause', '=', False)
    & Domain('source_transaction_id.sale_order_ids', 'any', [('state', '=', 'cancel')])
    & Domain('payment_id.state', 'in', ('in_process', 'paid')) & (
        Domain('invoice_ids', 'any', [('move_type', '=', 'out_refund'), ('state', '!=', 'posted')])
        | Domain('payment_id', 'any', [('is_reconciled', '=', False), ('move_id', '!=', False)])
        | (
            Domain('payment_id.move_id', '=', False) & Domain(
                'source_transaction_id.sale_order_ids.invoice_ids', 'any', [('move_type', '=', 'out_invoice'), ('state', '=', 'posted')],
            )
        )
    )
)
# How long after the payment or refund, or its last try, an issued document is still mailed: what held it back (no sender, no
# address, a tenant that was not active, ZATCA) may end late, and nobody expects a mail about an older one.
MAIL_WINDOW = timedelta(days=30)
# How many documents one call of the mail is offered: few, so that it leaves none out and the time is looked at often.
MAIL_BATCH = 10
UNMAILED = Domain('state', '=', 'posted') & Domain('is_move_sent', '=', False)
RECORDED = Domain('state', '=', 'done') & Domain('is_post_processed', '=', True)
# The documents the customer of an order gets by mail, each with the transactions that bring it: the invoice of a payment of a
# confirmed order, and the credit note of a refund of any order.
MAILED_DOCUMENTS = (
    ('out_invoice', RECORDED & Domain('sale_order_ids', 'any', [('state', '=', 'sale')])),
    ('out_refund', RECORDED & Domain('operation', '=', 'refund') & Domain('source_transaction_id.sale_order_ids', '!=', False)),
)
# The credit note of what nobody paid of a cancelled order is mailed too, although no transaction brings it.
UNPAID_CREDIT = Domain('move_type', '=', 'out_refund') & Domain('liwan_credits_unpaid', '=', True)


class LiwanPaymentsService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    # ---- one order ----

    @api.model
    def _liwan_finish_order(self, order):
        """Do what the recorded receipts of ``order`` still wait for; running it again changes nothing.

        The order is confirmed if it is still open, then the open money of each receipt is matched with its posted invoices and
        invoiced, the oldest first. The first refusal stops the rest and is the cause of every receipt that waits
        (``sale.order._liwan_due_receipts``, the one rule). Of a cancelled order nothing is matched or invoiced here: who listens
        to its receipts is told, and those that wait no more lose their cause.
        """
        order = self._liwan_elevated(order).with_company(order.company_id)
        order._liwan_take()
        order.invalidate_recordset()
        if order.state == 'cancel':
            for receipt in order._liwan_receipts().filtered(lambda tx: tx.liwan_invoice_cause == FOLLOW_UP):
                receipt._liwan_tell_recorded()
            order._liwan_drop_causes()
            order._liwan_wait_untried()
            return
        cause = self._liwan_confirm_received(order) or self._liwan_use_receipts(order)
        if cause:
            order._liwan_wait_for(cause)

    @api.model
    def _liwan_confirm_received(self, order):
        """Confirm the order if it is still open and received what it asks; the cause of the refusal, if any.

        A held order is not tried while it is held: a person releases it. It is tried once more past its deadline. Money that
        can no longer confirm its order (a part of it went back, or the quotation expired) waits for nothing.
        """
        receipts = order._liwan_receipts()
        if order.state not in OPEN_STATES or not receipts:
            return None
        if not order._liwan_payment_may_confirm():
            order._liwan_drop_causes()
            return None
        if order._liwan_confirmation_held() and not order._liwan_past_deadline():
            return receipts.filtered('liwan_invoice_cause')[-1:].liwan_invoice_cause
        receipt = receipts[-1]
        confirmed, error = receipt._liwan_attempt(receipt._liwan_confirm_paid_order)
        if error:
            return self._liwan_invoice_cause_of(error, 'order_refused')
        receipts.liwan_invoice_cause = 'pending' if confirmed else False
        if confirmed:
            receipt._liwan_mail_confirmation(confirmed)
        return None

    @api.model
    def _liwan_use_receipts(self, order):
        """Use the open money of each receipt that waits, the oldest first, then tell who listens to each, whatever became of its
        invoice; the cause of the first refusal, if any, which stops the use of the rest."""
        if order.state != 'sale':
            return None
        order._liwan_wait_untried()
        waiting = order._liwan_receipts().filtered('liwan_invoice_cause')
        cause = None
        for receipt in waiting:
            cause = self._liwan_use_receipt(order, receipt)
            if cause:
                break
        for receipt in waiting:
            if receipt.liwan_invoice_cause != FOLLOW_UP and receipt not in order._liwan_due_receipts():
                receipt._liwan_stop_waiting()
            receipt._liwan_tell_recorded()
        if not cause:
            order._liwan_wait_untried()
        return cause

    @api.model
    def _liwan_use_receipt(self, order, receipt):
        """Match the open money of ``receipt`` with the posted invoices of the order, then invoice it for what the order still
        owes, until neither takes any of it; the cause of a refusal, if any.

        A receipt whose order has a draft then keeps its cause until that is posted, cancelled or deleted. One that nothing took,
        although its order owes it something, needs a person.
        """
        before = None
        while receipt in order._liwan_due_receipts() and before != (now := (receipt._liwan_open_amount(), order.invoice_ids)):
            before = now
            for step in (receipt._liwan_match_open_invoices, receipt._liwan_make_due_invoice):
                _done, error = receipt._liwan_attempt(step)
                if error:
                    return self._liwan_invoice_cause_of(error)
        if receipt in order._liwan_due_receipts() and receipt.liwan_invoice_cause != FOLLOW_UP and not order._liwan_draft_invoices():
            receipt._liwan_wait('other')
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
        return (FOLLOW_UP,)

    # ---- the hourly run ----

    @api.model
    def _liwan_finish_soon(self):
        """Run the finishing cron now: a receipt waits that nobody tried yet, or a credit note is to be mailed."""
        self.env.ref('liwan_payments.ir_cron_finish_due_invoices')._trigger()

    @api.model
    def _liwan_cron_finish_due_invoices(self):
        """Record every captured payment and refund that has no entry yet, finish every order that owes a receipt something and
        every refund that waits for its credit note.

        Receipts and refunds wait in one line. Each is tried once a run, the longest untried first, and in a transaction of its
        own that starts by stamping it, so one that never succeeds holds nothing back. There is no age limit. Odoo calls again
        at once while some remain: one tried less than ``RETRY_AFTER`` ago is none of them, so a backlog that only fails lets
        the run end.

        Before that, the finished refunds whose credit note was reset, cancelled or deleted since join the line.
        """
        for refund in self._liwan_lost_refunds():
            if refund._liwan_stamp_try():
                refund.write({'liwan_invoice_cause': 'pending', 'liwan_invoice_tried_at': False})
        Transaction = self.env['payment.transaction']
        Cron = self.env['ir.cron']
        rested = Domain('liwan_invoice_tried_at', '=', False) | Domain('liwan_invoice_tried_at', '<', fields.Datetime.now() - RETRY_AFTER)
        waiting = TO_FINISH & rested
        time_left = Cron._commit_progress(remaining=Transaction.search_count(waiting))
        tried = []
        while time_left and (batch := Transaction.search(waiting & Domain('id', 'not in', tried), order=FINISH_ORDER, limit=FINISH_BATCH)):
            for tx in batch:
                tried.append(tx.id)
                if tx._liwan_stamp_try():
                    Cron._commit_progress()
                    self._liwan_finish_receipt(tx)
                time_left = Cron._commit_progress(1)
                if not time_left:
                    break
        self._liwan_mail_late_documents(time_left)

    @api.model
    def _liwan_lost_refunds(self):
        """The refunds that were finished and need a run again (``LOST_REFUND``). One that cannot be read is logged and left out: it must
        not stop the run. A conflict with another transaction is raised."""
        def is_lost(part):
            try:
                with self.env.cr.savepoint():
                    return self._liwan_is_lost(part)
            except (LockError, ConcurrencyError, OperationalError):
                raise
            except Exception as error:  # noqa: BLE001 - one of them must not stop the run, whatever it was
                _logger.warning('Finished refund %s could not be checked (%s); the next run checks it again', part.reference, type(error).__name__)
                return False
        return self.env['payment.transaction'].search(LOST_REFUND).filtered(is_lost)

    @api.model
    def _liwan_is_lost(self, part):
        """Whether ``part``, which ``LOST_REFUND`` found, needs a run again. The ledger says nothing about one without a journal entry:
        it does only while a credit note is due for it."""
        if not part._liwan_lacks_entry() or part._liwan_credit_notes_in('draft') or part._liwan_credit_notes_in('cancel'):
            return True
        orders = part.source_transaction_id.sale_order_ids
        orders = orders.with_company(orders.company_id[:1])
        refund = next(refund for refund in orders._liwan_recorded_refunds() if part in refund)
        return refund.currency_id.compare_amounts(self._liwan_refund_to_credit(orders, refund), 0.0) > 0

    @api.model
    def _liwan_finish_receipt(self, tx):
        """Finish this captured payment or this refund. A conflict leaves it to the next run."""
        try:
            with self.env.cr.savepoint():
                if tx.operation == 'refund':
                    self._liwan_finish_waiting_refund(tx)
                else:
                    self._liwan_finish_waiting_receipt(tx)
        except Exception as error:  # noqa: BLE001 - one of them must not stop the run, whatever it was
            # The class only: a message can name the customer.
            _logger.warning('Payment transaction %s was not finished (%s); the next run tries it again', tx.reference, type(error).__name__)

    @api.model
    def _liwan_finish_waiting_receipt(self, tx):
        """Record this captured payment if it has no entry yet, then finish its orders."""
        tx._liwan_post_process_now()
        if tx.is_post_processed and tx.liwan_invoice_cause:
            for order in tx.sale_order_ids:
                self._liwan_finish_order(order)

    @api.model
    def _liwan_finish_waiting_refund(self, refund):
        """Record this done refund if it has no entry yet, then finish it. One that another part of the same gateway refund
        finished earlier in the run waits no more."""
        if not refund.is_post_processed:
            refund.with_context(**{FINISHED_BY_CALLER: True})._liwan_post_process_now()
        elif not refund.liwan_invoice_cause:
            return
        if refund.is_post_processed:
            self._liwan_finish_refund(refund)

    # ---- the documents that were not mailed ----

    @api.model
    def _liwan_mail_late_documents(self, time_left):
        """Mail the invoices of paid orders and the credit notes of cancelled ones that were not mailed yet, in what the receipts
        left of the time of the run.

        They are offered in batches, each committed. What may be left of a batch that mailed something is offered again; one
        that mailed nothing is over for this run, so documents that cannot be mailed neither repeat nor hold the others back.

        A run whose time is over asks Odoo for another at once only if it mailed something, or had no time to try: each such
        run leaves fewer documents, and a backlog that only fails waits for the next hour, which takes it in another order.
        """
        Cron = self.env['ir.cron']
        waiting = self._liwan_documents_to_mail()
        mailed = None  # nothing was offered yet
        while time_left and waiting:
            batch, waiting = self.env['account.move'].browse(waiting[:MAIL_BATCH]), waiting[MAIL_BATCH:]
            sent = self._liwan_offer_documents(batch)
            if sent:
                waiting += batch.filtered_domain(UNMAILED).ids
            mailed = (mailed or 0) + sent
            time_left = Cron._commit_progress(sent)
        if waiting and mailed != 0:
            Cron._commit_progress(remaining=len(waiting))

    @api.model
    def _liwan_documents_to_mail(self):
        """The ids of the documents to mail (``MAILED_DOCUMENTS``, ``UNPAID_CREDIT``), the orders in random order and the documents
        of one as they were made, which is how they are posted; none while the tenant invoices by hand (stock's own run mails
        nothing then either) or may not act outward.

        ``MAIL_WINDOW`` counts from the payment or refund (``last_state_change``, as in stock) or from its last try. A try may
        only match an old payment with an old document, so it counts for no document dated before the window. It counts from the
        date of a note that no refund is linked to.
        """
        if not self.env['liwan.payments.settings']._liwan_invoices_when_paid():
            return []
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            return []
        since = fields.Datetime.now() - MAIL_WINDOW
        made = Domain('last_state_change', '>=', since)
        tried = Domain('liwan_invoice_tried_at', '>=', since)
        recent = Domain('invoice_date', '>=', since.date())
        brought = Domain.OR(
            Domain('move_type', '=', move_type) & (
                Domain('transaction_ids', 'any', source & made) | (recent & Domain('transaction_ids', 'any', source & tried))
            )
            for move_type, source in MAILED_DOCUMENTS
        )
        documents = self.env['account.move'].search(UNMAILED & (brought | (UNPAID_CREDIT & recent)))
        by_order = list(documents.grouped(lambda move: move.invoice_line_ids.sale_line_ids.order_id or move).values())
        return [move_id for group in random.sample(by_order, len(by_order)) for move_id in sorted(group.ids)]

    @api.model
    def _liwan_offer_documents(self, documents):
        """Offer ``documents`` to the mail; how many were mailed. If the call fails, each is offered alone."""
        try:
            with self.env.cr.savepoint():
                documents._liwan_mail_online_documents()
        except Exception as error:  # noqa: BLE001 - one document that cannot be rendered must not hold the others back
            if len(documents) > 1:
                return sum(self._liwan_offer_documents(document) for document in documents)
            _logger.warning('The document %s of an online order was not mailed (%s)', documents.id, type(error).__name__)
        return len(documents.filtered('is_move_sent'))
