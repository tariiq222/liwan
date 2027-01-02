# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan payments notifications',
    'summary': 'liwan platform: mails the customer the invoice of an online payment and the credit notes of its refund and unpaid part, and tells the team when it cannot',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # A bridge (rank 5) between two shared services: liwan_payments and liwan_notify share rank 3 and may not
    # depend on each other, so the mail of an online order's invoices and credit notes lives here and installs with both.
    'depends': ['liwan_payments', 'liwan_notify'],
    'auto_install': True,
    'data': ['data/invoice_mail.xml'],
    'installable': True,
    'application': False,
}
