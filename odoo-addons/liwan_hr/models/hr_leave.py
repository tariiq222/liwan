# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, fields, models
from odoo.exceptions import AccessError, LockError, UserError, ValidationError
from odoo.fields import Domain

from .leave_approval_constants import (
    LEAVE_APPROVAL_CONTEXT,
    LEAVE_APPROVAL_TOKEN,
    LEAVE_APPROVE,
)
from .notification_types import DECISION_KINDS, FINAL_APPROVAL_KIND, FIRST_APPROVAL_KIND
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_approval_service.models.common import EXTERNAL_CLOSE

# ``(LEAVE_APPROVAL_TOKEN, employee id)`` while a direct manager gives the first approval: stock's balance check of that
# step reads the employee's allocations, which the manager reads at no other time.
MANAGER_STEP_CONTEXT = 'hr_leave_manager_step'


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    liwan_approval_request_ids = fields.One2many('liwan.operation.request', 'hr_leave_id', readonly=True)
    # The direct manager who decided the request, by relationship. Stock keeps a decider's employee record of the working
    # company (first_approver_id), which is empty for a manager who has none there, so it cannot carry their read right.
    liwan_manager_decider_id = fields.Many2one('res.users', ondelete='set null', readonly=True, copy=False)

    def write(self, vals):
        if vals.get('state') == 'cancel' and not self.env.is_superuser():
            raise AccessError(self.env._('Use the policy checked cancellation wizard.'))
        return super().write(vals)

    def _liwan_request_approval(self):
        """Called once after a request is created: file its approval workflow request when the company has a process."""
        self.ensure_one()
        if self.state != 'confirm' or not self.env['liwan.entitlement.service']._liwan_feature_write('hr.enabled'):
            return
        processes = self.env['liwan.operation.process']
        process = processes._hr_leave_governing_process(self.company_id)
        if not process:
            if processes._hr_leave_is_being_edited(self.company_id):
                raise ValidationError(self.env._('The leave approval process is being edited. Request leave again once it is published.'))
            self._liwan_notify_first_approval()
            return
        requests = self.env['liwan.operation.request'].with_company(self.company_id).with_context(**{LEAVE_APPROVAL_CONTEXT: LEAVE_APPROVAL_TOKEN})
        record = requests.create({'name': self._hr_leave_summary(), 'process_id': process.id, 'target_id': self.id})
        record.action_submit(record.revision)
        subject = self.employee_id.user_id
        if subject and subject not in record.participant_ids:
            # A leave an HR actor files on someone's behalf stays visible to the person it is for.
            record._ops_write({'participant_ids': [Command.link(subject.id)]})

    def _hr_leave_summary(self):
        self.ensure_one()
        return self.env._(
            'Leave request: %(employee)s, %(date_from)s - %(date_to)s',
            employee=self.employee_id.name,
            date_from=self.request_date_from, date_to=self.request_date_to,
        )[:200]

    def _hr_leave_open_requests(self):
        # A user without read access to requests has no workflow role on the leave: the leave staff
        # who decide hold it through the leave approval access rows, and a requester through their role.
        requests = self.env['liwan.operation.request']
        if not requests.has_access('read'):
            return requests
        return self.liwan_approval_request_ids.filtered(lambda record: record.state == 'pending')

    def _liwan_approval_governed(self):
        """Whether the approval workflow owns this leave's decision, so HR's own decision routes refuse it.

        ``any!`` also counts a workflow request the caller cannot read: it only ever refuses a decision.
        """
        self.ensure_one()
        return bool(self.search_count(
            Domain('id', '=', self.id) & Domain('liwan_approval_request_ids', 'any!', Domain('state', '=', 'pending')),
        ))

    def _liwan_direct_manager(self):
        """The time-off approver who can decide this leave; empty when HR stands in for them.

        The eligibility of the workflow's manager stage: an active member of the company, other than the employee and
        never vendor support, who holds the read capability. It is evaluated in the leave's company, so the answer is
        the same whoever asks. ``active`` comes last: the capability is false for a user outside the company, whose
        record the caller may not read.
        """
        self.ensure_one()
        service = self.env['liwan.access.service'].with_company(self.company_id)
        return self.employee_id.leave_manager_id.filtered(
            lambda user: user != self.employee_id.user_id
            and service._liwan_has_capability(user, 'hr.leave.read', company=self.company_id)
            and not service._liwan_is_vendor_support(user)
            and user.active,
        )

    def _liwan_awaits_first_approval(self):
        """Whether the request waits for the first of two approvals under its company's approval mode."""
        self.ensure_one()
        return self.state == 'confirm' and self.env[
            'liwan.hr.leave.settings'
        ]._liwan_effective_approval_mode(self.company_id) == 'manager_then_hr'

    def _liwan_decision_rights(self):
        """Whether the caller may approve and may refuse this request now, as ``(approve, refuse)``.

        The one rule of a leave no approval workflow governs. HR (``hr.leave.approve``) decides; in the
        ``manager_then_hr`` mode the direct manager gives the first approval, or refuses, by relationship, and HR gives
        it only when the employee has no direct manager. Nobody decides their own request, and vendor support decides
        none. The stock flags stay a ceiling, so this narrows stock and never widens it.
        """
        self.ensure_one()
        user = self.env.user
        service = self.env['liwan.access.service']
        if self.state not in ('confirm', 'validate1', 'validate') or self.employee_id in user.employee_ids \
                or not service._liwan_may_decide() or self._liwan_approval_governed():
            return False, False
        is_hr = service._liwan_has_capability(user, LEAVE_APPROVE, company=self.company_id)
        if self._liwan_awaits_first_approval():
            manager = self._liwan_direct_manager()
            approve = (manager == user if manager else is_hr) and self.can_approve
            refuse = manager == user or is_hr
        else:
            approve = is_hr and self.state != 'validate' and self.can_validate
            refuse = is_hr
        return bool(approve), bool(refuse and self.can_refuse)

    def _liwan_claim_decision(self, expected_state):
        """Lock the request for one decision on the state its caller saw; a stale or repeated decision is a 409.

        The row stays locked until the decision commits, so a concurrent repeat is refused here, or Odoo replays it
        and it then reads the state the first decision left.
        """
        self.ensure_one()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise ApiError(409, 'conflict', 'the request is being decided; reload before deciding') from error
        self.invalidate_recordset()
        if self.state != expected_state:
            raise ApiError(409, 'conflict', 'the request changed; reload before deciding')

    def _liwan_approve(self):
        """One approval by the caller: the first of two (confirm to validate1), or the final one."""
        self.env['liwan.access.service']._liwan_require_decider()
        self.ensure_one()
        may_approve, _may_refuse = self._liwan_decision_rights()
        if not may_approve:
            raise AccessError(self.env._('You cannot approve this leave request at its current stage.'))
        if not self._liwan_awaits_first_approval():
            self.action_approve()
            return
        manager = self._liwan_direct_manager()
        leave = self
        if manager:
            self.liwan_manager_decider_id = manager
            leave = self.with_context(**{MANAGER_STEP_CONTEXT: (LEAVE_APPROVAL_TOKEN, self.employee_id.id)})
        # Without the state check stock gives a two-approval type its first approval even to an HR officer
        # (hr_holidays/models/hr_leave.py:1149); its write still checks the transition.
        leave.action_approve(check_state=False)
        if not manager:
            self.message_post(body=self.env._('HR gave the first approval because the employee has no direct manager.'))
        self._liwan_notify_approvers(FINAL_APPROVAL_KIND, self._liwan_hr_approvers())

    def _liwan_refuse(self, reason=''):
        """Refuse a pending or approved request as the caller's own decision.

        ``action_refuse`` cannot tell a decision: stock also calls it when a contract or a public holiday change replaces
        a leave, and whoever administers those records decides nothing about the leave.
        """
        self.env['liwan.access.service']._liwan_require_decider()
        self.ensure_one()
        _may_approve, may_refuse = self._liwan_decision_rights()
        if not may_refuse:
            raise AccessError(self.env._('You cannot refuse this leave request at its current stage.'))
        if self._liwan_awaits_first_approval() and self._liwan_direct_manager() == self.env.user:
            self.liwan_manager_decider_id = self.env.user
        self.action_refuse()
        if reason:
            self.message_post(body=reason)

    def _liwan_withdraw_approval(self):
        """Called before a pending request is withdrawn: withdraw or close its open workflow requests."""
        self.ensure_one()
        for record in self._hr_leave_open_requests():
            if record.requester_id == self.env.user:
                record.with_context(**{LEAVE_APPROVAL_CONTEXT: LEAVE_APPROVAL_TOKEN}).action_withdraw(record.revision)
            else:
                self._hr_leave_close_externally(record)

    def _hr_leave_close_externally(self, record):
        record.with_context(operations_external_close=EXTERNAL_CLOSE)._operations_close_externally(
            self.env._('The leave request was decided outside the approval workflow.'),
        )

    def _hr_leave_assert_not_governed(self):
        if self.env.context.get(LEAVE_APPROVAL_CONTEXT) is LEAVE_APPROVAL_TOKEN:
            return
        if any(leave._liwan_approval_governed() for leave in self):
            raise UserError(self.env._('This request is decided by its approval workflow.'))

    def action_approve(self, check_state=True):
        # Stock approves a leave whose type needs no validation from inside its own create, in sudo: the type decided it,
        # not whoever recorded the leave.
        if not self.env.su or any(leave.validation_type != 'no_validation' for leave in self):
            self.env['liwan.access.service']._liwan_require_decider()
        self._hr_leave_assert_not_governed()
        return super().action_approve(check_state)

    def action_refuse(self):
        self._hr_leave_assert_not_governed()
        return super().action_refuse()

    def _liwan_notify_decision(self):
        """Bell row for the employee once the request is approved or refused, never for the decider."""
        self.ensure_one()
        kind = DECISION_KINDS.get(self.state)
        user = self.employee_id.user_id
        if not kind or not user or user == self.env.user:
            return
        self.env['liwan.notify.service']._liwan_deliver(
            self._name, self.id, kind, user.partner_id,
            self.env._('%(actor)s decided your leave request', actor=self.env.user.name),
            key=f'{kind}:{self.id}:{user.partner_id.id}',
            values={'subject': f'{self.request_date_from} - {self.request_date_to}'},
            replace=True,
        )

    def _liwan_hr_approvers(self):
        self.ensure_one()
        return self.env['liwan.access.service'].with_company(self.company_id)._liwan_users_with_capability(
            self.company_id, LEAVE_APPROVE,
        )

    def _liwan_notify_first_approval(self):
        """Tell the direct manager, or HR when there is none, that a new request waits for the first approval."""
        if self._liwan_awaits_first_approval():
            self._liwan_notify_approvers(FIRST_APPROVAL_KIND, self._liwan_direct_manager() or self._liwan_hr_approvers())

    def _liwan_notify_approvers(self, kind, users):
        """One bell row per approver, never for the caller or the employee the request is for."""
        self.ensure_one()
        for user in users - self.env.user - self.employee_id.user_id:
            self.env['liwan.notify.service']._liwan_deliver(
                self._name, self.id, kind, user.partner_id,
                self.env._('A leave request of %(employee)s waits for your approval', employee=self.employee_id.name),
                key=f'{kind}:{self.id}:{user.partner_id.id}',
                values={'subject': f'{self.employee_id.name}: {self.request_date_from} - {self.request_date_to}'},
            )
