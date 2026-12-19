# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_inventory.serializers.common import (
    dump_location_ref,
    dump_product_ref,
    dump_quantity,
    dump_state,
)
from odoo.addons.liwan_inventory.serializers.parsing import (
    parse_choice_arg,
    parse_id_arg,
)
from odoo.addons.liwan_inventory.services.stock_service import MOVE_KINDS, MOVE_STATES

LIST_ARGS = frozenset({'kind', 'state', 'product_id', 'location_id', 'picking_id'})


def dump_move(service, move):
    """One ledger line: what moved, between which locations, and the document it came from."""
    return {
        'id': move.id,
        'kind': service._liwan_move_kind(move),
        'state': dump_state(move.state),
        'date': iso(move.date),
        'reference': move.reference or None,
        'picking': ref(move.picking_id),
        'product': dump_product_ref(move.product_id),
        'source': dump_location_ref(move.location_id),
        'destination': dump_location_ref(move.location_dest_id),
        'quantity': dump_quantity(move.quantity if move.state == 'done' else move.product_uom_qty),
        'unit': move.product_uom.name or None,
    }


def parse_move_filters(args):
    """``{kind, state, product_id, location_id, picking_id}`` of a list request; ``state`` is the stock name."""
    state = parse_choice_arg(args, 'state', MOVE_STATES)
    return {
        'kind': parse_choice_arg(args, 'kind', MOVE_KINDS),
        'state': 'cancel' if state == 'cancelled' else state,
        'product_id': parse_id_arg(args, 'product_id'),
        'location_id': parse_id_arg(args, 'location_id'),
        'picking_id': parse_id_arg(args, 'picking_id'),
    }
