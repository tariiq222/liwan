# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .refusals import invalid, lock, not_found

# The locations a warehouse is built from: staff never rename, move or archive them.
WAREHOUSE_LOCATION_FIELDS = (
    'view_location_id', 'lot_stock_id', 'wh_input_stock_loc_id', 'wh_qc_stock_loc_id',
    'wh_output_stock_loc_id', 'wh_pack_stock_loc_id',
)
PARENT_USAGES = ('internal', 'view')
OPEN_MOVE_STATES = ('done', 'cancel')


class LiwanInventoryLocationService(models.AbstractModel):
    """Stock locations: every one is read; staff create, rename, move and archive internal ones that are theirs.

    Callers pass values already parsed by ``serializers/location.py``.
    """

    _name = 'liwan.inventory.location.service'
    _description = 'LiwanOS Inventory location service'

    @api.model
    def _liwan_domain(self, archived=False):
        """The locations of the working company, and the shared virtual ones (customers, suppliers, loss)."""
        return [('company_id', 'in', [False, self.env.company.id]), ('active', '=', not archived)]

    @api.model
    def _liwan_list(self, filters, limit, offset):
        """``(locations, total)`` matching ``filters`` (``q``, ``usage``, ``warehouse_id``, ``archived``)."""
        domain = self._liwan_domain(filters['archived'])
        if filters['q']:
            domain.append(('complete_name', 'ilike', filters['q']))
        if filters['usage']:
            domain.append(('usage', '=', filters['usage']))
        if filters['warehouse_id']:
            domain.append(('warehouse_id', '=', filters['warehouse_id']))
        Location = self.env['stock.location']
        return Location.search(domain, order='complete_name, id', limit=limit, offset=offset), Location.search_count(domain)

    @api.model
    def _liwan_location(self, location_id):
        """The location ``location_id``, active or archived, of the working company or a shared virtual one, else 404."""
        location = self.env['stock.location'].with_context(active_test=False).search(
            [('company_id', 'in', [False, self.env.company.id]), ('id', '=', location_id)], limit=1,
        )
        if not location:
            not_found('location')
        return location

    @api.model
    def _liwan_internal(self, location_id, field):
        """The active internal location of the working company that a request body names, else 422 ``invalid``."""
        location = self.env['stock.location'].search([
            ('company_id', '=', self.env.company.id), ('usage', '=', 'internal'), ('id', '=', location_id),
        ], limit=1)
        if not location:
            invalid('an internal location of this company is required', field=field)
        return location

    @api.model
    def _liwan_warehouse_locations(self):
        """The locations the warehouses of the working company are built from."""
        warehouses = self.env['stock.warehouse'].with_context(active_test=False).search(
            [('company_id', '=', self.env.company.id)],
        )
        return self.env['stock.location'].union(*(warehouses.mapped(name) for name in WAREHOUSE_LOCATION_FIELDS))

    @api.model
    def _liwan_staff_location(self, location_id):
        """The location, once it is one staff may change: internal and not part of a warehouse's own set-up."""
        location = self._liwan_location(location_id)
        if location.usage != 'internal' or location in self._liwan_warehouse_locations():
            invalid('only the internal locations staff created can be changed', code='invalid_state')
        return location

    @api.model
    def _liwan_parent(self, parent_id, location=None):
        """The location a new or moved location goes under: an internal or view location of the working company that
        is not ``location`` or inside it."""
        parent = self.env['stock.location'].search([
            ('company_id', '=', self.env.company.id), ('usage', 'in', PARENT_USAGES), ('id', '=', parent_id),
        ], limit=1)
        if not parent:
            invalid('an internal or view location of this company is required', field='parent_id')
        if location and parent.parent_path.startswith(location.parent_path):
            invalid('a location cannot go under itself', field='parent_id')
        return parent

    @api.model
    def _liwan_create(self, values):
        """An internal location named ``values['name']`` under ``values['parent_id']``."""
        parent = self._liwan_parent(values['parent_id'])
        return self.env['stock.location'].create({
            'name': values['name'], 'location_id': parent.id, 'usage': 'internal', 'company_id': parent.company_id.id,
        })

    @api.model
    def _liwan_update(self, location_id, values):
        location = self._liwan_staff_location(location_id)
        changes = {}
        if 'name' in values:
            changes['name'] = values['name']
        if 'parent_id' in values:
            changes['location_id'] = self._liwan_parent(values['parent_id'], location).id
        location.write(changes)
        return location

    @api.model
    def _liwan_in_use(self, location):
        """True when stock or an open move is in ``location`` or a location inside it."""
        inside = self.env['stock.location'].with_context(active_test=False).search([('id', 'child_of', location.id)])
        holds_stock = self.env['stock.quant'].search_count(
            [('location_id', 'in', inside.ids), '|', ('quantity', '!=', 0), ('reserved_quantity', '!=', 0)], limit=1,
        )
        has_moves = self.env['stock.move'].search_count([
            ('state', 'not in', OPEN_MOVE_STATES), '|', ('location_id', 'in', inside.ids), ('location_dest_id', 'in', inside.ids),
        ], limit=1)
        return bool(holds_stock or has_moves)

    @api.model
    def _liwan_archive(self, location_id):
        location = self._liwan_staff_location(location_id)
        lock(location)
        if not location.active:
            invalid('the location is already archived', code='invalid_state')
        if self._liwan_in_use(location):
            invalid('the location holds stock or has open moves', code='location_in_use')
        location.active = False
        return location

    @api.model
    def _liwan_restore(self, location_id):
        location = self._liwan_staff_location(location_id)
        lock(location)
        if location.active:
            invalid('the location is not archived', code='invalid_state')
        if not location.location_id.active:
            invalid('restore the location it is under first', code='invalid_state')
        location.active = True
        return location
