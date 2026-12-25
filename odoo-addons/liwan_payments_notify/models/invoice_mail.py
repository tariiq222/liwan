# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The invoice issued for an online payment reaches the customer through ``liwan.mail.send``.

Stock ends every such path (the post-processing and its own cron) in ``payment.transaction._send_invoice``, which marks the
invoice sent and builds stock mail; ``liwan_notify`` cancels that mail.
The override here queues a contract mail instead and marks the invoice sent only with it, in the same transaction.

No sudo: the callers run it as the superuser (the stock cron belongs to ``base.user_root``, and asynchronous mails are on in
every LiwanOS database, so stock's post-processing only wakes that cron). A log line names record ids, a refusal code or an
exception class, never the text of an exception: it can name the customer.
"""
import logging
import random

from odoo import fields, models
from odoo.tools import format_amount
from odoo.tools.osutil import clean_filename

from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_send import document_mail_address

_logger = logging.getLogger(__name__)

MAIL_KIND = 'payments.invoice'
MAIL_TEMPLATE = 'liwan_payments_notify.invoice_mail'
INVOICE_REPORT = 'account.account_invoices'
# The most invoices one call renders and queues, whatever their company: they are all locked until its transaction ends.
MAX_INVOICES_PER_RUN = 20


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _send_invoice(self):
        """Mail the invoices of these transactions to their customers, each in its own company; stock mail is never built.

        Only a transaction of a confirmed order counts, whoever calls: the payment of a statement, of a subscription or of
        an invoice link has invoices too, and none of them is mailed here.

        One call takes at most ``MAX_INVOICES_PER_RUN`` invoices, drawn at random so that those that fail every time cannot
        keep the others out. It wakes the cron for the rest only when it queued one: each immediate rerun leaves fewer
        invoices waiting, and a call that queued nothing leaves them to the next wake-up or the daily run.

        Every PDF is rendered before the first mail is queued, because queuing takes the tenant's slot lock until the
        transaction ends. Nothing is committed: a caller may hold a savepoint.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9), so ``super()`` is not called.
        """
        invoices = self.filtered(lambda tx: 'sale' in tx.sale_order_ids.mapped('state')).invoice_ids
        waiting = invoices.filtered(lambda invoice: invoice._liwan_awaits_mail())
        if not waiting:
            return
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            _logger.info('payment invoices not mailed: the tenant may not act outward')
            return
        ready = invoices.browse()
        for company, group in waiting.grouped('company_id').items():
            ready |= group.with_company(company)._liwan_mailable()
        batch = ready.browse(random.sample(ready.ids, min(len(ready), MAX_INVOICES_PER_RUN)))
        mails = [(invoice, invoice._liwan_mail_step(invoice._liwan_prepare_mail)) for invoice in batch]
        queued = [invoice._liwan_mail_step(invoice._liwan_queue_mail, mail) for invoice, mail in mails if mail]
        if any(queued) and len(batch) < len(ready):
            self.env.ref('sale.send_invoice_cron')._trigger()


class AccountMove(models.Model):
    _inherit = 'account.move'

    def button_draft(self):
        """An invoice reset to draft is not to reach the customer: its mail that has not left is cancelled, and the invoice
        may be mailed once it is posted again. One whose mail left stays sent."""
        result = super().button_draft()
        unsent = self.env['liwan.mail.send']._liwan_cancel_queued(self._name, self.filtered('is_move_sent').ids, MAIL_KIND)
        self.browse(unsent).is_move_sent = False
        return result

    def _liwan_awaits_mail(self):
        """Whether this is an issued customer invoice that was not mailed and may leave now.

        Stock says no while an electronic document of it still waits: a ZATCA invoice pending, blocked or rejected.
        """
        self.ensure_one()
        return self.move_type == 'out_invoice' and self.state == 'posted' and not self.is_move_sent and self._is_ready_to_be_sent()

    def _liwan_mail_address(self):
        """The address the mail of this invoice goes to, or None."""
        self.ensure_one()
        return document_mail_address(self.partner_id, self.commercial_partner_id)

    def _liwan_mailable(self):
        """Those of these invoices, all of the current company, that can be mailed now: none while the company has no sender.
        The team is told of the ones whose customer has no address."""
        sender, refusal = self.env['liwan.mail.send']._liwan_sender_or_refusal()
        if not sender:
            _logger.warning(
                'payment invoices of company %s not mailed: %s', self.env.company.id, refusal.code if refusal else 'no_sender',
            )
            return self.browse()
        silent = self.filtered(lambda invoice: not invoice._liwan_mail_address())
        for invoice in silent:
            invoice._liwan_mail_step(invoice._liwan_tell_missing_address)
        return self - silent

    def _liwan_mail_step(self, step, *args):
        """What ``step`` of this invoice returns, or None when it failed: undone alone, logged, and left to the next run."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                return step(*args)
        except LiwanMailRefused as refusal:
            _logger.warning('payment invoice %s not mailed: %s', self.id, refusal.code)
        except Exception as error:  # noqa: BLE001 - one invoice that cannot be mailed must not hold the others back
            _logger.warning('payment invoice %s not mailed (%s); the next run tries again', self.id, type(error).__name__)
        return None

    def _liwan_prepare_mail(self):
        """Lock this invoice and render its mail: the arguments of ``_liwan_send`` after the kind, or None when it is no
        longer to be mailed. The lock stays until the transaction ends."""
        if not self.try_lock_for_update(allow_referencing=True):
            _logger.info('payment invoice %s left to the next run: it is busy', self.id)
            return None
        self.invalidate_recordset()
        if not self._liwan_awaits_mail():
            return None
        invoice = self.with_company(self.company_id)
        report = invoice.env.ref(INVOICE_REPORT)
        pdf = invoice.env['ir.actions.report']._render_qweb_pdf(INVOICE_REPORT, invoice.ids)[0]
        return {
            'recipients': [invoice._liwan_mail_address()],
            'subject': f'فاتورة {invoice.name} / Invoice {invoice.name}',
            'body': invoice._liwan_invoice_mail_body(),
            'attachments': [(invoice._liwan_mail_filename(report), pdf)],
            'download_link': f'{invoice.get_base_url()}{invoice.get_portal_url()}',
        }

    def _liwan_mail_filename(self, report):
        """Stock's name, which ZATCA defines for a Saudi invoice from the seller's VAT number. Without that number, the
        display name: ``_get_report_base_filename`` of l10n_sa_edi would start with ``False`` too."""
        self.ensure_one()
        if self.company_id.vat:
            return self._get_invoice_report_filename(report=report)
        return f'{clean_filename(self._get_move_display_name(), "_")}.pdf'

    def _liwan_queue_mail(self, mail):
        """Queue the prepared ``mail`` of this locked invoice, mark the invoice sent with it, and return its row."""
        row = self.env['liwan.mail.send'].with_company(self.company_id)._liwan_send(self._name, self.id, MAIL_KIND, **mail)
        if not row:
            # The sender went away between the company check and this send.
            message = 'No sender address is configured.'
            raise LiwanMailRefused(message, 'no_sender')
        self.is_move_sent = True
        return row

    def _liwan_invoice_mail_body(self):
        return self.env['ir.qweb']._render(MAIL_TEMPLATE, {
            'company_name': self.company_id.name,
            'number': self.name,
            'date': fields.Date.to_string(self.invoice_date),
            'amount': format_amount(self.env, self.amount_total, self.currency_id),
        })
