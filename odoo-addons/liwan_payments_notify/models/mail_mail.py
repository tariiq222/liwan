# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Check an invoice recipient at delivery, including when queuing raced an address correction."""
import logging

from odoo import models

from .invoice_mail import MAIL_KIND

_logger = logging.getLogger(__name__)


class MailMail(models.Model):
    _inherit = 'mail.mail'

    def send(self, auto_commit=False, raise_exception=False, post_send_callback=None):
        """Deliver each invoice under its document and address locks, then the existing sender checks.

        A correction may have missed a newly queued row in its repeatable-read snapshot. The postcommit sender has a
        fresh cursor and rejects that row here. An older mail worker cannot use a stale address: locking a partner
        changed since its snapshot raises a serialization error before SMTP. A correction that starts after these locks
        waits until delivery finishes. No write stamps a partner merely to make its readers retry.

        Stock commits after each mail when ``auto_commit`` is true: lock and pass one invoice at a time so a preceding
        mail's commit cannot release the locks of the next. Other kinds keep their normal batching and callbacks.
        """
        invoices = self.exists().filtered(lambda mail: mail.liwan_kind == MAIL_KIND and mail.model == 'account.move')
        result = super(MailMail, self - invoices).send(
            auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
        )
        for mail in invoices:
            with self.env.cr.savepoint() as savepoint:
                deliver = mail._liwan_invoice_recipient_current()
                if deliver is None:
                    savepoint.rollback()  # do not keep partial locks while another transaction corrects the address
                    _logger.info('invoice mail %s left queued: its document or address is busy', mail.id)
            if deliver:
                result = super(MailMail, mail).send(
                    auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
                )
            else:
                if post_send_callback:
                    post_send_callback(mail.ids)
                if auto_commit:
                    self.env.cr.commit()
        return result

    def _liwan_invoice_recipient_current(self):
        """True to deliver this row, False if cancelled/already final, None for a busy document or address."""
        self.ensure_one()
        move = self.env['account.move'].browse(self.res_id).exists()
        if move:
            if not move.try_lock_for_update(allow_referencing=True):
                return None
            move.invalidate_recordset()
            partners = move.partner_id | move.commercial_partner_id
            if partners.try_lock_for_update(allow_referencing=True) != partners:
                return None
            partners.invalidate_recordset(['email'])
        if not self.try_lock_for_update(allow_referencing=True):
            return None
        self.invalidate_recordset()
        if self.state != 'outgoing':
            return False
        if move and self.email_to == move._liwan_mail_address():
            return True
        # Only this stale row is cancelled: another queued resend may already name the corrected address.
        outbox = self.env['liwan.mail.send']._liwan_outbox()
        outbox.browse(self.id).write({'state': 'cancel'})
        if move and not outbox.search_count([
            ('liwan_kind', '=', MAIL_KIND), ('model', '=', move._name), ('res_id', '=', move.id), ('state', '!=', 'cancel'),
        ], limit=1):
            move.is_move_sent = False
        if move:
            self.env.ref('sale.send_invoice_cron')._trigger()
        return False
