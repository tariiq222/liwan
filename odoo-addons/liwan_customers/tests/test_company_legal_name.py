# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_customers.tests.common import CUSTOMERS, CustomersCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

ROUTE = '/api/v1/admin/company'
NAME = 'liwan_legal_name'
LEGAL_NAME = 'شركة الإرادة للتجارة المحدودة'


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyLegalName(CustomersCase):
    """The legal name on the company profile, one value with the company's partner."""

    def extension(self):
        response = self.api('GET', ROUTE)
        self.assertEqual(response.status_code, 200, response.text)
        return next(item for item in response.json()['extensions'] if item['name'] == NAME)

    def test_the_administrator_reads_and_edits_it_on_the_profile(self):
        for login, company in (('wc_root_admin', self.root_company), ('mb_a_admin', self.branch_a)):
            with self.subTest(login=login):
                self.sign_in(login)
                self.assertFalse(self.extension()['value'])
                response = self.api('PATCH', ROUTE, {NAME: LEGAL_NAME})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual((self.extension()['value'], self.extension()['section']), (LEGAL_NAME, 'identity'))
                self.env.invalidate_all()
                self.assertEqual((company.liwan_legal_name, company.partner_id.liwan_legal_name), (LEGAL_NAME, LEGAL_NAME))
                self.assertEqual(self.api('PATCH', ROUTE, {NAME: None}).status_code, 200)
                self.assertFalse(self.extension()['value'])

    def test_too_long_a_name_and_a_reader_without_the_right_are_refused(self):
        self.sign_in('wc_root_admin')
        response = self.api('PATCH', ROUTE, {NAME: 'x' * 256})
        self.assertEqual((response.status_code, response.json()['field']), (422, NAME))
        self.sign_in('cu_nobody')
        self.assertEqual(self.api('PATCH', ROUTE, {NAME: LEGAL_NAME}).status_code, 403)
        self.env.invalidate_all()
        self.assertFalse(self.root_company.liwan_legal_name)

    def test_its_label_is_arabic(self):
        labels = self.env['res.company'].fields_get([NAME], ['string'])
        self.assertEqual(labels[NAME]['string'], 'Legal name')
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module'].search([('name', '=', 'liwan_customers')])._update_translations(['ar_001'])
        labels = self.env['res.company'].with_context(lang='ar_001').fields_get([NAME], ['string'])
        self.assertEqual(labels[NAME]['string'], 'الاسم النظامي')


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestTeamAccountIsNoCustomer(CustomersCase):
    """The contact of the vendor's team account is out of reach of the customer routes, the privacy erase included."""

    def test_no_customer_route_changes_or_erases_the_contact(self):
        tenant = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        contact = tenant._liwan_ensure_support_account('Vendor team', 'team@vendor.example').partner_id
        before = contact.read(['name', 'email', 'phone', 'active', 'liwan_party', 'write_date'])
        self.sign_in('wc_root_admin')
        for method, tail, body in (
            ('PATCH', '', {'name': 'Changed'}), ('POST', '/archive', {}), ('POST', '/restore', {}),
            ('POST', '/privacy/erase-preview', {}),
            ('POST', '/privacy/erase', {'token': 'x', 'confirmation': contact.name, 'reason': 'x'}),
            ('POST', '/privacy/export', {}),
        ):
            with self.subTest(method=method, tail=tail):
                self.assertIn(self.api(method, f'{CUSTOMERS}/{contact.id}{tail}', body).status_code, (403, 404, 422))
        self.assertEqual(self.env['liwan.customers.service']._liwan_adopt(contact)[0], contact.browse())
        self.env.invalidate_all()
        self.assertEqual(contact.read(['name', 'email', 'phone', 'active', 'liwan_party', 'write_date']), before)
