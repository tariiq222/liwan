# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_integrations_sa.models.constants import MANAGE


def dump_keys(keys):
    """Whitelist keys as `IntegrationKeySchema`; the value and its hash never appear.

    A customer is named only to a holder of `integrations.manage` whose own access reads it: `integrations.read` opens
    no customer, and stock lets every employee read contacts. To anyone else its name is null.
    """
    env = keys.env
    manager = env['liwan.access.service']._liwan_has_capability(env.user, MANAGE, company=env.company)
    customers = keys.customer_id._filtered_access('read') if manager else keys.customer_id.browse()
    names = {customer.id: customer.name or None for customer in customers}
    return [_dump(key, names) for key in keys]


def dump_key(key):
    return dump_keys(key)[0]


def _dump(key, names):
    return {
        'id': key.id,
        'company_id': key.company_id.id,
        'name': key.name,
        'kind': key.kind,
        'scopes': list(key.scopes),
        'bound_record': {'model': key.bound_model, 'id': key.bound_res_id} if key.bound_model else None,
        'customer': {'id': key.customer_id.id, 'name': names.get(key.customer_id.id)} if key.customer_id else None,
        'rate_limit_per_minute': key.rate_limit_per_minute,
        'allowed_origins': list(key.allowed_origins) if key.allowed_origins else None,
        'prefix': key.prefix,
        'active': key.active,
        'created_at': iso(key.create_date),
        'last_used_at': iso(key.last_used_at),
        'rotated_at': iso(key.rotated_at),
    }


def dump_key_with_value(key, value):
    """`IntegrationKeyWithValueSchema`: the answer of create and rotate, the only one that carries the value."""
    return {'key': dump_key(key), 'value': value}


def dump_scope(definition):
    """One registered scope as the settings page offers it."""
    return {
        'key': definition['key'],
        'browser_safe': definition['browser_safe'],
        'binding_model': definition['binding_model'],
        'needs_customer': definition['needs_customer'],
    }
