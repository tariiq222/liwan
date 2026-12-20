# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import parse_bool_arg
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_inventory.serializers.common import (
    dump_location_ref,
    dump_product_ref,
    dump_quantity,
    dump_unit,
)
from odoo.addons.liwan_inventory.serializers.parsing import parse_id_arg

LIST_ARGS = frozenset({'q', 'product_id', 'location_id', 'warehouse_id', 'negative'})


def _quantities(quantity, reserved):
    return {
        'quantity': dump_quantity(quantity),
        'reserved': dump_quantity(reserved),
        'available': dump_quantity(quantity - reserved),
        'negative': dump_quantity(quantity) < 0,
    }


def dump_stock_row(row):
    """One product in one internal location, from a service row ``{product, location, quantity, reserved}``."""
    return {
        'product': dump_product_ref(row['product']),
        'location': dump_location_ref(row['location']),
        'warehouse': ref(row['location'].warehouse_id),
        'unit': dump_unit(row['product']),
        **_quantities(row['quantity'], row['reserved']),
    }


def dump_product_stock(product, rows):
    """One product's totals and the locations that hold it, from its service rows."""
    return {
        'product': dump_product_ref(product),
        'unit': dump_unit(product),
        **_quantities(sum(row['quantity'] for row in rows), sum(row['reserved'] for row in rows)),
        'locations': [
            {'location': dump_location_ref(row['location']), **_quantities(row['quantity'], row['reserved'])}
            for row in rows
        ],
    }


def parse_stock_filters(args):
    """``{q, product_id, location_id, warehouse_id, negative}`` of a list request."""
    return {
        'q': (args.get('q') or '').strip() or None,
        'product_id': parse_id_arg(args, 'product_id'),
        'location_id': parse_id_arg(args, 'location_id'),
        'warehouse_id': parse_id_arg(args, 'warehouse_id'),
        'negative': parse_bool_arg(args, 'negative'),
    }
