# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Inventory and Sales',
    'summary': 'liwan platform: the delivery of a confirmed sale out of stock, and the settings that turn it on',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # The bridge between two applications (spec 2.1, rank 5): installed by Odoo as soon as liwan_inventory and liwan_sales
    # are both installed. liwan_sales owns the order and liwan_inventory the stock engine; the bridge owns the two Sales
    # settings that decide whether confirming an order creates its delivery and how goods are invoiced, and the switch
    # between those modes. It adds no model and depends on no accounting addon.
    'depends': ['liwan_inventory', 'liwan_sales'],
    'auto_install': True,
    'installable': True,
    'application': False,
}
