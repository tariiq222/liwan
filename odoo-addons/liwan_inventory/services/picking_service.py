# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, models
from odoo.tools import plaintext2html

from .refusals import invalid, lock, not_found
from odoo.addons.liwan_inventory.models.access_service import STOCK_MANAGE

# The stock operation type of each kind of picking.
PICKING_KINDS = {'incoming': 'receipt', 'outgoing': 'delivery', 'internal': 'internal'}
PICKING_STATES = frozenset({'draft', 'waiting', 'confirmed', 'assigned', 'done', 'cancelled'})
OPEN_STATES = ('draft', 'waiting', 'confirmed', 'assigned')
WAITING_MOVE_STATES = ('confirmed', 'waiting', 'partially_available')


class LiwanInventoryPickingService(models.AbstractModel):
    """Pickings: the engine behind receipts, deliveries and internal transfers.

    Staff create and edit internal transfers only; a receipt or delivery is made by the application that owns it and
    is read, confirmed, reserved, validated and cancelled here. Callers pass values already parsed by
    ``serializers/picking.py``; a value that cannot be done is a ``LiwanAccessRule``.
    """

    _name = 'liwan.inventory.picking.service'
    _description = 'LiwanOS Inventory picking service'

    # ---- reading ----

    @api.model
    def _liwan_domain(self):
        return [('company_id', '=', self.env.company.id), ('picking_type_code', 'in', list(PICKING_KINDS))]

    @api.model
    def _liwan_list(self, filters, limit, offset):
        """``(pickings, total)`` of the working company, narrowed by ``filters`` (``q``, ``kind``, ``state``,
        ``warehouse_id``)."""
        domain = self._liwan_domain()
        if filters['q']:
            domain += ['|', ('name', 'ilike', filters['q']), ('origin', 'ilike', filters['q'])]
        if filters['kind']:
            domain.append(('picking_type_code', '=', next(code for code, kind in PICKING_KINDS.items() if kind == filters['kind'])))
        if filters['state']:
            domain.append(('state', '=', filters['state']))
        if filters['warehouse_id']:
            domain.append(('picking_type_id.warehouse_id', '=', filters['warehouse_id']))
        Picking = self.env['stock.picking']
        return Picking.search(domain, order='scheduled_date desc, id desc', limit=limit, offset=offset), Picking.search_count(domain)

    @api.model
    def _liwan_picking(self, picking_id):
        """The picking ``picking_id`` of the working company, else 404."""
        picking = self.env['stock.picking'].search([*self._liwan_domain(), ('id', '=', picking_id)], limit=1)
        if not picking:
            not_found('transfer')
        return picking

    @api.model
    def _liwan_picking_kind(self, picking):
        return PICKING_KINDS[picking.picking_type_code]

    @api.model
    def _liwan_picking_source(self, picking):
        """The document ``picking`` came from as ``{kind, id, name}``, named by the application that owns it.

        ``None`` for a transfer staff made by hand. A bridge answers for the pickings of its application and
        defers to ``super()`` for the rest.
        """
        return

    @api.model
    def _liwan_actions(self, picking):
        """What the caller may do with ``picking`` now: the record page shows exactly these."""
        manage = self.env['liwan.access.service']._liwan_has_capability(self.env.user, STOCK_MANAGE)
        state = picking.state
        waiting = any(move.state in WAITING_MOVE_STATES for move in picking.move_ids)
        return {
            'edit': manage and state == 'draft' and self._liwan_picking_kind(picking) == 'internal',
            'confirm': manage and state == 'draft',
            'reserve': manage and state in ('waiting', 'confirmed', 'assigned') and waiting,
            'validate': manage and state in ('confirmed', 'assigned'),
            'cancel': manage and state in OPEN_STATES,
        }

    # ---- writing ----

    @api.model
    def _liwan_internal_type(self, source):
        """The internal transfer operation of the warehouse that holds ``source``.

        Read from the warehouse, whatever its active flag: Odoo keeps it archived until multi-locations is on, and a
        search by code could pick another internal operation of the warehouse, such as quality control.
        """
        picking_type = source.warehouse_id.int_type_id
        if not picking_type:
            invalid('the location has no warehouse internal transfer operation; set up a warehouse first', code='invalid_state')
        return picking_type

    @api.model
    def _liwan_locations(self, source_id, destination_id):
        """``(source, destination)``: two different internal locations of the working company."""
        locations = self.env['liwan.inventory.location.service']
        source = locations._liwan_internal(source_id, 'source_location_id')
        destination = locations._liwan_internal(destination_id, 'destination_location_id')
        if source == destination:
            invalid('a transfer needs two different locations', field='destination_location_id')
        return source, destination

    @api.model
    def _liwan_move_commands(self, lines):
        """The create commands of the moves of ``lines``; every product is one that stock is kept of."""
        products = self.env['liwan.inventory.stock.service']._liwan_storable_products(
            [line['product_id'] for line in lines], [f'lines[{index}].product_id' for index in range(len(lines))],
        )
        return [
            Command.create({
                'product_id': line['product_id'], 'product_uom_qty': line['quantity'],
                'product_uom': products[line['product_id']].uom_id.id,
            })
            for line in lines
        ]

    @api.model
    def _liwan_create(self, values):
        """A draft internal transfer between two internal locations."""
        source, destination = self._liwan_locations(values['source_location_id'], values['destination_location_id'])
        picking = {
            'picking_type_id': self._liwan_internal_type(source).id,
            'location_id': source.id,
            'location_dest_id': destination.id,
            'note': plaintext2html(values['note']) if values.get('note') else False,
            'move_ids': self._liwan_move_commands(values['lines']),
        }
        if values.get('scheduled_date'):
            picking['scheduled_date'] = values['scheduled_date']
        return self.env['stock.picking'].create(picking)

    @api.model
    def _liwan_acting(self, picking_id, action):
        """The picking, locked and read fresh, once the caller may do ``action`` on it: 404 when it is not theirs,
        422 ``invalid_state`` when its state does not allow it."""
        picking = self._liwan_picking(picking_id)
        lock(picking)
        if not self._liwan_actions(picking)[action]:
            invalid(f'{action} is not allowed in this state', code='invalid_state')
        return picking

    @api.model
    def _liwan_update(self, picking_id, values):
        """Edit a draft internal transfer; ``lines``, when present, replace all its lines."""
        picking = self._liwan_acting(picking_id, 'edit')
        changes = {}
        if 'source_location_id' in values or 'destination_location_id' in values:
            source, destination = self._liwan_locations(
                values.get('source_location_id', picking.location_id.id),
                values.get('destination_location_id', picking.location_dest_id.id),
            )
            changes.update(location_id=source.id, location_dest_id=destination.id)
        if values.get('scheduled_date'):
            changes['scheduled_date'] = values['scheduled_date']
        if 'note' in values:
            changes['note'] = plaintext2html(values['note']) if values['note'] else False
        if 'lines' in values:
            commands = self._liwan_move_commands(values['lines'])
            picking.move_ids.unlink()
            changes['move_ids'] = commands
        picking.write(changes)
        return picking

    @api.model
    def _liwan_confirm(self, picking_id):
        picking = self._liwan_acting(picking_id, 'confirm')
        picking.action_confirm()
        return picking

    @api.model
    def _liwan_reserve(self, picking_id):
        picking = self._liwan_acting(picking_id, 'reserve')
        picking.action_assign()
        return picking

    @api.model
    def _liwan_cancel(self, picking_id):
        picking = self._liwan_acting(picking_id, 'cancel')
        picking.action_cancel()
        return picking

    @api.model
    def _liwan_set_done(self, moves, done):
        """Record the done quantity of the open ``moves``: as reserved when ``done`` is ``None``, else the entries of
        ``done`` (``{line_id, quantity}``), a line left out being done for nothing and so left to a backorder."""
        if done is None:
            moves.filtered('quantity').write({'picked': True})
            return
        by_id = {move.id: move for move in moves}
        quantities = {}
        for index, entry in enumerate(done):
            move = by_id.get(entry['line_id'])
            if not move:
                invalid('the line is not an open line of this transfer', field=f'lines[{index}].line_id')
            if move.product_uom.compare(entry['quantity'], move.product_uom_qty) > 0:
                invalid('a line cannot be done for more than its demand', field=f'lines[{index}].quantity')
            quantities[move.id] = entry['quantity']
        for move in moves:
            move.quantity = quantities.get(move.id, 0.0)
            move.picked = move.quantity > 0

    @api.model
    def _liwan_validate(self, picking_id, done):
        """Do the transfer, whole or in part: the lines done for less than their demand leave a backorder.

        Stock's own validation does the work (its sanity checks, the done move lines and the negative stock guard).
        The wizard it may answer with is not for an API caller, so it is ignored; the picking must be done.
        """
        picking = self._liwan_acting(picking_id, 'validate')
        self._liwan_set_done(picking.move_ids.filtered(lambda move: move.state not in ('done', 'cancel')), done)
        picking.with_context(skip_backorder=True).button_validate()
        if picking.state != 'done':
            invalid('the transfer could not be completed', code='invalid_state')
        return picking
