# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The settings routes of secret integration keys (spec section 5, "Settings routes"): the only writers of them.

Lists need `integrations.read`; writes and binding selection need `integrations.manage`, behind `integrations.enabled`.
A session sees and changes only the secret keys of its current company; another company's key answers like a missing one,
and so does the key of a website, which its own routes serve (``controllers/sites.py``).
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
    parse_flag,
    parse_limit,
    parse_text,
    reject,
)
from odoo.addons.liwan_integrations_sa.models.constants import (
    FEATURE,
    KEY_RATE_LIMIT_DEFAULT,
    KEY_RATE_LIMIT_MAX,
    MANAGE,
    READ,
    SITE_MODEL,
)
from odoo.addons.liwan_integrations_sa.serializers.key import (
    dump_key,
    dump_key_with_value,
    dump_keys,
    dump_scope,
)

BASE = '/api/v1/integrations'
CREATE_FIELDS = {'name', 'scopes', 'bound_record', 'customer_id', 'rate_limit_per_minute'}
UPDATE_FIELDS = {'name', 'rate_limit_per_minute', 'active'}
BINDING_FIELDS = {'model', 'id'}


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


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
    check_fields(payload, CREATE_FIELDS, required=('name', 'scopes'))
    customer_id = payload.get('customer_id')
    if customer_id is not None and not _positive_int(customer_id):
        reject('customer_id must be null or a contact id', 'customer_id')
    return {
        'name': parse_text(payload, 'name', TEXT_MAX),
        'kind': 'secret',
        'scopes': _parse_scopes(payload),
        **_parse_binding(payload.get('bound_record')),
        'customer_id': customer_id or False,
        'rate_limit_per_minute': (
            parse_limit(payload, 'rate_limit_per_minute', KEY_RATE_LIMIT_MAX) if 'rate_limit_per_minute' in payload
            else KEY_RATE_LIMIT_DEFAULT
        ),
    }


def _parse_update(payload):
    check_fields(payload, UPDATE_FIELDS)
    values = {}
    if 'name' in payload:
        values['name'] = parse_text(payload, 'name', TEXT_MAX)
    if 'rate_limit_per_minute' in payload:
        values['rate_limit_per_minute'] = parse_limit(payload, 'rate_limit_per_minute', KEY_RATE_LIMIT_MAX)
    if 'active' in payload:
        values['active'] = parse_flag(payload, 'active')
    return values


def _find_key(key_id):
    """The secret key of the current company, disabled ones included, or 404."""
    key = request.env['liwan.integration.key'].with_context(active_test=False).search(
        [('id', '=', key_id), ('company_id', '=', request.env.company.id), ('kind', '=', 'secret')], limit=1,
    )
    if not key:
        raise not_found()
    return key


def _open_scopes():
    """The registered scopes a secret key may hold whose owning feature is open, in registration order.

    A scope bound to the website is browser-only: a site's components give it.
    """
    registry = request.env['liwan.integration.registry']
    return {
        key: definition for key, definition in registry._liwan_key_scope_map().items()
        if definition['binding_model'] != SITE_MODEL and registry._liwan_key_scope_open(definition, write=False)
    }


class IntegrationKeyController(http.Controller):

    @http.route(f'{BASE}/keys', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(READ)
    def list_keys(self, **_):
        keys = request.env['liwan.integration.key'].with_context(active_test=False).search(
            [('company_id', '=', request.env.company.id), ('kind', '=', 'secret')],
        )
        return {'items': dump_keys(keys), 'total': len(keys)}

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
        key._liwan_update(_parse_update(payload))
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
        options, total = request.env['liwan.integration.registry']._liwan_key_customer_options(scope, query)
        return {'items': [{'id': option['id'], 'name': option['name']} for option in options], 'total': total}
