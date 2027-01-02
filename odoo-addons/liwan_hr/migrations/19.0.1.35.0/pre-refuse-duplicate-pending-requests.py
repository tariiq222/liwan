# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tools.sql import table_exists


def migrate(cr, version):
    """Stop before the one-pending index is created: a failed index creation is only logged during an upgrade."""
    if not version:
        return
    # A database older than 19.0.1.33.0 has no requests yet: the table comes with this same upgrade.
    if not table_exists(cr, 'liwan_hr_shift_request'):
        return
    cr.execute(
        """
        SELECT employee_id
          FROM liwan_hr_shift_request
         WHERE state = 'pending'
         GROUP BY employee_id
        HAVING COUNT(*) > 1
         ORDER BY employee_id
        """,
    )
    employee_ids = [employee_id for employee_id, in cr.fetchall()]
    if employee_ids:
        raise ValueError(
            f'liwan_hr: employees with more than one pending shift request: {employee_ids}. '
            'Decide or withdraw all but one request of each before upgrading.',
        )
