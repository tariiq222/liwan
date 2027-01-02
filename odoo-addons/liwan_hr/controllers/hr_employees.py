# Part of Odoo. See LICENSE file for full copyright and licensing details.
import contextlib

from psycopg2.errors import UniqueViolation

from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import hr_rule_handler, own_employee, related_record
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    require_capabilities,
    requires_feature,
    serves_own_data,
)
from odoo.addons.liwan_api.controllers.lookups import (
    list_countries as lookup_countries,
)
from odoo.addons.liwan_hr.serializers.hr_employee import (
    dump_employee,
    parse_employee_create,
    parse_employee_patch,
)

MAX_LIMIT = 200
EMPLOYEE_NUMBER_CONSTRAINT = 'hr_employee_barcode_uniq'


def _can(capability, employee=None):
    return request.env['liwan.access.service']._liwan_has_capability(
        request.env.user, capability, record=employee,
    )


def _require(capability):
    require_capabilities(capability)


def _dump(employee):
    """Detail shape: the contract block needs management; the list shape never carries it.

    A caller who manages the employee passes the ``hr.employee`` record, never the public one.
    """
    manages = _can('hr.employees.manage', employee)
    return dump_employee(
        employee,
        include_access=_can('hr.employees.access_status.read', employee),
        include_contract=manages,
        managed=employee if manages else None,
    )


def _admin_employee(employee_id):
    employee = request.env['hr.employee'].with_context(active_test=False).search([
        ('id', '=', int(employee_id)),
        ('company_id', 'in', request.env.companies.ids),
    ], limit=1)
    if not employee:
        raise MissingError(request.env._('hr.employee %(id)s does not exist', id=employee_id))
    employee.check_access('read')
    return employee


def _public_employee(employee_id, *, include_archived=False):
    domain = [
        ('id', '=', int(employee_id)),
        ('company_id', 'in', request.env.companies.ids),
    ]
    if not include_archived:
        domain.append(('active', '=', True))
    employee = request.env['hr.employee.public'].with_context(active_test=False).search(domain, limit=1)
    if not employee:
        raise MissingError(request.env._('hr.employee %(id)s does not exist', id=employee_id))
    return employee


def _validate_employee_relations(vals, employee=None):
    if vals.get('department_id'):
        related_record('hr.department', vals['department_id'], 'department_id')
    if vals.get('parent_id'):
        if employee and vals['parent_id'] == employee.id:
            raise ApiError(422, 'invalid', 'an employee cannot manage themselves', field='parent_id')
        related_record('hr.employee', vals['parent_id'], 'parent_id')
    if vals.get('country_id') and not request.env['res.country'].browse(vals['country_id']).exists():
        raise ApiError(422, 'invalid', 'nationality_id does not reference an existing country', field='nationality_id')


def _employee_number_taken():
    return ApiError(422, 'invalid', 'employee_number is already used by another employee', field='employee_number')


def _validate_employee_number(vals, employee=None):
    """Refuse a number another employee the caller can read holds, archived ones included."""
    if not vals.get('barcode'):
        return
    holder = request.env['hr.employee'].with_context(active_test=False).search([
        ('barcode', '=', vals['barcode']),
    ], limit=1)
    if holder and holder != employee:
        raise _employee_number_taken()


@contextlib.contextmanager
def _unique_employee_number():
    """Give the same answer for a holder the caller cannot read: an employee of another company or a concurrent write."""
    try:
        yield
    except UniqueViolation as error:
        if error.diag.constraint_name != EMPLOYEE_NUMBER_CONSTRAINT:
            raise
        raise _employee_number_taken() from error


def _validate_contract_vals(vals, employee):
    if vals.get('contract_type_id') and not request.env['hr.contract.type'].browse(vals['contract_type_id']).exists():
        raise ApiError(
            422, 'invalid', 'contract.contract_type_id does not reference an existing record',
            field='contract.contract_type_id',
        )
    if 'contract_date_start' in vals or 'contract_date_end' in vals:
        start = vals.get('contract_date_start', employee.contract_date_start)
        end = vals.get('contract_date_end', employee.contract_date_end)
        if end and not start:
            raise ApiError(422, 'invalid', 'contract.end_date needs a start_date', field='contract.end_date')
        if start and end and end < start:
            raise ApiError(422, 'invalid', 'contract.end_date is before start_date', field='contract.end_date')


class HrEmployeeController(http.Controller):
    @http.route('/api/v1/hr/me', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @serves_own_data()
    @requires_feature('hr.enabled', operation='read')
    def own_profile(self, **_):
        _require('hr.employees.read')
        employee = own_employee(public=True)
        return dump_employee(employee, include_access=False, include_contract=False) if employee else None

    @http.route('/api/v1/hr/countries', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', operation='read')
    def list_countries(self, **_):
        # The nationality picker of the employee form.
        _require('hr.employees.manage')
        return lookup_countries()

    @http.route('/api/v1/hr/employees', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', operation='read')
    def list_employees(self, **_):
        args = request.httprequest.args
        q = args.get('q')
        department_id = args.get('department_id')
        archived_param = args.get('archived')
        managers_param = args.get('managers')
        if managers_param not in (None, '1'):
            raise ApiError(422, 'invalid', "managers must be '1'", field='managers')
        if archived_param not in (None, '0', 'false', '1', 'true'):
            raise ApiError(422, 'invalid', "archived must be '0', 'false', '1' or 'true'", field='archived')
        archived = archived_param in ('1', 'true')
        _require('hr.employees.read')
        if archived:
            _require('hr.employees.archive')
        limit, offset = parse_page(args, maximum=MAX_LIMIT)
        domain = [('company_id', 'in', request.env.companies.ids)]
        if q:
            domain.append(('name', 'ilike', q))
        if managers_param:
            # The manager pickers: a manager approves leaves and expenses, which vendor support never does.
            support = request.env['liwan.access.service']._liwan_vendor_support_users()
            domain.append(('user_id', 'not in', support.ids))
        if department_id not in (None, ''):
            try:
                department_id = int(department_id)
            except (TypeError, ValueError):
                raise ApiError(422, 'invalid', 'department_id must be an integer', field='department_id') from None
            if department_id <= 0:
                raise ApiError(422, 'invalid', 'department_id must be a positive integer', field='department_id')
            domain.append(('department_id', '=', department_id))
        if archived:
            Employee = request.env['hr.employee.public'].with_context(active_test=False)
            domain.append(('active', '=', False))
        else:
            Employee = request.env['hr.employee.public']
        recs = Employee.search(domain, order='name, id', limit=limit, offset=offset)
        # One recordset, so its private fields load in one read for the whole page.
        managed = {
            employee.id: employee for employee in request.env['hr.employee'].browse(
                recs.filtered(lambda employee: _can('hr.employees.manage', employee)).ids,
            )
        }
        return {
            'items': [
                dump_employee(
                    employee,
                    include_access=_can('hr.employees.access_status.read', employee),
                    managed=managed.get(employee.id),
                ) for employee in recs
            ],
            'total': Employee.search_count(domain),
        }

    @http.route('/api/v1/hr/employees/<int:employee_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', operation='read')
    def get_employee(self, employee_id):
        _require('hr.employees.read')
        # Deliberate: managing employees implies the full record, archived ones included
        # (_admin_employee searches with active_test=False); only the archived list needs archive.
        employee = _public_employee(employee_id, include_archived=True)
        privileged = any(_can(key, employee) for key in (
            'hr.employees.manage', 'hr.employees.archive', 'hr.employees.access_status.read',
        ))
        if _can('hr.employees.manage', employee):
            employee = _admin_employee(employee_id)
        elif not privileged and not employee.active:
            raise MissingError(request.env._('hr.employee %(id)s does not exist', id=employee_id))
        return _dump(employee)

    @http.route('/api/v1/hr/employees', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', operation='write')
    def create_employee(self, **payload):
        _require('hr.employees.manage')
        vals = parse_employee_create(payload)
        _validate_employee_relations(vals)
        _validate_employee_number(vals)
        with _unique_employee_number():
            employee = request.env['hr.employee']._liwan_create(vals)
        return request.make_json_response(
            _dump(employee),
            status=201,
        )

    @http.route('/api/v1/hr/employees/<int:employee_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', operation='write')
    def patch_employee(self, employee_id, **payload):
        _require('hr.employees.manage')
        employee = _admin_employee(employee_id)
        payload.pop('employee_id', None)
        if not payload:
            raise ApiError(422, 'invalid', 'no fields to update')
        vals = parse_employee_patch(payload)
        _validate_employee_relations(vals, employee)
        _validate_contract_vals(vals, employee)
        _validate_employee_number(vals, employee)
        with _unique_employee_number():
            employee._liwan_write(vals)
        return _dump(employee)

    @http.route('/api/v1/hr/employees/<int:employee_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', operation='write')
    def archive_employee(self, employee_id, **_):
        _require('hr.employees.archive')
        employee = _admin_employee(employee_id)
        employee._liwan_archive()
        return _dump(employee)

    @http.route('/api/v1/hr/employees/<int:employee_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', operation='write')
    def unarchive_employee(self, employee_id, **_):
        _require('hr.employees.archive')
        employee = _admin_employee(employee_id)
        employee._liwan_unarchive()
        return _dump(employee)
