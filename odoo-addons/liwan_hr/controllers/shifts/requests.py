# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/shifts/requests: the shift changes asked for in the current company, the managers' decision and the
requester's withdrawal.

A request is raised outside HR (``liwan.hr.shift.request._liwan_submit``); nothing here creates one.
"""
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    parse_bool_arg,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_hr.controllers.common import hr_rule_handler
from odoo.addons.liwan_hr.controllers.shifts.hr_shifts import assignable_schedule
from odoo.addons.liwan_hr.serializers.shifts.request import (
    dump_shift_request,
    parse_apply,
    parse_reject,
    parse_state_filter,
    parse_withdraw,
)

SCHEDULE_UNAVAILABLE_CODE = 'shift_request_schedule_unavailable'


def _current_request(request_id):
    """A shift request of the current company (another company's request is a 404)."""
    row = request.env['liwan.hr.shift.request'].search([
        ('id', '=', int(request_id)), ('company_id', '=', request.env.company.id),
    ], limit=1)
    if not row:
        raise MissingError(request.env._('%(model)s %(id)s does not exist', model='liwan.hr.shift.request', id=request_id))
    return row


class HrShiftRequestController(http.Controller):

    @http.route('/api/v1/hr/shifts/requests', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='read')
    @requires_capability('hr.shifts.read')
    def list_requests(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = [('company_id', '=', request.env.company.id)]
        state = parse_state_filter(args.get('state'))
        if state:
            domain.append(('state', '=', state))
        if parse_bool_arg(args, 'mine'):
            domain.append(('requested_by_id', '=', request.env.uid))
        rows = request.env['liwan.hr.shift.request']
        records = rows.search(domain, limit=limit, offset=offset)
        return {'items': [dump_shift_request(record) for record in records], 'total': rows.search_count(domain)}

    @http.route('/api/v1/hr/shifts/requests/<int:request_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='read')
    @requires_capability('hr.shifts.read')
    def get_request(self, request_id, **_):
        return dump_shift_request(_current_request(request_id))

    @http.route('/api/v1/hr/shifts/requests/<int:request_id>/apply', type='json2', auth='user', methods=['POST'])
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def apply_request(self, request_id, **payload):
        row = _current_request(request_id)
        row._liwan_apply(assignable_schedule(parse_apply(payload), SCHEDULE_UNAVAILABLE_CODE))
        return dump_shift_request(row)

    @http.route('/api/v1/hr/shifts/requests/<int:request_id>/reject', type='json2', auth='user', methods=['POST'])
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.manage')
    def reject_request(self, request_id, **payload):
        row = _current_request(request_id)
        row._liwan_reject(parse_reject(payload))
        return dump_shift_request(row)

    @http.route('/api/v1/hr/shifts/requests/<int:request_id>/withdraw', type='json2', auth='user', methods=['POST'])
    @api_handler
    @hr_rule_handler
    @requires_feature('hr.enabled', 'hr.shifts', operation='write')
    @requires_capability('hr.shifts.read')
    def withdraw_request(self, request_id, **payload):
        row = _current_request(request_id)
        parse_withdraw(payload)
        row._liwan_withdraw()
        return dump_shift_request(row)
