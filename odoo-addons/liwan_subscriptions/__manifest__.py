# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Subscriptions',
    'summary': 'liwan platform: the Subscriptions application — /api/v1/subscriptions and the state machine of a subscription',
    'version': '19.0.1.3.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: shared api_handler/ApiError + LiwanApiCase. liwan_customers and liwan_products: the one customer
    # directory and the one product and price function a subscription picks from. liwan_notify: the bell the seller is
    # told in and the tenant mail the customer is notified by. liwan_integrations_sa: the outbox its three events are
    # emitted to and the registry of the event types and key scopes it registers (a shared service). liwan_payments:
    # charges the customer's saved card for the invoice of a renewal (a shared service). An application
    # depends on no other application (spec R3); it owns its capabilities, groups, role and record rules (spec R2).
    'depends': ['liwan_api', 'liwan_customers', 'liwan_products', 'liwan_notify', 'liwan_integrations_sa', 'liwan_payments'],
    'data': [
        'security/subscriptions_capability_groups.xml',
        'security/ir.model.access.csv',
        'data/subscriptions_settings.xml',
        'security/subscriptions_rules.xml',
        'data/subscriptions_access_permissions.xml',
        'data/subscriptions_timers_cron.xml',
        'data/subscriptions_autocharge_cron.xml',
    ],
    'installable': True,
    'application': False,
}
