# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    @api.constrains('company_id')
    def _check_booking_types_company(self):
        self.env['resource.booking.type'].with_context(active_test=False).search([
            ('resource_calendar_id', 'in', self.ids),
        ])._check_calendar_company()
