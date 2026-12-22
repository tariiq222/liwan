# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""``/api/v1/helpdesk/intakes`` and ``/api/v1/helpdesk/request-types``: what a tenant decides about the product intake.

An intake is the doorway an integration key opens tickets through; disabling one (never deleting it) closes the key. The
five request types always exist: a row stores only what the tenant changed from the declared defaults.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_helpdesk.controllers.intake import json_body
from odoo.addons.liwan_helpdesk.models.helpdesk_request_type import REQUEST_TYPE_CODES
from odoo.addons.liwan_helpdesk.serializers.intake import (
    dump_intake,
    dump_request_type,
    parse_intake,
    parse_request_type,
)

SETTINGS_READ = 'helpdesk.settings.read'
SETTINGS_MANAGE = 'helpdesk.settings.manage'
REFERENCES = {'team_id': ('helpdesk.ticket.team', 'team'), 'category_id': ('helpdesk.ticket.category', 'category')}


def intakes():
    """Every intake of the working company, disabled ones included."""
    return request.env['liwan.helpdesk.intake'].with_context(active_test=False)


def find_intake(intake_id):
    intake = intakes().search([('id', '=', intake_id), ('company_id', '=', request.env.company.id)], limit=1)
    if not intake:
        raise ApiError(404, 'not_found', 'Intake does not exist')
    return intake


def checked_references(values):
    """``values`` with each named team or category proved to belong to the working company (``null`` clears it)."""
    service = request.env['liwan.helpdesk.service']
    for field, (model, label) in REFERENCES.items():
        if values.get(field):
            values[field] = service._liwan_reference(model, values[field], label).id
    return values


class HelpdeskIntakeSettingsController(http.Controller):

    @http.route('/api/v1/helpdesk/intakes', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('helpdesk.enabled', operation='read')
    @requires_capability(SETTINGS_READ)
    def list_intakes(self, **_):
        rows = intakes().search([('company_id', '=', request.env.company.id)])
        return {'items': [dump_intake(row) for row in rows], 'total': len(rows)}

    @http.route('/api/v1/helpdesk/intakes', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(SETTINGS_MANAGE)
    def create_intake(self, **_):
        values = checked_references(parse_intake(json_body(), create=True))
        row = intakes().create({'company_id': request.env.company.id, **values})
        return request.make_json_response(dump_intake(row), status=201)

    @http.route('/api/v1/helpdesk/intakes/<int:intake_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(SETTINGS_MANAGE)
    def update_intake(self, intake_id, **_):
        row = find_intake(intake_id)
        row.write(checked_references(parse_intake(json_body(), create=False)))
        return dump_intake(row)

    @http.route('/api/v1/helpdesk/request-types', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('helpdesk.enabled', operation='read')
    @requires_capability(SETTINGS_READ)
    def list_request_types(self, **_):
        model = request.env['liwan.helpdesk.request.type']
        rows = [model._liwan_for(request.env.company, code) for code in REQUEST_TYPE_CODES]
        return {'items': [dump_request_type(row) for row in rows], 'total': len(rows)}

    @http.route('/api/v1/helpdesk/request-types/<string:code>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(SETTINGS_MANAGE)
    def update_request_type(self, code, **_):
        if code not in REQUEST_TYPE_CODES:
            raise ApiError(404, 'not_found', 'Request type does not exist')
        values = checked_references(parse_request_type(json_body()))
        row = request.env['liwan.helpdesk.request.type']._liwan_save(request.env.company, code, values)
        return dump_request_type(row)
