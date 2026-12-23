# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Sales and Subscriptions',
    'summary': 'liwan platform: an accepted quotation with subscription terms opens the subscription it sells',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # The bridge between two applications (spec 2.1, rank 5), installed as soon as both are. It owns the subscription terms
    # of a quotation, the subscription its confirmation opens, the payments that prepay it and the routes that show both.
    'depends': ['liwan_sales', 'liwan_subscriptions'],
    'data': ['report/saleorder_document.xml'],
    'auto_install': True,
    'installable': True,
    'application': False,
}
