# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Non-payroll HR datasets of the tenant export: departments, jobs, directory profiles, leaves, shift requests, warning types and settings.

Payroll, compensation, payslips, employee bank accounts/IBANs, GOSI rates and end-of-service settlements sit behind
dedicated payroll capabilities and are strictly excluded from this export. Disciplinary warnings and medical insurance
sit behind dedicated private-HR capabilities (``hr.warnings.*``, ``hr.insurance.*``) and are excluded the same way.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_COMPENSATION,
    REASON_LOG,
    REASON_PRIVATE_HR,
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
    'liwan_manager_decider_id',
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
    'approval_mode',
    'revision',
    'create_date',
    'write_date',
)
SHIFT_REQUEST_FIELDS = (
    'id',
    'company_id',
    'employee_id',
    'requested_by_id',
    'date_start',
    'date_end',
    'note',
    'state',
    'decided_by_id',
    'decided_at',
    'rejection_reason',
    'assignment_id',
    'schedule_id',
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
EXPENSE_CATEGORY_FIELDS = (
    'id',
    'company_id',
    'name',
    'code',
    'sequence',
    'requires_receipt',
    'active',
    'create_date',
    'write_date',
)
EXPENSE_SETTINGS_FIELDS = (
    'id',
    'company_id',
    'claim_approval',
    'claim_threshold',
    'process_id',
    'receipt_required',
    'receipt_threshold',
    'custody',
    'custody_limit_per_employee',
    'revision',
    'create_date',
    'write_date',
)
EXPENSE_CLAIM_FIELDS = (
    'id',
    'name',
    'employee_id',
    'company_id',
    'date',
    'state',
    'funding',
    'custody_id',
    'total',
    'approval_mode',
    'submitted_at',
    'decided_by_id',
    'decided_at',
    'refused_by_id',
    'refused_at',
    'refusal_reason',
    'create_date',
    'write_date',
)
EXPENSE_LINE_FIELDS = (
    'id',
    'claim_id',
    'company_id',
    'date',
    'category_id',
    'description',
    'merchant',
    'amount',
    'create_date',
    'write_date',
)
CUSTODY_FIELDS = (
    'id',
    'name',
    'employee_id',
    'company_id',
    'amount',
    'purpose',
    'state',
    'issued_at',
    'create_date',
    'write_date',
)
CUSTODY_RETURN_FIELDS = (
    'id',
    'custody_id',
    'company_id',
    'date',
    'amount',
    'note',
    'state',
    'create_date',
    'write_date',
)

# (key, title, model, columns, whether the records' files go with it): the receipts hang on the claim lines.
EXPENSE_DATASETS = (
    ('hr_expense_categories', 'Expense categories', 'liwan.hr.expense.category', EXPENSE_CATEGORY_FIELDS, False),
    ('hr_expense_settings', 'Expense settings', 'liwan.hr.expense.settings', EXPENSE_SETTINGS_FIELDS, False),
    ('hr_expense_claims', 'Expense claims', 'liwan.hr.expense.claim', EXPENSE_CLAIM_FIELDS, False),
    ('hr_expense_lines', 'Expense claim lines', 'liwan.hr.expense.line', EXPENSE_LINE_FIELDS, True),
    ('hr_custody', 'Custody', 'liwan.hr.custody', CUSTODY_FIELDS, False),
    ('hr_custody_returns', 'Custody returns', 'liwan.hr.custody.return', CUSTODY_RETURN_FIELDS, False),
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
# Disciplinary records sit behind PRIVATE_HR_PERMISSIONS (hr.warnings.*); warning types and settings are exported.
WARNING_MODELS = ('liwan.hr.warning',)
PRIVATE_HR_MODELS = (*INSURANCE_MODELS, *WARNING_MODELS)


class LiwanHrTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_expense_export_columns(self):
        """The columns the finance bridge adds to the expense datasets, by model: none without it."""
        return {}

    @api.model
    def _liwan_export_datasets(self):
        extra = self._liwan_expense_export_columns()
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
            model_dataset(
                self.env, APP, 'hr_plan_runs', 'Onboarding & offboarding runs', 'liwan.hr.plan.run',
                fields=PLAN_RUN_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_leave_settings', 'Leave settings', 'liwan.hr.leave.settings',
                fields=LEAVE_SETTINGS_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_shift_requests', 'Shift change requests', 'liwan.hr.shift.request',
                fields=SHIFT_REQUEST_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_shift_settings', 'Shift settings', 'liwan.hr.shift.settings',
                fields=SHIFT_SETTINGS_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'hr_warning_settings', 'Warning settings', 'liwan.hr.warning.settings',
                fields=WARNING_SETTINGS_FIELDS,
            ),
            *(
                model_dataset(self.env, APP, key, title, model, fields=(*fields, *extra.get(model, ())), attachments=files or None)
                for key, title, model, fields, files in EXPENSE_DATASETS
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            **dict.fromkeys(COMPENSATION_MODELS, REASON_COMPENSATION),
            **dict.fromkeys(PRIVATE_HR_MODELS, REASON_PRIVATE_HR),
            'liwan.hr.audit.event': REASON_LOG,
            'liwan.hr.audit.change': REASON_LOG,
        }
