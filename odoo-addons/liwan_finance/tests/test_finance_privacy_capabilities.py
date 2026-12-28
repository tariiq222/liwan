# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The privacy export and erase follow the caller's finance capabilities, whatever other applications let the ORM show."""
import io
from types import SimpleNamespace

import openpyxl

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanFinanceCase, company_values
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.privacy_hooks import (
    ANNOUNCEMENT,
    ANNOUNCEMENT_KEY,
    DOCUMENT_KEY,
    DRAFT_KEY,
    LINE_KEY,
    PAYMENT_KEY,
    STATEMENT_KEY,
    document_domain,
)

ADMIN = 'liwan_core.role_system_admin'
NAME = 'Zahra Trading Establishment'
ONLINE = 'Noura Contracting'
EMAIL = 'accounts@zahra.example.test'
REFERENCE = 'ZAHRA-1010101010'
REASON = 'caller_cannot_reach_all_records'
INVOICE_SHEET = 'Invoices and credit notes'
PAYMENT_SHEET = 'Payments'
ANNOUNCEMENT_SHEET = 'Paid invoice announcements'
REQUESTS = 'liwan.customers.privacy.request'
KEYS = (DOCUMENT_KEY, LINE_KEY, DRAFT_KEY, PAYMENT_KEY, STATEMENT_KEY)
SALES = {'sales.read': 'sales_team.group_sale_salesman'}
CRM = {
    'crm.leads.read': 'sales_team.group_sale_salesman',
    'crm.leads.work': 'sales_team.group_sale_salesman',
    'crm.leads.assign': 'sales_team.group_sale_salesman_all_leads',
}
PURCHASE = {'purchase.orders.read': 'purchase.group_purchase_user'}
READ = {key: 'account.group_account_readonly' for key in ('finance.invoices.read', 'finance.payments.read', 'finance.bank.read')}
MANAGE = {**READ, 'finance.invoices.manage': 'account.group_account_invoice'}
ACCOUNTS = {'finance.accounts.read': 'account.group_account_readonly'}


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePrivacyCapabilities(LiwanFinanceCase):
    """Every caller holds the system administrator role, which opens the privacy routes, and the capabilities named."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer = cls.party(NAME, '+966501230001')
        cls.customer.ref = REFERENCE
        cls.online = cls.party(ONLINE, '+966501230002')
        cls.assigned = cls.document('out_invoice', cls.customer, seller=cls.manager)
        cls.unassigned = cls.document('out_invoice', cls.customer)
        cls.bill = cls.document('in_invoice', cls.customer)
        # Paid as it is posted, so it is announced with the reference of the customer.
        cls.free = cls.document('out_invoice', cls.customer, seller=cls.manager, price=0)
        cls.draft = cls._draft_sale_invoice(cls.company, cls.customer)
        cls.draft.invoice_source_email = EMAIL
        cls.documents = cls.assigned | cls.unassigned | cls.bill | cls.free | cls.draft
        cls.online_invoice = cls.document('out_invoice', cls.online)
        cls.payment, cls.statement_line = cls.money(cls.company)

    @classmethod
    def party(cls, name, phone):
        """A customer of the company, so that a session of that company covers it."""
        party = cls.env['liwan.customers.service']._liwan_create({'name': name, 'phone': phone})
        party.company_id = cls.company
        return party

    @classmethod
    def money(cls, company):
        """``(payment, statement line)`` of the customer in ``company``."""
        bank = cls.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'bank')], limit=1)
        payment = cls.env['account.payment'].with_company(company).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': cls.customer.id, 'amount': 50,
            'date': '2026-10-18', 'journal_id': bank.id,
        })
        payment.action_post()
        return payment, cls.env['account.bank.statement.line'].with_company(company).create({
            'journal_id': bank.id, 'date': '2026-10-19', 'amount': 25, 'payment_ref': 'Transfer',
            'partner_id': cls.customer.id,
        })

    @classmethod
    def document(cls, move_type, partner, seller=None, price=1000):
        """A posted document whose salesperson is ``seller``, nobody by default."""
        move = cls.env['account.move'].with_company(cls.company).create({
            'move_type': move_type, 'partner_id': partner.id, 'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Consulting', 'quantity': 1, 'price_unit': price, 'tax_ids': []})],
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
            'key': f'{login}_role_{company.id}', 'name_ar': login, 'name_en': login, 'type': 'custom',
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

    def branch_records(self):
        """A branch of the company with a draft, a payment and a statement line of the customer."""
        branch = self.env['res.company'].create(company_values(
            'Privacy branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        # Stock loads the chart of a branch, with its journals, at the next flush.
        self.env.cr.flush()
        self._unlink_zatca(branch)
        draft = self._draft_sale_invoice(branch, self.customer)
        draft.invoice_source_email = EMAIL
        payment, statement_line = self.money(branch)
        self.assertEqual((draft | payment.move_id | statement_line.move_id).company_id, branch)
        return SimpleNamespace(company=branch, draft=draft, payment=payment, statement_line=statement_line)

    def member(self, login, groups):
        """A system administrator of each company of ``groups`` (``{company: the groups of the role there}``), working in
        the parent company."""
        companies = [company.id for company in groups]
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set(companies)],
        )
        self.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'role_id': role.id, 'company_id': company.id}
            for company, granted in groups.items() for role in (self.env.ref(ADMIN), self.role(login, granted, company))
        ])
        return user

    def service(self, user):
        return self.env['liwan.customers.privacy.service'].with_user(user)

    def over_companies(self, user, capability):
        """The service in a session of the parent company over every company of ``user``, as its route opens it."""
        service = self.service(user).with_context(
            allowed_company_ids=[self.company.id, *(user.company_ids - self.company).ids],
            liwan_capability_scope=(((capability,), 'all'),),
        )
        self.assertEqual(service.env.company, self.company)
        return service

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

    def stored(self, customer):
        """What an erase would change: the customer, its drafts and its announcements, and the erases logged for it."""
        self.env.flush_all()
        self.env.invalidate_all()
        of_customer = [('partner_id', '=', customer.id)]
        return (
            customer.read(['name', 'phone', 'ref', 'active']),
            self.env['account.move'].search([*of_customer, ('state', '=', 'draft')]).read(['partner_id', 'invoice_source_email']),
            self.env[ANNOUNCEMENT].search([('commercial_partner_id', '=', customer.id)]).read(['move_id', 'customer_external_ref']),
            self.env[REQUESTS].search([*of_customer, ('kind', '=', 'erase')]).ids,
        )

    def assert_erase_refused(self, service, customer, *keys):
        before = self.stored(customer)
        token = service._liwan_erase_preview(customer.id)['token']
        refusal = None
        # Not assertRaises: it rolls back to a savepoint, which would hide a write made before the refusal.
        try:
            service._liwan_erase(customer.id, token, customer.name, 'Request')
        except LiwanAccessRule as error:
            refusal = error
        self.assertTrue(refusal, 'the erase was not refused')
        self.assertEqual((refusal.status, refusal.code), (409, 'erase_incomplete'))
        refused = {item['key']: item['reason'] for item in refusal.details['incomplete'] if item['key'] in KEYS}
        self.assertEqual(refused, dict.fromkeys(keys, REASON))
        self.assertEqual(self.stored(customer), before)

    def assert_no_document(self, user, visible):
        """``user`` reads ``visible`` through the ORM, gets no finance record of the customer from the privacy requests and
        cannot erase the customer."""
        self.assertTrue(visible.with_user(user).has_access('read'), 'the case needs a document the ORM shows')
        service = self.service(user)
        self.assertEqual(self.exported(service, self.customer), (set(), set(), dict.fromkeys(KEYS, REASON)))
        self.assertEqual(self.reached(service, self.customer), dict.fromkeys(KEYS, (0, False)))
        self.assert_erase_refused(service, self.customer, *KEYS)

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
        before = self.stored(self.online)
        erase = self.api('POST', f'{privacy}/erase', {
            'token': preview.json()['token'], 'confirmation': ONLINE, 'reason': 'Request',
        })
        self.assertEqual((erase.status_code, erase.json()['code']), (409, 'erase_incomplete'), erase.text)
        self.assertEqual(self.stored(self.online), before)

    def test_a_crm_manager_gets_no_customer_invoice(self):
        self.assert_no_document(self.caller('privacy_crm', CRM), self.assigned | self.unassigned)

    def test_a_purchase_reader_gets_no_vendor_bill(self):
        self.assert_no_document(self.caller('privacy_purchase', PURCHASE), self.bill)

    def test_a_reader_of_the_accounts_alone_gets_no_document_payment_or_statement_line(self):
        user = self.caller('privacy_accounts', ACCOUNTS)
        self.assertTrue(self.payment.with_user(user).has_access('read'))
        self.assertTrue(self.statement_line.with_user(user).has_access('read'))
        self.assert_no_document(user, self.documents)

    def test_each_finance_capability_opens_its_own_records_only(self):
        opened = {
            'finance.invoices.read': (set(self.documents.ids), set(), {DOCUMENT_KEY, LINE_KEY, DRAFT_KEY}),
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

    def test_a_reader_of_invoices_without_payments_gets_a_file_that_says_so(self):
        """The announcements are opened by the privacy capability, so they are listed whatever the finance rights."""
        service = self.service(self.caller('privacy_invoices', {'finance.invoices.read': READ['finance.invoices.read']}))
        content, _filename, logged = service._liwan_export(self.customer.id, 'Access request')
        invoices, payments, missing = self.read_export(content)
        self.assertEqual((invoices, payments), (set(self.documents.ids), set()))
        self.assertEqual(missing, {PAYMENT_KEY: REASON, STATEMENT_KEY: REASON})
        rows = list(openpyxl.load_workbook(io.BytesIO(content))[ANNOUNCEMENT_SHEET].values)[1:]
        self.assertEqual([(row[1], row[3]) for row in rows], [(self.free.id, REFERENCE)])
        self.assertEqual(logged.counts[ANNOUNCEMENT_KEY], 1)
        self.assertNotIn(ANNOUNCEMENT_KEY, logged.counts['incomplete'])

    def test_a_capability_in_one_company_opens_no_record_of_another(self):
        branch = self.branch_records()
        user = self.member('privacy_companies', {self.company: READ, branch.company: ACCOUNTS})
        service = self.over_companies(user, 'customers.privacy.export')
        # The ORM shows the records of both companies.
        for record in (self.draft, branch.draft, branch.payment, branch.statement_line):
            self.assertTrue(record.with_env(service.env).has_access('read'))
        self.assertEqual(
            self.exported(service, self.customer),
            (set(self.documents.ids), {self.payment.id}, dict.fromkeys(KEYS, REASON)),
        )
        service = self.over_companies(user, 'customers.erase')
        in_company = [*document_domain(self.customer), ('company_id', '=', self.company.id)]
        self.assertEqual(self.reached(service, self.customer), {
            DOCUMENT_KEY: (self.env['account.move'].search_count(in_company), False),
            LINE_KEY: (self.env['account.move.line'].search_count(in_company), False),
            DRAFT_KEY: (1, False), PAYMENT_KEY: (1, False), STATEMENT_KEY: (1, False),
        })
        self.assert_erase_refused(service, self.customer, *KEYS)

    def test_an_erase_needs_the_right_to_change_drafts_in_the_company_of_each_draft(self):
        """The session is in the parent company each time: its right decides about its own drafts only."""
        branch = self.branch_records()
        for login, groups in (
            ('privacy_drafts_parent', {self.company: MANAGE, branch.company: READ}),
            ('privacy_drafts_branch', {self.company: READ, branch.company: MANAGE}),
        ):
            with self.subTest(login):
                service = self.over_companies(self.member(login, groups), 'customers.erase')
                self.assertTrue(all(complete for _count, complete in self.reached(service, self.customer).values()))
                self.assert_erase_refused(service, self.customer, DRAFT_KEY)

    def test_an_erase_clears_the_drafts_of_every_company_where_the_caller_may_change_them(self):
        branch = self.branch_records()
        user = self.member('privacy_drafts_both', {self.company: MANAGE, branch.company: MANAGE})
        service = self.over_companies(user, 'customers.erase')
        drafts = self.draft | branch.draft
        self.assertEqual(drafts.mapped('invoice_source_email'), [EMAIL, EMAIL])
        token = service._liwan_erase_preview(self.customer.id)['token']
        logged, counts = service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual((logged.kind, counts[DRAFT_KEY], counts[ANNOUNCEMENT_KEY]), ('erase', 2, 1))
        _customer, stored_drafts, announcements, requests = self.stored(self.customer)
        self.assertEqual({row['id']: row['invoice_source_email'] for row in stored_drafts}, dict.fromkeys(drafts.ids, False))
        self.assertEqual((announcements, requests), ([], logged.ids))
