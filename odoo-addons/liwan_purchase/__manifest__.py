# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Purchasing',
    'summary': 'liwan platform: the Purchasing application — /api/v1/purchase orders, receiving and settings',
    'version': '19.0.1.1.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: shared api_handler/ApiError + LiwanApiCase. An application depends
    # on liwan_api, shared services and stock Odoo modules, and no other application
    # (spec R3); it owns its capabilities, groups, role and record rule (spec R2).
    # purchase_stock is explicit: it pulls stock and makes goods lines stock moves.
    'depends': ['liwan_api', 'liwan_customers', 'liwan_products', 'liwan_approval_service', 'purchase_stock'],
    'data': [
        'security/purchase_capability_groups.xml',
        'security/purchase_rules.xml',
        'security/ir.model.access.csv',
        'data/purchase_settings.xml',
        'data/purchase_access_permissions.xml',
        'report/purchase_order_report.xml',
    ],
    'installable': True,
    'application': False,
}
