# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Inventory',
    'summary': 'liwan platform: the Inventory application — /api/v1/inventory warehouses, stock and transfers',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: shared api_handler/ApiError + LiwanApiCase. liwan_products: the one product definition the
    # `track_inventory` key extends. stock and sale_stock are stock Odoo: the stock engine, and the delivery of a sale
    # (switched off by default, see models/sale_order_line.py). An application depends on no other application (spec R3);
    # it owns its capabilities, groups, roles and record rules (spec R2).
    'depends': ['liwan_api', 'liwan_products', 'stock', 'sale_stock'],
    'data': [
        'security/inventory_capability_groups.xml',
        'security/ir.model.access.csv',
        'data/inventory_settings.xml',
        'data/inventory_access_permissions.xml',
    ],
    'installable': True,
    'application': False,
}
