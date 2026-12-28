# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .refusals import invalid, not_found

MOVE_KINDS = frozenset({'receipt', 'delivery', 'internal', 'adjustment', 'scrap'})
MOVE_STATES = frozenset({'draft', 'waiting', 'confirmed', 'partially_available', 'assigned', 'done', 'cancelled'})
# The stock operation type each kind of move belongs to.
PICKING_CODE_KINDS = {'incoming': 'receipt', 'outgoing': 'delivery'}
# What a kind of move is, as a domain on ``stock.move``: a scrap and a count correction first, then the operation type.
KIND_DOMAINS = {
    'scrap': [('scrap_id', '!=', False)],
    'adjustment': [('scrap_id', '=', False), ('is_inventory', '=', True)],
    'receipt': [('scrap_id', '=', False), ('is_inventory', '=', False), ('picking_code', '=', 'incoming')],
    'delivery': [('scrap_id', '=', False), ('is_inventory', '=', False), ('picking_code', '=', 'outgoing')],
    'internal': [
        ('scrap_id', '=', False), ('is_inventory', '=', False), ('picking_code', 'not in', ['incoming', 'outgoing']),
    ],
}


class LiwanInventoryStockService(models.AbstractModel):
    """Stock on hand and the move ledger of the working company, read only. Quantities only: no cost or valuation."""

    _name = 'liwan.inventory.stock.service'
    _description = 'LiwanOS Inventory stock service'

    @api.model
    def _liwan_product_choices(self, query, limit, offset):
        """Active stock variants of the working company or shared catalog, without prices or valuation."""
        domain = [('company_id', 'in', [False, self.env.company.id]), ('is_storable', '=', True)]
        if query:
            domain += ['|', ('name', 'ilike', query), ('default_code', 'ilike', query)]
        Product = self.env['product.product']
        return Product.search(domain, order='name, default_code, id', limit=limit, offset=offset), Product.search_count(domain)

    # ---- stock on hand ----

    @api.model
    def _liwan_stock_domain(self, filters):
        """Quants holding or reserving stock in an internal location of the working company, narrowed by ``filters``
        (``q``, ``product_id``, ``location_id`` (the location and what is inside it) and ``warehouse_id``)."""
        domain = [
            ('company_id', '=', self.env.company.id), ('location_id.usage', '=', 'internal'),
            '|', ('quantity', '!=', 0), ('reserved_quantity', '!=', 0),
        ]
        if filters.get('q'):
            domain += ['|', ('product_id.name', 'ilike', filters['q']), ('product_id.default_code', 'ilike', filters['q'])]
        if filters.get('product_id'):
            domain.append(('product_id', '=', filters['product_id']))
        if filters.get('location_id'):
            domain.append(('location_id', 'child_of', filters['location_id']))
        if filters.get('warehouse_id'):
            domain.append(('location_id.warehouse_id', '=', filters['warehouse_id']))
        return domain

    @api.model
    def _liwan_stock_rows(self, filters):
        """Every ``{product, location, quantity, reserved}`` row matching ``filters``, one per product and location.

        ``filters['negative']`` keeps only the rows below zero.
        """
        having = [('quantity:sum', '<', 0)] if filters.get('negative') else []
        groups = self.env['stock.quant']._read_group(
            self._liwan_stock_domain(filters), ['product_id', 'location_id'], ['quantity:sum', 'reserved_quantity:sum'],
            having=having, order='product_id, location_id',
        )
        return [
            {'product': product, 'location': location, 'quantity': quantity, 'reserved': reserved}
            for product, location, quantity, reserved in groups
        ]

    @api.model
    def _liwan_stock_page(self, filters, limit, offset):
        """``(rows, total)``: the page of ``_liwan_stock_rows`` and how many rows there are."""
        rows = self._liwan_stock_rows(filters)
        return rows[offset:offset + limit], len(rows)

    @api.model
    def _liwan_product(self, product_id):
        """The product ``product_id`` the working company can hold, else 404."""
        product = self.env['product.product'].search([
            ('company_id', 'in', [False, self.env.company.id]), ('id', '=', product_id),
        ], limit=1)
        if not product:
            not_found('product')
        return product

    @api.model
    def _liwan_storable_products(self, product_ids, fields):
        """``{id: product}`` of ``product_ids``, each a product the working company holds and keeps stock of.

        ``fields`` names the request field of each id, in order, for the 422 that refuses the first one that is not:
        ``invalid`` when it is not found, ``not_storable`` when stock is not kept of it.
        """
        products = self.env['product.product'].search([
            ('company_id', 'in', [False, self.env.company.id]), ('id', 'in', product_ids),
        ])
        by_id = {product.id: product for product in products}
        for product_id, field in zip(product_ids, fields):
            product = by_id.get(product_id)
            if not product:
                invalid('product not found', field=field)
            if not product.is_storable:
                invalid('stock is not kept of this product', field=field, code='not_storable')
        return by_id

    @api.model
    def _liwan_product_stock(self, product_id):
        """``(product, rows)``: one product and its rows, one per internal location that holds it."""
        product = self._liwan_product(product_id)
        return product, self._liwan_stock_rows({'product_id': product.id})

    # ---- move ledger ----

    @api.model
    def _liwan_move_kind(self, move):
        """The kind of ``move``, the definition ``KIND_DOMAINS`` filters by."""
        if move.scrap_id:
            return 'scrap'
        if move.is_inventory:
            return 'adjustment'
        return PICKING_CODE_KINDS.get(move.picking_code, 'internal')

    @api.model
    def _liwan_moves(self, filters, limit, offset):
        """``(moves, total)`` of the working company, newest first, narrowed by ``filters`` (``kind``, ``state``,
        ``product_id``, ``location_id`` (source or destination) and ``picking_id``)."""
        domain = [('company_id', '=', self.env.company.id)]
        if filters['kind']:
            domain += KIND_DOMAINS[filters['kind']]
        if filters['state']:
            domain.append(('state', '=', filters['state']))
        if filters['product_id']:
            domain.append(('product_id', '=', filters['product_id']))
        if filters['location_id']:
            domain += ['|', ('location_id', '=', filters['location_id']), ('location_dest_id', '=', filters['location_id'])]
        if filters['picking_id']:
            domain.append(('picking_id', '=', filters['picking_id']))
        Move = self.env['stock.move']
        return Move.search(domain, order='date desc, id desc', limit=limit, offset=offset), Move.search_count(domain)
