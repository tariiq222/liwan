# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Saving a quotation with the customer it already has derives nothing from that customer again."""
from odoo.tests import tagged

from .payment_common import ORDERS, TOTAL, SalesPaymentsCase


@tagged('post_install', '-at_install', 'liwan')
class TestUnchangedCustomer(SalesPaymentsCase):

    def terms(self, order):
        order.invalidate_recordset()
        return [order[name] for name in (
            'partner_id', 'partner_invoice_id', 'partner_shipping_id', 'pricelist_id', 'payment_term_id', 'fiscal_position_id',
            'user_id', 'amount_total',
        )]

    def moved_contact(self):
        """A contact of a customer, that customer and the one the contact moves to."""
        service = self.env['liwan.customers.service']
        old, new = (service._liwan_create({'name': name, 'is_company': True}) for name in ('Former customer', 'Next customer'))
        contact = service._liwan_create({'name': 'Moving contact', 'parent_id': old.id})
        contact.property_product_pricelist = self.sar_pricelist
        return contact, old, new

    def test_saving_the_same_customer_keeps_the_addresses_and_terms(self):
        billed = self.party('Billed company')
        order = self.quotation(partner_id=self.buyer.id, partner_invoice_id=billed.id, partner_shipping_id=billed.id)
        self.buyer.property_payment_term_id = self.env['account.payment.term'].create({'name': 'Later terms'})
        self.buyer.property_account_position_id = self.env['account.fiscal.position'].create({'name': 'Later position'})
        self.buyer.property_product_pricelist = self.env['product.pricelist'].create({'name': 'Later prices'})
        before = self.terms(order)
        saved = self.patch_order(self.agent, order.id, {'customer_id': self.buyer.id, 'terms': 'Edited'})
        self.assertEqual((saved['customer']['id'], self.terms(order)), (self.buyer.id, before))
        self.assertIn('Edited', order.note)

    def test_another_customer_is_still_written(self):
        order = self.quotation(partner_id=self.buyer.id)
        other = self.party('Another customer')
        self.patch_order(self.agent, order.id, {'customer_id': other.id})
        self.assertEqual((order.partner_id, order.partner_invoice_id), (other, other))

    def test_a_paid_draft_whose_contact_moved_stays_with_the_former_customer_when_saved(self):
        contact, old, new = self.moved_contact()
        order = self.payable('full', partner_id=contact.id)
        self.act(self.agent, order.id, 'reopen')
        self.pay(order, TOTAL)
        self.assertEqual(order.state, 'draft')
        contact.write({'parent_id': new.id})
        before = self.terms(order)
        self.assertEqual(before[:3], [old] * 3)
        body = self.api_as(self.agent, 'GET', f'{ORDERS}/{order.id}').json()
        self.assertEqual(body['customer']['id'], old.id)
        self.patch_order(self.agent, order.id, {'customer_id': body['customer']['id'], 'terms': 'Edited'})
        self.assertEqual(self.terms(order), before)

    def test_the_public_page_of_a_moved_contact_names_the_former_customer(self):
        contact, old, new = self.moved_contact()
        order = self.payable('full', partner_id=contact.id)
        token = order.access_token
        self.assertEqual(self.public(order).json()['customer_name'], contact.name)
        contact.write({'parent_id': new.id})
        page = self.public(order, token=token)
        self.assertEqual((page.status_code, page.json()['customer_name']), (200, old.name), page.text)
        for name in (contact.name, new.name):
            self.assertNotIn(name, page.text)
