# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/shifts: the LiwanOS surface over stock resource.calendar and the OCA
hr_employee_calendar_planning engine (spec 6.2).

A schedule is a company-owned, non-auto-generated resource.calendar; an assignment is
one hr.employee.calendar planning row. The engine keeps its own behaviour (overlap
refusal as a backstop, the employee's auto calendar regeneration, the in-use refusal on archive);
this controller checks the LiwanOS capability, scopes every query to the current
company and serializes the whitelisted shape. Writes run as the caller: the
hr.shifts.manage capability depends on hr.employees.manage, whose group supplies the
engine ACLs.
"""
from odoo import fields, http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    parse_positive_int,
    requires_capability,
    requires_feature,
    serves_own_data,
)
from odoo.addons.liwan_hr.controllers.common import hr_rule_handler, own_employee
from odoo.addons.liwan_hr.controllers.hr_work_schedule import (
    lock_work_schedule_company,
    timezones,
)
from odoo.addons.liwan_hr.serializers.dates import parse_optional_date
from odoo.addons.liwan_hr.serializers.shifts.hr_shift import (
    dump_assignment,
    dump_schedule,
    parse_assignment_create,
    parse_assignment_patch,
    parse_shift_schedule_create,
    parse_shift_schedule_patch,
)

ACTIVE_VALUES = {'1': True, 'true': True, '0': False, 'false': False, 'all': None}


def _parse_active(value):
    """The ``active`` filter: on by default, ``all`` includes the archived schedules."""
    if value is None:
        return True
    if value in ACTIVE_VALUES:
        return ACTIVE_VALUES[value]
    raise ApiError(422, 'invalid', "active must be '0', 'false', '1', 'true' or 'all'", field='active')


def schedule_body(schedule):
    return dump_schedule(schedule, schedule._liwan_attendance_lines().get(schedule.id, ()), request.env.company.resource_calendar_id)


def _missing(model, record_id):
    raise MissingError(request.env._('%(model)s %(id)s does not exist', model=model, id=record_id))


def _current_schedule(schedule_id):
    """A schedule of the current company, archived ones included."""
    schedule = request.env['resource.calendar'].with_context(active_test=False).search([
        ('id', '=', int(schedule_id)),
        ('company_id', '=', request.env.company.id),
        ('auto_generate', '=', False),
    ], limit=1)
    if not schedule:
        _missing('resource.calendar', schedule_id)
    return schedule


def _reject_default_schedule_mutation(schedule):
    company = lock_work_schedule_company()
    if schedule == company.resource_calendar_id:
        raise ApiError(
            422, 'invalid',
            request.env._('Edit the company work week in HR settings (/settings/apps/hr?tab=leave#work-week).'),
            field='default_schedule_id',
        )


def assignable_schedule(schedule_id, refusal_code='invalid'):
    """The schedule an assignment points at: current-company, active and not auto-generated, else a 422 ``refusal_code``."""
    schedule = request.env['resource.calendar'].search([
        ('id', '=', schedule_id),
        ('company_id', '=', request.env.company.id),
        ('auto_generate', '=', False),
    ], limit=1)
    if not schedule:
        raise ApiError(
            422, refusal_code, 'schedule_id is not an available work schedule', field='schedule_id',
        )
    return schedule


def current_employee(employee_id):
    """The employee an assignment points at: current-company and active."""
    employee = request.env['hr.employee'].search([
        ('id', '=', employee_id),
        ('company_id', '=', request.env.company.id),
        ('active', '=', True),
    ], limit=1)
    if not employee:
        raise ApiError(
            422, 'invalid', 'employee_id is not an active employee of the current company',
            field='employee_id',
        )
    return employee


def _current_assignment(assignment_id):
    """One planning row of the current company (another company's row is a 404)."""
    row = request.env['hr.employee.calendar'].search([
        ('id', '=', int(assignment_id)),
        ('company_id', '=', request.env.company.id),
    ], limit=1)
    if not row:
        _missing('hr.employee.calendar', assignment_id)
    return row


def reject_self_assignment(employee):
    """Self-decision: nobody plans their own shifts."""
    if employee in request.env.user.employee_ids:
        raise ApiError(403, 'forbidden', 'an assignment of the caller cannot be planned by the caller')


class HrShiftController(http.Controller):

    @http.route('/api/v1/hr/shifts/schedules', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='read')
    @requires_capability('hr.shifts.read')
    def list_schedules(self, **_):
        args = request.httprequest.args
        active = _parse_active(args.get('active'))
        limit, offset = parse_page(args)
        # active_test stays off: the domain below carries the active filter whenever one is wanted,
        # and 'all' (active None) must not be narrowed back to the active schedules by the ORM.
        schedules = request.env['resource.calendar'].with_context(active_test=False)
        domain = [('company_id', '=', request.env.company.id), ('auto_generate', '=', False)]
        if active is not None:
            domain.append(('active', '=', active))
        total = schedules.search_count(domain)
        records = schedules.search(domain, limit=limit, offset=offset, order='name, id')
        lines = records._liwan_attendance_lines()
        return {
            'items': [dump_schedule(record, lines.get(record.id, ()), request.env.company.resource_calendar_id) for record in records],
            'total': total,
        }

    @http.route('/api/v1/hr/shifts/schedules', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def create_schedule(self, **payload):
        vals = parse_shift_schedule_create(payload, timezones(), request.env.company.id)
        return schedule_body(request.env['resource.calendar'].create(vals))

    @http.route('/api/v1/hr/shifts/schedules/<int:schedule_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='read')
    @requires_capability('hr.shifts.read')
    def get_schedule(self, schedule_id, **_):
        return schedule_body(_current_schedule(schedule_id))

    @http.route('/api/v1/hr/shifts/schedules/<int:schedule_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def update_schedule(self, schedule_id, **payload):
        schedule = _current_schedule(schedule_id)
        # The work-week settings own the default schedule but carry no colour, so a colour alone is written here.
        if set(payload) != {'color'}:
            _reject_default_schedule_mutation(schedule)
        schedule.write(parse_shift_schedule_patch(payload, timezones()))
        return schedule_body(schedule)

    @http.route('/api/v1/hr/shifts/schedules/<int:schedule_id>/archive', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def archive_schedule(self, schedule_id, **payload):
        schedule = _current_schedule(schedule_id)
        _reject_default_schedule_mutation(schedule)
        if payload:
            field = sorted(payload)[0]
            raise ApiError(422, 'invalid', f"field {field!r} is not writable", field=field)
        # The engine refuses a schedule that is still planned for a current employee (422).
        schedule.write({'active': False})
        return schedule_body(schedule)

    @http.route('/api/v1/hr/shifts/assignments', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='read')
    @requires_capability('hr.shifts.read')
    def list_assignments(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = [('company_id', '=', request.env.company.id)]
        if args.get('employee_id'):
            domain.append(('employee_id', '=', parse_positive_int(args['employee_id'], 'employee_id')))
        if args.get('schedule_id'):
            domain.append(('calendar_id', '=', parse_positive_int(args['schedule_id'], 'schedule_id')))
        if args.get('on_date'):
            on_date = parse_optional_date(args['on_date'], 'on_date')
            # A row covers the date when each open end of its range includes it.
            domain.extend([
                '|', ('date_start', '<=', on_date), ('date_start', '=', False),
                '|', ('date_end', '>=', on_date), ('date_end', '=', False),
            ])
        rows = request.env['hr.employee.calendar']
        total = rows.search_count(domain)
        records = rows.search(domain, limit=limit, offset=offset, order='date_start desc, id desc')
        return {'items': [dump_assignment(record) for record in records], 'total': total}

    @http.route('/api/v1/hr/shifts/assignments', type='json2', auth='user', methods=['POST'])
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def create_assignment(self, **payload):
        vals = parse_assignment_create(payload, today=fields.Date.context_today(request.env.user))
        employee = current_employee(vals['employee_id'])
        schedule = assignable_schedule(vals['schedule_id'])
        reject_self_assignment(employee)
        row = request.env['hr.employee.calendar']._liwan_plan(employee, schedule, vals['date_start'], vals['date_end'])
        return dump_assignment(row)

    @http.route('/api/v1/hr/shifts/assignments/<int:assignment_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='read')
    @requires_capability('hr.shifts.read')
    def get_assignment(self, assignment_id, **_):
        return dump_assignment(_current_assignment(assignment_id))

    @http.route('/api/v1/hr/shifts/assignments/<int:assignment_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def update_assignment(self, assignment_id, **payload):
        row = _current_assignment(assignment_id)
        reject_self_assignment(row.employee_id)
        vals = parse_assignment_patch(payload, row)
        if 'calendar_id' in vals:
            vals['calendar_id'] = assignable_schedule(vals['calendar_id']).id
        request.env['hr.employee.calendar']._liwan_reject_overlap(
            row.employee_id, vals.get('date_start', row.date_start), vals.get('date_end', row.date_end), exclude=row,
        )
        row.write(vals)
        return dump_assignment(row)

    @http.route('/api/v1/hr/shifts/assignments/<int:assignment_id>', type='json2', auth='user', methods=['DELETE'])
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def delete_assignment(self, assignment_id, **_):
        row = _current_assignment(assignment_id)
        reject_self_assignment(row.employee_id)
        row.unlink()
        return {'id': int(assignment_id)}

    @http.route('/api/v1/hr/shifts/me', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @serves_own_data()
    @requires_feature('hr.enabled', 'hr.shifts', operation='read')
    @requires_capability('hr.employees.read')
    def my_assignments(self, **_):
        """The caller's own planning rows in the current company."""
        employee = own_employee(required=True)
        limit, offset = parse_page(request.httprequest.args)
        domain = [
            ('company_id', '=', request.env.company.id),
            ('employee_id', '=', employee.id),
        ]
        rows = request.env['hr.employee.calendar']
        total = rows.search_count(domain)
        records = rows.search(domain, limit=limit, offset=offset, order='date_start desc, id desc')
        return {'items': [dump_assignment(record) for record in records], 'total': total}
