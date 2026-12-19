# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.controllers.common import parse_number
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_inventory.serializers.common import (
    dump_location_ref,
    dump_product_ref,
    dump_quantity,
    dump_state,
)
from odoo.addons.liwan_inventory.serializers.parsing import (
    MAX_NOTE,
    MAX_PICKING_LINES,
    MAX_QUANTITY,
    invalid,
    parse_choice_arg,
    parse_id,
    parse_id_arg,
    parse_items,
    parse_quantity,
    parse_schedule,
    parse_text,
    refuse_unknown,
)
from odoo.addons.liwan_inventory.services.picking_service import (
    PICKING_KINDS,
    PICKING_STATES,
)

LIST_ARGS = frozenset({'q', 'kind', 'state', 'warehouse_id'})
LINE_KEYS = ('product_id', 'quantity')
EDIT_KEYS = ('source_location_id', 'destination_location_id', 'scheduled_date', 'note', 'lines')


def dump_picking(service, picking):
    return {
        'id': picking.id,
        'name': picking.name,
        'kind': service._liwan_picking_kind(picking),
        'state': dump_state(picking.state),
        'scheduled_date': iso(picking.scheduled_date),
        'source_location': dump_location_ref(picking.location_id),
        'destination_location': dump_location_ref(picking.location_dest_id),
        'warehouse': ref(picking.picking_type_id.warehouse_id),
        'partner': ref(picking.partner_id),
        'source': service._liwan_picking_source(picking),
    }


def dump_line(move):
    """A line as saved: the demand, what is reserved while it waits and what was done once it is."""
    done = move.state == 'done'
    return {
        'id': move.id,
        'product': dump_product_ref(move.product_id),
        'unit': move.product_uom.name or None,
        'demand': dump_quantity(move.product_uom_qty),
        'reserved': 0.0 if done else dump_quantity(move.quantity),
        'done': dump_quantity(move.quantity) if done else 0.0,
    }


def dump_picking_detail(service, picking):
    """The picking with its lines (a cancelled line only on a cancelled picking) and what the caller may do now."""
    moves = picking.move_ids.filtered(lambda move: move.state != 'cancel' or picking.state == 'cancel')
    return {
        **dump_picking(service, picking),
        'note': html2plaintext(picking.note or '').strip() or None,
        'backorder_of': ref(picking.backorder_id),
        'lines': [dump_line(move) for move in moves.sorted('id')],
        'actions': service._liwan_actions(picking),
    }


def parse_picking_filters(args):
    """``{q, kind, state, warehouse_id}`` of a list request; ``state`` is the stock name."""
    state = parse_choice_arg(args, 'state', PICKING_STATES)
    return {
        'q': (args.get('q') or '').strip() or None,
        'kind': parse_choice_arg(args, 'kind', set(PICKING_KINDS.values())),
        'state': 'cancel' if state == 'cancelled' else state,
        'warehouse_id': parse_id_arg(args, 'warehouse_id'),
    }


def _parse_lines(value):
    lines = []
    for index, entry in enumerate(parse_items(value, 'lines', MAX_PICKING_LINES)):
        refuse_unknown(entry, LINE_KEYS, prefix=f'lines[{index}].')
        for key in LINE_KEYS:
            if key not in entry:
                invalid(f'lines[{index}].{key}', f'{key} is required')
        lines.append({
            'product_id': parse_id(entry['product_id'], f'lines[{index}].product_id'),
            'quantity': parse_quantity(entry['quantity'], f'lines[{index}].quantity'),
        })
    return lines


def _parse_edit(payload):
    """The keys a create and an edit share; the service reads each value that is present."""
    values = {}
    for key in ('source_location_id', 'destination_location_id'):
        if key in payload:
            values[key] = parse_id(payload[key], key)
    if 'scheduled_date' in payload:
        values['scheduled_date'] = parse_schedule(payload['scheduled_date'], 'scheduled_date')
    if 'note' in payload:
        values['note'] = parse_text(payload['note'], 'note', required=False, maximum=MAX_NOTE)
    if 'lines' in payload:
        values['lines'] = _parse_lines(payload['lines'])
    return values


def parse_picking_create(payload):
    refuse_unknown(payload, EDIT_KEYS)
    for key in ('source_location_id', 'destination_location_id', 'lines'):
        if key not in payload:
            invalid(key, f'{key} is required')
    return _parse_edit(payload)


def parse_picking_patch(payload):
    refuse_unknown(payload, EDIT_KEYS)
    if not payload:
        invalid('lines', 'nothing to change')
    return _parse_edit(payload)


def parse_validate(payload):
    """The done quantity of each line named, or ``None`` when every line is done as reserved."""
    refuse_unknown(payload, ('lines',))
    if 'lines' not in payload:
        return None
    done = []
    seen = set()
    for index, entry in enumerate(parse_items(payload['lines'], 'lines', MAX_PICKING_LINES)):
        refuse_unknown(entry, ('line_id', 'quantity'), prefix=f'lines[{index}].')
        for key in ('line_id', 'quantity'):
            if key not in entry:
                invalid(f'lines[{index}].{key}', f'{key} is required')
        line_id = parse_id(entry['line_id'], f'lines[{index}].line_id')
        if line_id in seen:
            invalid(f'lines[{index}].line_id', 'a line is named once')
        seen.add(line_id)
        done.append({'line_id': line_id, 'quantity': parse_number(entry['quantity'], f'lines[{index}].quantity', maximum=MAX_QUANTITY)})
    return done
