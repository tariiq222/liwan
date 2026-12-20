# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .refusals import conflict, invalid


class LiwanInventoryAdjustmentService(models.AbstractModel):
    """Stock counts: the counted quantity of each product in one location replaces what the system held.

    Stock records a count as one done move per product between the location and the inventory loss location; a
    row is one such move. Callers pass values already parsed by ``serializers/adjustment.py``.
    """

    _name = 'liwan.inventory.adjustment.service'
    _description = 'LiwanOS Inventory adjustment service'

    @api.model
    def _liwan_domain(self, filters):
        """The done count moves of the working company, narrowed by ``filters`` (``product_id``, ``location_id``)."""
        domain = [
            ('company_id', '=', self.env.company.id), ('state', '=', 'done'),
            ('is_inventory', '=', True), ('scrap_id', '=', False),
        ]
        if filters['product_id']:
            domain.append(('product_id', '=', filters['product_id']))
        if filters['location_id']:
            domain += ['|', ('location_id', '=', filters['location_id']), ('location_dest_id', '=', filters['location_id'])]
        return domain

    @api.model
    def _liwan_on_hand_before(self, move, location):
        """What ``location`` held of the product of ``move`` before ``move`` was done, from the done move lines."""
        lines = self.env['stock.move.line']
        # Dates are whole seconds, so moves done in the same second are ordered by id.
        base = [
            ('product_id', '=', move.product_id.id), ('move_id.state', '=', 'done'),
            '|', ('move_id.date', '<', move.date), '&', ('move_id.date', '=', move.date), ('move_id', '<', move.id),
        ]
        [(received,)] = lines._read_group([*base, ('location_dest_id', '=', location.id)], aggregates=['quantity_product_uom:sum'])
        [(sent,)] = lines._read_group([*base, ('location_id', '=', location.id)], aggregates=['quantity_product_uom:sum'])
        return (received or 0.0) - (sent or 0.0)

    @api.model
    def _liwan_rows(self, moves):
        """A ``{move, location, previous, difference}`` row for each count move, oldest first.

        ``difference`` is what the count added to the internal location (or took from it, below zero); ``previous``
        what it held before.
        """
        rows = []
        for move in moves:
            adds = move.location_dest_id.usage == 'internal'
            location = move.location_dest_id if adds else move.location_id
            rows.append({
                'move': move,
                'location': location,
                'previous': self._liwan_on_hand_before(move, location),
                'difference': move.quantity if adds else -move.quantity,
            })
        return rows

    @api.model
    def _liwan_list(self, filters, limit, offset):
        """``(rows, total)``: the newest count lines of the working company."""
        domain = self._liwan_domain(filters)
        Move = self.env['stock.move']
        moves = Move.search(domain, order='date desc, id desc', limit=limit, offset=offset)
        return self._liwan_rows(moves), Move.search_count(domain)

    @api.model
    def _liwan_create(self, values):
        """Count ``values['lines']`` in ``values['location_id']`` and answer the rows of the moves it made.

        A quant whose count was set before and the stock moved since is outdated: stock asks the user to settle it in
        a wizard, which has no meaning here, so the whole count is refused with 409 and nothing is written.
        """
        location = self.env['liwan.inventory.location.service']._liwan_internal(values['location_id'], 'location_id')
        lines = values['lines']
        product_ids = [line['product_id'] for line in lines]
        if len(set(product_ids)) != len(product_ids):
            invalid('a product is counted once', field='lines')
        self.env['liwan.inventory.stock.service']._liwan_storable_products(
            product_ids, [f'lines[{index}].product_id' for index in range(len(lines))],
        )
        Move = self.env['stock.move']
        last_move = Move.search([], order='id desc', limit=1).id or 0
        quants = self.env['stock.quant'].with_context(
            inventory_mode=True, inventory_name=values.get('note') or self.env._('Stock count'),
        ).create([
            {'product_id': line['product_id'], 'location_id': location.id, 'inventory_quantity': line['count']}
            for line in lines
        ])
        if quants.action_apply_inventory():
            conflict('the stock changed since the quantity was counted; count again')
        return self._liwan_rows(Move.search([
            ('id', '>', last_move), ('is_inventory', '=', True), ('product_id', 'in', product_ids),
            '|', ('location_id', '=', location.id), ('location_dest_id', '=', location.id),
        ], order='id'))
