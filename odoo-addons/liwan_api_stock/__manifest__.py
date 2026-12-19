# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Company Warehouse',
    'summary': "liwan platform: every company, branches included, has exactly one stock warehouse",
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # A rank-5 bridge of `liwan_api` and stock `stock`. Stock creates a warehouse for the first company only, so a branch
    # (created through `res.company.create`) would have no warehouse and no receipt operation type; applications that
    # receive goods (purchasing) need one in every company. The bridge defines no model: it extends `res.company`.
    'depends': ['liwan_api', 'stock'],
    'auto_install': ['liwan_api', 'stock'],
    'data': [
        'security/stock_capability_groups.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
