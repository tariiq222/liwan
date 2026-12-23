# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Subscriptions and Finance',
    'summary': 'liwan platform: customer invoices of a subscription and the payment, void and refund facts reported back to it',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # The bridge between two applications (spec 2.1, rank 5): installed by Odoo as soon as liwan_subscriptions and
    # liwan_finance are both installed. liwan_subscriptions owns what is due and what each fact means; liwan_finance owns
    # the invoice. The bridge asks Subscriptions what is due, makes and posts the customer invoice through Finance's own
    # model, and tells Subscriptions what happened to it (created, paid, voided, refunded). It adds no model, no route
    # and elevates nothing.
    'depends': ['liwan_subscriptions', 'liwan_finance'],
    'data': [
        'security/subscriptions_finance_groups.xml',
        'data/subscriptions_finance_cron.xml',
    ],
    'auto_install': True,
    'installable': True,
    'application': False,
}
