# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Inventory and Finance',
    'summary': 'liwan platform: how stock is valued (periodic or real time, the cost method) and the stock closing of the books',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # The bridge between two applications (spec 2.1, rank 5): installed by Odoo as soon as liwan_inventory and liwan_finance
    # are both installed. liwan_inventory owns the stock and its settings, liwan_finance the entries and the posting gate;
    # stock `stock_account` owns the valuation fields and the closing entry. The bridge owns the two settings `valuation`
    # and `cost_method` (stored on the root company, copied to every branch and every category), the posting kinds of the
    # stock entries, the pin of the stock closing to LiwanOS's own route and the stock-closing blocker of the year-end.
    # It adds no model and no stored field.
    'depends': ['liwan_inventory', 'liwan_finance', 'stock_account'],
    'auto_install': ['liwan_inventory', 'liwan_finance'],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
