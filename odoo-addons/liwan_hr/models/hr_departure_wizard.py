# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, models
from odoo.exceptions import AccessError


class LiwanHrDepartureWizard(models.TransientModel):
    _inherit = 'hr.departure.wizard'

    def action_register_departure(self):
        """Stock takes back what outlasts the departure, which vendor support never decides; it leaves that to the customer."""
        if self._liwan_ends_leaves() or self._liwan_deletes_allocations():
            self.env['liwan.access.service']._liwan_require_decider(self.env._(
                'This departure ends coming leaves of the employee or deletes a balance that has not started. '
                "The customer's own HR staff record it.",
            ), reason='departure_needs_customer_hr')
        self._liwan_require_visible_departure_records(self.employee_ids, self.departure_date)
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

    @api.model
    def _liwan_require_visible_departure_records(self, employees, departure_date):
        """Refuse before stock can silently skip affected rows hidden by leave read rules.

        Only counts cross the read fence. Stock still performs every mutation as the caller.
        The domains match hr_holidays' departure wizard, including open allocations it shortens.
        """
        employees.check_access('read')
        if self.env.su:
            return
        service = self.env['liwan.access.service']
        for employee in employees:
            if employee.company_id not in self.env.companies or not service._liwan_has_capability(
                self.env.user, 'hr.employees.manage', company=employee.company_id,
            ):
                raise AccessError(self.env._('Employee management access is required to record a departure.'))
        for model_name, company_field, effects in (
            ('hr.leave', 'company_id', [('date_to', '>', departure_date)]),
            ('hr.leave.allocation', 'employee_company_id', [
                '|', ('date_to', '=', False), ('date_to', '>', departure_date),
            ]),
        ):
            domain = [
                ('employee_id', 'in', employees.ids),
                (company_field, 'in', employees.company_id.ids),
                *effects,
            ]
            model = self.env[model_name]
            # Count only: no leave rows or elevated mutation escape this visibility check.
            if model.search_count(domain) != model.sudo().search_count(domain):
                raise AccessError(self.env._(
                    'Departure requires HR staff with access to all affected leave records.',
                ))
