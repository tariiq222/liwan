# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/inbox routes of the agents whose working time HR owns: their week, the change asked of HR, and how many they are.

An agent of another company, or a person who does not reply, is a 404, as on the other agent routes. The roster is read
elevated, so every handler first requires the capability in the working company itself.
"""
from odoo import fields, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.serializers.common import iso, parse_iso_date
from odoo.addons.liwan_hr.controllers.common import hr_rule_handler
from odoo.addons.liwan_hr.serializers.shifts.request import parse_withdraw
from odoo.addons.liwan_inbox.controllers.agents import (
    AGENT,
    agent_service,
    find_inbox_agent,
    reply_agents,
)
from odoo.addons.liwan_inbox.controllers.helpers import (
    check_fields,
    not_found,
    parse_text,
    reject,
    require_in_working_company,
)
from odoo.addons.liwan_inbox.models.access_service import MANAGE_SETTINGS
from odoo.addons.liwan_inbox.models.constants import INBOX_FEATURE, TEAM_FEATURE

MAX_NOTE_LENGTH = 1000


def dump_inbox_shift_request(row):
    """A shift request as its requester sees it in the inbox: no schedule and nobody's name."""
    return {
        'id': row.id,
        'date_start': fields.Date.to_string(row.date_start),
        'date_end': fields.Date.to_string(row.date_end) or None,
        'note': row.note,
        'state': row.state,
        'rejection_reason': row.rejection_reason or None,
        'can_withdraw': row._liwan_can_withdraw(),
        'created_at': iso(row.create_date),
    }


def parse_shift_request(payload):
    """The start, the end (None when open) and the trimmed note of a request body; 422 on anything else."""
    check_fields(payload, {'date_start', 'date_end', 'note'}, required=('date_start', 'note'))
    for key in {'date_start', 'date_end'} & payload.keys():
        if payload[key] is None:
            reject(f'{key} must be YYYY-MM-DD', key)
    start = parse_iso_date(payload['date_start'], 'date_start')
    end = parse_iso_date(payload.get('date_end'), 'date_end')
    if end and end < start:
        reject('date_end must not precede date_start', 'date_end')
    return start, end, parse_text(payload, 'note', MAX_NOTE_LENGTH)


def find_shift_request(user, request_id):
    """A request the caller reads for that agent in the current company; 404 otherwise."""
    company = request.env.company
    employee_id = agent_service()._liwan_hr_shift_owner(user, company).get(user.id)
    row = request.env['liwan.hr.shift.request'].search([
        ('id', '=', request_id), ('company_id', '=', company.id), ('employee_id', '=', employee_id),
    ], limit=1) if employee_id else None
    if not row:
        raise not_found()
    return row


class AgentShiftsController(http.Controller):

    @http.route(f'{AGENT}/shift-source', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(INBOX_FEATURE, TEAM_FEATURE, 'hr.enabled', 'hr.shifts', operation='read')
    @requires_capability(MANAGE_SETTINGS)
    def get_shift_source(self, user_id, **_):
        """Who owns the agent's working time; for HR, the week from its roster and the caller's latest request."""
        require_in_working_company(MANAGE_SETTINGS)
        user, company = find_inbox_agent(user_id), request.env.company
        week = agent_service()._liwan_hr_week(user, company)
        row = agent_service()._liwan_hr_shift_request(user, company)
        return {
            'managed_by': 'hr' if week else 'inbox',
            'week': week,
            'request': dump_inbox_shift_request(row) if row else None,
        }

    @http.route(f'{AGENT}/shift-requests', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature(INBOX_FEATURE, TEAM_FEATURE, 'hr.enabled', 'hr.shifts', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def create_shift_request(self, user_id, **payload):
        require_in_working_company(MANAGE_SETTINGS)
        user = find_inbox_agent(user_id)
        row = agent_service()._liwan_request_hr_shift_change(user, request.env.company, *parse_shift_request(payload))
        return request.make_json_response(dump_inbox_shift_request(row), status=201)

    @http.route(f'{AGENT}/shift-requests/<int:request_id>/withdraw', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @hr_rule_handler
    @requires_feature(INBOX_FEATURE, TEAM_FEATURE, 'hr.enabled', 'hr.shifts', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def withdraw_shift_request(self, user_id, request_id, **payload):
        require_in_working_company(MANAGE_SETTINGS)
        row = find_shift_request(find_inbox_agent(user_id), request_id)
        parse_withdraw(payload)
        row._liwan_withdraw()
        return dump_inbox_shift_request(row)

    @http.route('/api/v1/inbox/hr/shift-ownership', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(INBOX_FEATURE, TEAM_FEATURE, 'hr.enabled', 'hr.shifts', operation='read')
    @requires_capability(MANAGE_SETTINGS)
    def get_shift_ownership(self, **_):
        """The agents who reply in the current company, and how many of them HR owns."""
        require_in_working_company(MANAGE_SETTINGS)
        agents = reply_agents()
        owners = agent_service()._liwan_hr_shift_owner(agents, request.env.company)
        return {'agents': len(agents), 'managed_by_hr': len(owners)}
