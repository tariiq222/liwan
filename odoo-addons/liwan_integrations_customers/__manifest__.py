# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Integrations and Customers',
    'summary': 'liwan platform: the stored outbound events about a customer, in its privacy export and erase',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # The bridge between the shared integrations service and the shared customers service (rank 5): both are rank 3 and
    # neither may depend on the other (spec R4), so the hooks that declare what the outbox holds about a customer live
    # here. Installed by Odoo as soon as both are. It owns the privacy hook of the stored events, whichever application
    # emitted them, and the ACL rows that let the privacy capabilities of liwan_customers read and redact them in the
    # caller's own environment.
    'depends': ['liwan_integrations_sa', 'liwan_customers'],
    'auto_install': ['liwan_integrations_sa', 'liwan_customers'],
    'data': [
        'security/ir.model.access.csv',
    ],
    'installable': True,
    'application': False,
}
