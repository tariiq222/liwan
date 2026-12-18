# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import parse_number
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_inventory.serializers.common import (
    dump_location_ref,
    dump_product_ref,
    dump_quantity,
    dump_unit,
)
from odoo.addons.liwan_inventory.serializers.parsing import (
    MAX_ADJUSTMENT_LINES,
    MAX_NOTE,
    MAX_QUANTITY,
    invalid,
    parse_id,
    parse_id_arg,
    parse_items,
    parse_text,
    refuse_unknown,
)

LIST_ARGS = frozenset({'product_id', 'location_id'})


def dump_adjustment(row):
    """One applied count line, from a service row ``{move, location, previous, difference}``."""
    move = row['move']
    return {
        'id': move.id,
        'date': iso(move.date),
        'reference': move.reference or None,
        'product': dump_product_ref(move.product_id),
        'location': dump_location_ref(row['location']),
        'unit': dump_unit(move.product_id),
        'previous': dump_quantity(row['previous']),
        'counted': dump_quantity(row['previous'] + row['difference']),
        'difference': dump_quantity(row['difference']),
    }


def parse_adjustment_filters(args):
    return {'product_id': parse_id_arg(args, 'product_id'), 'location_id': parse_id_arg(args, 'location_id')}


def parse_adjustment_create(payload):
    refuse_unknown(payload, ('location_id', 'note', 'lines'))
    for key in ('location_id', 'lines'):
        if key not in payload:
            invalid(key, f'{key} is required')
    lines = []
    for index, entry in enumerate(parse_items(payload['lines'], 'lines', MAX_ADJUSTMENT_LINES)):
        refuse_unknown(entry, ('product_id', 'count'), prefix=f'lines[{index}].')
        for key in ('product_id', 'count'):
            if key not in entry:
                invalid(f'lines[{index}].{key}', f'{key} is required')
        lines.append({
            'product_id': parse_id(entry['product_id'], f'lines[{index}].product_id'),
            'count': parse_number(entry['count'], f'lines[{index}].count', maximum=MAX_QUANTITY),
        })
    return {
        'location_id': parse_id(payload['location_id'], 'location_id'),
        'note': parse_text(payload.get('note'), 'note', required=False, maximum=MAX_NOTE),
        'lines': lines,
    }
