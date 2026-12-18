# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Expenses and Finance',
    'summary': 'liwan platform: approved expense claims and employee custody meet accounting through settings, entries and payments',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # The bridge between two applications (spec 2.1, rank 5): liwan_hr owns claims and custody up to approval, liwan_finance
    # the posting gate. The bridge adds the states after approval, the accounting mapping and the routes that post, pay,
    # issue, take back and close. It defines no model of its own and uses no sudo().
    'depends': ['liwan_hr', 'liwan_finance'],
    'data': [
        'security/ir.model.access.csv',
        'data/expense_finance_roles.xml',
    ],
    'auto_install': True,
    'installable': True,
    'application': False,
}
