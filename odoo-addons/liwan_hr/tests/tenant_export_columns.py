# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The columns of this addon's pinned tenant export datasets, and those it adds to a dataset of another addon.

The dataset derives its columns from the model, so a field this addon defines on it reaches the export. The test that
compares them with this file fails until someone decides whether a new column belongs in an export a tenant takes away.
"""
COLUMNS = {
    'hr_shift_requests': (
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
    ),
}
ADDED = {
    'documents': (
        'department_id',
        'employee_id',
    ),
    'operation_requests': (
        'hr_leave_id',
    ),
}
