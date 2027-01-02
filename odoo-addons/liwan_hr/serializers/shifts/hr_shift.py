# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The optional shifts module's employee calendar-assignment shapes."""
from odoo import fields

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_hr.models.resource_calendar import SHIFT_COLORS
from odoo.addons.liwan_hr.serializers.dates import parse_optional_date
from odoo.addons.liwan_hr.serializers.hr_work_schedule import (
    _reject_unknown,
    parse_schedule_create,
    parse_schedule_patch,
)
from odoo.addons.liwan_hr.serializers.hr_work_schedule import (
    dump_schedule as dump_work_schedule,
)

ASSIGNMENT_FIELDS = {'employee_id', 'schedule_id', 'date_start', 'date_end'}
ASSIGNMENT_PATCH_FIELDS = {'schedule_id', 'date_start', 'date_end'}


def dump_schedule(calendar, attendances, default_schedule):
    return {
        **dump_work_schedule(calendar, attendances),
        'is_default': calendar == default_schedule,
        'color': calendar.color,
    }


def _split_color(payload):
    """The validated colour values of a schedule body and the rest, which the base parsers own."""
    if 'color' not in payload:
        return {}, payload
    if payload['color'] not in SHIFT_COLORS:
        raise ApiError(422, 'invalid', f"color must be one of {', '.join(SHIFT_COLORS)}", field='color')
    return {'color': payload['color']}, {key: value for key, value in payload.items() if key != 'color'}


def parse_shift_schedule_create(payload, timezones, company_id):
    color, base = _split_color(payload)
    return {**parse_schedule_create(base, timezones, company_id), **color}


def parse_shift_schedule_patch(payload, timezones):
    """The patch body; the base parser refuses an empty one, so a colour alone skips it."""
    color, base = _split_color(payload)
    if color and not base:
        return color
    return {**parse_schedule_patch(base, timezones), **color}


def dump_assignment(row):
    return {
        'id': row.id,
        'employee': ref(row.employee_id),
        'schedule': ref(row.calendar_id),
        'date_start': fields.Date.to_string(row.date_start) or None,
        'date_end': fields.Date.to_string(row.date_end) or None,
    }


def _check_range(date_start, date_end):
    if date_start and date_end and date_end < date_start:
        raise ApiError(422, 'invalid', 'date_end is before date_start', field='date_end')


def parse_assignment_create(payload, today):
    """The create body; an assignment without a start date starts ``today``, like a launched onboarding run."""
    _reject_unknown(payload, ASSIGNMENT_FIELDS)
    date_start = parse_optional_date(payload.get('date_start'), 'date_start') or today
    date_end = parse_optional_date(payload.get('date_end'), 'date_end')
    _check_range(date_start, date_end)
    return {
        'employee_id': parse_positive_int(payload.get('employee_id'), 'employee_id'),
        'schedule_id': parse_positive_int(payload.get('schedule_id'), 'schedule_id'),
        'date_start': date_start,
        'date_end': date_end,
    }


def parse_assignment_patch(payload, row):
    """The patch body against the stored row: the range is checked on the merged values."""
    _reject_unknown(payload, ASSIGNMENT_PATCH_FIELDS)
    vals = {}
    if 'schedule_id' in payload:
        vals['calendar_id'] = parse_positive_int(payload['schedule_id'], 'schedule_id')
    if 'date_start' in payload:
        vals['date_start'] = parse_optional_date(payload['date_start'], 'date_start')
    if 'date_end' in payload:
        vals['date_end'] = parse_optional_date(payload['date_end'], 'date_end')
    if not vals:
        raise ApiError(422, 'invalid', 'at least one field is required')
    date_start = vals.get('date_start', row.date_start)
    date_end = vals.get('date_end', row.date_end)
    _check_range(date_start, date_end)
    return vals
