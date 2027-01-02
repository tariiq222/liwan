# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

from .hr_leave import MANAGER_STEP_CONTEXT
from .leave_approval_constants import KIND, LEAVE_APPROVAL_TOKEN, REJECTING_CONTEXT

# The payslip models fenced per payroll company, with the path from each to its payslip. OCA hr.payslip.line
# copies hr.salary.rule's company_id (payroll/models/hr_salary_rule.py:44-48, the computing environment's
# company), never the payslip's, so a line answers through its slip (payroll/models/hr_payslip_line.py:13-15).
PAYSLIP_PATHS = {'hr.payslip': '', 'hr.payslip.line': 'slip_id.'}
# The insurance models fenced per company, with the path from each to the user of its enrollment's employee.
INSURANCE_OWNER_PATHS = {
    'liwan.hr.insurance.provider': 'plan_ids.enrollment_ids.employee_user_id',
    'liwan.hr.insurance.plan': 'enrollment_ids.employee_user_id',
    'liwan.hr.insurance.enrollment': 'employee_user_id',
    'liwan.hr.insurance.dependent': 'employee_user_id',
}


class LiwanHrIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if (model_name == 'hr.version' and mode == 'read' and not self.env.su
                and not self.env.user.has_group('base.group_system')):
            # Native has_access/_filtered_access call _check_access directly;
            # public check_access overrides do not protect attachment targets.
            companies = self.env['hr.version']._liwan_version_read_company_ids()
            domain &= Domain('company_id', 'in', companies)
        if (model_name in {'hr.leave', 'hr.leave.allocation'} and mode == 'read' and not self.env.su
                and not self.env.user.has_group('base.group_system')):
            # Native staff rules use globally unioned groups. Recheck staff rights
            # in each owning company after native caching, including inheritance revocation.
            service = self.env['liwan.access.service']
            staff_ids = set()
            # hr_payroll_rules.xml:162-178 explicitly opens leave data to
            # payroll readers for the existing engine, in their owning companies.
            for key in ('hr.leave.approve', 'hr.leave.manage', 'hr.payroll.read'):
                staff_ids.update(service._liwan_operation_capability_company_ids(key))
            # Stock hr.leave.allocation owns employee_company_id (stored related),
            # not company_id: hr_leave_allocation.py:74-77. Keep own requests inside
            # the declared model/company scope too, including foreign memberships.
            owner_field = 'employee_company_id' if model_name == 'hr.leave.allocation' else 'company_id'
            companies = service._liwan_model_company_ids(model_name, mode)
            # A user's own request follows their stored membership, as in stock
            # hr_holidays: base.group_user grants the read ACL, and the descendant
            # projection never adds that internal baseline to a branch company, so the
            # staff gate alone would hide an inherited branch owner's own leave.
            memberships = service._liwan_membership_company_ids()
            extra = (self._liwan_leave_extra_read_domain() if model_name == 'hr.leave'
                     else self._liwan_manager_step_allocation_domain())
            domain &= ((Domain('employee_id.user_id', '=', self.env.uid)
                        & Domain(owner_field, 'in', memberships))
                       | (Domain(owner_field, 'in', companies)
                          & Domain(owner_field, 'in', sorted(staff_ids)))
                       | extra)
        if (model_name in PAYSLIP_PATHS and mode == 'read' and not self.env.su
                and not self.env.user.has_group('base.group_system')):
            domain &= self._liwan_payslip_read_fence(PAYSLIP_PATHS[model_name])
        if model_name == 'liwan.hr.plan.run' and mode == 'read' and not self.env.su \
                and not self.env.user.has_group('base.group_system'):
            domain &= self._liwan_plan_run_read_fence()
        if model_name == 'liwan.hr.warning' and mode == 'read' and not self.env.su \
                and not self.env.user.has_group('base.group_system'):
            domain &= self._liwan_warning_read_fence()
        if model_name in INSURANCE_OWNER_PATHS and mode == 'read' and not self.env.su \
                and not self.env.user.has_group('base.group_system'):
            domain &= self._liwan_insurance_read_fence(model_name)
        if model_name == 'liwan.hr.shift.request' and mode == 'read' and not self.env.su \
                and not self.env.user.has_group('base.group_system'):
            domain &= self._liwan_shift_request_read_fence()
        if model_name == 'liwan.hr.leave.settings' and not self.env.su:
            service = self.env['liwan.access.service']
            companies = set()
            for key in ('hr.leave.read', 'hr.leave.config'):
                companies.update(service._liwan_operation_capability_company_ids(key))
            domain &= Domain('company_id', 'in', sorted(companies))
        if model_name == 'liwan.hr.leave.cancellation' and not self.env.su:
            # Aggregate history requires its own actor grant and the native leave
            # visibility, reevaluated after every policy change outside ir.rule's cache.
            domain &= (self.env['liwan.hr.leave.cancellation']._liwan_visibility_domain()
                       & Domain('leave_id', 'in', self.env['hr.leave']._search([])))
        return domain

    @api.model
    def _liwan_plan_run_read_fence(self):
        """The area readers read the runs of their purpose in their own companies; a person reads the runs of their steps.

        The area read groups and the employees-read group are unioned across companies, so the native rules alone
        would let an onboarding reader of one company read every run of another company where they only read
        employees. The own branch needs no company list: the base fence already limits the companies to those
        where an ACL group of the model is projected.
        """
        service = self.env['liwan.access.service']
        onboarding = service._liwan_operation_capability_company_ids('hr.onboarding.read')
        offboarding = service._liwan_operation_capability_company_ids('hr.offboarding.read')
        return ((Domain('hr_purpose', '=', 'onboarding') & Domain('company_id', 'in', onboarding))
                | (Domain('hr_purpose', '=', 'offboarding') & Domain('company_id', 'in', offboarding))
                | (Domain('hr_purpose', '=', 'onboarding')
                   & (Domain('employee_user_id', '=', self.env.uid) | Domain('assignee_ids', 'in', [self.env.uid]))))

    @api.model
    def _liwan_warning_read_fence(self):
        """Warnings are read by the readers of their company, by their subject, and by the manager who drafted them.

        The drafter's right ends with his authority: it needs the company's manager policy now and his being the
        employee's direct manager now, so flipping the policy or moving the employee takes the warning back.
        """
        readers = self.env['liwan.access.service']._liwan_operation_capability_company_ids('hr.warnings.read')
        fence = Domain('company_id', 'in', sorted(readers)) | Domain('employee_user_id', '=', self.env.uid)
        company = self.env.company
        # The policy is readable by whoever reads employees in the current company; anyone else (a user with
        # rights only in another company, the notification service answering for another app) is no drafter,
        # and this rule must never raise for them.
        if not self.env['liwan.access.service']._liwan_has_capability(
            self.env.user, 'hr.employees.read', company=company,
        ):
            return fence
        policy = self.env['liwan.hr.warning.settings']._liwan_effective(company)
        if policy['warnings_issued_by'] == 'manager_and_hr':
            fence |= (Domain('create_uid', '=', self.env.uid) & Domain('company_id', '=', company.id)
                      & Domain('employee_id.parent_id.user_id', '=', self.env.uid))
        return fence

    @api.model
    def _liwan_insurance_read_fence(self, model_name):
        """Insurance readers read the rows of their companies; an employee reads the rows of their own enrollment.

        The readers are those who hold ``hr.insurance.read`` in the owning company. Dependents of the employee's
        own enrollment also follow the company's visibility policy. The insurance group and the native
        (1, '=', 1) reader rules are unioned across companies, so the native rules alone would let an insurance
        reader of one company read every row of another company where they only read employees.
        """
        readers = self.env['liwan.access.service']._liwan_operation_capability_company_ids('hr.insurance.read')
        own = Domain(INSURANCE_OWNER_PATHS[model_name], '=', self.env.uid)
        if model_name == 'liwan.hr.insurance.dependent' and not self._liwan_insurance_shows_dependents():
            own = Domain.FALSE
        return Domain('company_id', 'in', sorted(readers)) | own

    @api.model
    def _liwan_shift_request_read_fence(self):
        """Shift readers read the requests of their companies; anyone else reads the requests they raised.

        The shifts read group and its (1, '=', 1) rule are unioned across companies, so the native rules alone would let
        a shift reader of one company read every request of another company where they may only ask. Managing shifts
        depends on reading them, so one key covers both. The own branch needs no company list: the base fence already
        limits the companies to those where an ACL group of the model is projected.
        """
        readers = self.env['liwan.access.service']._liwan_operation_capability_company_ids('hr.shifts.read')
        return Domain('company_id', 'in', readers) | Domain('requested_by_id', '=', self.env.uid)

    @api.model
    def _liwan_insurance_shows_dependents(self):
        """Whether the current company's visibility policy shows an employee the dependents of their enrollment."""
        company = self.env.company
        # The policy is readable by whoever reads employees in the current company; this must never raise for
        # anyone else.
        if not self.env['liwan.access.service']._liwan_has_capability(
            self.env.user, 'hr.employees.read', company=company,
        ):
            return False
        policy = self.env['liwan.hr.insurance.settings']._liwan_effective(company)
        return policy['insurance_visibility'] == 'own_enrollment_and_dependents'

    @api.model
    def _liwan_leave_extra_read_domain(self):
        """The leaves a time-off approver reads by relationship.

        In the approval workflow: a leave that is pending while they hold its snapshotted review right. Outside it:
        see ``_liwan_leave_manager_read_domain``.
        """
        extra = self._liwan_leave_manager_read_domain()
        requests = self.env['liwan.operation.request']
        if not requests.has_access('read'):
            return extra
        memberships = self.env['liwan.access.service']._liwan_membership_company_ids()
        candidates = requests.search([
            ('state', '=', 'pending'), ('execution_kind', '=', KIND),
            ('company_id', 'in', memberships), ('participant_ids', 'in', [self.env.uid]),
        ])
        eligible = candidates.filtered(lambda approval: approval._is_stage_reviewer())
        rejecting = self.env.context.get(REJECTING_CONTEXT)
        if isinstance(rejecting, tuple) and rejecting[0] is LEAVE_APPROVAL_TOKEN:
            eligible |= requests.search([('execution_kind', '=', KIND), ('id', '=', rejecting[1]), ('state', '=', 'rejected')])
        return extra | (
            Domain('employee_id.leave_manager_id', '=', self.env.uid)
            & Domain('company_id', 'in', memberships)
            & Domain('liwan_approval_request_ids', 'in', eligible.ids)
        )

    @api.model
    def _liwan_leave_manager_read_domain(self):
        """The leaves no approval workflow governs that a direct manager decides, or decided, by relationship.

        Only the caller's own direct reports, where the caller reads leave: a request of the working company waiting for
        the first of two approvals, when its approval mode asks the manager for it, and a request the caller decided.
        A relationship lends no write in a descendant company, so a manager decides a branch's requests while working
        in that branch. ``not any!`` also sees a workflow request the caller cannot read, so a governed leave never
        matches. Vendor support decides none, whoever names it.
        """
        service = self.env['liwan.access.service']
        if not service._liwan_may_decide():
            return Domain.FALSE
        company = self.env.company
        companies = service._liwan_operation_capability_company_ids('hr.leave.read')
        decided = Domain('liwan_manager_decider_id', '=', self.env.uid) & Domain('company_id', 'in', companies)
        waiting = Domain.FALSE
        if (company.id in companies
                and self.env['liwan.hr.leave.settings']._liwan_effective_approval_mode(company) == 'manager_then_hr'):
            waiting = (Domain('state', '=', 'confirm')
                       & Domain('company_id', '=', company.id)
                       & Domain('liwan_approval_request_ids', 'not any!', Domain('state', '=', 'pending')))
        return Domain('employee_id.leave_manager_id', '=', self.env.uid) & (waiting | decided)

    @api.model
    def _liwan_manager_step_allocation_domain(self):
        """The allocations of the employee whose request a direct manager is approving, during that step alone.

        Stock checks the balance on every approval in the caller's environment (hr_holidays/models/hr_leave.py:792
        ``_check_validity``) and refuses the request when the caller reads no allocation. Its own rule lets the
        time-off approver read them; the fence above does not. The token is a private object, so no client context can
        carry it, and no route returns these rows.
        """
        step = self.env.context.get(MANAGER_STEP_CONTEXT)
        if not (isinstance(step, tuple) and step[0] is LEAVE_APPROVAL_TOKEN):
            return Domain.FALSE
        companies = self.env['liwan.access.service']._liwan_operation_capability_company_ids('hr.leave.read')
        return (Domain('employee_id', '=', step[1])
                & Domain('employee_id.leave_manager_id', '=', self.env.uid)
                & Domain('employee_company_id', 'in', companies))

    @api.model
    def _liwan_payslip_read_fence(self, slip):
        """Payroll readers read their payroll companies; an employee reads their own approved payslips.

        The payroll groups and the native (1, '=', 1) payroll read rules are unioned across companies, and the
        employee read ACL opens hr.payslip in every company holding it, so the native rules alone would let a
        payroll reader of one company read every payslip of another company where they only read employees.
        Each branch is rechecked per owning company, after the native cache. ``slip`` is the path to the payslip.
        """
        service = self.env['liwan.access.service']
        payroll = service._liwan_operation_capability_company_ids('hr.payroll.read')
        employee = service._liwan_operation_capability_company_ids('hr.employees.read')
        return (Domain(f'{slip}company_id', 'in', payroll)
                | (Domain(f'{slip}employee_id.user_id', '=', self.env.uid)
                   & Domain(f'{slip}state', '=', 'done')
                   & Domain(f'{slip}company_id', 'in', employee)))
