# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The settings routes of outbound event endpoints and their delivery log (spec section 5, "Settings routes").

Reads need `integrations.read`, the delivery log `integrations.log.read`, writes (and a redeliver) `integrations.manage`,
all behind `integrations.enabled`. A session sees and changes only the records of its current company; another
company's record answers like a missing one. The secret leaves only in the answers of create and rotate.
"""
import re

from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_integrations_sa.controllers.helpers import (
    TEXT_MAX,
    check_fields,
    not_found,
    parse_text,
    query_int,
    reject,
)
from odoo.addons.liwan_integrations_sa.models.constants import (
    FEATURE,
    LOG_READ,
    MANAGE,
    READ,
)
from odoo.addons.liwan_integrations_sa.models.integration_delivery import (
    DELIVERY_STATUSES,
)
from odoo.addons.liwan_integrations_sa.serializers.endpoint import (
    dump_delivery,
    dump_endpoint,
    dump_endpoint_with_secret,
    dump_event_type,
)

BASE = '/api/v1/integrations'
CREATE_FIELDS = {'name', 'url', 'event_types'}
UPDATE_FIELDS = {'name', 'url', 'event_types', 'active'}
URL_MAX = 2048
EVENT_ID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
STATUS_KEYS = tuple(key for key, _label in DELIVERY_STATUSES)


def _parse_url(payload):
    url = parse_text(payload, 'url', URL_MAX)
    try:
        request.env['liwan.integration.endpoint']._liwan_check_url(url)
    except ValidationError as refused:
        reject(str(refused), 'url')
    return url


def _parse_event_types(payload):
    value = payload['event_types']
    if not isinstance(value, list) or not value or not all(isinstance(item, str) for item in value):
        reject('event_types must be a list of one or more event types', 'event_types')
    if len(set(value)) != len(value):
        reject('event_types must not repeat a type', 'event_types')
    try:
        request.env['liwan.integration.endpoint']._liwan_check_subscribable(value)
    except ValidationError as refused:
        reject(str(refused), 'event_types')
    return value


def _parse_create(payload):
    check_fields(payload, CREATE_FIELDS, required=CREATE_FIELDS)
    return {
        'name': parse_text(payload, 'name', TEXT_MAX),
        'url': _parse_url(payload),
        'event_types': _parse_event_types(payload),
    }


def _parse_update(payload):
    check_fields(payload, UPDATE_FIELDS)
    values = {}
    if 'name' in payload:
        values['name'] = parse_text(payload, 'name', TEXT_MAX)
    if 'url' in payload:
        values['url'] = _parse_url(payload)
    if 'event_types' in payload:
        values['event_types'] = _parse_event_types(payload)
    if 'active' in payload:
        if not isinstance(payload['active'], bool):
            reject('active must be true or false', 'active')
        values['active'] = payload['active']
    return values


def _find_endpoint(endpoint_id):
    """The endpoint of the current company, whatever its state, or 404."""
    endpoint = request.env['liwan.integration.endpoint'].search(
        [('id', '=', endpoint_id), ('company_id', '=', request.env.company.id)], limit=1,
    )
    if not endpoint:
        raise not_found()
    return endpoint


def _find_delivery(delivery_id):
    """The log row of the current company, or 404."""
    delivery = request.env['liwan.integration.delivery'].search(
        [('id', '=', delivery_id), ('company_id', '=', request.env.company.id)], limit=1,
    )
    if not delivery:
        raise not_found()
    return delivery


def _delivery_domain(args):
    domain = [('company_id', '=', request.env.company.id)]
    endpoint_id = query_int(args, 'endpoint_id')
    if endpoint_id is not None:
        domain.append(('endpoint_id', '=', endpoint_id))
    event_id = args.get('event_id')
    if event_id is not None:
        if not EVENT_ID.fullmatch(event_id):
            reject('event_id must be an event id (lowercase UUID version 4)', 'event_id')
        domain.append(('event_uuid', '=', event_id))
    status = args.get('status')
    if status is not None:
        if status not in STATUS_KEYS:
            reject(f'status must be one of {", ".join(STATUS_KEYS)}', 'status')
        domain.append(('status', '=', status))
    return domain


class IntegrationEndpointController(http.Controller):

    @http.route(f'{BASE}/endpoints', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def list_endpoints(self, **_):
        endpoints = request.env['liwan.integration.endpoint'].search([('company_id', '=', request.env.company.id)])
        return {'items': [dump_endpoint(endpoint) for endpoint in endpoints], 'total': len(endpoints)}

    @http.route(f'{BASE}/endpoints', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def create_endpoint(self, **payload):
        endpoint, secret = request.env['liwan.integration.endpoint']._liwan_create_endpoint(_parse_create(payload))
        return request.make_json_response(dump_endpoint_with_secret(endpoint, secret), status=201)

    @http.route(f'{BASE}/endpoints/<int:endpoint_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def update_endpoint(self, endpoint_id, **payload):
        endpoint = _find_endpoint(endpoint_id)
        endpoint._liwan_update(_parse_update(payload))
        return dump_endpoint(endpoint)

    @http.route(f'{BASE}/endpoints/<int:endpoint_id>/rotate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def rotate_endpoint(self, endpoint_id, **_):
        endpoint = _find_endpoint(endpoint_id)
        return dump_endpoint_with_secret(endpoint, endpoint._liwan_rotate())

    @http.route(f'{BASE}/endpoints/<int:endpoint_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def delete_endpoint(self, endpoint_id, **_):
        _find_endpoint(endpoint_id)._liwan_delete()
        return request.make_json_response('', status=204)

    @http.route(f'{BASE}/event-types', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def list_event_types(self, **_):
        items = [dump_event_type(item) for item in request.env['liwan.integration.registry']._liwan_open_event_types()]
        return {'items': items, 'total': len(items)}

    @http.route(f'{BASE}/deliveries', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(LOG_READ)
    def list_deliveries(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = _delivery_domain(args)
        Delivery = request.env['liwan.integration.delivery']
        deliveries = Delivery.search(domain, order='id desc', limit=limit, offset=offset)
        return {'items': [dump_delivery(delivery) for delivery in deliveries], 'total': Delivery.search_count(domain)}

    @http.route(f'{BASE}/deliveries/<int:delivery_id>/redeliver', type='json2', auth='user', methods=['POST'],
                readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def redeliver(self, delivery_id, **_):
        row = _find_delivery(delivery_id)._liwan_redeliver()
        return request.make_json_response(dump_delivery(row), status=201)
