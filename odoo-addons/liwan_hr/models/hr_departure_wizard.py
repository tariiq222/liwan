# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import models


class LiwanHrDepartureWizard(models.TransientModel):
    _inherit = 'hr.departure.wizard'

    def action_register_departure(self):
        """Stock takes back what outlasts the departure, which vendor support never decides; it leaves that to the customer."""
        if self._liwan_ends_leaves() or self._liwan_deletes_allocations():
            self.env['liwan.access.service']._liwan_require_decider(self.env._(
                'This departure ends coming leaves of the employee or deletes a balance that has not started. '
                "The customer's own HR staff record it.",
            ), reason='departure_needs_customer_hr')
        return super().action_register_departure()

    def _liwan_ends_leaves(self):
        """Whether stock cancels, shortens or deletes a leave: one that lasts beyond the departure day.

        Stock splits by the requested days and cancels by the UTC day of the end, so either counts. A refused or
        cancelled leave is no longer anyone's decision.
        """
        return bool(self.env['hr.leave'].search_count([
            ('employee_id', 'in', self.employee_ids.ids), ('state', 'not in', ('refuse', 'cancel')),
            '|', ('request_date_to', '>', self.departure_date), ('date_to', '>=', self.departure_date + timedelta(days=1)),
        ], limit=1))

    def _liwan_deletes_allocations(self):
        """Whether stock deletes a leave balance: one that starts after the departure. It only end-dates the others."""
        return bool(self.env['hr.leave.allocation'].search_count([
            ('employee_id', 'in', self.employee_ids.ids), ('date_from', '>', self.departure_date),
        ], limit=1))
