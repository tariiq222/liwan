# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The settings routes of integration keys (spec section 5, "Settings routes"): the only writers of keys.

Lists need `integrations.read`; writes and binding selection need `integrations.manage`, behind `integrations.enabled`.
A session sees and
changes only the keys of its current company; another company's key answers like a missing one.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_integrations_sa.controllers.helpers import (
    TEXT_MAX,
    check_fields,
    not_found,
    parse_text,
    reject,
)
from odoo.addons.liwan_integrations_sa.models.constants import (
    FEATURE,
    KEY_KINDS,
    KEY_ORIGINS_MAX,
    KEY_RATE_LIMIT_DEFAULT,
    KEY_RATE_LIMIT_MAX,
    MANAGE,
    READ,
)
from odoo.addons.liwan_integrations_sa.serializers.key import (
    dump_key,
    dump_key_with_value,
    dump_scope,
)

BASE = '/api/v1/integrations'
CREATE_FIELDS = {'name', 'kind', 'scopes', 'bound_record', 'customer_id', 'rate_limit_per_minute', 'allowed_origins'}
UPDATE_FIELDS = {'name', 'rate_limit_per_minute', 'allowed_origins', 'active'}
BINDING_FIELDS = {'model', 'id'}


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _parse_rate_limit(payload):
    value = payload['rate_limit_per_minute']
    if not _positive_int(value) or value > KEY_RATE_LIMIT_MAX:
        reject(f'rate_limit_per_minute must be an integer of 1 to {KEY_RATE_LIMIT_MAX}', 'rate_limit_per_minute')
    return value


def _parse_origins(value):
    """A list of 1 to 20 strings; their exact form is the key model's rule."""
    if not isinstance(value, list) or not 1 <= len(value) <= KEY_ORIGINS_MAX or not all(isinstance(item, str) for item in value):
        reject(f'allowed_origins must be a list of 1 to {KEY_ORIGINS_MAX} origins', 'allowed_origins')
    return value


def _parse_scopes(payload):
    value = payload['scopes']
    if not isinstance(value, list) or not value or not all(isinstance(item, str) for item in value):
        reject('scopes must be a list of one or more scopes', 'scopes')
    offered = _open_scopes()
    unknown = [scope for scope in value if scope not in offered]
    if unknown:
        reject(f'scope {unknown[0]!r} is not available', 'scopes')
    return value


def _parse_binding(value):
    if value is None:
        return {'bound_model': False, 'bound_res_id': False}
    valid = (
        isinstance(value, dict) and set(value) == BINDING_FIELDS
        and isinstance(value['model'], str) and value['model'] and _positive_int(value['id'])
    )
    if not valid:
        reject('bound_record must be null or {model, id}', 'bound_record')
    return {'bound_model': value['model'], 'bound_res_id': value['id']}


def _parse_create(payload):
    check_fields(payload, CREATE_FIELDS, required=('name', 'kind', 'scopes'))
    if payload['kind'] not in dict(KEY_KINDS):
        reject('kind must be secret or publishable', 'kind')
    customer_id = payload.get('customer_id')
    if customer_id is not None and not _positive_int(customer_id):
        reject('customer_id must be null or a contact id', 'customer_id')
    origins = payload.get('allowed_origins')
    return {
        'name': parse_text(payload, 'name', TEXT_MAX),
        'kind': payload['kind'],
        'scopes': _parse_scopes(payload),
        **_parse_binding(payload.get('bound_record')),
        'customer_id': customer_id or False,
        'rate_limit_per_minute': (
            _parse_rate_limit(payload) if 'rate_limit_per_minute' in payload else KEY_RATE_LIMIT_DEFAULT
        ),
        'allowed_origins': None if origins is None else _parse_origins(origins),
    }


def _parse_update(key, payload):
    check_fields(payload, UPDATE_FIELDS)
    values = {}
    if 'name' in payload:
        values['name'] = parse_text(payload, 'name', TEXT_MAX)
    if 'rate_limit_per_minute' in payload:
        values['rate_limit_per_minute'] = _parse_rate_limit(payload)
    if 'allowed_origins' in payload:
        if key.kind != 'publishable':
            reject('a secret key has no allowed origins', 'allowed_origins')
        values['allowed_origins'] = _parse_origins(payload['allowed_origins'])
    if 'active' in payload:
        if not isinstance(payload['active'], bool):
            reject('active must be true or false', 'active')
        values['active'] = payload['active']
    return values


def _find_key(key_id):
    """The key of the current company, disabled ones included, or 404."""
    key = request.env['liwan.integration.key'].with_context(active_test=False).search(
        [('id', '=', key_id), ('company_id', '=', request.env.company.id)], limit=1,
    )
    if not key:
        raise not_found()
    return key


def _open_scopes():
    """The registered scopes whose owning feature is open, in registration order."""
    registry = request.env['liwan.integration.registry']
    return {
        key: definition for key, definition in registry._liwan_key_scope_map().items()
        if registry._liwan_key_scope_open(definition, write=False)
    }


class IntegrationKeyController(http.Controller):

    @http.route(f'{BASE}/keys', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def list_keys(self, **_):
        keys = request.env['liwan.integration.key'].with_context(active_test=False).search(
            [('company_id', '=', request.env.company.id)],
        )
        return {'items': [dump_key(key) for key in keys], 'total': len(keys)}

    @http.route(f'{BASE}/keys', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def create_key(self, **payload):
        values = _parse_create(payload)
        registry = request.env['liwan.integration.registry']
        if not registry._liwan_key_customer_selected(values['scopes'], values['customer_id']):
            reject('the selected customer is not available for this key', 'customer_id')
        key, value = request.env['liwan.integration.key']._liwan_create_key(values)
        return request.make_json_response(dump_key_with_value(key, value), status=201)

    @http.route(f'{BASE}/keys/<int:key_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def update_key(self, key_id, **payload):
        key = _find_key(key_id)
        key._liwan_update(_parse_update(key, payload))
        return dump_key(key)

    @http.route(f'{BASE}/keys/<int:key_id>/rotate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def rotate_key(self, key_id, **_):
        key = _find_key(key_id)
        value = key._liwan_rotate()
        return dump_key_with_value(key, value)

    @http.route(f'{BASE}/keys/<int:key_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(MANAGE)
    def delete_key(self, key_id, **_):
        _find_key(key_id)._liwan_delete()
        return request.make_json_response('', status=204)

    @http.route(f'{BASE}/key-scopes', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def list_key_scopes(self, **_):
        items = [dump_scope(definition) for definition in _open_scopes().values()]
        return {'items': items, 'total': len(items)}

    @http.route(f'{BASE}/key-scopes/<string:scope>/binding-options', type='json2', auth='user', methods=['GET'],
                readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(MANAGE)
    def list_binding_options(self, scope, **_):
        if scope not in _open_scopes():
            raise not_found()
        options = request.env['liwan.integration.registry']._liwan_key_binding_options(scope)
        items = [{'id': option['id'], 'name': option['name']} for option in options]
        return {'items': items, 'total': len(items)}

    @http.route(f'{BASE}/key-scopes/<string:scope>/customer-options', type='json2', auth='user', methods=['GET'],
                readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(MANAGE)
    def list_customer_options(self, scope, **_):
        definition = _open_scopes().get(scope)
        if not definition or not definition['needs_customer']:
            raise not_found()
        query = request.httprequest.args.get('q', '').strip()
        if len(query) > TEXT_MAX:
            reject('search text is too long', 'q')
        options = request.env['liwan.integration.registry']._liwan_key_customer_options(scope, query)
        items = [{'id': option['id'], 'name': option['name']} for option in options]
        return {'items': items, 'total': len(items)}
