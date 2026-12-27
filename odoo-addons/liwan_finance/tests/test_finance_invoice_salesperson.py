# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The salesperson of an invoice made in Finance is its maker: the owner of the customer gets no access through it."""
from odoo import Command
from odoo.tests import new_test_user, tagged

from .write_common import INVOICES, LiwanFinanceWriteCase

OWNER_LOGIN = 'invoice_customer_owner'
OWNER_PASSWORD = 'invoice_customer_owner_pass_123'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoiceSalesperson(LiwanFinanceWriteCase):

    def test_the_owner_of_a_customer_reaches_no_invoice_made_for_it_or_its_contact(self):
        # The stock salesman group, which ``sales.read`` implies, opens the invoices of their salesperson.
        owner = new_test_user(
            self.env, login=OWNER_LOGIN, password=OWNER_PASSWORD, name='Customer owner', company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)], groups='liwan_core.group_employee,sales_team.group_sale_salesman',
        )
        self.partner.user_id = owner
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': self.partner.id, 'liwan_party': True})
        self.assertEqual(contact.user_id, owner)
        invoices = self.env['account.move'].browse([
            self.posted_invoice(self.invoice_body(partner_id=partner.id))['id'] for partner in (self.partner, contact)
        ])
        self.authenticate(OWNER_LOGIN, OWNER_PASSWORD)
        for invoice in invoices:
            with self.subTest(partner=invoice.partner_id.name):
                self.assertEqual((invoice.state, invoice.invoice_user_id), ('posted', self.manager))
                self.assertFalse(invoice.with_user(owner).has_access('read'))
                response = self.api('GET', f'{INVOICES}/{invoice.id}')
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
