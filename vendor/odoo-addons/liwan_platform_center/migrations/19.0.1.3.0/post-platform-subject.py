# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    # init() fills the new required column before constraints, even on a first install over existing base users.
    # This idempotent post step preserves the identity already stored in an upgraded or restored database.
    env['res.users']._liwan_initialize_platform_subjects()
