# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """An applied request takes the schedule of its assignment; one whose assignment is gone stays without a schedule."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    for request in env['liwan.hr.shift.request'].search([
        ('state', '=', 'applied'), ('schedule_id', '=', False), ('assignment_id', '!=', False),
    ]):
        request.schedule_id = request.assignment_id.calendar_id
