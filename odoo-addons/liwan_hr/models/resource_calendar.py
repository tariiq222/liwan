# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

# Avoid hr_work_entry's restricted work_entry_type_id in the published attendance read.
ATTENDANCE_SOURCE_FIELDS = ('dayofweek', 'day_period', 'hour_from', 'hour_to', 'week_type')
SHIFT_COLORS = ('none', 'ink', 'teal', 'amber', 'olive', 'blue')


class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    color = fields.Selection([(color, color.capitalize()) for color in SHIFT_COLORS], required=True, default='none')

    def _liwan_attendance_lines(self):
        """Contract work-time lines in the engine's own order, without two-week sections."""
        rows = self.env['resource.calendar.attendance'].search_read(
            [('calendar_id', 'in', self.ids), ('display_type', '=', False)],
            ['calendar_id', *ATTENDANCE_SOURCE_FIELDS],
        )
        lines = {}
        for row in rows:
            lines.setdefault(row['calendar_id'][0], []).append(row)
        return lines
