# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command

VALIDATING_TYPES_DOMAIN = [('leave_validation_type', 'not in', ('no_validation', 'both'))]


def remove_support_from_leave_types(env):
    """Take the seeded support account out of the time-off officers of every leave type.

    Stock hr_holidays data names base.user_admin in ``responsible_ids``. Stock then assigns those officers the
    approval activities of each request (``_get_responsible_for_approval``) and mails them the cancellations.
    """
    support = env.ref('base.user_admin')
    env['hr.leave.type'].with_context(active_test=False).search([
        ('responsible_ids', 'in', support.ids),
    ]).write({'responsible_ids': [Command.unlink(support.id)]})


def post_init_hook(env):
    """Existing companies get the Sunday to Thursday schedule (Saudi ones), their payroll structure, their warning types, their expense settings and categories and their leave approval process once HR is installed; the support account leaves the leave types."""
    companies = env['res.company'].with_context(active_test=False).search([])
    companies._liwan_ensure_saudi_schedule()
    companies._liwan_ensure_payroll_structure()
    companies._liwan_ensure_warning_types()
    companies._liwan_ensure_expenses()
    # Stock lets the employee's time-off approver refuse a pending leave (stage one of the workflow)
    # only when the leave type validates in two steps, so no override is needed.
    env['hr.leave.type'].with_context(active_test=False).search(VALIDATING_TYPES_DOMAIN).write({'leave_validation_type': 'both'})
    env['res.company'].search([])._hr_leave_seed_default_process()
    remove_support_from_leave_types(env)
