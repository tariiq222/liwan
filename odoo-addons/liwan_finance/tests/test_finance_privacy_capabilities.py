# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The privacy export and erase follow the caller's finance capabilities, whatever other applications let the ORM show."""
import io

import openpyxl

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanFinanceCase, company_values
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.privacy_hooks import (
    DOCUMENT_KEY,
    DRAFT_KEY,
    LINE_KEY,
    PAYMENT_KEY,
    STATEMENT_KEY,
)

ADMIN = 'liwan_core.role_system_admin'
MANAGER = 'liwan_finance.role_finance_manager'
NAME = 'Zahra Trading Establishment'
ONLINE = 'Noura Contracting'
REASON = 'caller_cannot_reach_all_records'
INVOICE_SHEET = 'Invoices and credit notes'
PAYMENT_SHEET = 'Payments'
KEYS = (DOCUMENT_KEY, LINE_KEY, DRAFT_KEY, PAYMENT_KEY, STATEMENT_KEY)
SALES = {'sales.read': 'sales_team.group_sale_salesman'}
CRM = {
    'crm.leads.read': 'sales_team.group_sale_salesman',
    'crm.leads.work': 'sales_team.group_sale_salesman',
    'crm.leads.assign': 'sales_team.group_sale_salesman_all_leads',
}
PURCHASE = {'purchase.orders.read': 'purchase.group_purchase_user'}


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePrivacyCapabilities(LiwanFinanceCase):
    """Every caller holds the system administrator role, which opens the privacy routes, and the capabilities named."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer = cls.party(NAME, '+966501230001')
        cls.online = cls.party(ONLINE, '+966501230002')
        cls.assigned = cls.document('out_invoice', cls.customer, seller=cls.manager)
        cls.unassigned = cls.document('out_invoice', cls.customer)
        cls.bill = cls.document('in_invoice', cls.customer)
        cls.draft = cls._draft_sale_invoice(cls.company, cls.customer)
        cls.online_invoice = cls.document('out_invoice', cls.online)
        cls.bank = cls.env['account.journal'].search([('company_id', '=', cls.company.id), ('type', '=', 'bank')], limit=1)
        cls.payment = cls.env['account.payment'].with_company(cls.company).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': cls.customer.id, 'amount': 50,
            'date': '2026-10-18', 'journal_id': cls.bank.id,
        })
        cls.payment.action_post()
        cls.env['account.bank.statement.line'].with_company(cls.company).create({
            'journal_id': cls.bank.id, 'date': '2026-10-19', 'amount': 25, 'payment_ref': 'Transfer',
            'partner_id': cls.customer.id,
        })

    @classmethod
    def party(cls, name, phone):
        """A customer of the company, so that a session of that company covers it."""
        party = cls.env['liwan.customers.service']._liwan_create({'name': name, 'phone': phone})
        party.company_id = cls.company
        return party

    @classmethod
    def document(cls, move_type, partner, seller=None):
        """A posted document whose salesperson is ``seller``, nobody by default."""
        move = cls.env['account.move'].with_company(cls.company).create({
            'move_type': move_type, 'partner_id': partner.id, 'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Consulting', 'quantity': 1, 'price_unit': 1000, 'tax_ids': []})],
        })
        move.invoice_user_id = seller
        move.action_post()
        return move

    def role(self, login, groups, company):
        """A custom role with the permissions of ``groups`` (``{key: the stock group it implies}``). In a database without
        the application that owns a key, a test permission that implies the same group stands for it."""
        permissions = self.env['liwan.access.permission']
        for key, group in groups.items():
            permission = permissions.search([('key', '=', key)])
            if not permission:
                if not self.env.ref(group, raise_if_not_found=False):
                    self.skipTest(f'{group} is not installed in this database')
                permission = permissions.create({
                    'key': f'finance_privacy_test.{key}', 'name_ar': 'اختبار', 'name_en': 'Test',
                    'domain': 'finance_privacy_test', 'resource': key, 'action': 'read', 'description_ar': 'اختبار',
                    'group_xmlid': group,
                })
            permissions |= permission
        return self.env['liwan.access.role'].with_company(company).create({
            'key': f'{login}_role', 'name_ar': login, 'name_en': login, 'type': 'custom',
            'permission_ids': [Command.set(permissions.ids)],
        })

    def caller(self, login, groups):
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set(self.company.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': role.id, 'company_id': self.company.id}
            for role in (self.env.ref(ADMIN), self.role(login, groups, self.company))
        ])
        return user

    def service(self, user):
        return self.env['liwan.customers.privacy.service'].with_user(user)

    def exported(self, service, customer):
        """``(invoice ids, payment ids, {finance key: reason} of the "Not included" sheet)`` of an export."""
        return self.read_export(service._liwan_export(customer.id, 'Access request')[0])

    def read_export(self, content):
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        invoices, payments = ({row[0] for row in list(workbook[title].values)[1:]} for title in (INVOICE_SHEET, PAYMENT_SHEET))
        missing = list(workbook['Not included'].values)[1:] if 'Not included' in workbook.sheetnames else []
        return invoices, payments, {key: reason for key, _owner, reason in missing if key in KEYS}

    def reached(self, service, customer):
        """``{finance key: (count, complete)}`` of the erase preview."""
        items = service._liwan_erase_preview(customer.id)['items']
        return {item['key']: (item['count'], item['complete']) for item in items if item['key'] in KEYS}

    def assert_erase_refused(self, service, customer, *keys):
        name = customer.name
        token = service._liwan_erase_preview(customer.id)['token']
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(customer.id, token, name, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        refused = {item['key']: item['reason'] for item in caught.exception.details['incomplete'] if item['key'] in KEYS}
        self.assertEqual(refused, dict.fromkeys(keys, REASON))
        self.env.invalidate_all()
        self.assertEqual(customer.name, name)

    def assert_no_document(self, user, visible):
        """``user`` reads ``visible`` through the ORM, and gets no document of the customer from the privacy requests."""
        self.assertTrue(visible.with_user(user).has_access('read'), 'the case needs a document the ORM shows')
        service = self.service(user)
        invoices, _payments, missing = self.exported(service, self.customer)
        self.assertEqual(invoices, set())
        self.assertEqual({missing.get(key) for key in (DOCUMENT_KEY, LINE_KEY, DRAFT_KEY)}, {REASON})
        reached = self.reached(service, self.customer)
        self.assertEqual({reached[key] for key in (DOCUMENT_KEY, LINE_KEY, DRAFT_KEY)}, {(0, False)})

    def test_a_sales_reader_gets_no_invoice_without_a_salesperson(self):
        user = self.caller('privacy_sales', SALES)
        self.assert_no_document(user, self.unassigned)
        service = self.service(user)
        self.assertTrue(self.online_invoice.with_user(user).has_access('read'))
        self.assertEqual(
            self.exported(service, self.online), (set(), set(), {DOCUMENT_KEY: REASON, LINE_KEY: REASON}),
        )
        self.assert_erase_refused(service, self.online, DOCUMENT_KEY, LINE_KEY)

    def test_the_routes_refuse_a_sales_reader_the_same_way(self):
        user = self.caller('privacy_sales_route', SALES)
        self.authenticate(user.login, f'{user.login}_pass_123')
        privacy = f'/api/v1/customers/{self.online.id}/privacy'
        export = self.url_open(f'{privacy}/export', json={'reason': 'Access request'}, method='POST')
        self.assertEqual(export.status_code, 200, export.text)
        self.assertEqual(self.read_export(export.content), (set(), set(), {DOCUMENT_KEY: REASON, LINE_KEY: REASON}))
        preview = self.api('POST', f'{privacy}/erase-preview')
        self.assertEqual(preview.status_code, 200, preview.text)
        erase = self.api('POST', f'{privacy}/erase', {
            'token': preview.json()['token'], 'confirmation': ONLINE, 'reason': 'Request',
        })
        self.assertEqual((erase.status_code, erase.json()['code']), (409, 'erase_incomplete'), erase.text)
        self.env.invalidate_all()
        self.assertEqual(self.online.name, ONLINE)

    def test_a_crm_manager_gets_no_customer_invoice(self):
        self.assert_no_document(self.caller('privacy_crm', CRM), self.assigned | self.unassigned)

    def test_a_purchase_reader_gets_no_vendor_bill(self):
        self.assert_no_document(self.caller('privacy_purchase', PURCHASE), self.bill)

    def test_a_reader_of_the_accounts_alone_gets_no_document_payment_or_statement_line(self):
        user = self.caller('privacy_accounts', {'finance.accounts.read': 'account.group_account_readonly'})
        self.assert_no_document(user, self.assigned | self.unassigned | self.bill | self.draft)
        self.assertTrue(self.payment.with_user(user).has_access('read'))
        service = self.service(user)
        self.assertEqual(self.exported(service, self.customer), (set(), set(), dict.fromkeys(KEYS, REASON)))
        self.assert_erase_refused(service, self.customer, *KEYS)

    def test_each_finance_capability_opens_its_own_records_only(self):
        documents = (self.assigned | self.unassigned | self.bill | self.draft).ids
        opened = {
            'finance.invoices.read': (set(documents), set(), {DOCUMENT_KEY, LINE_KEY, DRAFT_KEY}),
            'finance.payments.read': (set(), {self.payment.id}, {PAYMENT_KEY}),
            'finance.bank.read': (set(), set(), {STATEMENT_KEY}),
        }
        for number, (capability, (invoices, payments, reached)) in enumerate(opened.items()):
            with self.subTest(capability=capability):
                service = self.service(self.caller(
                    f'privacy_single_{number}', {capability: 'account.group_account_readonly'},
                ))
                closed = [key for key in KEYS if key not in reached]
                self.assertEqual(self.exported(service, self.customer), (invoices, payments, dict.fromkeys(closed, REASON)))
                self.assertEqual({key for key, (_count, complete) in self.reached(service, self.customer).items() if complete}, reached)
                self.assert_erase_refused(service, self.customer, *closed)

    def test_a_capability_in_one_company_opens_no_document_of_another(self):
        branch = self.env['res.company'].create(company_values(
            'Privacy branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        # A new branch has no default receivable account of its own: it books on the one of its parent's chart.
        self.online.with_company(branch).property_account_receivable_id = self.online_invoice.line_ids.account_id.filtered(
            lambda account: account.account_type == 'asset_receivable',
        )
        in_branch = self.env['account.move'].with_company(branch).create({
            'move_type': 'out_invoice', 'partner_id': self.online.id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Branch', 'quantity': 1, 'price_unit': 100, 'tax_ids': []})],
        })
        companies = self.company | branch
        user = new_test_user(
            self.env, login='privacy_companies', password='privacy_companies_pass_123', name='privacy_companies',
            groups='liwan_core.group_employee', company_id=self.company.id, company_ids=[Command.set(companies.ids)],
        )
        accounts = self.role(user.login, {'finance.accounts.read': 'account.group_account_readonly'}, branch)
        self.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'role_id': role.id, 'company_id': company.id}
            for role, company in (
                (self.env.ref(ADMIN), self.company), (self.env.ref(MANAGER), self.company),
                (self.env.ref(ADMIN), branch), (accounts, branch),
            )
        ])
        # Both companies are in the session, as on the route, and the ORM shows the document of each.
        service = self.service(user).with_context(
            allowed_company_ids=companies.ids, liwan_capability_scope=((('customers.privacy.export',), 'all'),),
        )
        documents = service.env['account.move'].browse((self.online_invoice | in_branch).ids)
        self.assertTrue(documents.has_access('read'))
        invoices, _payments, missing = self.exported(service, self.online)
        self.assertEqual(invoices, {self.online_invoice.id})
        self.assertEqual(missing, dict.fromkeys((DOCUMENT_KEY, LINE_KEY, DRAFT_KEY), REASON))
        self.assertEqual(self.reached(service, self.online)[DOCUMENT_KEY], (1, False))
