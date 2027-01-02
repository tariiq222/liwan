# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Platform Center',
    'summary': 'liwan vendor layer: the platform center capabilities and the role that holds them',
    'version': '19.0.1.3.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: api_handler, the route gates and LiwanApiCase. liwan_subscriptions: the hooks on the modules and limits of a line.
    # The vendor layer is the top of the dependency order (R4): nothing depends on it. Customer images never carry it.
    'depends': ['liwan_api', 'liwan_subscriptions'],
    'data': [
        'security/platform_center_capability_groups.xml',
        'data/platform_center_access_permissions.xml',
        'data/platform_center_roles.xml',
    ],
    'installable': True,
    'application': False,
}
