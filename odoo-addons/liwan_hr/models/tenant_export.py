# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Non-payroll HR datasets of the tenant export: departments, jobs, directory profiles, leaves, warnings and settings.

Payroll, compensation, payslips, employee bank accounts/IBANs, GOSI rates and end-of-service settlements sit behind
dedicated payroll capabilities and are strictly excluded from this export.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_COMPENSATION,
    REASON_LOG,
    model_dataset,
)

APP = 'hr'

DEPARTMENT_FIELDS = (
    'id',
    'name',
    'company_id',
    'parent_id',
    'manager_id',
    'active',
    'note',
    'create_date',
    'write_date',
)
JOB_FIELDS = (
    'id',
    'name',
    'company_id',
    'department_id',
    'contract_type_id',
    'sequence',
    'no_of_recruitment',
    'active',
    'description',
    'create_date',
    'write_date',
)
# Explicit non-payroll allowlist: never bank accounts, IBANs, salary distribution, wages, GOSI or private IDs.
EMPLOYEE_FIELDS = (
    'id',
    'name',
    'company_id',
    'user_id',
    'active',
    'department_id',
    'job_id',
    'job_title',
    'parent_id',
    'coach_id',
    'work_email',
    'work_phone',
    'mobile_phone',
    'work_location_id',
    'resource_calendar_id',
    'tz',
    'contract_type_id',
    'contract_date_start',
    'contract_date_end',
    'trial_date_end',
    'notice_period_days',
    'departure_date',
    'departure_reason_id',
    'create_date',
    'write_date',
)
LEAVE_TYPE_FIELDS = (
    'id',
    'name',
    'company_id',
    'active',
    'sequence',
    'time_type',
    'request_unit',
    'requires_allocation',
    'employee_requests',
    'leave_validation_type',
    'allocation_validation_type',
    'unpaid',
    'support_document',
    'allows_negative',
    'max_allowed_negative',
    'create_date',
    'write_date',
)
LEAVE_FIELDS = (
    'id',
    'employee_id',
    'company_id',
    'employee_company_id',
    'department_id',
    'user_id',
    'holiday_status_id',
    'state',
    'request_date_from',
    'request_date_to',
    'date_from',
    'date_to',
    'number_of_days',
    'number_of_hours',
    'duration_display',
    'first_approver_id',
    'second_approver_id',
    'notes',
    'create_date',
    'write_date',
)
ALLOCATION_FIELDS = (
    'id',
    'name',
    'employee_id',
    'employee_company_id',
    'department_id',
    'holiday_status_id',
    'state',
    'allocation_type',
    'date_from',
    'date_to',
    'number_of_days',
    'approver_id',
    'second_approver_id',
    'notes',
    'create_date',
    'write_date',
)
LEAVE_CANCELLATION_FIELDS = (
    'id',
    'leave_id',
    'company_id',
    'requester_id',
    'initiator_id',
    'reason',
    'requested_at',
    'state',
    'reviewer_id',
    'reviewed_at',
    'review_reason',
    'create_date',
    'write_date',
)
WARNING_TYPE_FIELDS = (
    'id',
    'company_id',
    'name',
    'code',
    'severity',
    'active',
    'create_date',
    'write_date',
)
WARNING_FIELDS = (
    'id',
    'employee_id',
    'company_id',
    'type_id',
    'date_issued',
    'reason',
    'corrective_action',
    'state',
    'acknowledgement',
    'issued_by_id',
    'issued_at',
    'acknowledged_at',
    'contested_at',
    'contest_note',
    'withdrawn_by_id',
    'withdrawn_at',
    'withdraw_reason',
    'create_date',
    'write_date',
)
PLAN_RUN_FIELDS = (
    'id',
    'employee_id',
    'company_id',
    'plan_id',
    'hr_purpose',
    'plan_date',
    'launched_by_id',
    'state',
    'cancelled_by_id',
    'cancelled_on',
    'cancel_reason',
    'create_date',
    'write_date',
)
LEAVE_SETTINGS_FIELDS = (
    'id',
    'company_id',
    'cancellation_policy',
    'revision',
    'create_date',
    'write_date',
)
SHIFT_SETTINGS_FIELDS = (
    'id',
    'company_id',
    'day_reference',
    'revision',
    'create_date',
    'write_date',
)
WARNING_SETTINGS_FIELDS = (
    'id',
    'company_id',
    'warnings_issued_by',
    'warnings_employee_acknowledgement',
    'warnings_escalation_window_months',
    'revision',
    'create_date',
    'write_date',
)

COMPENSATION_MODELS = (
    'liwan.hr.compensation',
    'liwan.hr.gosi.rate',
    'liwan.hr.payroll.bank.profile',
    'liwan.hr.payroll.bank.profile.column',
    'liwan.hr.payroll.eos.case',
    'liwan.hr.payroll.eos.settlement',
    'liwan.hr.payroll.file',
    'liwan.hr.payroll.settings',
    'liwan.hr.payslip.payment',
)
# Medical insurance holds employee benefit shares, member numbers and dependent national IDs behind
# PRIVATE_HR_PERMISSIONS (hr.insurance.*), so it stays out of the general tenant export.
INSURANCE_MODELS = (
    'liwan.hr.insurance.dependent',
    'liwan.hr.insurance.enrollment',
    'liwan.hr.insurance.plan',
    'liwan.hr.insurance.provider',
    'liwan.hr.insurance.settings',
)


class LiwanHrTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'hr_departments', 'Departments', 'hr.department', fields=DEPARTMENT_FIELDS),
            model_dataset(self.env, APP, 'hr_jobs', 'Job positions', 'hr.job', fields=JOB_FIELDS),
            model_dataset(self.env, APP, 'hr_employees', 'Employees', 'hr.employee', fields=EMPLOYEE_FIELDS),
            model_dataset(self.env, APP, 'hr_leave_types', 'Leave types', 'hr.leave.type', fields=LEAVE_TYPE_FIELDS),
            model_dataset(self.env, APP, 'hr_leaves', 'Leave requests', 'hr.leave', fields=LEAVE_FIELDS),
            model_dataset(
                self.env, APP, 'hr_leave_allocations', 'Leave allocations', 'hr.leave.allocation',
                fields=ALLOCATION_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_leave_cancellations', 'Leave cancellations', 'liwan.hr.leave.cancellation',
                fields=LEAVE_CANCELLATION_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_warning_types', 'Warning types', 'liwan.hr.warning.type',
                fields=WARNING_TYPE_FIELDS,
            ),
            model_dataset(self.env, APP, 'hr_warnings', 'Warnings', 'liwan.hr.warning', fields=WARNING_FIELDS),
            model_dataset(
                self.env, APP, 'hr_plan_runs', 'Onboarding & offboarding runs', 'liwan.hr.plan.run',
                fields=PLAN_RUN_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_leave_settings', 'Leave settings', 'liwan.hr.leave.settings',
                fields=LEAVE_SETTINGS_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_shift_settings', 'Shift settings', 'liwan.hr.shift.settings',
                fields=SHIFT_SETTINGS_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_warning_settings', 'Warning settings', 'liwan.hr.warning.settings',
                fields=WARNING_SETTINGS_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            **dict.fromkeys(COMPENSATION_MODELS, REASON_COMPENSATION),
            **dict.fromkeys(INSURANCE_MODELS, REASON_COMPENSATION),
            'liwan.hr.audit.event': REASON_LOG,
            'liwan.hr.audit.change': REASON_LOG,
        }
