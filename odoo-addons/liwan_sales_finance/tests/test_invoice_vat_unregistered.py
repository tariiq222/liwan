# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An order confirmed while its establishment was registered for VAT is invoiced with its tax after it left the
registration: the invoice line keeps the tax of the order line it invoices, and no other."""
from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import FINANCE_MANAGER, SALES_AGENT, SalesFinanceCase
from .test_gateway_billing import GatewayBillingCase


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceVatUnregistered(SalesFinanceCase):

    def test_a_staff_order_confirmed_while_registered_is_invoiced_and_posted_with_its_tax(self):
        order = self.confirmed(lines=[self.line(self.item, 1)])
        self.fin.liwan_vat_registered = False
        self.assertEqual(order.order_line.tax_ids, self.vat)
        block = self.invoice_order(self.biller, order)['invoicing']
        invoice = self.env['account.move'].browse(block['invoices'][0]['id'])
        self.assertEqual((invoice.invoice_line_ids.tax_ids, invoice.amount_tax, invoice.amount_total), (self.vat, 13.04, 100.0))
        # Only the tax of the order line is kept.
        other = self.vat.copy({'name': 'Other VAT'})
        with self.assertRaises(ValidationError):
            invoice.invoice_line_ids.tax_ids = [Command.set(other.ids)]
        invoice.invalidate_recordset()
        # A finance manager whose Sales visibility hides the order still posts what the order sold.
        poster = self.member('vat_poster', self.fin, SALES_AGENT, FINANCE_MANAGER)
        posted = self.post_invoice(invoice.id, poster)
        self.assertEqual((posted['state'], posted['amount_tax'], posted['amount_total']), ('posted', 13.04, 100.0))

    def test_an_order_of_an_unregistered_establishment_is_invoiced_without_tax(self):
        self.fin.liwan_vat_registered = False
        order = self.confirmed(lines=[self.line(self.item, 1)])
        block = self.invoice_order(self.biller, order)['invoicing']
        invoice = self.env['account.move'].browse(block['invoices'][0]['id'])
        self.assertFalse(invoice.invoice_line_ids.tax_ids)
        with self.assertRaises(ValidationError):
            invoice.invoice_line_ids.tax_ids = [Command.set(self.vat.ids)]


@tagged('post_install', '-at_install', 'liwan')
class TestGatewayVatUnregistered(GatewayBillingCase):

    def test_a_payment_settled_after_the_deregistration_bills_its_deposit_with_the_order_tax(self):
        order = self.staff_order()
        transaction = self.start_checkout(order)
        self.confirm(order)
        self.fin.liwan_vat_registered = False
        transaction = self.settle(30.0, transaction.reference)
        self.assertTrue(transaction.is_post_processed)
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual(self.invoicing_of(block), [('down_payment', 30.0, 0.0, 'posted')])
        deposit = self.env['account.move'].browse(block['invoices'][0]['id'])
        self.assertEqual((deposit.invoice_line_ids.tax_ids, deposit.amount_tax), (self.vat, 3.91))
        self.assertEqual(block['amount_paid'], 30.0)
