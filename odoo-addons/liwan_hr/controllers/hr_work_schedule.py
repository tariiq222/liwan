# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The company work week belongs to HR base, independently of optional shifts."""
from odoo import fields, http
from odoo.exceptions import LockError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_hr.serializers.hr_work_schedule import (
    dump_schedule,
    parse_default_schedule,
    parse_work_schedule_patch,
)

# Avoid hr_work_entry's restricted work_entry_type_id in the published attendance read.
ATTENDANCE_SOURCE_FIELDS = ('dayofweek', 'day_period', 'hour_from', 'hour_to', 'week_type')


def timezones():
    """Every timezone the engine's Selection field accepts."""
    calendar = request.env['resource.calendar']
    return dict(calendar._fields['tz']._description_selection(calendar.env))


def attendance_lines(calendars):
    """Contract work-time lines in the engine's own order, without two-week sections."""
    rows = request.env['resource.calendar.attendance'].search_read(
        [('calendar_id', 'in', calendars.ids), ('display_type', '=', False)],
        ['calendar_id', *ATTENDANCE_SOURCE_FIELDS],
    )
    lines = {}
    for row in rows:
        lines.setdefault(row['calendar_id'][0], []).append(row)
    return lines


def schedule_body(schedule):
    return dump_schedule(schedule, attendance_lines(schedule).get(schedule.id, ()))


def lock_work_schedule_company():
    """Serialize default selection and its editors, returning a fresh default reference."""
    company = request.env.company
    try:
        company.lock_for_update(allow_referencing=True)
    except LockError as error:
        raise ApiError(409, 'conflict', 'company work schedule changed; reload before saving') from error
    # Request/company setup may have cached the old default before this lock was acquired.
    company.invalidate_recordset(['resource_calendar_id'])
    return company


def _default_schedule(schedule_id):
    """An active, non-generated schedule of exactly the current company."""
    calendar = request.env['resource.calendar'].search([
        ('id', '=', schedule_id),
        ('company_id', '=', request.env.company.id),
        ('auto_generate', '=', False),
    ], limit=1)
    if not calendar:
        raise ApiError(422, 'invalid', 'default_schedule_id is not an available work schedule', field='default_schedule_id')
    return calendar


def _other_schedule_employee_count(default):
    """Count active employees on another current schedule, keeping their assignments intact."""
    employees = request.env['hr.employee'].search([('company_id', '=', request.env.company.id)])
    today = fields.Date.context_today(request.env.user.with_context(tz=default.tz or 'UTC'))
    planning = request.env['hr.employee.calendar'].search([
        ('company_id', '=', request.env.company.id),
        ('employee_id', 'in', employees.ids),
        '|', ('date_start', '=', False), ('date_start', '<=', today),
        '|', ('date_end', '=', False), ('date_end', '>=', today),
    ])
    planned = planning.employee_id
    other_planned = planning.filtered(lambda row: row.calendar_id != default).employee_id
    unplanned = employees - planned
    other_unplanned = unplanned.filtered(lambda employee: employee.resource_calendar_id and employee.resource_calendar_id != default)
    return len(other_planned | other_unplanned)


def _work_schedule_body():
    company = request.env.company
    choices = request.env['resource.calendar'].search([
        ('company_id', '=', company.id), ('auto_generate', '=', False),
    ], order='name, id')
    default = company.resource_calendar_id
    return {
        'default_schedule': schedule_body(default) if default else None,
        'choices': [{'id': calendar.id, 'name': calendar.name} for calendar in choices],
        'other_schedule_employee_count': _other_schedule_employee_count(default),
    }


class HrWorkScheduleController(http.Controller):

    @http.route('/api/v1/hr/work-schedule', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', operation='read')
    @requires_capability('hr.employees.manage')
    def get_work_schedule(self, **_):
        return _work_schedule_body()

    @http.route('/api/v1/hr/work-schedule', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', operation='write')
    @requires_capability('hr.employees.manage')
    def patch_work_schedule(self, **payload):
        schedule_id, vals = parse_work_schedule_patch(payload, timezones())
        company = lock_work_schedule_company()
        if schedule_id != company.resource_calendar_id.id:
            raise ApiError(409, 'conflict', 'company work schedule changed; reload before saving')
        _default_schedule(schedule_id).write(vals)
        return _work_schedule_body()

    @http.route('/api/v1/hr/work-schedule/default', type='json2', auth='user', methods=['PUT'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', operation='write')
    @requires_capability('hr.employees.manage')
    def put_default_work_schedule(self, **payload):
        schedule_id = parse_default_schedule(payload)
        company = lock_work_schedule_company()
        company._liwan_write_default_schedule(_default_schedule(schedule_id))
        return _work_schedule_body()
