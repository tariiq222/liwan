# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_inventory.serializers.common import dump_quantity, dump_state
from odoo.addons.liwan_sales.serializers.parsing import refuse_unknown


def parse_delivery_body(payload):
    """The delivery action takes no body: any field is a 422 naming it."""
    refuse_unknown(payload, ())


def dump_delivery_line(line):
    """A goods line with the quantity ordered and the quantity delivered; the product is the template, as an order line names it."""
    product = line.product_id.product_tmpl_id
    return {
        'line_id': line.id,
        'product': {'id': product.id, 'name': product.name},
        'ordered': dump_quantity(line.product_uom_qty),
        'delivered': dump_quantity(line.qty_delivered),
    }


def dump_delivery_picking(picking):
    return {'id': picking.id, 'name': picking.name, 'state': dump_state(picking.state)}


def dump_delivery(status, lines, pickings, can_deliver):
    """The ``delivery`` block of a staff order: ``pickings`` is None for a caller who does not read Inventory pickings."""
    return {
        'status': status,
        'lines': [dump_delivery_line(line) for line in lines],
        'pickings': None if pickings is None else [dump_delivery_picking(picking) for picking in pickings],
        'can_deliver': can_deliver,
    }
