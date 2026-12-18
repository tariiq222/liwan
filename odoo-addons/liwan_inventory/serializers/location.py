# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import parse_bool_arg
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_inventory.serializers.common import dump_location_ref
from odoo.addons.liwan_inventory.serializers.parsing import (
    MAX_NAME,
    invalid,
    parse_choice_arg,
    parse_id,
    parse_id_arg,
    parse_text,
    refuse_unknown,
)

USAGES = frozenset({'internal', 'view', 'supplier', 'customer', 'inventory', 'production', 'transit'})
LIST_ARGS = frozenset({'q', 'usage', 'warehouse_id', 'archived'})


def dump_location(location):
    return {
        'id': location.id,
        'name': location.name,
        'complete_name': location.complete_name,
        'usage': location.usage,
        'parent': dump_location_ref(location.location_id) if location.location_id else None,
        'warehouse': ref(location.warehouse_id),
        'company': ref(location.company_id),
        'active': location.active,
    }


def parse_location_filters(args):
    """``{q, usage, warehouse_id, archived}`` of a list request."""
    return {
        'q': (args.get('q') or '').strip() or None,
        'usage': parse_choice_arg(args, 'usage', USAGES),
        'warehouse_id': parse_id_arg(args, 'warehouse_id'),
        'archived': parse_bool_arg(args, 'archived'),
    }


def parse_location_create(payload):
    refuse_unknown(payload, ('name', 'parent_id'))
    for key in ('name', 'parent_id'):
        if key not in payload:
            invalid(key, f'{key} is required')
    return {
        'name': parse_text(payload['name'], 'name', required=True, maximum=MAX_NAME),
        'parent_id': parse_id(payload['parent_id'], 'parent_id'),
    }


def parse_location_patch(payload):
    refuse_unknown(payload, ('name', 'parent_id'))
    if not payload:
        invalid('name', 'nothing to change')
    values = {}
    if 'name' in payload:
        values['name'] = parse_text(payload['name'], 'name', required=True, maximum=MAX_NAME)
    if 'parent_id' in payload:
        values['parent_id'] = parse_id(payload['parent_id'], 'parent_id')
    return values
