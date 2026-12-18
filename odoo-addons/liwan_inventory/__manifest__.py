# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Inventory',
    'summary': 'liwan platform: the Inventory application — /api/v1/inventory records',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: shared api_handler/ApiError + LiwanApiCase. An application depends
    # on liwan_api and no other application (spec R3); it owns its capabilities,
    # groups, role and record rule (spec R2).
    'depends': ['liwan_api'],
    'data': [
        'security/inventory_capability_groups.xml',
        'security/inventory_rules.xml',
        'security/ir.model.access.csv',
        'data/inventory_access_permissions.xml',
    ],
    'installable': True,
    'application': False,
}
