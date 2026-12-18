# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from .stock_support import make_delivery, put_stock, storable_product, validate
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'inventory_warehouses',
    'inventory_locations',
    'inventory_stock',
    'inventory_pickings',
    'inventory_moves',
    'inventory_move_lines',
    'inventory_scraps',
    'inventory_settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryTenantExport(TransactionCase):

    def test_warehouses_locations_stock_transfers_moves_and_settings_are_exported_across_companies(self):
        branch = self.env['res.company'].create({'name': 'Export Inventory branch'})
        warehouse = self.env['stock.warehouse'].with_company(branch).create({
            'name': 'Export warehouse', 'code': 'EXPW', 'company_id': branch.id,
        })
        branch_env = self.env(context={**self.env.context, 'allowed_company_ids': [branch.id]})
        product = storable_product(branch_env, 'Export bolt')
        put_stock(branch_env, product, warehouse.lot_stock_id, 5)
        delivery = validate(make_delivery(branch_env, warehouse, [(product, 2)]))
        datasets = assert_contribution(self, KEYS, required={
            'inventory_warehouses': ('id', 'name', 'code', 'company_id', 'lot_stock_id'),
            'inventory_locations': ('id', 'name', 'complete_name', 'usage', 'company_id'),
            'inventory_stock': ('id', 'product_id', 'location_id', 'quantity', 'reserved_quantity'),
            'inventory_pickings': ('id', 'name', 'state', 'picking_type_id', 'location_id', 'location_dest_id'),
            'inventory_moves': ('id', 'state', 'product_id', 'product_uom_qty', 'quantity', 'picking_id'),
            'inventory_move_lines': ('id', 'move_id', 'product_id', 'quantity', 'location_id', 'location_dest_id'),
            'inventory_scraps': ('id', 'name', 'product_id', 'scrap_qty'),
            'inventory_settings': ('id', 'negative_stock', 'revision'),
        })
        self.assertIn(warehouse.id, column(datasets['inventory_warehouses'], rows_of(datasets['inventory_warehouses']), 'id'))
        self.assertIn(delivery.id, column(datasets['inventory_pickings'], rows_of(datasets['inventory_pickings']), 'id'))
        quants = datasets['inventory_stock']
        self.assertIn(product.id, column(quants, rows_of(quants), 'product_id'))

    def test_no_cost_or_valuation_column_is_exported(self):
        datasets = assert_contribution(self, KEYS)
        for key in KEYS:
            for forbidden in ('price_unit', 'value', 'remaining_value', 'standard_price', 'cost'):
                self.assertNotIn(forbidden, datasets[key]['header'], key)
