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

from odoo import fields, models
from odoo.tools import format_amount

from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_send import partner_mail_address

_logger = logging.getLogger(__name__)

MAIL_KIND = 'payments.invoice'
MAIL_TEMPLATE = 'liwan_payments_notify.invoice_mail'
INVOICE_REPORT = 'account.account_invoices'


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _send_invoice(self):
        """Mail the invoices of these transactions to their customers, each in its own company; stock mail is never built.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9), so ``super()`` is not called. It
        commits nothing: a caller may hold a savepoint.
        """
        for company, invoices in self.invoice_ids.grouped('company_id').items():
            invoices.with_company(company)._liwan_mail_invoices()


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _liwan_awaits_mail(self):
        """Whether this is an issued customer invoice that was not mailed and may leave now.

        Stock says no while an electronic document of it still waits: a ZATCA invoice pending, blocked or rejected.
        """
        self.ensure_one()
        return self.move_type == 'out_invoice' and self.state == 'posted' and not self.is_move_sent and self._is_ready_to_be_sent()

    def _liwan_mail_invoices(self):
        """Mail those of these invoices, all of the current company, that wait for it; what fails is left to the next run."""
        waiting = self.filtered(lambda invoice: invoice._liwan_awaits_mail())
        if not waiting:
            return
        sender, refusal = self.env['liwan.mail.send']._liwan_sender_or_refusal()
        if not sender:
            self._liwan_log_held(refusal.code if refusal else 'no_sender')
            return
        for invoice in waiting:
            try:
                with self.env.cr.savepoint():
                    invoice._liwan_mail_invoice()
            except LiwanMailRefused as error:
                self._liwan_log_held(error.code)
                return
            except Exception as error:  # noqa: BLE001 - one invoice that cannot be mailed must not hold the others back
                _logger.warning('payment invoice %s not mailed (%s); the next run tries again', invoice.id, type(error).__name__)

    def _liwan_log_held(self, code):
        _logger.warning('payment invoices of company %s not mailed: %s', self.env.company.id, code)

    def _liwan_mail_invoice(self):
        """Queue the mail of this invoice and mark it sent, or tell the team that its customer has no address."""
        email = partner_mail_address(self.partner_id)
        if not email:
            self._liwan_tell_missing_address()
            return
        if not self.try_lock_for_update(allow_referencing=True):
            _logger.info('payment invoice %s left to the next run: it is busy', self.id)
            return
        self.invalidate_recordset()
        if not self._liwan_awaits_mail():
            return
        report = self.env.ref(INVOICE_REPORT)
        pdf = self.env['ir.actions.report']._render_qweb_pdf(INVOICE_REPORT, self.ids)[0]
        mail = self.env['liwan.mail.send']._liwan_send(
            self._name, self.id, MAIL_KIND, [email],
            f'فاتورة {self.name} / Invoice {self.name}',
            self._liwan_invoice_mail_body(),
            attachments=[(self._get_invoice_report_filename(report=report), pdf)],
            download_link=f'{self.get_base_url()}{self.get_portal_url()}',
        )
        if not mail:
            # The sender went away between the company check and this send.
            message = 'No sender address is configured.'
            raise LiwanMailRefused(message, 'no_sender')
        self.is_move_sent = True

    def _liwan_invoice_mail_body(self):
        return self.env['ir.qweb']._render(MAIL_TEMPLATE, {
            'company_name': self.company_id.name,
            'number': self.name,
            'date': fields.Date.to_string(self.invoice_date),
            'amount': format_amount(self.env, self.amount_total, self.currency_id),
        })
