# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """An export the previous version was building starts again: its directory can hold temporaries under the old name.

    With no row naming that directory, the expiry cron deletes it.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['liwan.tenant.export'].search([('state', '=', 'running')]).write({
        'state': 'requested', 'started_at': False, 'archive_name': False, 'progress': False,
        'steps_done': 0, 'steps_total': 0, 'attempts': 0,
    })
