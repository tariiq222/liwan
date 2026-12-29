# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bell row and email a leave request sends: to whoever must approve it, then to its employee once it is decided.

An email leaves the workspace, so it carries the dates and, for an approver, the employee's name in the body. The leave
type, the notes, a refusal reason and who decided stay in the application. Nothing is elevated here.
"""
from odoo import api, models
from odoo.fields import Domain

from .leave_approval_constants import EMPLOYEES_MANAGE, LEAVE_APPROVE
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

    @api.model
    def _liwan_notify_waiting(self, domain):
        """Tell whoever now decides the undecided requests in ``domain``, after a change of who that is.

        Only the requests the caller reads as leave staff, and none that an approval workflow governs.
        """
        if not self.env['liwan.entitlement.service']._liwan_feature_write('hr.enabled') or not self.has_access('read'):
            return
        domain = Domain(domain) & Domain('state', 'in', ('confirm', 'validate1'))
        if not self.env.su:
            readable = self.env['liwan.access.service']._liwan_operation_capability_company_ids('hr.leave.read')
            domain &= Domain('company_id', 'in', readable)
        for leave in self.search(domain):
            if not leave._liwan_approval_governed():
                leave._liwan_notify_deciders()

    def _liwan_notify_deciders(self):
        """Tell the direct manager that the request waits for them, or HR when it decides now.

        A manager who can settle the request for HR too gives the final approval.
        """
        self.ensure_one()
        if not self._liwan_awaits_first_approval():
            self._liwan_notify_approvers(FINAL_APPROVAL_KIND, self.state, self._liwan_hr_approvers(), self.company_id)
            return
        manager = self._liwan_direct_manager()
        kind = FINAL_APPROVAL_KIND if self._liwan_completes_approval(manager, self.company_id) else FIRST_APPROVAL_KIND
        self._liwan_notify_approvers(kind, self.state, manager, self.company_id)

    def _liwan_hr_approvers(self):
        """The active members who can settle this request for HR by a role in its own company.

        A head office role the branch inherits does not count: its holder works in the head office, where the approval
        reads the account of an employee of the branch alone and is refused.
        """
        self.ensure_one()
        # An employee write may come with archived records shown; an archived account is never asked.
        service = self.env['liwan.access.service'].with_company(self.company_id).with_context(active_test=True)
        return service._liwan_users_with_capability(self.company_id, LEAVE_APPROVE).filtered(
            lambda user: service._liwan_has_capability(user, EMPLOYEES_MANAGE, company=self.company_id),
        )

    def _liwan_notify_approvers(self, kind, stage, users, company):
        """One bell row and one email per approver and stage, never for the caller or the employee the request is for.

        Each notice is written from the request as its own recipient reads it in ``company``, the request's: the caller
        may no longer read it, and nobody is told of a request they cannot open.
        """
        self.ensure_one()
        texts = [APPROVER_TEXT, HR_FOLLOWS_TEXT] if kind == FIRST_APPROVAL_KIND else [APPROVER_TEXT]
        for user in users - self.env.user:
            leave = self.with_user(user).with_context(
                allowed_company_ids=company.ids, liwan_capability_scope=None,
            ).search([('id', '=', self.id)])
            if not leave or leave.employee_id.user_id == user:
                continue
            delivered = self.env['liwan.notify.service']._liwan_deliver(
                self._name, self.id, kind, user.partner_id,
                self.env._('A leave request of %(employee)s waits for your approval', employee=leave.employee_id.name),
                key=f'{kind}:{stage}:{self.id}:{user.partner_id.id}',
                values={'subject': f'{leave.employee_id.name}: {leave.request_date_from} - {leave.request_date_to}'},
            )
            if delivered:
                self.env['liwan.notify.mail']._liwan_send(
                    user, *leave._liwan_mail_content(APPROVER_TITLE, texts),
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
