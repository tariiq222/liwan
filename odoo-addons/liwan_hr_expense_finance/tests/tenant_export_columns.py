# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The columns this addon adds to a tenant export dataset of another addon, pinned.

The dataset takes them from the bridge's own list, so a new field of this addon stays out of the export until someone decides
it belongs in what a tenant takes away. The test that compares them with this file fails until the list and this file agree.
"""
ADDED = {
    'hr_expense_categories': (
        'account_id',
        'analytic_account_id',
    ),
    'hr_expense_settings': (
        'journal_id',
        'employee_payable_account_id',
        'custody_account_id',
    ),
    'hr_expense_claims': (
        'state',
        'liwan_move_id',
        'liwan_payment_id',
    ),
    'hr_custody': (
        'state',
        'liwan_payment_id',
    ),
    'hr_custody_returns': (
        'state',
        'liwan_payment_id',
    ),
}
