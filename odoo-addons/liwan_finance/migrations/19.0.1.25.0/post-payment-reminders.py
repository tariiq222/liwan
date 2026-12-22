# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_finance.models.payment_reminder import DEFAULT_OFFSETS


def migrate(cr, version):
    """Give every existing finance settings record the default payment reminder days; reminders stay off.

    A record created from now on is seeded by ``liwan.finance.settings._liwan_create_row``. A record that already has
    steps is left as it is, so the script is idempotent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    rows = env['liwan.finance.settings'].with_context(active_test=False).search([('payment_reminder_step_ids', '=', False)])
    env['liwan.finance.payment.reminder.step'].create([
        {'settings_id': row.id, 'offset_days': offset} for row in rows for offset in DEFAULT_OFFSETS
    ])
