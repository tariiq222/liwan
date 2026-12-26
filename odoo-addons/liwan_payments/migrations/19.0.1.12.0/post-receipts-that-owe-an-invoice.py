# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Hand the recorded receipts of online orders that still owe an invoice to the finishing cron.

Before this version nothing issued the invoice of a receipt whose order had none. A database with a company registered for VAT
gets "invoice when paid" on first, as registering does from this version. A paid order that was cancelled because its payment
could not be recorded within four days stays cancelled, with its money due back. An order the customer cancelled, which keeps money
that was never invoiced, gets the cause too: nothing invoices it yet, and staff see it. Running it again marks nothing twice.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['res.company'].search([('liwan_vat_registered', '=', True)])._liwan_invoice_once_registered()
    for order in env['sale.order'].search([
        ('liwan_payment_deadline', '!=', False), ('state', 'in', ('sale', 'cancel')),
        ('transaction_ids', 'any', [('state', '=', 'done'), ('is_post_processed', '=', True)]),
    ]):
        order._liwan_wait_untried()
