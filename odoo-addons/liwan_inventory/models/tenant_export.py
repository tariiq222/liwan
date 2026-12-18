# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Inventory datasets of the tenant export: warehouses, locations, stock on hand, transfers, moves, scrap and settings.

Every dataset uses an explicit column allowlist. No cost or valuation column is exported: Inventory carries none.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import model_dataset

APP = 'inventory'

WAREHOUSE_FIELDS = (
    'id', 'name', 'code', 'active', 'company_id', 'partner_id', 'view_location_id', 'lot_stock_id', 'reception_steps',
    'delivery_steps', 'sequence', 'create_date', 'write_date',
)
LOCATION_FIELDS = (
    'id', 'name', 'complete_name', 'active', 'usage', 'location_id', 'company_id', 'warehouse_id', 'barcode',
    'replenish_location', 'create_date', 'write_date',
)
QUANT_FIELDS = (
    'id', 'product_id', 'product_uom_id', 'company_id', 'location_id', 'lot_id', 'package_id', 'owner_id', 'quantity',
    'reserved_quantity', 'in_date', 'create_date', 'write_date',
)
PICKING_FIELDS = (
    'id', 'name', 'origin', 'state', 'priority', 'scheduled_date', 'date_deadline', 'date_done', 'location_id',
    'location_dest_id', 'picking_type_id', 'partner_id', 'company_id', 'user_id', 'backorder_id', 'move_type', 'note',
    'create_date', 'write_date',
)
MOVE_FIELDS = (
    'id', 'reference', 'origin', 'state', 'picked', 'date', 'date_deadline', 'product_id', 'product_uom',
    'product_uom_qty', 'quantity', 'location_id', 'location_dest_id', 'picking_id', 'picking_type_id', 'company_id',
    'partner_id', 'is_inventory', 'scrap_id', 'create_date', 'write_date',
)
MOVE_LINE_FIELDS = (
    'id', 'move_id', 'picking_id', 'product_id', 'product_uom_id', 'quantity', 'picked', 'lot_id', 'package_id',
    'owner_id', 'location_id', 'location_dest_id', 'company_id', 'state', 'date', 'create_date', 'write_date',
)
SCRAP_FIELDS = (
    'id', 'name', 'origin', 'product_id', 'product_uom_id', 'scrap_qty', 'lot_id', 'package_id', 'owner_id',
    'location_id', 'scrap_location_id', 'picking_id', 'company_id', 'state', 'date_done', 'create_date', 'write_date',
)
SETTINGS_FIELDS = ('id', 'negative_stock', 'revision', 'create_date', 'write_date')


class LiwanInventoryTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'inventory_warehouses', 'Warehouses', 'stock.warehouse', fields=WAREHOUSE_FIELDS),
            model_dataset(self.env, APP, 'inventory_locations', 'Locations', 'stock.location', fields=LOCATION_FIELDS),
            model_dataset(self.env, APP, 'inventory_stock', 'Stock on hand', 'stock.quant', fields=QUANT_FIELDS),
            model_dataset(self.env, APP, 'inventory_pickings', 'Transfers', 'stock.picking', fields=PICKING_FIELDS),
            model_dataset(self.env, APP, 'inventory_moves', 'Stock moves', 'stock.move', fields=MOVE_FIELDS),
            model_dataset(self.env, APP, 'inventory_move_lines', 'Stock move lines', 'stock.move.line', fields=MOVE_LINE_FIELDS),
            model_dataset(self.env, APP, 'inventory_scraps', 'Scrap', 'stock.scrap', fields=SCRAP_FIELDS),
            model_dataset(self.env, APP, 'inventory_settings', 'Settings', 'liwan.inventory.settings', fields=SETTINGS_FIELDS),
        ]
