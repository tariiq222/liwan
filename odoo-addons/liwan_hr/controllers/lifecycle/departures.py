# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The read-only offboarding departure register and its clearance."""
from odoo import http
from odoo.http import request

from .common import EMPLOYEE_MODEL, _clearance_runs, _require
from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    parse_page,
    requires_feature,
)
from odoo.addons.liwan_hr.controllers.hr_departures import _departed_employee
from odoo.addons.liwan_hr.serializers.lifecycle.departure import (
    clearance_done,
    dump_departure,
    parse_cleared,
)


def _clearance_run(employee):
    """The latest offboarding run of EMPLOYEE, or an empty recordset."""
    return _clearance_runs().get(employee.id, request.env['liwan.hr.plan.run'])


def _list_departures():
    args = request.httprequest.args
    limit, offset = parse_page(args)
    cleared = parse_cleared(args.get('cleared'))
    query = (args.get('q') or '').strip()
    latest = _clearance_runs()
    cleared_ids = [employee_id for employee_id, run in latest.items() if clearance_done(run)]
    domain = [
        ('company_id', 'in', request.env.companies.ids),
        ('departure_date', '!=', False),
    ]
    if query:
        domain.append(('name', 'ilike', query))
    if cleared is True:
        if not cleared_ids:
            return {'items': [], 'total': 0}
        domain.append(('id', 'in', cleared_ids))
    elif cleared is False and cleared_ids:
        domain.append(('id', 'not in', cleared_ids))
    Employee = request.env[EMPLOYEE_MODEL].with_context(active_test=False)
    employees = Employee.search(domain, order='departure_date desc, id', limit=limit, offset=offset)
    return {
        'items': [dump_departure(employee, latest.get(employee.id)) for employee in employees],
        'total': Employee.search_count(domain),
    }


class HrLifecycleDepartureController(http.Controller):

    @http.route('/api/v1/hr/offboarding/departures', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.offboarding', operation='read')
    def list_departures(self, **_):
        _require('hr.offboarding.read')
        return _list_departures()

    @http.route('/api/v1/hr/offboarding/departures/<int:employee_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.offboarding', operation='read')
    def get_departure(self, employee_id):
        _require('hr.offboarding.read')
        employee = _departed_employee(employee_id)
        return dump_departure(employee, _clearance_run(employee))
