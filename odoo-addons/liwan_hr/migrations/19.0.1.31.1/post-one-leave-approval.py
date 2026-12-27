# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_approval_service.models.common import TOKEN
from odoo.addons.liwan_hr.models.leave_approval_constants import KIND


def migrate(cr, version):
    """One approval covers the consecutive stages of one reviewer in every leave process still in use.

    A request already submitted keeps the mode it was submitted under.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'_operations_write': TOKEN})
    env['liwan.operation.process'].search([
        ('execution_kind', '=', KIND), ('state', '!=', 'archived'), ('stage_approval_mode', '=', 'per_stage'),
    ]).write({'stage_approval_mode': 'single'})
