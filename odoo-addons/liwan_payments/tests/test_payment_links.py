# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import PAYMOB_CREDENTIALS, LiwanPayerCase, branch_values, company_values
from odoo.addons.liwan_payments.controllers.links import PaymentLinkController

LINKS = '/api/v1/payments/links'
LINKS_MANAGE = 'payments.links.manage'
INVOICES_READ = 'finance.invoices.read'
SALES_READ = 'sales.read'
SYSTEM_ADMIN = 'access.roles.manage'
SETTINGS_MANAGE = 'payments.settings.manage'


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentLinks(LiwanPayerCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A link needs the finance capability to read invoices in the invoice's company.
        cls.invoice_access = cls.grant(cls.admin, 'links_invoices', INVOICES_READ)
        cls.sales_role = cls.role('links_sales_reader', SALES_READ)

    def create_link(self, invoice_id, **extra):
        return self.api('POST', LINKS, json={'invoice_id': invoice_id, **extra})

    def sign_in(self, login, *capabilities):
        """Sign in a new user who holds exactly ``capabilities`` in the current company."""
        password = f'{login}_pass_123'
        user = new_test_user(self.env, login=login, password=password, groups='liwan_core.group_employee')
        self.grant(user, login, *capabilities)
        self.authenticate(login, password)
        return user

    def unassigned_invoice(self, **values):
        """An invoice without a salesperson, which stock lets every salesman read, and no link made for it yet."""
        invoice = self.customer_invoice(**values)
        invoice.write({'invoice_user_id': False, 'access_token': False})
        return invoice

    def branch_invoice(self):
        """A new branch and a draft invoice of it, without a salesperson."""
        branch = self.env['res.company'].create(branch_values('Links company B', self.env.company))
        return branch, self.draft_invoice_of(branch)

    def draft_invoice_of(self, company):
        """A draft invoice of the new ``company``, without a salesperson."""
        income = self.env['account.account'].create({
            'name': 'Income B', 'code': '400100', 'account_type': 'income', 'company_ids': [Command.set(company.ids)],
        })
        receivable = self.env['account.account'].create({
            'name': 'Receivable B', 'code': '120100', 'account_type': 'asset_receivable', 'reconcile': True,
            'company_ids': [Command.set(company.ids)],
        })
        self.customer.with_company(company).property_account_receivable_id = receivable
        self.env['account.journal'].create({'name': 'Sales B', 'code': 'SLB', 'type': 'sale', 'company_id': company.id})
        return self.env['account.move'].with_company(company).create({
            'move_type': 'out_invoice', 'partner_id': self.customer.id, 'invoice_date': '2026-10-28', 'invoice_user_id': False,
            'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': 10, 'account_id': income.id, 'tax_ids': []})],
        })

    def allow_administrators(self, company, allow=True):
        return self.env['liwan.payments.settings'].create({'company_id': company.id, 'system_admin_links': allow})

    def assert_refused(self, response):
        self.assertEqual((response.status_code, response.json().get('code')), (403, 'link_access_required'), response.text)
        self.assertEqual(response.json()['details'], {'capability': INVOICES_READ})

    def assert_past_the_gate(self, response):
        """The caller may name the draft ``response`` answers for: it is refused only because it has nothing to pay yet."""
        self.assertEqual((response.status_code, response.json().get('code')), (409, 'not_payable'), response.text)

    def link_either_way(self, user, invoice):
        """The answer to the signed-in ``user`` for ``invoice``: the same when they cannot read it and when Sales opens it to them."""
        own = invoice.with_user(user).with_company(invoice.company_id)
        self.assertFalse(own.has_access('read'))
        unreadable = self.create_link(invoice.id)
        sales = self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': self.sales_role.id, 'company_id': invoice.company_id.id,
        })
        self.assertTrue(own.has_access('read'))
        readable = self.create_link(invoice.id)
        sales.unlink()
        self.assertEqual((unreadable.status_code, unreadable.content), (readable.status_code, readable.content))
        return unreadable

    def test_the_link_is_the_pay_page_path_with_the_access_token(self):
        self.login_admin()
        response = self.create_link(self.invoice.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {'path': f'/pay/invoice/{self.invoice.id}?access_token={self.invoice.access_token}'},
        )
        self.assertEqual(self.invoice.access_url, f'/pay/invoice/{self.invoice.id}')
        credit = self.customer_invoice(move_type='out_refund')
        self.assertEqual(credit.access_url, f'/my/invoices/{credit.id}')

    def test_only_a_payable_customer_invoice_gets_a_link(self):
        self.login_admin()
        draft = self.customer_invoice(post=False)
        credit = self.customer_invoice(move_type='out_refund')
        for invoice_id, status, code in (
            (draft.id, 409, 'not_payable'),
            (credit.id, 422, 'invalid'),
            (self.invoice.id + 100000, 404, 'not_found'),
        ):
            with self.subTest(code=code):
                response = self.create_link(invoice_id)
                self.assertEqual((response.status_code, response.json()['code']), (status, code))
        unknown = self.create_link(self.invoice.id, amount=1)
        self.assertEqual((unknown.status_code, unknown.json()['code']), (422, 'unknown_field'))

    def test_no_link_without_a_live_gateway(self):
        self.login_admin()
        for state in ('test', 'disabled'):
            with self.subTest(state=state):
                self.paymob.sudo().write({'state': state, 'is_published': False})
                response = self.create_link(self.invoice.id)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'no_gateway'))

    def test_an_invoice_the_caller_cannot_read_gets_no_link(self):
        self.invoice_access.unlink()
        self.login_admin()
        response = self.create_link(self.invoice.id)
        body = response.json()
        self.assertEqual((response.status_code, body['code']), (403, 'link_access_required'))
        self.assertIn('finance.invoices.read', body['message'])
        self.assertEqual(body['details'], {'capability': 'finance.invoices.read'})

    def test_the_owner_of_a_customer_gets_no_access_to_the_invoices_made_for_it(self):
        # The stock salesman group, which reading quotations implies, opens the invoices of the salesperson.
        seller = self.env['res.users'].browse(self.admin.id)
        self.invoice_access.unlink()
        self.grant(seller, 'links_seller', SALES_READ)
        self.customer.user_id = seller
        contact = self.env['res.partner'].create({'name': 'Contact of the payer', 'parent_id': self.customer.id})
        contact.user_id = False
        invoice = self.customer_invoice()
        named = self.env['account.move'].create({'move_type': 'out_invoice', 'partner_id': contact.id})
        self.assertEqual((invoice | named).invoice_user_id, self.env.user)
        self.assertFalse(invoice.with_user(seller).has_access('read'))
        self.login_admin()
        response = self.create_link(invoice.id)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'link_access_required'), response.text)

    def test_an_invoice_changed_or_made_by_an_outsider_takes_its_internal_creator_or_nobody(self):
        # A user who is not internal acts with elevated rights, as on the public routes of a payment.
        owner = new_test_user(self.env, login='fallback_owner', groups='sales_team.group_sale_salesman')
        maker = new_test_user(self.env, login='fallback_maker', groups='account.group_account_invoice')
        visitor = new_test_user(self.env, login='fallback_visitor', groups='base.group_portal')
        other = self.env['res.partner'].create({'name': 'Owned customer', 'user_id': owner.id})
        values = {'move_type': 'out_invoice', 'partner_id': self.customer.id}

        for actor in (visitor, self.env.ref('base.public_user')):
            with self.subTest(creator='internal', actor=actor.login):
                invoice = self.env['account.move'].with_user(maker).create({**values, 'invoice_user_id': False})
                changed = invoice.with_user(actor).sudo()
                changed.partner_id = other
                self.assertEqual((changed.create_uid, changed.invoice_user_id), (maker, maker))

        with self.subTest(creator='portal'):
            made = self.env['account.move'].with_user(visitor).sudo().create({**values, 'partner_id': other.id})
            self.assertEqual((made.create_uid, made.invoice_user_id), (visitor, self.env['res.users']))
            made.partner_id = self.customer
            self.assertFalse(made.invoice_user_id)

    def without_invoice_access(self, allow):
        """The system administrator holds no invoice access; the company setting says whether that is enough."""
        self.invoice_access.unlink()
        settings = self.env['liwan.payments.settings'].create({'company_id': self.env.company.id, 'system_admin_links': allow})
        self.login_admin()
        return settings

    def test_a_system_administrator_creates_links_without_invoice_access_when_the_company_allows_it(self):
        self.without_invoice_access(True)
        response = self.create_link(self.invoice.id)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'path': f'/pay/invoice/{self.invoice.id}?access_token={self.invoice.access_token}'})
        self.assertEqual(self.create_link(self.invoice.id + 100000).status_code, 404)

    def test_the_company_setting_off_refuses_a_system_administrator_and_names_the_capability(self):
        self.without_invoice_access(False)
        response = self.create_link(self.invoice.id)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'link_access_required'))
        self.assertIn('finance.invoices.read', response.json()['message'])

    def test_the_invoice_company_decides_not_the_company_of_the_session(self):
        # Company A allows system administrators to create links, company B does not; the session is in A and reaches both.
        company_b, invoice_b = self.branch_invoice()
        self.without_invoice_access(True)
        admin = self.env['res.users'].browse(self.admin.id)
        admin.company_ids |= company_b
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': company_b.id,
        })
        self.login_admin()
        refused = self.create_link(invoice_b.id)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'link_access_required'), refused.text)
        self.env['liwan.payments.settings'].create({'company_id': company_b.id, 'system_admin_links': True})
        allowed = self.create_link(invoice_b.id)
        # Past the permission gate: a draft invoice has nothing to pay yet.
        self.assertEqual((allowed.status_code, allowed.json()['code']), (409, 'not_payable'), allowed.text)

    def test_the_setting_gives_nothing_to_a_user_who_is_not_a_system_administrator(self):
        self.without_invoice_access(True)
        self.sign_in('links_only', LINKS_MANAGE)
        self.assert_refused(self.create_link(self.invoice.id))

    def test_the_setting_needs_the_right_to_the_settings_as_the_statement_link_does(self):
        self.without_invoice_access(True)
        invoice = self.unassigned_invoice()
        user = self.sign_in('links_roles', LINKS_MANAGE, 'access.roles.manage', SALES_READ)
        self.assertTrue(invoice.with_user(user).has_access('read'))
        self.assert_refused(self.create_link(invoice.id))
        self.assert_refused(self.api('POST', f'/api/v1/payments/statements/{self.customer.id}', json={}))

    def test_an_administrator_of_the_invoice_company_gets_its_links_from_any_session(self):
        branch, invoice = self.branch_invoice()
        user = self.sign_in('links_branch_admin', LINKS_MANAGE)
        user.company_ids |= branch
        self.grant(user, 'links_branch_admin_there', LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE, company=branch)
        settings = self.allow_administrators(branch)
        self.assert_past_the_gate(self.link_either_way(user, invoice))
        self.assert_refused(self.link_either_way(user, self.unassigned_invoice()))
        settings.system_admin_links = False
        self.assert_refused(self.link_either_way(user, invoice))

    def test_a_caller_with_no_link_authority_in_the_session_company_gets_a_payable_branch_link(self):
        branch, invoice = self.branch_invoice()
        self._unlink_zatca_when_registered(branch)
        invoice.action_post()
        cash = self.env['account.account'].create({
            'name': 'Links branch bank', 'code': '100100', 'account_type': 'asset_cash',
            'company_ids': [Command.set(branch.ids)],
        })
        self.env['account.journal'].create({
            'name': 'Links branch bank', 'code': 'LBB', 'type': 'bank', 'company_id': branch.id,
            'default_account_id': cash.id,
        })
        provider = self.paymob.sudo().copy({'company_id': branch.id})
        provider.write({
            **PAYMOB_CREDENTIALS, 'paymob_account_country_id': self.env.ref('base.sa').id,
            'state': 'enabled', 'is_published': True,
        })
        user = self.sign_in('links_branch_only')
        user.company_ids |= branch
        self.grant(user, 'links_branch_only_there', LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE, company=branch)
        self.allow_administrators(branch)
        access = self.env['liwan.access.service'].with_user(user)
        self.assertEqual(access.env.company, self.env.company)
        for key in (LINKS_MANAGE, INVOICES_READ, SYSTEM_ADMIN, SETTINGS_MANAGE):
            self.assertFalse(access._liwan_has_capability(user, key, company=self.env.company), key)
        for key in (LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE):
            self.assertTrue(access._liwan_has_capability(user, key, company=branch), key)
        self.assertFalse(invoice.access_token)
        response = self.link_either_way(user, invoice)
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertTrue(invoice.access_token)
        self.assertEqual(response.json(), {'path': f'/pay/invoice/{invoice.id}?access_token={invoice.access_token}'})
        self.assertFalse(invoice.transaction_ids, 'issuing a link starts no payment')

    def test_the_setting_is_the_one_of_the_invoice_company(self):
        branch, invoice = self.branch_invoice()
        user = self.sign_in('links_both_admin', LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE)
        user.company_ids |= branch
        self.grant(user, 'links_both_admin_there', LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE, company=branch)
        self.allow_administrators(self.env.company)
        self.assertEqual(self.link_either_way(user, self.unassigned_invoice()).status_code, 200)
        self.assert_refused(self.link_either_way(user, invoice))
        settings = self.allow_administrators(branch, allow=False)
        self.assert_refused(self.link_either_way(user, invoice))
        settings.system_admin_links = True
        self.assert_past_the_gate(self.link_either_way(user, invoice))

    def test_each_right_of_an_administrator_counts_in_the_invoice_company_only(self):
        branch, invoice = self.branch_invoice()
        self.allow_administrators(self.env.company)
        self.allow_administrators(branch)
        for name, there in (('settings', SYSTEM_ADMIN), ('roles', SETTINGS_MANAGE)):
            with self.subTest(missing=name):
                user = self.sign_in(f'links_no_{name}', LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE)
                user.company_ids |= branch
                self.grant(user, f'links_no_{name}_there', LINKS_MANAGE, there, company=branch)
                service = self.env['liwan.payments.service'].with_user(user).with_context(
                    allowed_company_ids=[self.env.company.id, branch.id],
                )
                self.assertEqual(service.env.company, self.env.company)
                self.assertIn(branch.id, service.env.companies.ids)
                access = service.env['liwan.access.service']
                for key in (SYSTEM_ADMIN, SETTINGS_MANAGE):
                    self.assertTrue(access._liwan_has_capability(user, key, company=self.env.company), key)
                    self.assertEqual(access._liwan_has_capability(user, key, company=branch), key == there, key)
                self.assertIsNone(service._liwan_system_admin_invoice(invoice.id))
                self.assert_refused(self.link_either_way(user, invoice))

    def test_an_administrator_gets_no_link_of_a_company_outside_the_session(self):
        other = self.env['res.company'].create(company_values('Links company C'))
        invoice = self.draft_invoice_of(other)
        user = self.sign_in('links_other_root', LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE)
        user.company_ids |= other
        self.grant(user, 'links_other_root_there', LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE, company=other)
        self.allow_administrators(self.env.company)
        self.allow_administrators(other)
        response = self.link_either_way(user, invoice)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.content, self.create_link(invoice.id + 100000).content)
        # The elevated search of the service keeps to the companies of the session too.
        service = self.env['liwan.payments.service'].with_user(user).with_context(allowed_company_ids=self.env.company.ids)
        self.assertEqual(service._liwan_system_admin_invoice(invoice.id), self.env['account.move'])

    def test_a_settings_manager_who_is_no_system_administrator_gets_no_link(self):
        self.allow_administrators(self.env.company)
        user = self.sign_in('links_settings', LINKS_MANAGE, SETTINGS_MANAGE)
        self.assert_refused(self.link_either_way(user, self.unassigned_invoice()))

    def test_an_administrator_not_managed_by_roles_is_refused_alike(self):
        self.allow_administrators(self.env.company)
        invoice = self.unassigned_invoice()
        user = new_test_user(self.env, login='links_legacy', password='links_legacy_pass_123', groups='liwan_core.group_access_admin')
        access = self.env['liwan.access.service'].with_user(user)
        self.assertTrue(all(access._liwan_has_capability(user, key) for key in (LINKS_MANAGE, SYSTEM_ADMIN, SETTINGS_MANAGE)))
        self.assertFalse(access.env['liwan.payments.settings'].has_access('read'))
        self.authenticate('links_legacy', 'links_legacy_pass_123')
        self.assertFalse(invoice.with_user(user).has_access('read'))
        for response in (
            self.create_link(invoice.id),
            self.api('GET', f'/api/v1/payments/statements/{self.customer.id}'),
            self.api('POST', f'/api/v1/payments/statements/{self.customer.id}', json={}),
        ):
            self.assert_refused(response)
        user.group_ids |= self.env.ref('sales_team.group_sale_salesman')
        self.assertTrue(invoice.with_user(user).has_access('read'))
        for response in (
            self.create_link(invoice.id),
            self.api('GET', f'/api/v1/payments/statements/{self.customer.id}'),
            self.api('POST', f'/api/v1/payments/statements/{self.customer.id}', json={}),
        ):
            self.assert_refused(response)

    def test_an_invoice_the_stock_rules_open_gets_no_link_without_the_finance_capability(self):
        invoice = self.unassigned_invoice()
        others = self.unassigned_invoice(post=False) | self.unassigned_invoice(move_type='out_refund')
        user = self.sign_in('links_sales', LINKS_MANAGE, SALES_READ)
        self.assertTrue((invoice | others).with_user(user).has_access('read'))
        refused = self.create_link(invoice.id)
        self.assert_refused(refused)
        for told in (invoice.name, self.customer.name, '115'):
            self.assertNotIn(told, refused.text)
        for other in others:
            # Neither the state nor the kind of the document is told.
            self.assertEqual(self.create_link(other.id).content, refused.content)
        self.env.invalidate_all()
        self.assertFalse(any((invoice | others).mapped('access_token')), 'no link was made')

    def test_the_finance_capability_with_the_links_capability_gets_the_link(self):
        invoice = self.unassigned_invoice()
        self.sign_in('links_finance', LINKS_MANAGE, INVOICES_READ)
        response = self.create_link(invoice.id)
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertTrue(invoice.access_token)
        self.assertEqual(response.json(), {'path': f'/pay/invoice/{invoice.id}?access_token={invoice.access_token}'})

    def test_the_finance_capability_counts_in_the_company_of_the_invoice(self):
        branch, invoice = self.branch_invoice()
        user = self.sign_in('links_root', LINKS_MANAGE, INVOICES_READ)
        user.company_ids |= branch
        self.grant(user, 'links_branch', LINKS_MANAGE, SALES_READ, company=branch)
        self.assertTrue(invoice.with_user(user).with_company(branch).has_access('read'))
        self.assert_refused(self.create_link(invoice.id))
        self.grant(user, 'links_branch_invoices', INVOICES_READ, company=branch)
        allowed = self.create_link(invoice.id)
        # Past the permission gate: a draft invoice has nothing to pay yet.
        self.assertEqual((allowed.status_code, allowed.json()['code']), (409, 'not_payable'), allowed.text)

    def test_a_system_administrator_who_reads_the_invoice_through_sales_still_needs_the_setting(self):
        settings = self.without_invoice_access(False)
        invoice = self.unassigned_invoice()
        self.grant(self.admin, 'links_admin_sales', SALES_READ)
        self.assertTrue(invoice.with_user(self.admin).has_access('read'))
        self.assert_refused(self.create_link(invoice.id))
        settings.system_admin_links = True
        allowed = self.create_link(invoice.id)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.env.invalidate_all()
        self.assertEqual(allowed.json(), {'path': f'/pay/invoice/{invoice.id}?access_token={invoice.access_token}'})

    def test_the_capability_gate_is_declared_and_refuses_an_employee(self):
        self.assertEqual(PaymentLinkController.create_link._liwan_capability_keys, ('payments.links.manage',))
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.create_link(self.invoice.id)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
