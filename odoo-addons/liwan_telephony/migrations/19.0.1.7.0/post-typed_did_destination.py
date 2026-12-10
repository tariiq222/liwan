# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """A line number that routes to an extension now says so in ``destination_type``.

    Odoo keeps the CHECK that ties the type to its target pending while the old rows break it, and adds it once the
    migrations have run.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['liwan.telephony.line.number'].search([
        ('extension_id', '!=', False), ('destination_type', '=', False),
    ]).write({'destination_type': 'extension'})
