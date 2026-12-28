# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Healthcare',
    'summary': 'liwan platform: the Healthcare application: capabilities, built-in roles, settings and data guards',
    'version': '19.0.1.1.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # Shared services only, no other application (spec R3): liwan_customers owns the person a patient file belongs to
    # and liwan_directory the people a practitioner is picked from. This addon owns its capabilities, groups and roles
    # (spec R2).
    'depends': ['liwan_api', 'liwan_customers', 'liwan_directory'],
    'data': [
        'security/healthcare_capability_groups.xml',
        'security/ir.model.access.csv',
        'security/healthcare_rules.xml',
        'data/healthcare_access_permissions.xml',
        'data/healthcare_settings.xml',
    ],
    'installable': True,
    'application': False,
}
