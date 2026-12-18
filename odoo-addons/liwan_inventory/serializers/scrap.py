# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_inventory.serializers.common import (
    dump_location_ref,
    dump_product_ref,
    dump_quantity,
    dump_unit,
)
from odoo.addons.liwan_inventory.serializers.parsing import (
    MAX_REASON,
    invalid,
    parse_id,
    parse_id_arg,
    parse_quantity,
    parse_text,
    refuse_unknown,
)

LIST_ARGS = frozenset({'product_id', 'location_id'})


def dump_scrap(scrap):
    return {
        'id': scrap.id,
        'name': scrap.name,
        'date': iso(scrap.date_done),
        'product': dump_product_ref(scrap.product_id),
        'location': dump_location_ref(scrap.location_id),
        'quantity': dump_quantity(scrap.scrap_qty),
        'unit': dump_unit(scrap.product_id),
        'reason': scrap.origin or None,
    }


def parse_scrap_filters(args):
    return {'product_id': parse_id_arg(args, 'product_id'), 'location_id': parse_id_arg(args, 'location_id')}


def parse_scrap_create(payload):
    refuse_unknown(payload, ('product_id', 'location_id', 'quantity', 'reason'))
    for key in ('product_id', 'location_id', 'quantity'):
        if key not in payload:
            invalid(key, f'{key} is required')
    reason = payload.get('reason')
    return {
        'product_id': parse_id(payload['product_id'], 'product_id'),
        'location_id': parse_id(payload['location_id'], 'location_id'),
        'quantity': parse_quantity(payload['quantity'], 'quantity'),
        'reason': None if reason is None else parse_text(reason, 'reason', required=True, maximum=MAX_REASON),
    }
