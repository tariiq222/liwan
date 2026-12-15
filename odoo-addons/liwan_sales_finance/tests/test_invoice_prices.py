# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The invoice carries the order's product, taxes, discount, currency and customer, as finance's own product lines do."""
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from .common import FINANCE_ACCOUNTANT, INVOICES, SALES_AGENT, SalesFinanceCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan')
class TestInvoicePrices(SalesFinanceCase):

    def invoice_of(self, order, body=None):
        block = self.invoice_order(self.biller, order, body)['invoicing']
        return self.env['account.move'].browse(block['invoices'][0]['id'])

    def test_an_establishment_not_registered_for_vat_invoices_without_tax_and_finance_can_edit_it(self):
        self.fin.liwan_vat_registered = False
        order = self.confirmed(lines=[self.line(self.item, 2), self.line(self.item2, 1)])
        self.assertFalse(order.order_line.tax_ids)
        invoice = self.invoice_of(order)
        self.assertFalse(invoice.invoice_line_ids.tax_ids)
        self.assertEqual((invoice.amount_tax, invoice.amount_total), (0.0, 240.0))
        seen = self.api_as(self.finance_manager, 'GET', f'{INVOICES}/{invoice.id}')
        self.assertEqual(seen.status_code, 200, seen.text)
        lines = seen.json()['lines']
        self.assertEqual([line['taxes'] for line in lines], [[], []])
        self.assertTrue(all(line['product'] for line in lines))
        edited = self.api_as(self.finance_manager, 'PATCH', f'{INVOICES}/{invoice.id}', {
            'lines': [{'product_id': self.item.id, 'quantity': 3}, {'product_id': self.item2.id, 'quantity': 1, 'discount': 50}],
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual((edited.json()['amount_tax'], edited.json()['amount_total']), (0.0, 320.0))
        typed = self.api_as(self.finance_manager, 'PATCH', f'{INVOICES}/{invoice.id}', {
            'lines': [{'product_id': self.item.id, 'quantity': 1, 'tax_ids': [self.vat.id]}],
        })
        self.assertEqual((typed.status_code, typed.json()['field']), (422, 'lines[0].tax_ids'), typed.text)

    def test_a_registered_establishment_invoices_with_the_product_tax_included_in_the_price(self):
        order = self.confirmed(lines=[self.line(self.item, 2, discount=10)])
        invoice = self.invoice_of(order)
        self.assertEqual(invoice.invoice_line_ids.tax_ids, self.vat)
        self.assertEqual((invoice.amount_total, invoice.amount_untaxed, invoice.amount_tax), (180.0, 156.52, 23.48))
        seen = self.api_as(self.finance_manager, 'GET', f'{INVOICES}/{invoice.id}').json()
        self.assertEqual((seen['lines'][0]['product']['id'], seen['lines'][0]['discount'], seen['lines'][0]['taxes'][0]['id']), (self.item.id, 10.0, self.vat.id))

    def test_a_price_that_adds_the_tax_invoices_the_taxed_total(self):
        order = self.confirmed(lines=[self.line(self.taxed, 2)])
        self.assertEqual(order.amount_total, 230.0)
        invoice = self.invoice_of(order)
        self.assertEqual((invoice.amount_untaxed, invoice.amount_tax, invoice.amount_total), (200.0, 30.0, 230.0))
        half = self.confirmed(lines=[self.line(self.taxed, 2)])
        down = self.invoice_order(self.biller, half, {'method': 'percent', 'percent': 50})['invoicing']
        self.assertEqual((down['invoices'][0]['amount_total'], down['amount_to_invoice']), (115.0, 115.0))

    def test_a_foreign_currency_order_invoices_in_its_currency_and_follows_a_repriced_draft(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create({'currency_id': usd.id, 'name': '2026-01-01', 'rate': 0.25, 'company_id': self.fin.id})
        pricelist = self.env['product.pricelist'].create({'name': 'USD list', 'currency_id': usd.id})
        order = self.confirmed(lines=[self.line(self.item, 2)], pricelist_id=pricelist.id)
        self.assertEqual(order.currency_id, usd)
        block = self.invoice_order(self.biller, order)['invoicing']
        invoice = self.env['account.move'].browse(block['invoices'][0]['id'])
        self.assertEqual((invoice.currency_id, block['invoices'][0]['currency'], block['amount_drafted']), (usd, 'USD', 200.0))
        patched = self.api_as(self.finance_manager, 'PATCH', f'{INVOICES}/{invoice.id}', {'currency': 'SAR'})
        self.assertEqual(patched.status_code, 200, patched.text)
        after = self.shape(self.biller, order)['invoicing']
        # The draft is now 200 SAR, which is 50 USD at this rate; the order is in USD.
        self.assertEqual((after['invoices'][0]['currency'], after['amount_drafted'], after['amount_to_invoice']), ('SAR', 50.0, 150.0))

    def foreign_order(self, user=None, company=None):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create({
            'currency_id': usd.id, 'name': '2026-01-01', 'rate': 0.25, 'company_id': self.fin.id,
        })
        pricelist = self.env['product.pricelist'].create({
            'name': 'USD list', 'currency_id': usd.id, 'company_id': (company or self.fin).id,
        })
        return self.confirmed(user=user, company=company, lines=[self.line(self.item, 2)], pricelist_id=pricelist.id)

    def test_a_foreign_currency_order_is_refused_an_invoice_and_a_down_payment_while_multi_currency_is_off(self):
        order = self.foreign_order()
        self.env['liwan.finance.settings']._liwan_ensure(self.fin).module_multi_currency = False
        for body in (None, {'method': 'percent', 'percent': 50}, {'method': 'amount', 'amount': 20}):
            with self.subTest(body=body):
                refused = self.invoice_order(self.biller, order, body, expect=403)
                self.assertEqual(refused['code'], 'module_disabled')
        self.assertFalse(order.invoice_ids)

    def test_the_invoicing_hints_follow_the_multi_currency_switch_for_a_foreign_currency_order(self):
        foreign = self.foreign_order()
        local = self.confirmed()
        settings = self.env['liwan.finance.settings']._liwan_ensure(self.fin)
        for order in (foreign, local):
            block = self.shape(self.biller, order)['invoicing']
            self.assertEqual((block['can_invoice'], block['can_down_payment']), (True, True))
        settings.module_multi_currency = False
        block = self.shape(self.biller, foreign)['invoicing']
        self.assertEqual((block['can_invoice'], block['can_down_payment']), (False, False))
        block = self.shape(self.biller, local)['invoicing']
        self.assertEqual((block['can_invoice'], block['can_down_payment']), (True, True))
        settings.module_multi_currency = True
        block = self.shape(self.biller, foreign)['invoicing']
        self.assertEqual((block['can_invoice'], block['can_down_payment']), (True, True))

    def test_the_switch_of_the_orders_company_decides_when_the_working_company_is_its_parent(self):
        user = self.biller
        user.company_ids = [Command.link(self.fin_branch.id)]
        for role in (SALES_AGENT, FINANCE_ACCOUNTANT):
            self.env['liwan.access.assignment'].create({
                'user_id': user.id, 'role_id': self.env.ref(role).id, 'company_id': self.fin_branch.id,
            })
        settings = self.env['liwan.finance.settings']
        self.set_invoice_actor('any_biller')
        order = self.foreign_order(self.branch_biller, self.fin_branch)
        # The session works in the root company; the sales visibility fence hides the branch order from it, so the order is
        # handed to the service as a caller who reaches it would find it.
        service = self.env['liwan.sales.service'].with_user(user).with_context(
            allowed_company_ids=[self.fin.id, self.fin_branch.id],
        )
        self.assertEqual(service.env.company, self.fin)
        settings._liwan_ensure(self.fin).module_multi_currency = True
        settings._liwan_ensure(self.fin_branch).module_multi_currency = False
        with patch.object(type(service), '_liwan_order', lambda _service, _order_id: order), self.assertRaises(LiwanAccessRule) as refused:
            service._liwan_invoiceable(order.id, {'method': 'order'})
        self.assertEqual(refused.exception.code, 'module_disabled')
        settings._liwan_ensure(self.fin).module_multi_currency = False
        settings._liwan_ensure(self.fin_branch).module_multi_currency = True
        # The currency gate is passed: the next refusal, if any (the root session does not see the branch's sales journal), is another.
        with patch.object(type(service), '_liwan_order', lambda _service, _order_id: order), self.assertRaises(LiwanAccessRule) as next_refusal:
            service._liwan_invoiceable(order.id, {'method': 'order'})
        self.assertEqual(next_refusal.exception.code, 'no_journal')

    def test_a_company_currency_order_is_invoiced_while_multi_currency_is_off(self):
        self.env['liwan.finance.settings']._liwan_ensure(self.fin).module_multi_currency = False
        order = self.confirmed()
        self.assertEqual(order.currency_id, self.fin.currency_id)
        self.assertEqual(self.invoice_of(order).currency_id, self.fin.currency_id)

    def test_a_foreign_currency_order_is_invoiced_again_once_multi_currency_is_back_on(self):
        order = self.foreign_order()
        settings = self.env['liwan.finance.settings']._liwan_ensure(self.fin)
        settings.module_multi_currency = False
        self.invoice_order(self.biller, order, expect=403)
        settings.module_multi_currency = True
        self.assertEqual(self.invoice_of(order).currency_id, order.currency_id)

    def test_the_customer_of_the_invoice_is_the_invoice_address_of_the_order(self):
        order = self.confirmed()
        address = self.env['res.partner'].create({'name': 'Head office', 'parent_id': order.partner_id.id, 'type': 'invoice'})
        invoice = self.invoice_of(order)
        self.assertEqual(invoice.partner_id, address if order.partner_invoice_id == address else order.partner_invoice_id)

    def test_every_order_line_kind_a_quotation_holds_makes_a_clean_invoice(self):
        order = self.confirmed(lines=[
            Command.create({'display_type': 'line_section', 'name': 'Phase one'}),
            self.line(self.item, 1),
            Command.create({'display_type': 'line_note', 'name': 'A note'}),
        ])
        invoice = self.invoice_of(order)
        self.assertEqual(invoice.amount_total, 100.0)
        self.assertEqual(len(invoice.invoice_line_ids.filtered(lambda line: line.display_type == 'product')), 1)
