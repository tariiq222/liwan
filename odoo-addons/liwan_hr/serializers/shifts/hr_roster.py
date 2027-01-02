# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/shifts/roster and /me/week: the week view over the employee calendar planning.

A week is seven consecutive days from a start date. For each employee and day the roster names
the work schedule whose planning row covers the day and the work-time lines of that weekday.
"""
from datetime import date

from odoo import fields

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_hr.models.hr_employee_calendar import BREAK_PERIOD

WEEK_DAYS = 7
WEEK_PATCH_FIELDS = {'employee_id', 'schedule_id', 'week_start'}


def parse_week_start(value, default):
    """The first day of the requested week, ``default`` when the query leaves it out."""
    if value in (None, ''):
        return default
    if isinstance(value, str) and len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ApiError(422, 'invalid', 'week_start must be a YYYY-MM-DD date', field='week_start')


def parse_week_set(payload):
    """The body of a week assignment: who, which schedule, which week."""
    extra = set(payload) - WEEK_PATCH_FIELDS
    if extra:
        field = sorted(extra)[0]
        raise ApiError(422, 'invalid', f"field {field!r} is not writable", field=field)
    values = {}
    for field in ('employee_id', 'schedule_id'):
        value = payload.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ApiError(422, 'invalid', f'{field} must be a positive integer', field=field)
        values[field] = value
    values['week_start'] = parse_week_start(payload.get('week_start'), None)
    if values['week_start'] is None:
        raise ApiError(422, 'invalid', 'week_start is required', field='week_start')
    return values


def week_hours(days):
    """The planned working hours of the week's shifts, breaks left out."""
    return round(sum(
        (
            shift['hour_to'] - shift['hour_from']
            for entry in days.values()
            for shift in entry['shifts']
            if shift['day_period'] != BREAK_PERIOD
        ),
        0.0,
    ), 2)


def _dump_day_schedule(row):
    return {**ref(row.calendar_id), 'color': row.calendar_id.color} if row else None


def dump_roster_employee(employee, days):
    """One employee's week; ``days`` is the employee's entry of ``_liwan_day_shifts``."""
    return {
        'employee': ref(employee),
        'job_title': employee.job_title or '',
        'week_hours': week_hours(days),
        'days': [
            {
                'date': fields.Date.to_string(day),
                'schedule': _dump_day_schedule(entry['row']),
                'shifts': entry['shifts'],
            }
            for day, entry in days.items()
        ],
    }
