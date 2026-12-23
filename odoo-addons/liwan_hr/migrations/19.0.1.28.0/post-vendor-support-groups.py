# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

from odoo.addons.liwan_hr.hooks import remove_support_from_leave_types

SUPPORT_GROUPS = (
    'liwan_hr.group_cap_hr_employees_read',
    'liwan_hr.group_cap_hr_employees_manage',
    'liwan_hr.group_cap_hr_employees_archive',
    'liwan_hr.group_cap_hr_employees_access_status_read',
    'liwan_hr.group_cap_hr_departments_read',
    'liwan_hr.group_cap_hr_departments_manage',
    'liwan_hr.group_cap_hr_leave_read',
    'liwan_hr.group_cap_hr_leave_request',
    'liwan_hr.group_cap_hr_leave_approve',
    'liwan_hr.group_cap_hr_leave_manage',
    'liwan_hr.group_cap_hr_leave_config',
    'liwan_hr.group_cap_hr_recruitment_read',
    'liwan_hr.group_cap_hr_recruitment_manage',
    'liwan_hr.group_cap_hr_shifts_read',
    'liwan_hr.group_cap_hr_shifts_manage',
    'liwan_hr.group_cap_hr_onboarding_read',
    'liwan_hr.group_cap_hr_onboarding_manage',
    'liwan_hr.group_cap_hr_offboarding_read',
    'liwan_hr.group_cap_hr_offboarding_manage',
    'liwan_hr.group_cap_hr_assets_read',
    'liwan_hr.group_cap_hr_assets_manage',
    'liwan_hr.group_cap_hr_warnings_read',
    'liwan_hr.group_cap_hr_warnings_manage',
    'liwan_hr.group_cap_hr_insurance_read',
    'liwan_hr.group_cap_hr_insurance_manage',
    'liwan_hr.group_cap_hr_payroll_read',
    'liwan_hr.group_cap_hr_payroll_manage',
    'liwan_hr.group_cap_hr_payroll_approve',
    'liwan_hr.group_cap_hr_payroll_config',
    'liwan_hr.group_cap_hr_payroll_audit_read',
    'liwan_hr.group_cap_hr_payroll_finance_manage',
    'liwan_hr.group_cap_hr_expenses_approve',
    'liwan_hr.group_cap_hr_expenses_post',
    'liwan_hr.group_cap_hr_expenses_config',
    'liwan_hr.group_cap_hr_custody_manage',
    'liwan_approval_service.group_cap_operations_requests_read',
)


def migrate(cr, version):
    """The vendor support group implies the capability groups of HR, and the support account is no time-off officer."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
    remove_support_from_leave_types(env)
