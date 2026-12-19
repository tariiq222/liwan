# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .refusals import not_found


class LiwanInventoryWarehouseService(models.AbstractModel):
    """The warehouses of the working company, read only: LiwanOS creates, renames and archives none."""

    _name = 'liwan.inventory.warehouse.service'
    _description = 'LiwanOS Inventory warehouse service'

    @api.model
    def _liwan_domain(self):
        return [('company_id', '=', self.env.company.id)]

    @api.model
    def _liwan_list(self, limit, offset):
        """``(warehouses, total)`` of the working company."""
        domain = self._liwan_domain()
        Warehouse = self.env['stock.warehouse']
        return Warehouse.search(domain, order='name, id', limit=limit, offset=offset), Warehouse.search_count(domain)

    @api.model
    def _liwan_warehouse(self, warehouse_id):
        """The warehouse ``warehouse_id`` of the working company, else 404."""
        warehouse = self.env['stock.warehouse'].search([*self._liwan_domain(), ('id', '=', warehouse_id)], limit=1)
        if not warehouse:
            not_found('warehouse')
        return warehouse
