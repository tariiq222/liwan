# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The settings routes of the connected websites (spec 2027-01-01, section 5.5): the only writers of sites and their keys.

Reads need `integrations.read`, writes and the options of a field `integrations.manage`, all behind `integrations.sites`.
Changing a component also needs the capability its application names. A session sees and changes only the sites of its
current company; another company's site answers like a missing one. The value of a site's key leaves only in the answers of
create and rotate.
"""
from odoo import Command, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    require_capabilities,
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
    positive_int,
    reject,
)
from odoo.addons.liwan_integrations_sa.models.constants import (
    KEY_ORIGINS_MAX,
    KEY_RATE_LIMIT_DEFAULT,
    KEY_RATE_LIMIT_MAX,
    MANAGE,
    READ,
    SITE_MODEL,
    SITE_VISITOR_LIMIT_DEFAULT,
    SITE_VISITOR_LIMIT_MAX,
    SITES_FEATURE,
)
from odoo.addons.liwan_integrations_sa.serializers.site import (
    dump_component_definition,
    dump_site,
    dump_site_with_value,
    dump_sites,
    open_components,
)

BASE = '/api/v1/integrations'
CREATE_DEFAULTS = {
    'human_check_connection_id': None,
    'visitor_limit_per_minute': SITE_VISITOR_LIMIT_DEFAULT,
    'rate_limit_per_minute': KEY_RATE_LIMIT_DEFAULT,
}
CREATE_FIELDS = {'name', 'allowed_origins', *CREATE_DEFAULTS}
UPDATE_FIELDS = {'revision', 'active', *CREATE_FIELDS}
COMPONENT_FIELDS = {'revision', 'enabled', 'values'}
STALE = 'The website changed; reload before saving'
# What an integer column of the database holds.
INTEGER_MIN, INTEGER_MAX = -2**31, 2**31 - 1


def _find_site(site_id):
    """The site of the current company, one that is off included, or 404."""
    site = request.env[SITE_MODEL].with_context(active_test=False).search(
        [('id', '=', site_id), ('company_id', '=', request.env.company.id)], limit=1,
    )
    if not site:
        raise not_found()
    return site


def _claim_revision(site, payload):
    """Raise the site's revision, or answer 409 when the body was made from an older one.

    It is written at once: of two requests made from the same revision the second waits for the first, is replayed by
    Odoo and then meets the new revision.
    """
    if 'revision' not in payload:
        reject("field 'revision' is required", 'revision')
    if positive_int(payload['revision'], 'revision') != site.revision:
        raise ApiError(409, 'conflict', STALE)
    site.write({'revision': site.revision + 1})
    site.flush_recordset(['revision'])


# --- the settings of a site and of its key ---

def _parse_connection(value):
    """The id of a human-check connection of the current company, or False for null."""
    field = 'human_check_connection_id'
    if value is None:
        return False
    connection = request.env['liwan.integration.connection'].search(
        [('id', '=', positive_int(value, field)), ('company_id', '=', request.env.company.id)], limit=1,
    )
    if not connection or 'human_check' not in connection._liwan_definition()['capabilities']:
        reject(f'{field} must be a human check connection of this company', field)
    return connection.id


def _parse_origins(value):
    """A list of 1 to 20 strings; their exact form is the key model's rule."""
    if not isinstance(value, list) or not 1 <= len(value) <= KEY_ORIGINS_MAX or not all(isinstance(item, str) for item in value):
        reject(f'allowed_origins must be a list of 1 to {KEY_ORIGINS_MAX} origins', 'allowed_origins')
    return value


def _parse_settings(payload):
    """``(site values, key values)`` of the settings a body names."""
    values, key_values = {}, {}
    if 'name' in payload:
        values['name'] = parse_text(payload, 'name', TEXT_MAX)
    if 'active' in payload:
        values['active'] = parse_flag(payload, 'active')
    if 'human_check_connection_id' in payload:
        values['human_check_connection_id'] = _parse_connection(payload['human_check_connection_id'])
    if 'visitor_limit_per_minute' in payload:
        values['visitor_limit_per_minute'] = parse_limit(payload, 'visitor_limit_per_minute', SITE_VISITOR_LIMIT_MAX)
    if 'allowed_origins' in payload:
        key_values['allowed_origins'] = _parse_origins(payload['allowed_origins'])
    if 'rate_limit_per_minute' in payload:
        key_values['rate_limit_per_minute'] = parse_limit(payload, 'rate_limit_per_minute', KEY_RATE_LIMIT_MAX)
    return values, key_values


# --- the components ---

def _find_component(key, *, write=False):
    """The registered component ``key`` of an application that is open, or 404."""
    definition = open_components(request.env, write=write).get(key)
    if not definition:
        raise not_found()
    return definition


def _require_component_capability(definition):
    """The capability the application asks for, held in the current company.

    The gate alone narrows the request to the companies of the grant and passes a grant of a branch; the site is one of
    the current company.
    """
    capability = definition['manage_capability']
    require_capabilities(capability)
    if not request.env['liwan.access.service']._liwan_has_capability(request.env.user, capability):
        raise ApiError(403, 'forbidden', f'{capability} capability is required')


def _writes(definition):
    return any(not scope.endswith('.read') for scope in definition['scopes'])


def _has_writing_component(site):
    """A component that accepts anything from visitors is on, its application open or not."""
    components = request.env['liwan.integration.registry']._liwan_site_component_map()
    return any(_writes(components[key]) for key in site._liwan_enabled_components())


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _option_ids(component, path):
    options = request.env['liwan.integration.registry']._liwan_site_component_options(component, path)
    return {option['id'] for option in options}


def _parse_scalar(declared, value, options, field):
    """The ORM value of one field or column. ``options`` holds what a selection or a relation may be set to."""
    kind, name = declared['type'], declared['name']
    if kind == 'text' and isinstance(value, str):
        value = value.strip() or None
    if value is None and kind != 'boolean':
        if declared['required']:
            reject(f'{name} is required', field)
        return False
    valid = {
        'boolean': lambda: isinstance(value, bool),
        'integer': lambda: _is_int(value) and INTEGER_MIN <= value <= INTEGER_MAX,
        'text': lambda: isinstance(value, str),
        'selection': lambda: isinstance(value, str) and value in options,
        'relation': lambda: _is_int(value) and value in options,
    }[kind]()
    if not valid:
        reject(f'{name} is not a valid {kind}', field)
    return value


def _parse_rows(component, declared, value, field):
    """The commands that replace every row of a ``rows`` field by the rows of the body."""
    columns = {column['name']: column for column in declared['columns']}
    options = {
        name: _option_ids(component, f'{declared["name"]}.{name}')
        for name, column in columns.items() if column['type'] in ('selection', 'relation')
    }
    commands = [Command.clear()]
    for row in value:
        if not isinstance(row, dict) or set(row) - set(columns):
            reject(f'a row of {declared["name"]} takes only {", ".join(columns)}', field)
        missing = [name for name, column in columns.items() if column['required'] and name not in row]
        if missing:
            reject(f'{missing[0]} is required', field)
        commands.append(Command.create({
            name: _parse_scalar(columns[name], item, options.get(name), field) for name, item in row.items()
        }))
    return commands


def _parse_value(component, declared, value):
    """The ORM write value of one declared field of a component."""
    kind, name = declared['type'], declared['name']
    field = f'values.{name}'
    if kind not in ('relations', 'rows'):
        options = _option_ids(component, name) if kind in ('selection', 'relation') else None
        return _parse_scalar(declared, value, options, field)
    if not isinstance(value, list):
        reject(f'{name} must be a list', field)
    if declared['required'] and not value:
        reject(f'{name} is required', field)
    if kind == 'rows':
        return _parse_rows(component, declared, value, field)
    options = _option_ids(component, name)
    if not all(_is_int(item) and item in options for item in value):
        reject(f'{name} must list records it offers', field)
    return [Command.set(value)]


def _parse_values(definition, payload):
    """The ORM write values of the component fields a body names."""
    values = payload.get('values', {})
    if not isinstance(values, dict):
        reject('values must be an object of field values', 'values')
    fields = {declared['name']: declared for declared in definition['fields']}
    unknown = sorted(set(values) - set(fields))
    if unknown:
        reject(f'field {unknown[0]!r} is not accepted', f'values.{unknown[0]}')
    return {name: _parse_value(definition['key'], fields[name], value) for name, value in values.items()}


def _check_enable(site, definition, values):
    """A component is switched on with its required fields set, and with a human check when it accepts writes."""
    for declared in definition['fields']:
        name = declared['name']
        # A false flag and a zero are values.
        if declared['required'] and declared['type'] not in ('boolean', 'integer') and name not in values and not site[name]:
            reject(f'{name} is required', f'values.{name}')
    if _writes(definition) and not site.human_check_connection_id:
        reject('choose the human check connection of the website first', 'human_check_connection_id')


class IntegrationSiteController(http.Controller):

    @http.route(f'{BASE}/sites', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='read')
    @requires_capability(READ)
    def list_sites(self, **_):
        sites = request.env[SITE_MODEL].with_context(active_test=False).search(
            [('company_id', '=', request.env.company.id)],
        )
        return {'items': dump_sites(sites), 'total': len(sites)}

    @http.route(f'{BASE}/sites', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='write')
    @requires_capability(MANAGE)
    def create_site(self, **payload):
        check_fields(payload, CREATE_FIELDS, required=('name', 'allowed_origins'))
        values, key_values = _parse_settings({**CREATE_DEFAULTS, **payload})
        site, value = request.env[SITE_MODEL]._liwan_create_site(values, **key_values)
        return request.make_json_response(dump_site_with_value(site, value), status=201)

    @http.route(f'{BASE}/sites/<int:site_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='read')
    @requires_capability(READ)
    def read_site(self, site_id, **_):
        return dump_site(_find_site(site_id))

    @http.route(f'{BASE}/sites/<int:site_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='write')
    @requires_capability(MANAGE)
    def update_site(self, site_id, **payload):
        site = _find_site(site_id)
        _claim_revision(site, payload)
        check_fields(payload, UPDATE_FIELDS)
        values, key_values = _parse_settings(payload)
        if not values and not key_values:
            reject('no fields to update')
        if values.get('human_check_connection_id') is False and _has_writing_component(site):
            reject('a component of the website needs the human check', 'human_check_connection_id')
        key, was_active = site._liwan_key(), site.active
        site.write(values)
        if key_values:
            key._liwan_update(key_values)
        if site.active != was_active:
            key._liwan_audit('enable' if site.active else 'disable')
        return dump_site(site)

    @http.route(f'{BASE}/sites/<int:site_id>/rotate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='write')
    @requires_capability(MANAGE)
    def rotate_site(self, site_id, **_):
        site = _find_site(site_id)
        value = site._liwan_rotate_key()
        return dump_site_with_value(site, value)

    @http.route(f'{BASE}/sites/<int:site_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='write')
    @requires_capability(MANAGE)
    def delete_site(self, site_id, **_):
        _find_site(site_id).unlink()
        return request.make_json_response('', status=204)

    @http.route(f'{BASE}/sites/<int:site_id>/components/<string:component>', type='json2', auth='user', methods=['PUT'],
                readonly=False)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='write')
    @requires_capability(MANAGE)
    def set_site_component(self, site_id, component, **payload):
        definition = _find_component(component, write=True)
        _require_component_capability(definition)
        # Found after the gate above, so that the site is written in the companies both capabilities are held in.
        site = _find_site(site_id)
        _claim_revision(site, payload)
        check_fields(payload, COMPONENT_FIELDS, required=('enabled',))
        enabled = parse_flag(payload, 'enabled')
        values = _parse_values(definition, payload)
        if enabled:
            _check_enable(site, definition, values)
        site._liwan_set_component(component, enabled, values)
        # What the key may do changed with the component.
        site._liwan_key()._liwan_audit('update')
        return dump_site(site)

    @http.route(f'{BASE}/site-components', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='read')
    @requires_capability(READ)
    def list_site_components(self, **_):
        items = [dump_component_definition(definition) for definition in open_components(request.env).values()]
        return {'items': items, 'total': len(items)}

    @http.route(f'{BASE}/site-components/<string:component>/options/<string:path>', type='json2', auth='user',
                methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(SITES_FEATURE, operation='read')
    @requires_capability(MANAGE)
    def list_site_component_options(self, component, path, **_):
        _find_component(component)
        registry = request.env['liwan.integration.registry']
        if registry._liwan_site_component_field(component, path) is None:
            raise not_found()
        options = registry._liwan_site_component_options(component, path)
        return {'items': [{'id': option['id'], 'name': option['name']} for option in options], 'total': len(options)}
