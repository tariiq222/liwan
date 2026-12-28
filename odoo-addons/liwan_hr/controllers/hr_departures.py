# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Base HR departure registration and correction, independent of clearance plans."""
from odoo import Command, http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import _employee, _reject_self_decision, hr_rule_handler
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_hr.serializers.hr_departure import (
    dump_departure,
    parse_departure_create,
    parse_departure_patch,
)


def _departure_reason(reason_id):
    """A reason of the company's country (or a shared one); anything else is a 422."""
    reason = request.env['hr.departure.reason'].search([
        ('id', '=', reason_id),
        ('country_id', 'in', [request.env.company.country_id.id, False]),
    ], limit=1)
    if not reason:
        raise ApiError(422, 'invalid', 'departure_reason_id is not available', field='departure_reason_id')
    return reason


def _departure_reasons():
    reasons = request.env['hr.departure.reason'].search([
        ('country_id', 'in', [request.env.company.country_id.id, False]),
    ], order='sequence, id')
    return {'items': [ref(reason) for reason in reasons], 'total': len(reasons)}


def _departed_employee(employee_id, *, current_company=False):
    employee = _employee(employee_id, current_company=current_company)
    if not employee.departure_date:
        raise MissingError(request.env._(
            '%(model)s %(id)s does not exist', model='hr.employee departure', id=employee_id,
        ))
    return employee


def _detail(employee):
    service = request.env['liwan.access.service']
    include_description = any(service._liwan_has_capability(request.env.user, key, company=employee.company_id) for key in (
        'hr.employees.manage', 'hr.offboarding.read',
    ))
    return dump_departure(employee, include_description=include_description)


def _reject_body_employee_id():
    # Odoo merges the path over the JSON body, so inspect the original body for this forbidden key.
    body = request.dispatcher.jsonrequest
    if not isinstance(body, dict):
        raise ApiError(422, 'invalid', 'body must be a JSON object')
    if 'employee_id' in body:
        raise ApiError(422, 'invalid', 'unknown field: employee_id', field='employee_id')


def _register_departure(employee_id, payload):
    _reject_body_employee_id()
    vals = parse_departure_create(payload)
    employee = _employee(employee_id, current_company=True)
    _reject_self_decision(employee)
    if employee.departure_date:
        raise ApiError(422, 'invalid', 'this employee already has a departure date', field='departure_date')
    reason = _departure_reason(vals['departure_reason_id'])
    # The request company is already pinned by api_handler; no extra context.
    wizard = request.env['hr.departure.wizard'].create({
        'employee_ids': [Command.set([employee.id])],
        'departure_reason_id': reason.id,
        'departure_date': vals['departure_date'],
        'departure_description': vals['description'],
        'set_date_end': vals['set_contract_end'],
        'remove_related_user': False,
        # The custody stays with the employee until the clearance step returns it; the wizard would free it at
        # once, even for a departure months ahead.
        'unassign_equipment': False,
    })
    wizard.action_register_departure()
    employee = _departed_employee(employee_id, current_company=True)
    return request.make_json_response(
        _detail(employee), status=201,
    )


def _move_contract_end(employee, vals):
    """Carry the contract end the departure set along with a corrected departure date.

    The register step ends the current contract on the departure date; a contract end that still
    equals the old departure date was set by it, so it follows the new date (a later or earlier end
    the user chose by hand stays as it is).
    """
    version = employee.version_id
    if not version.contract_date_start or version.contract_date_end != employee.departure_date:
        return
    if vals['departure_date'] < version.contract_date_start:
        raise ApiError(
            422, 'invalid', "departure_date can't be earlier than the contract start", field='departure_date',
        )
    vals['contract_date_end'] = vals['departure_date']


def _patch_departure(employee_id, payload):
    _reject_body_employee_id()
    vals = parse_departure_patch(payload)
    employee = _departed_employee(employee_id, current_company=True)
    _reject_self_decision(employee)
    if 'departure_reason_id' in vals:
        vals['departure_reason_id'] = _departure_reason(vals['departure_reason_id']).id
    if 'departure_date' in vals:
        if vals['departure_date'] != employee.departure_date:
            request.env['hr.departure.wizard']._liwan_require_visible_departure_records(employee, vals['departure_date'])
        _move_contract_end(employee, vals)
    employee._liwan_write(vals)
    return _detail(employee)


class HrDepartureController(http.Controller):

    @http.route('/api/v1/hr/departure-reasons', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', operation='read')
    @requires_capability('hr.employees.manage', 'hr.offboarding.read', 'hr.payroll.read', match='any')
    def list_departure_reasons(self, **_):
        return _departure_reasons()

    @http.route('/api/v1/hr/employees/<int:employee_id>/departure', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', operation='read')
    @requires_capability('hr.employees.manage', 'hr.offboarding.read', 'hr.payroll.read', match='any')
    def get_departure(self, employee_id):
        return _detail(_employee(employee_id, current_company=True))

    @http.route('/api/v1/hr/employees/<int:employee_id>/departure', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', operation='write')
    @requires_capability('hr.employees.manage')
    def register_departure(self, employee_id, **payload):
        return _register_departure(employee_id, payload)

    @http.route('/api/v1/hr/employees/<int:employee_id>/departure', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', operation='write')
    @requires_capability('hr.employees.manage')
    def patch_departure(self, employee_id, **payload):
        return _patch_departure(employee_id, payload)
