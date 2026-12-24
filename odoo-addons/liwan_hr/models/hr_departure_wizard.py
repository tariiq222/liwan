# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrDepartureWizard(models.TransientModel):
    _inherit = 'hr.departure.wizard'

    def action_register_departure(self):
        """Stock shortens, cancels or deletes the leaves that outlast the departure: a decision vendor support never takes.

        The search is the one stock hr_holidays makes; a refused or cancelled leave is no longer anyone's decision.
        """
        coming = self.env['hr.leave'].search_count([
            ('employee_id', 'in', self.employee_ids.ids), ('date_to', '>', self.departure_date),
            ('state', 'not in', ('refuse', 'cancel')),
        ], limit=1)
        if coming:
            self.env['liwan.access.service']._liwan_require_decider()
        return super().action_register_departure()
