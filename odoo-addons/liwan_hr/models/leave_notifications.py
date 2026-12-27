# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bell row and email a leave request sends: to whoever must approve it, then to its employee once it is decided.

An email leaves the workspace, so it carries the dates and, for an approver, the employee's name in the body. The leave
type, the notes, a refusal reason and who decided stay in the application. Nothing is elevated here.
"""
from odoo import models

from .leave_approval_constants import LEAVE_APPROVE
from .notification_types import DECISION_KINDS, FINAL_APPROVAL_KIND, FIRST_APPROVAL_KIND
from odoo.addons.liwan_core.models.mail_layout import Heading, Text

KICKER = ('الإجازات', 'Leave')
APPROVER_TITLE = ('طلب إجازة بانتظار اعتمادك', 'Leave request awaiting your approval')
APPROVER_TEXT = (
    'طلب إجازة للموظف {employee} من {date_from} إلى {date_to} ينتظر اعتمادك.',
    'A leave request for {employee} from {date_from} to {date_to} is waiting for your approval.',
)
HR_FOLLOWS_TEXT = ('بعد اعتمادك ينتقل الطلب إلى الموارد البشرية.', 'After your approval it goes to HR.')
# hr.leave state after a decision -> (title, body), each as (Arabic, English).
DECISION_TEXTS = {
    'validate': (
        ('تم اعتماد طلب إجازتك', 'Your leave request was approved'),
        ('تم اعتماد طلب إجازتك من {date_from} إلى {date_to}.', 'Your leave request from {date_from} to {date_to} was approved.'),
    ),
    'refuse': (
        ('تم رفض طلب إجازتك', 'Your leave request was refused'),
        ('تم رفض طلب إجازتك من {date_from} إلى {date_to}.', 'Your leave request from {date_from} to {date_to} was refused.'),
    ),
}


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def _liwan_notify_new_request(self):
        """Tell the direct manager that a new request waits for them, or HR when it decides alone.

        A manager who also approves for HR settles the request, so theirs is the final approval.
        """
        self.ensure_one()
        if not self._liwan_awaits_first_approval():
            self._liwan_notify_approvers(FINAL_APPROVAL_KIND, self._liwan_hr_approvers())
            return
        manager = self._liwan_direct_manager()
        kind = FINAL_APPROVAL_KIND if self._liwan_is_hr_approver(manager) else FIRST_APPROVAL_KIND
        self._liwan_notify_approvers(kind, manager)

    def _liwan_hr_approvers(self):
        self.ensure_one()
        return self.env['liwan.access.service'].with_company(self.company_id)._liwan_users_with_capability(
            self.company_id, LEAVE_APPROVE,
        )

    def _liwan_notify_approvers(self, kind, users):
        """One bell row and one email per approver, never for the caller or the employee the request is for."""
        self.ensure_one()
        texts = [APPROVER_TEXT, HR_FOLLOWS_TEXT] if kind == FIRST_APPROVAL_KIND else [APPROVER_TEXT]
        for user in users - self.env.user - self.employee_id.user_id:
            delivered = self.env['liwan.notify.service']._liwan_deliver(
                self._name, self.id, kind, user.partner_id,
                self.env._('A leave request of %(employee)s waits for your approval', employee=self.employee_id.name),
                key=f'{kind}:{self.id}:{user.partner_id.id}',
                values={'subject': f'{self.employee_id.name}: {self.request_date_from} - {self.request_date_to}'},
            )
            if delivered:
                self.env['liwan.notify.mail']._liwan_send(
                    user, *self._liwan_mail_content(APPROVER_TITLE, texts),
                    ('فتح الطلب', 'Open the request', f'/hr/leave/{self.id}'),
                )

    def _liwan_notify_decision(self):
        """One bell row and one email for the employee once the request is approved or refused, never for the decider."""
        self.ensure_one()
        kind = DECISION_KINDS.get(self.state)
        user = self.employee_id.user_id
        if not kind or not user or user == self.env.user:
            return
        delivered = self.env['liwan.notify.service']._liwan_deliver(
            self._name, self.id, kind, user.partner_id,
            self.env._('%(actor)s decided your leave request', actor=self.env.user.name),
            key=f'{kind}:{self.id}:{user.partner_id.id}',
            values={'subject': f'{self.request_date_from} - {self.request_date_to}'},
        )
        if delivered:
            title, body = DECISION_TEXTS[self.state]
            self.env['liwan.notify.mail']._liwan_send(
                user, *self._liwan_mail_content(title, [body]),
                ('عرض الطلب', 'View the request', f'/account/leave/{self.id}'),
            )

    def _liwan_mail_content(self, title, texts):
        """``(subject, kicker, blocks)`` of one email about this request, from (Arabic, English) pairs."""
        values = {'employee': self.employee_id.name, 'date_from': self.request_date_from, 'date_to': self.request_date_to}
        return ' · '.join(title), KICKER, (
            Heading(*title),
            *(Text(arabic.format(**values), english.format(**values)) for arabic, english in texts),
        )
