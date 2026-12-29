# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, LockError, UserError, ValidationError
from odoo.fields import Domain

from .leave_approval_constants import (
    EMPLOYEES_MANAGE,
    LEAVE_APPROVAL_CONTEXT,
    LEAVE_APPROVAL_TOKEN,
    LEAVE_APPROVE,
)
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
            self._liwan_notify_deciders()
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
        """The time-off approver who can decide this leave; empty when HR decides without them.

        An active member of the company, other than the employee and never vendor support, who holds the read capability
        and stock's time-off responsible group, without which stock's record rules hide the request from them. Stock
        gives that group to whoever is named and lacks it, so a manager named while in HR, who has it through the role,
        loses it with the role. It is evaluated in the leave's company, so the answer is the same whoever asks. The
        user's own record is read last: the capability is false for a user outside the company, whose record the caller
        may not read.
        """
        self.ensure_one()
        service = self.env['liwan.access.service'].with_company(self.company_id)
        return self.employee_id.leave_manager_id.filtered(
            lambda user: user != self.employee_id.user_id
            and service._liwan_has_capability(user, 'hr.leave.read', company=self.company_id)
            and not service._liwan_is_vendor_support(user)
            and user.has_group('hr_holidays.group_hr_holidays_responsible')
            and user.active,
        )

    def _liwan_mode_asks_manager(self):
        """Whether the request is undecided in a company whose approval mode puts the direct manager before HR."""
        self.ensure_one()
        return self.state == 'confirm' and self.env[
            'liwan.hr.leave.settings'
        ]._liwan_effective_approval_mode(self.company_id) == 'manager_then_hr'

    def _liwan_awaits_first_approval(self):
        """Whether the request waits for its direct manager to approve before HR; without one HR decides alone."""
        return self._liwan_mode_asks_manager() and bool(self._liwan_direct_manager())

    @api.model
    def _liwan_user_holds(self, user, company, *keys):
        """Whether ``user`` holds every one of ``keys`` for the requests of ``company``.

        A role held there counts, and so does one a parent company hands down to it, which only a session of that parent
        knows. It is asked as the user, in a session of each of those companies they belong to, so the answer is the same
        whoever asks and whichever company they work in.
        """
        service = self.env['liwan.access.service'].with_user(user).with_context(allowed_company_ids=[])
        memberships = service._liwan_membership_company_ids()
        # Unfiltered: the active test reads each parent, which an employee of the branch alone may not.
        parents = company.with_context(active_test=False).parent_ids
        return company.id in memberships and any(
            all(session._liwan_has_capability(session.env.user, key, company=company) for key in keys)
            for session in (
                service.with_context(allowed_company_ids=(parent | company).ids)
                for parent in parents if parent.id in memberships
            )
        )

    def _liwan_is_hr_approver(self, user):
        """Whether ``user`` decides leave for HR in the company of this request; enough to refuse it."""
        self.ensure_one()
        return self._liwan_user_holds(user, self.company_id, LEAVE_APPROVE)

    @api.model
    def _liwan_completes_approval(self, user, company):
        """Whether an approval by ``user`` can settle a request of ``company`` for HR.

        The stock approval also reads the employee's working calendar, which the employee management capability opens.
        """
        return self._liwan_user_holds(user, company, LEAVE_APPROVE, EMPLOYEES_MANAGE)

    def _liwan_decision_rights(self):
        """Whether the caller may approve and may refuse this request now, as ``(approve, refuse)``.

        The one rule of a leave no approval workflow governs. HR (``hr.leave.approve``) refuses, and approves when it
        can also settle the request (``_liwan_completes_approval``); in the ``manager_then_hr`` mode the direct manager
        gives the first approval, or refuses, by relationship, and HR may only refuse until then. One approval settles
        the request, as in ``hr_only``, when there is no direct manager or when that manager can settle it for HR.
        Nobody decides their own request, and vendor support decides none.
        The stock flags stay a ceiling, so this narrows stock and never widens it.
        """
        self.ensure_one()
        user = self.env.user
        service = self.env['liwan.access.service']
        if self.state not in ('confirm', 'validate1', 'validate') or self.employee_id in user.employee_ids \
                or not service._liwan_may_decide() or self._liwan_approval_governed():
            return False, False
        is_hr = self._liwan_is_hr_approver(user)
        completes = is_hr and self._liwan_completes_approval(user, self.company_id)
        if self._liwan_awaits_first_approval():
            is_manager = self._liwan_direct_manager() == user
            approve = is_manager and (self.can_validate if completes else self.can_approve)
            refuse = is_manager or is_hr
        else:
            approve = completes and self.state != 'validate' and self.can_validate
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
        """One approval by the caller: a direct manager's first of two (confirm to validate1), or the one that settles it.

        A direct manager who can also settle it for HR does so in both capacities.
        """
        self.env['liwan.access.service']._liwan_require_decider()
        self.ensure_one()
        may_approve, _may_refuse = self._liwan_decision_rights()
        if not may_approve:
            raise AccessError(self.env._('You cannot approve this leave request at its current stage.'))
        note = ''
        if self._liwan_awaits_first_approval():
            self.liwan_manager_decider_id = self.env.user
            if not self._liwan_completes_approval(self.env.user, self.company_id):
                self._liwan_give_first_approval()
                return
            note = self.env._('The direct manager also approved for HR.')
        elif self._liwan_mode_asks_manager():
            note = self.env._('HR approved alone because the employee has no eligible direct manager.')
        self.action_approve()
        if note:
            self.message_post(body=note)

    def _liwan_give_first_approval(self):
        """The direct manager's approval, which hands the request over to HR."""
        # Without the state check stock takes the first step of a two-approval type
        # (hr_holidays/models/hr_leave.py:1149); its write still checks the transition.
        self.with_context(
            **{MANAGER_STEP_CONTEXT: (LEAVE_APPROVAL_TOKEN, self.employee_id.id)},
        ).action_approve(check_state=False)
        self._liwan_notify_deciders()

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
