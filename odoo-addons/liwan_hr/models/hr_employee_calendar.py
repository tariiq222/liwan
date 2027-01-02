# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Roster reading and shift planning over the planning rows of hr_employee_calendar_planning."""
from datetime import date, timedelta

from odoo import api, fields, models

from odoo.addons.liwan_hr.rules import LiwanHrRule

ASSIGNMENT_OVERLAP_CODE = 'assignment_overlap'
INVALID_CODE = 'invalid'
BREAK_PERIOD = 'lunch'
# The days a shift may be planned on: planning also writes the day before a period and the day after it.
FIRST_DAY, LAST_DAY = date(1900, 1, 1), date(2999, 12, 31)


def _week_type(day):
    """The engine's alternation of a two-week calendar (``resource.calendar.get_week_type``)."""
    return str((day.toordinal() - 1) // 7 % 2)


def _covering_row(rows, day):
    """The planning row that covers ``day``, or an empty set; the engine keeps one per employee and day."""
    for row in rows:
        if (not row.date_start or row.date_start <= day) and (not row.date_end or row.date_end >= day):
            return row
    return rows.browse()


def _shifts_of(row, day, lines_by_calendar):
    if not row:
        return []
    weekday = str(day.weekday())
    week_type = _week_type(day)
    return [
        {'hour_from': line['hour_from'], 'hour_to': line['hour_to'], 'day_period': line['day_period']}
        for line in lines_by_calendar.get(row.calendar_id.id, ())
        if line['dayofweek'] == weekday and line['week_type'] in (False, None, week_type)
    ]


class HrEmployeeCalendar(models.Model):
    _inherit = 'hr.employee.calendar'

    @api.model
    def _liwan_day_shifts(self, employees, company, days):
        """``{employee_id: {day: {'row', 'shifts'}}}`` for the employees of ``company``; others are left out."""
        employees = employees.filtered(lambda employee: employee.company_id == company)
        rows = self.search([
            ('employee_id', 'in', employees.ids),
            ('company_id', '=', company.id),
            '|', ('date_start', '=', False), ('date_start', '<=', max(days)),
            '|', ('date_end', '=', False), ('date_end', '>=', min(days)),
        ], order='date_start desc, id desc')
        lines = rows.calendar_id._liwan_attendance_lines()
        rows_by_employee = rows.grouped('employee_id')
        result = {}
        for employee in employees:
            planned = rows_by_employee.get(employee, self.browse())
            result[employee.id] = {}
            for day in days:
                row = _covering_row(planned, day)
                result[employee.id][day] = {'row': row, 'shifts': _shifts_of(row, day, lines)}
        return result

    @api.model
    def _liwan_on_shift(self, employees, company, at):
        """Who works at ``at`` (naive UTC); each planning row's calendar decides the local day and hour."""
        # A timezone moves the local day at most one day away from the UTC one.
        days = [at.date() + timedelta(days=offset) for offset in (-1, 0, 1)]
        roster = self._liwan_day_shifts(employees, company, days)

        def works(day, entry):
            row = entry['row']
            if not row:
                return False
            local = fields.Datetime.context_timestamp(row.with_context(tz=row.calendar_id.tz), at)
            hour = local.hour + local.minute / 60 + local.second / 3600
            return local.date() == day and any(
                shift['day_period'] != BREAK_PERIOD and shift['hour_from'] <= hour < shift['hour_to']
                for shift in entry['shifts']
            )

        return {
            employee.id: any(works(day, entry) for day, entry in roster.get(employee.id, {}).items())
            for employee in employees
        }

    @api.model
    def _liwan_reject_overlap(self, employee, date_start, date_end, exclude=None):
        """Refuse a period that meets another planning row of the employee."""
        domain = [('employee_id', '=', employee.id)]
        if exclude:
            domain.append(('id', '!=', exclude.id))
        if date_end:
            domain += ['|', ('date_start', '=', False), ('date_start', '<=', date_end)]
        if date_start:
            domain += ['|', ('date_end', '=', False), ('date_end', '>=', date_start)]
        if self.search_count(domain):
            raise LiwanHrRule(
                ASSIGNMENT_OVERLAP_CODE,
                'the employee already has a work schedule assigned in this period',
                field='date_start',
            )

    @api.model
    def _liwan_require_plannable(self, date_start, date_end):
        """Refuse a period that leaves the days a shift may be planned on; an open end is fine."""
        for field, day in (('date_start', date_start), ('date_end', date_end)):
            if day and not FIRST_DAY <= day <= LAST_DAY:
                message = f'{field} must be from {FIRST_DAY} to {LAST_DAY}'
                raise LiwanHrRule(INVALID_CODE, message, field=field)

    @api.model
    def _liwan_plan(self, employee, schedule, date_start, date_end):
        """Plan ``schedule`` for the period and return the new row; a refusal leaves every row as it was.

        The engine keeps one non-overlapping planning per employee and gives every employee an
        open-ended default row, so a plain create would always be refused. That row ends the day
        before the new period starts; when the new period has an end, the remainder continues as
        a row of the same calendar. A row with an end date is a planned period and is never cut.
        """
        self._liwan_require_plannable(date_start, date_end)
        with self.env.cr.savepoint():
            open_ended = self.search([
                ('employee_id', '=', employee.id),
                ('date_end', '=', False),
                '|', ('date_start', '=', False), ('date_start', '<', date_start),
            ])
            for row in open_ended:
                row.date_end = date_start - timedelta(days=1)
                if date_end:
                    self.create({
                        'employee_id': employee.id,
                        'calendar_id': row.calendar_id.id,
                        'date_start': date_end + timedelta(days=1),
                    })
            self._liwan_reject_overlap(employee, date_start, date_end)
            return self.create({
                'employee_id': employee.id,
                'calendar_id': schedule.id,
                'date_start': date_start,
                'date_end': date_end or False,
            })
