# Part of Odoo. See LICENSE file for full copyright and licensing details.
# utm.source gained a stable `code`: give the starter sources theirs (the seed does it on a fresh install).
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    api.Environment(cr, SUPERUSER_ID, {})['utm.source']._liwan_seed_sources()
