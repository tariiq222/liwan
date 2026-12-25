# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Expire the finished exports that exist only as a directory tree and start the running ones again.

    With no row naming their directories, the expiry cron deletes them.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    exports = env['liwan.tenant.export']
    exports.search([('state', '=', 'done')]).filtered(lambda export: export._liwan_archive_size() is None).write({
        'state': 'expired', 'archive_name': False,
    })
    exports.search([('state', '=', 'running')]).write({
        'state': 'requested', 'started_at': False, 'archive_name': False, 'progress': False,
        'steps_done': 0, 'steps_total': 0, 'attempts': 0,
    })
