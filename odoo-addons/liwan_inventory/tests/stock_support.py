# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Fixtures of the stock engine for the Inventory tests: products, quantities and finished transfers."""
from odoo import Command


def storable_product(env, name, **values):
    """A goods product that tracks inventory."""
    return env['product.product'].create({'name': name, 'type': 'consu', 'is_storable': True, **values})


def put_stock(env, product, location, quantity):
    """Add ``quantity`` of ``product`` to ``location`` the way a finished move does, without a move."""
    env['stock.quant']._update_available_quantity(product, location, quantity)


def on_hand(env, product, location):
    """The quantity of ``product`` the quants of ``location`` hold."""
    quants = env['stock.quant'].search([('product_id', '=', product.id), ('location_id', '=', location.id)])
    return sum(quants.mapped('quantity'))


def make_picking(env, picking_type, source, destination, lines):
    """A confirmed transfer of ``lines`` (``[(product, quantity)]``) with every quantity already picked.

    The quantities are set by hand, as the stock engine allows, so a transfer can ask for more than the source holds.
    """
    picking = env['stock.picking'].create({
        'picking_type_id': picking_type.id,
        'location_id': source.id,
        'location_dest_id': destination.id,
        'move_ids': [Command.create({
            'product_id': product.id, 'product_uom_qty': quantity, 'location_id': source.id, 'location_dest_id': destination.id,
        }) for product, quantity in lines],
    })
    picking.action_confirm()
    for move, (_product, quantity) in zip(picking.move_ids, lines, strict=True):
        move.quantity = quantity
        move.picked = True
    return picking


def validate(picking):
    """Validate ``picking`` whole, with no backorder question."""
    picking.with_context(skip_backorder=True).button_validate()
    return picking


def make_delivery(env, warehouse, lines):
    """A delivery of ``lines`` out of the stock location of ``warehouse``, not yet validated."""
    customers = env.ref('stock.stock_location_customers')
    return make_picking(env, warehouse.out_type_id, warehouse.lot_stock_id, customers, lines)


def make_receipt(env, warehouse, lines):
    """A receipt of ``lines`` into the stock location of ``warehouse``, not yet validated."""
    suppliers = env.ref('stock.stock_location_suppliers')
    return make_picking(env, warehouse.in_type_id, suppliers, warehouse.lot_stock_id, lines)
