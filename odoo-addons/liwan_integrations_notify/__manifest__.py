# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan integrations notifications',
    'summary': 'liwan platform: tells the integrations managers in the bell when an outbound event endpoint is disabled after repeated failures',
    'version': '19.0.1.1.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # A bridge (rank 5) between two shared services: liwan_integrations_sa and liwan_notify share rank 3 and may not
    # depend on each other, so the disable notice lives here and installs with both.
    'depends': ['liwan_integrations_sa', 'liwan_notify'],
    'auto_install': True,
    'data': [
        'security/ir.model.access.csv',
    ],
    'installable': True,
    'application': False,
}
