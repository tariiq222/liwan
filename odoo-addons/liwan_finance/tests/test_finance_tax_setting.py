# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Switching the establishment's tax off and back on keeps its sale tax list usable.

The company tax setting (``PATCH /api/v1/admin/company/tax``, the root's ``liwan_vat_registered``) is one switch:
with it on, tax is computed, shown and invoiced; with it off, no tax appears. Switching it on over an empty sale
tax list would report tax enabled while no product line could carry a tax, so the enable refuses that state.
"""
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import SAUDI_VAT
from .write_common import PASSWORD, LiwanFinanceWriteCase

TAX_ROUTE = '/api/v1/admin/company/tax'
TAX_ADMIN_LOGIN = 'finance_tax_admin'
STANDARD_VAT = 15


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceTaxSetting(LiwanFinanceWriteCase):
    """The one tax choice of an establishment with the Saudi chart, switched off and on again."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({'vat': SAUDI_VAT, 'liwan_vat_registered': False})
        # The VAT right is a system permission no custom role may hold: the tax setting's own holder is the
        # administrator role, assigned here rather than a custom one.
        cls.tax_admin = new_test_user(
            cls.env, login=TAX_ADMIN_LOGIN, password=PASSWORD, name=TAX_ADMIN_LOGIN,
            groups='liwan_core.group_employee', company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.tax_admin.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id,
            'company_id': cls.company.id,
        })

    def setUp(self):
        super().setUp()
        self.authenticate(TAX_ADMIN_LOGIN, PASSWORD)

    def set_registered(self, registered):
        return self.api('PATCH', TAX_ROUTE, json={'registered': registered})

    def enable(self):
        response = self.set_registered(True)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def sale_taxes(self):
        return self.env['account.tax'].search([('company_id', '=', self.company.id), ('type_tax_use', '=', 'sale')])

    def assert_sale_tax_list_usable(self):
        self.assertTrue(self.sale_taxes(), 'the establishment has no active sale tax')
        self.assertIn(self.sale_vat, self.sale_taxes())

    def empty_the_sale_tax_list(self):
        """The archive the finance tax list allows: every sale tax of the company goes dormant."""
        self.sale_taxes().write({'active': False})
        self.assertFalse(self.sale_taxes())

    def product_invoice(self):
        """A draft customer invoice whose line names a product, as a screen or a route would build it."""
        product = self.env['product.template'].create({
            'name': 'Taxed service', 'type': 'service', 'list_price': 100.0, 'company_id': self.company.id,
            'liwan_product': True, 'taxes_id': [Command.set(self.sale_vat.ids)],
        })
        return self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({
                'product_id': product.product_variant_id.id, 'quantity': 1, 'price_unit': 100,
            })],
        })

    def assert_invoice_carries_the_standard_tax(self):
        invoice = self.product_invoice()
        self.assertEqual(invoice.invoice_line_ids.tax_ids, self.sale_vat)
        self.assertEqual(
            (invoice.amount_untaxed, invoice.amount_tax, invoice.amount_total), (100, STANDARD_VAT, 115),
        )

    def test_a_first_enable_leaves_a_usable_sale_tax_list(self):
        body = self.enable()
        self.assertTrue(body['registered'])
        self.assert_sale_tax_list_usable()
        self.assert_invoice_carries_the_standard_tax()

    def test_switching_tax_off_and_back_on_keeps_the_sale_tax_list_usable(self):
        self.enable()
        disabled = self.set_registered(False)
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertFalse(disabled.json()['registered'])
        self.assert_sale_tax_list_usable()
        self.assertTrue(self.enable()['registered'])
        self.assert_sale_tax_list_usable()
        self.assert_invoice_carries_the_standard_tax()

    def test_switching_tax_on_over_an_empty_sale_tax_list_is_refused_and_writes_nothing(self):
        self.enable()
        self.set_registered(False)
        self.empty_the_sale_tax_list()
        response = self.set_registered(True)
        self.assertEqual(
            (response.status_code, response.json().get('code'), response.json().get('field')),
            (422, 'invalid', 'registered'), response.text,
        )
        self.assertIn('sale tax', response.json()['message'])
        self.env.invalidate_all()
        self.assertFalse(self.company.liwan_vat_registered)
        self.assertFalse(self.sale_taxes())
