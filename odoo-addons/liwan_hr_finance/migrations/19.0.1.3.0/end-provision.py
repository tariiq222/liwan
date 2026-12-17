# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['liwan.finance.settings']._liwan_provision_all()
    env['liwan.access.service']._liwan_repair_builtin_role_grants()
