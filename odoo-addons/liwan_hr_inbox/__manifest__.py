# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan HR and Customer Messages',
    'summary': 'liwan platform: agents whose working time HR owns — /api/v1/inbox/agents/<id>/shift-source',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # The bridge between two applications (rank 5): installed by Odoo as soon as liwan_hr and liwan_inbox are both
    # installed. It reads an agent's working time from HR's roster and asks HR for a change of it; neither application
    # knows the other. It adds no column and no model.
    'depends': ['liwan_hr', 'liwan_inbox'],
    'data': [
        'security/ir.model.access.csv',
        'security/shift_request_rules.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'auto_install': True,
    'installable': True,
    'application': False,
}
