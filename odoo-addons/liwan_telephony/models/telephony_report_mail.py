# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Revalidate the report's authority and rebuild its summary immediately before every transport attempt."""
import logging

from odoo import models
from odoo.exceptions import AccessError, MissingError
from odoo.tools import email_normalize

from odoo.addons.liwan_api.controllers.common import ApiError

REPORT_KIND = 'telephony.queue_report'
ATTEMPT_MODEL = 'liwan.telephony.report.attempt'
_logger = logging.getLogger(__name__)


class LiwanOSTelephonyReportMail(models.Model):
    _inherit = 'mail.mail'

    def _liwan_prepare_report(self):
        self.ensure_one()
        if self.model != ATTEMPT_MODEL or not self.res_id:
            return False
        attempt = self.env[ATTEMPT_MODEL].browse(self.res_id).exists()
        if not attempt or attempt.mail_id != self or self.state != 'outgoing':
            return False
        schedule = attempt.schedule_id.try_lock_for_update()
        if not schedule:
            return None
        schedule.invalidate_recordset()
        service = self.env['liwan.telephony.report.service']
        user = attempt.recipient_id
        if (not schedule.active or schedule.revision != attempt.revision or user not in schedule.recipient_ids
                or not service._liwan_recipient_allowed(schedule.owner_id, schedule.company_id, require_email=False)
                or not service._liwan_recipient_allowed(user, schedule.company_id)):
            return False
        # Only the exact current authorized address may receive it; stale addresses cannot become new recipients.
        address = email_normalize(user.email or '')
        if (self.email_to != address or self.email_cc or self.recipient_ids or self.attachment_ids
                or ('email_bcc' in self._fields and self.email_bcc)):
            return False
        if not schedule._liwan_queue_visible(user):
            return False
        reader = service.with_user(user).with_context(allowed_company_ids=[schedule.company_id.id], lang=user.lang).with_company(schedule.company_id)
        report = reader._liwan_report(attempt.period_from, attempt.period_to, schedule.timezone, schedule.queue_id.id or None)
        self.write({'body_html': attempt._liwan_body(report, reader.env), 'subject': reader.env._('Scheduled call queue report')})
        return True

    def send(self, auto_commit=False, raise_exception=False, post_send_callback=None):
        # Public stock extension point: stock queue cron, send_after_commit and liwan_notify retries all call send.
        report_mails = self.exists().filtered(lambda mail: mail.liwan_kind == REPORT_KIND)
        result = super(LiwanOSTelephonyReportMail, self - report_mails).send(
            auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
        )
        # A scheduler send may commit each row. Prepare and dispatch each report together, so an earlier commit
        # cannot release the remaining schedule locks after their access was checked but before their send.
        for candidate in report_mails:
            mail = candidate.try_lock_for_update()
            if not mail:
                continue
            mail.invalidate_recordset()
            try:
                valid = mail._liwan_prepare_report()
            except (ApiError, AccessError, MissingError):
                valid = False
                _logger.info('telephony report mail %s refused after access changed', mail.id)
            if valid:
                company = mail.env[ATTEMPT_MODEL].browse(mail.res_id).company_id
                pinned = mail.with_context(allowed_company_ids=[company.id]).with_company(company)
                super(LiwanOSTelephonyReportMail, pinned).send(
                    auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
                )
            elif valid is False and mail.state not in ('sent', 'cancel'):
                mail.write({'state': 'cancel', 'failure_reason': 'telephony_report_access_changed'})
        return result
