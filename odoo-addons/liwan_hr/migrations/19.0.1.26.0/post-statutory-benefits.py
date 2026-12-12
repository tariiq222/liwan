# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_hr.models.hr_compensation import (
    RELATIONSHIP_TYPES,
    statutory_benefits_default,
)


def migrate(cr, version):
    """Give every existing compensation record the statutory-benefits switch its relationship type defaults to."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    compensation = env['liwan.hr.compensation']
    for relationship_type, _label in RELATIONSHIP_TYPES:
        compensation.search([('relationship_type', '=', relationship_type)]).write({
            'statutory_benefits_apply': statutory_benefits_default(relationship_type),
        })
