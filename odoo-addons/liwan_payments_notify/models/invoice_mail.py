# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A customer invoice or credit note reaches the customer through ``liwan.mail.send``: the mail hooks of ``liwan_payments``.

The invoice of an online payment and the credit notes of its cancelled order use them by themselves, from the hourly run of
``liwan_payments``. Stock mails the invoice too: every such path (the post-processing and its own cron) ends in
``payment.transaction._send_invoice``, which marks the invoice sent and builds stock mail; ``liwan_notify`` cancels that mail.
The override here queues a contract mail instead and marks the invoice sent only with it, in the same transaction.

No sudo: the online payment runs it as the superuser (the stock cron belongs to ``base.user_root``, and asynchronous mails are
on in every LiwanOS database, so stock's post-processing only wakes that cron), and another caller with its own rights. The mail
rows, which only administrators may read, are read through the outbox of the mail contract. A log line names record ids, a
refusal code or an exception class, never the text of an exception: it can name the customer.
"""
import logging
import random
from time import monotonic

from odoo import fields, models
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY
from odoo.tools import format_amount

from .unmailed_notice import NOTICES
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_mail import MAX_ENCODED_BYTES
from odoo.addons.liwan_notify.models.mail_send import (
    document_mail_address,
    same_mail_address,
)
from odoo.addons.liwan_payments.models.account_move import MailOutcome

_logger = logging.getLogger(__name__)

MAIL_KIND = 'payments.invoice'
MAIL_TEMPLATE = 'liwan_payments_notify.invoice_mail'
INVOICE_REPORT = 'account.account_invoices'
# The documents that are mailed, each with the name its subject gives it.
MAIL_SUBJECTS = {
    'out_invoice': 'فاتورة %(number)s / Invoice %(number)s',
    'out_refund': 'إشعار دائن %(number)s / Credit note %(number)s',
}
# The most documents one call renders and queues, whatever their company: they are all locked until its transaction ends.
MAX_INVOICES_PER_RUN = 20
# One call starts no other PDF after this many seconds: the cron that calls it is killed at 120 (``limit_time_real_cron``).
RENDER_SECONDS = 60


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _send_invoice(self):
        """Mail the invoices of these transactions to their customers, each in its own company; stock mail is never built.

        Only a transaction of a confirmed order counts, whoever calls: the payment of a statement, of a subscription or of
        an invoice link has invoices too, and none of them is mailed here.

        It wakes the cron for the invoices the call did not reach only when it queued one: each immediate rerun leaves fewer
        invoices waiting, and a call that queued nothing leaves them to the next wake-up or the daily run.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9), so ``super()`` is not called.
        """
        invoices = self.filtered(lambda tx: 'sale' in tx.sale_order_ids.mapped('state')).invoice_ids
        outcomes = invoices._liwan_mail_online_documents()
        if {'queued', 'busy'} <= {outcome.code for outcome in outcomes.values()}:
            self.env.ref('sale.send_invoice_cron')._trigger()


class AccountMove(models.Model):
    _inherit = 'account.move'

    def button_draft(self):
        """An invoice reset to draft is not to reach the customer: its mail that has not left is cancelled, and the invoice
        may be mailed once it is posted again. One whose mail left stays sent."""
        result = super().button_draft()
        self.filtered('is_move_sent')._liwan_take_back_mail()
        return result

    def _liwan_mail_to_customer(self, resend=False):
        """One call takes at most ``MAX_INVOICES_PER_RUN`` documents, drawn at random so that those that fail every time
        cannot keep the others out, and starts no PDF after ``RENDER_SECONDS``. What it did not reach is ``busy``.

        Every PDF is rendered before the first mail is queued, because queuing takes the tenant's slot lock until the
        transaction ends. The mails are queued in the order the documents were made. Nothing is committed: a caller may hold a savepoint.
        """
        outcomes = {move.id: move._liwan_mail_refusal(resend) for move in self}
        asked = self.filtered(lambda move: not outcomes[move.id])
        if not asked:
            return outcomes
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            _logger.info('payment invoices not mailed: the tenant may not act outward')
            return outcomes | dict.fromkeys(asked.ids, MailOutcome('unavailable', 'tenant_inactive'))
        for company, group in asked.grouped('company_id').items():
            outcomes |= group.with_company(company)._liwan_unmailable()
        ready = asked.filtered(lambda move: not outcomes[move.id])
        outcomes |= dict.fromkeys(ready.ids, MailOutcome('busy'))
        started = monotonic()
        prepared = []
        for move in ready.browse(random.sample(ready.ids, min(len(ready), MAX_INVOICES_PER_RUN))):
            if monotonic() - started >= RENDER_SECONDS:
                break
            prepared.append((move, move._liwan_mail_step(move._liwan_prepare_mail, resend)))
        for move, mail in sorted(prepared, key=lambda ready_mail: ready_mail[0].id):
            refused = isinstance(mail, MailOutcome)
            outcomes[move.id] = mail if refused else move._liwan_mail_step(move._liwan_queue_mail, mail)
        return outcomes

    def _liwan_mail_online_documents(self):
        """The readers of online orders are told once of each document whose customer has no address or whose PDF is too large. One
        they know to be too large is not rendered again: only staff send it."""
        told = self._liwan_told_too_large()
        outcomes = super(AccountMove, self - told)._liwan_mail_online_documents()
        for move in self - told:
            if outcomes[move.id].code in NOTICES:
                move._liwan_mail_step(move.with_company(move.company_id)._liwan_tell_unmailed, outcomes[move.id].code)
        return outcomes | dict.fromkeys(told.ids, MailOutcome('too_large'))

    def _liwan_mail_delivery(self):
        """The latest mail of each document that was not cancelled decides; without one, the sent flag does."""
        delivery = super()._liwan_mail_delivery()
        rows = self.env['liwan.mail.send']._liwan_outbox().search([
            ('liwan_kind', '=', MAIL_KIND), ('model', '=', self._name), ('res_id', 'in', self.ids), ('state', '!=', 'cancel'),
        ], order='id')
        retried = rows.filtered_domain(rows._liwan_retry_domain())
        for row in rows:
            waiting = row.state == 'outgoing' or row in retried
            delivery[row.res_id] = {
                'status': 'waiting' if waiting else 'sent' if row.state == 'sent' else 'failed',
                'at': None if row in retried else row.scheduled_date,
                'to': row.email_to,
                'with_document': bool(row.attachment_ids),
            }
        return delivery

    def _liwan_redirect_customer_mail(self):
        """The mail that waits for an address its document no longer has is cancelled, and the crons woken: they mail the invoice
        of an online payment and the credit notes of its refund and unpaid part again, to the new address. Any other document may
        be sent again by whoever sent it."""
        super()._liwan_redirect_customer_mail()
        delivery = self._liwan_mail_delivery()
        astray = self.filtered(
            lambda move: delivery[move.id]['status'] == 'waiting'
            and not same_mail_address(delivery[move.id]['to'], move._liwan_mail_address()),
        )
        if astray:
            astray._liwan_take_back_mail()
            astray._liwan_wake_mail()

    def _liwan_wake_mail(self):
        """Wake the crons that mail these documents by themselves: stock's never looks at a refund, the finishing one does."""
        self.env.ref('sale.send_invoice_cron')._trigger()
        if 'out_refund' in self.mapped('move_type'):
            self.env['liwan.payments.service']._liwan_finish_soon()

    def _liwan_take_back_mail(self):
        """Cancel the mail of these documents that has not left. One with no mail that left counts as not sent again."""
        unsent = self.env['liwan.mail.send']._liwan_cancel_queued(self._name, self.ids, MAIL_KIND)
        self.browse(unsent).is_move_sent = False

    def _liwan_mail_refusal(self, resend):
        """The outcome that keeps this document from being mailed now, or None when it may leave.

        Stock says a document is not ready while an electronic document of it still waits: a ZATCA invoice pending, blocked
        or rejected. Finance says it of one that another ZATCA environment than the company's took.
        """
        self.ensure_one()
        if self.move_type not in MAIL_SUBJECTS or self.state != 'posted' or not self._is_ready_to_be_sent():
            return MailOutcome('not_ready')
        if not self.is_move_sent:
            return None
        if not resend:
            return MailOutcome('already_sent')
        return MailOutcome('waiting') if self._liwan_mail_delivery()[self.id]['status'] == 'waiting' else None

    def _liwan_mail_address(self):
        """The address the mail of this invoice goes to, or None."""
        self.ensure_one()
        return document_mail_address(self.partner_id, self.commercial_partner_id)

    def _liwan_unmailable(self):
        """``{id: outcome}`` of those of these documents, all of the current company, that cannot be mailed now: all of them
        while the company has no sender, else the ones whose customer has no address."""
        sender, refusal = self.env['liwan.mail.send']._liwan_sender_or_refusal()
        if not sender:
            reason = refusal.code if refusal else 'no_sender'
            _logger.warning('payment invoices of company %s not mailed: %s', self.env.company.id, reason)
            return dict.fromkeys(self.ids, MailOutcome('unavailable', reason))
        return {move.id: MailOutcome('no_address') for move in self if not move._liwan_mail_address()}

    def _liwan_mail_step(self, step, *args):
        """What ``step`` of this invoice returns, or the outcome of its failure: undone alone, logged, and left to the next
        run."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                return step(*args)
        except LiwanMailRefused as refusal:
            _logger.warning('payment invoice %s not mailed: %s', self.id, refusal.code)
            return MailOutcome('unavailable', refusal.code)
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
            _logger.info('payment invoice %s left to the next run: another transaction changed it', self.id)
            return MailOutcome('busy')
        except Exception as error:  # noqa: BLE001 - one invoice that cannot be mailed must not hold the others back
            _logger.warning('payment invoice %s not mailed (%s); the next run tries again', self.id, type(error).__name__)
            return MailOutcome('failed')

    def _liwan_prepare_mail(self, resend):
        """Lock this document and render its mail: the arguments of ``_liwan_send`` after the kind, or the outcome when it is
        not to be mailed after all. The lock stays until the transaction ends."""
        if not self.try_lock_for_update(allow_referencing=True):
            _logger.info('payment invoice %s left to the next run: it is busy', self.id)
            return MailOutcome('busy')
        self.invalidate_recordset()
        refusal = self._liwan_mail_refusal(resend)
        if refusal:
            return refusal
        invoice = self.with_company(self.company_id)
        report = invoice.env.ref(INVOICE_REPORT)
        pdf = invoice.env['ir.actions.report']._render_qweb_pdf(INVOICE_REPORT, invoice.ids)[0]
        body, attachments = invoice._liwan_invoice_mail_body(), [(invoice._liwan_pdf_filename(report), pdf)]
        # The pay page serves invoices only, so a large credit note has no link to go with instead.
        has_page = invoice._liwan_is_pay_document()
        if not has_page and invoice.env['liwan.mail.send']._liwan_encoded_size(body, attachments) > MAX_ENCODED_BYTES:
            _logger.warning('payment document %s not mailed: its PDF is over the mail limit', self.id)
            return MailOutcome('too_large')
        return {
            'recipients': [invoice._liwan_mail_address()],
            'subject': MAIL_SUBJECTS[invoice.move_type] % {'number': invoice.name},
            'body': body,
            'attachments': attachments,
            'download_link': f'{invoice.get_base_url()}{invoice.get_portal_url()}' if has_page else None,
        }

    def _liwan_queue_mail(self, mail):
        """Queue the prepared ``mail`` of this locked document and mark it sent with it. A resend writes the flag again on
        purpose: the row changes, so a resend that ran beside this one is refused by the database instead of mailing twice."""
        row = self.env['liwan.mail.send'].with_company(self.company_id)._liwan_send(self._name, self.id, MAIL_KIND, **mail)
        if not row:
            # The sender went away between the company check and this send.
            message = 'No sender address is configured.'
            raise LiwanMailRefused(message, 'no_sender')
        self.is_move_sent = True
        return MailOutcome('queued')

    def _liwan_invoice_mail_body(self):
        return self.env['ir.qweb']._render(MAIL_TEMPLATE, {
            'credit_note': self.move_type == 'out_refund',
            'company_name': self.company_id.name,
            'number': self.name,
            'date': fields.Date.to_string(self.invoice_date),
            'amount': format_amount(self.env, self.amount_total, self.currency_id),
        })
