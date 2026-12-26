# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Check invoice readiness and recipient at delivery, including changes after queuing."""
import logging
from datetime import timedelta

from odoo import fields, models
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from .invoice_mail import MAIL_KIND
from odoo.addons.liwan_notify.models.mail_send import same_mail_address

_logger = logging.getLogger(__name__)

# How soon the mail queue looks again at a mail whose document or address was busy; its own run is hourly.
BUSY_DELAY = timedelta(minutes=1)
# The ``failure_reason`` of a mail cancelled at delivery.
NOT_READY_REASON = 'document_not_ready'
ADDRESS_CHANGED_REASON = 'recipient_changed'


class MailMail(models.Model):
    _inherit = 'mail.mail'

    def send(self, auto_commit=False, raise_exception=False, post_send_callback=None):
        """Deliver each invoice under its document and address locks, then the existing sender checks.

        A correction may have missed a newly queued row in its repeatable-read snapshot. The postcommit sender has a
        fresh cursor and rejects that row here. An older mail worker cannot use a stale address: locking a partner
        changed since its snapshot fails, and the mail waits for the next run. A correction that starts after these locks
        waits until delivery finishes. No write stamps a partner merely to make its readers retry.

        Invoices pass one at a time, each on a connection of its own. With ``auto_commit`` every one is committed, whatever
        became of it: a preceding mail's commit cannot release the locks of the next, each check reads a fresh snapshot, and
        a cron killed at its time limit loses nothing it recorded. After a connection failure the rest stays queued for the
        next run, because each more attempt could wait a whole SMTP timeout. Other kinds keep their normal batching and
        callbacks.
        """
        existing = self.exists()
        invoices = existing.filtered(lambda mail: mail.liwan_kind == MAIL_KIND and mail.model == 'account.move')
        waiting = (existing - invoices).filtered(lambda mail: mail.state == 'outgoing')
        result = super(MailMail, self - invoices).send(
            auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
        )
        if not invoices:
            return result
        if auto_commit:
            self.env.cr.commit()
        unreachable = waiting._liwan_connection_failed()
        for mail in invoices:
            if unreachable:
                break
            if mail._liwan_check_invoice_delivery():
                result = super(MailMail, mail).send(
                    auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
                )
                unreachable = mail._liwan_connection_failed()
            elif post_send_callback:
                post_send_callback(mail.ids)
            if auto_commit:
                self.env.cr.commit()
        if unreachable:
            _logger.warning('the mail server did not answer: the invoice mails not tried yet are left to the next run')
            if post_send_callback:
                post_send_callback(self.ids)  # nothing remains for this run: the cron would start again at once
        return result

    def _liwan_connection_failed(self):
        """Whether the send of these mails, all ``outgoing`` before it, ended because the mail server was not reached."""
        return any(mail.state == 'exception' and mail.failure_type == 'mail_smtp' for mail in self.exists())

    def _liwan_check_invoice_delivery(self):
        """Whether this invoice mail leaves now. One that is busy stays queued, holds no lock and wakes the queue soon."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint() as savepoint:
                deliver = self._liwan_invoice_delivery_current()
                if deliver is None:
                    savepoint.rollback()  # do not keep partial locks while another transaction corrects the address
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
            deliver = None
        if deliver is None:
            _logger.info('invoice mail %s left queued: its document or address is busy', self.id)
            self.env.ref('mail.ir_cron_mail_scheduler_action')._trigger(at=fields.Datetime.now() + BUSY_DELAY)
        return bool(deliver)

    def _liwan_invoice_delivery_current(self):
        """True to deliver, False if cancelled/final, None for a busy document or address."""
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
        refusal = self._liwan_delivery_refusal(move)
        if not refusal:
            return True
        # Only this obsolete row is cancelled: another queued resend may still be valid.
        contract = self.env['liwan.mail.send']
        contract._liwan_outbox().browse(self.id).write({'state': 'cancel', 'failure_reason': refusal})
        _logger.info('invoice mail %s of document %s cancelled at delivery: %s', self.id, self.res_id, refusal)
        if move:
            if contract._liwan_none_left(move._name, move.ids, MAIL_KIND):
                move.is_move_sent = False
            self.env.ref('sale.send_invoice_cron')._trigger()
        return False

    def _liwan_delivery_refusal(self, move):
        """Why this mail must not leave for ``move`` (empty when it is gone), or None.

        ``_is_ready_to_be_sent`` holds the ZATCA rules, the environment of the company included. The company is read without
        a lock: a ZATCA submission holds that row through its call to the authority, and would be refused during an SMTP
        session that held it.
        """
        if move.state != 'posted' or not move._is_ready_to_be_sent():
            return NOT_READY_REASON
        return None if same_mail_address(self.email_to, move._liwan_mail_address()) else ADDRESS_CHANGED_REASON
