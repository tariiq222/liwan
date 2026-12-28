# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Queue',
    'summary': 'liwan platform: the Queue application — walk-in tickets per branch',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: shared api_handler/ApiError + LiwanApiCase; liwan_notify: the bell. An application depends on
    # no other application (spec R3); it owns its capabilities, groups, roles and record rules (spec R2).
    'depends': ['liwan_api', 'liwan_notify'],
    'data': [
        'security/queue_capability_groups.xml',
        'security/queue_rules.xml',
        'security/ir.model.access.csv',
        'data/queue_access_permissions.xml',
        'data/queue_cron.xml',
    ],
    'installable': True,
    'application': False,
}
