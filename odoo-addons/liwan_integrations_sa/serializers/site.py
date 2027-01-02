# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.http import request

from odoo.addons.liwan_api.serializers.common import iso


def open_components(env, *, write=False):
    """``{key: definition}`` of the registered website components whose application is open for a read, or a ``write``."""
    registry = env['liwan.integration.registry']
    scopes = registry._liwan_key_scope_map()
    return {
        key: definition for key, definition in registry._liwan_site_component_map().items()
        if all(registry._liwan_key_scope_open(scopes[scope], write=write) for scope in definition['scopes'])
    }


def dump_sites(sites):
    """Whitelist websites as `IntegrationSiteSchema`; the value of the key and its hash never appear."""
    components = open_components(sites.env)
    return [_dump(site, components) for site in sites]


def dump_site(site):
    return dump_sites(site)[0]


def dump_site_with_value(site, value):
    """`IntegrationSiteWithValueSchema`: the answer of create and rotate, the only one that carries the value."""
    return {'site': dump_site(site), 'value': value}


def dump_component_definition(definition):
    """One registered component as the settings page renders it; ``can_manage`` is the caller's, in the current company."""
    return {
        'key': definition['key'],
        'owner': definition['owner'],
        'scopes': list(definition['scopes']),
        'manage_capability': definition['manage_capability'],
        'label': definition['label'],
        'fields': [_dump_field(field) for field in definition['fields']],
        'can_manage': request.env['liwan.access.service']._liwan_has_capability(
            request.env.user, definition['manage_capability'],
        ),
    }


def _dump_field(field):
    dumped = {name: field[name] for name in ('name', 'type', 'label', 'required')}
    if field['type'] == 'rows':
        dumped['columns'] = [_dump_field(column) for column in field['columns']]
    return dumped


def _dump(site, components):
    key, connection = site._liwan_key(), site.human_check_connection_id
    enabled = site._liwan_enabled_components()
    return {
        'id': site.id,
        'company_id': site.company_id.id,
        'name': site.name,
        'active': site.active,
        'revision': site.revision,
        'created_at': iso(site.create_date),
        # The account id of a human-check connection is the public key of its widget.
        'human_check_connection': {
            'id': connection.id, 'label': connection.label or '', 'site_key': connection.external_id,
        } if connection.external_id else None,
        'visitor_limit_per_minute': site.visitor_limit_per_minute,
        'key': {
            'prefix': key.prefix,
            'allowed_origins': list(key.allowed_origins),
            'rate_limit_per_minute': key.rate_limit_per_minute,
            'last_used_at': iso(key.last_used_at),
            'rotated_at': iso(key.rotated_at),
        },
        'components': [
            {
                'key': component, 'enabled': component in enabled,
                'values': {field['name']: _dump_value(site, field) for field in definition['fields']},
            }
            for component, definition in components.items()
        ],
    }


def _dump_value(record, field):
    """The value of a declared ``field`` of ``record`` by its declared type."""
    value, kind = record[field['name']], field['type']
    if kind == 'relation':
        return _record_ref(value) if value else None
    if kind == 'relations':
        return [_record_ref(item) for item in value]
    if kind == 'rows':
        return [
            {'id': row.id, **{column['name']: _dump_value(row, column) for column in field['columns']}} for row in value
        ]
    if kind in ('boolean', 'integer'):
        return value
    return value or None


def _record_ref(record):
    """``{id, name}`` of an application's record. The name is empty for a caller who may not read the record."""
    return {'id': record.id, 'name': record.display_name or '' if record.has_access('read') else ''}
