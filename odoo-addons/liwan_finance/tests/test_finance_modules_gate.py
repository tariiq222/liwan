# Part of Odoo. See LICENSE file for full copyright and licensing details.
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import MANAGER_PASSWORD
from .oca_common import LiwanFinanceOcaCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.controllers import (
    analytic_support,
    common,
    write_support,
)
from odoo.addons.liwan_finance.models.finance_settings import MODULE_KEYS

FINANCE = '/api/v1/finance'
# Collection routes use the working company. Record routes below use actual visible records.
SECTION_ROUTES = {
    'assets': (
        ('GET', f'{FINANCE}/assets'), ('GET', f'{FINANCE}/assets/summary'),
        ('POST', f'{FINANCE}/assets'), ('POST', f'{FINANCE}/assets/compute-depreciation'),
        ('GET', f'{FINANCE}/asset-profiles'), ('POST', f'{FINANCE}/asset-profiles'),
    ),
    'budgets': (
        ('GET', f'{FINANCE}/budgets'), ('GET', f'{FINANCE}/budgets/summary'), ('POST', f'{FINANCE}/budgets'),
        ('GET', f'{FINANCE}/reports/budget-vs-actual'),
    ),
    'analytic': (
        ('GET', f'{FINANCE}/analytic-plans'), ('POST', f'{FINANCE}/analytic-plans'),
        ('GET', f'{FINANCE}/analytic-accounts'), ('POST', f'{FINANCE}/analytic-accounts'),
        ('GET', f'{FINANCE}/reports/analytic'), ('GET', f'{FINANCE}/reports/analytic/lines'),
    ),
    'cheques': (
        ('GET', f'{FINANCE}/cheques'), ('GET', f'{FINANCE}/cheques/summary'),
        ('GET', f'{FINANCE}/cheques/deposits'), ('POST', f'{FINANCE}/cheques/deposits'),
    ),
}
# Routes that carry no section: they answer with every switch off.
OPEN_ROUTES = (
    f'{FINANCE}/setup', f'{FINANCE}/zatca/status', f'{FINANCE}/invoices', f'{FINANCE}/payments', f'{FINANCE}/accounts',
    f'{FINANCE}/journals', f'{FINANCE}/partners', f'{FINANCE}/settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceModulesGate(LiwanFinanceOcaCase):
    """A section is open when its entitlement and its switch both hold; ZATCA has no switch."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        usd = cls.env.ref('base.USD')
        usd.active = True
        cls.env['res.currency.rate'].create({
            'currency_id': usd.id, 'name': '2026-10-01', 'rate': 1 / 3.75, 'company_id': cls.company.id,
        })
        cls.depreciation_profile = cls.asset_profile(cls.company)
        plan = cls.env['account.analytic.plan'].create({'name': 'Branches'})
        cls.cost_center = cls.env['account.analytic.account'].create({
            'name': 'Riyadh', 'plan_id': plan.id, 'company_id': cls.company.id,
        })

    def switch(self, company=None, **modules):
        self.env['liwan.finance.settings']._liwan_ensure(company or self.company).write({
            f'module_{key}': value for key, value in modules.items()
        })

    def quiet_get(self, path):
        """A read that the contract-fixture recorder does not keep: these lists must not outgrow the recorded ones."""
        return self.url_open(path, json={}, headers={'Content-Type': 'application/json'}, method='GET')

    def code_of(self, method, path):
        """The error code a route answers with, or ``None`` when it does not refuse."""
        result = self.api(method, path, json={})
        return result.json().get('code') if result.status_code >= 400 else None

    def assertModuleDisabled(self, result):  # noqa: N802
        self.assertRefused(result, 403, 'module_disabled')

    # --- sections ---------------------------------------------------------------------------------------

    def test_collection_routes_of_a_switched_off_section_answer_module_disabled(self):
        for key, routes in SECTION_ROUTES.items():
            self.switch(**{key: False})
            for method, path in routes:
                with self.subTest(section=key, method=method, path=path):
                    self.assertModuleDisabled(self.api(method, path, json={}))

    def test_a_switched_on_section_answers_as_before(self):
        for key, routes in SECTION_ROUTES.items():
            self.switch(**{key: True})
            for method, path in routes:
                with self.subTest(section=key, method=method, path=path):
                    self.assertNotEqual(self.code_of(method, path), 'module_disabled')

    def create_branch(self):
        branch = self.env['res.company'].create({'name': 'Section gate branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        return branch

    def grant_branch(self, branch):
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id,
        })
        self.authenticate(self.manager.login, MANAGER_PASSWORD)

    def branch_records(self, branch):
        def account(code, kind):
            return self.env['account.account'].with_company(branch).create({
                'name': f'Branch {kind} {code}', 'code': code, 'account_type': kind, 'company_ids': [Command.set(branch.ids)],
            })

        journal = self.env['account.journal'].with_company(branch).create({'name': 'Branch asset journal', 'code': 'GATE', 'type': 'general'})
        expense = account('989903', 'expense_depreciation')
        profile = self.env['account.asset.profile'].with_company(branch).create({
            'name': 'Branch furniture profile', 'company_id': branch.id, 'journal_id': journal.id,
            'account_asset_id': account('989901', 'asset_fixed').id, 'account_depreciation_id': account('989902', 'asset_fixed').id,
            'account_expense_depreciation_id': expense.id, 'method': 'linear', 'method_time': 'year',
            'method_number': 5, 'method_period': 'year',
        })
        asset = self.env['account.asset'].with_company(branch).create({
            'name': 'Branch furniture', 'profile_id': profile.id, 'purchase_value': 500, 'date_start': '2026-01-01',
        })
        budget = self.orm_budget(branch)
        line = self.env['mis.budget.by.account.item'].with_company(branch).create({
            'budget_id': budget.id, 'account_id': expense.id, 'debit': 5, 'company_id': branch.id,
            'date_from': budget.date_from, 'date_to': budget.date_to,
        })
        analytic = self.cost_center.copy({'company_id': branch.id})
        return asset, profile, budget, line, analytic

    def test_record_routes_follow_the_branch_switch_for_parent_and_branch_sessions(self):
        branch = self.create_branch()
        asset, profile, budget, line, analytic = self.branch_records(branch)
        asset_path = f'{FINANCE}/assets/{asset.id}'
        profile_path = f'{FINANCE}/asset-profiles/{profile.id}'
        budget_path = f'{FINANCE}/budgets/{budget.id}'
        analytic_path = f'{FINANCE}/analytic-accounts/{analytic.id}'
        line_path = f'{budget_path}/lines/{line.id}'
        report_path = f'{FINANCE}/reports/budget-vs-actual?budget_id={budget.id}'
        off = dict(assets=False, budgets=False, analytic=False)
        on = dict.fromkeys(off, True)
        self.switch(branch, **off)
        for parent_switches in (on, off):
            self.switch(**parent_switches)
            for path in (asset_path, profile_path, budget_path, analytic_path, report_path):
                with self.subTest(parent_switches=parent_switches, hidden=path):
                    self.assertRefused(self.api('GET', path), 404, 'not_found')

        self.switch(**on)
        self.grant_branch(branch)
        record_requests = (
            ('GET', asset_path), ('PATCH', asset_path), ('DELETE', asset_path),
            ('POST', f'{asset_path}/validate'), ('POST', f'{asset_path}/dispose'),
            ('POST', f'{asset_path}/correct'), ('POST', f'{asset_path}/reset-to-draft'),
            ('POST', f'{asset_path}/lines/1/reverse'),
            ('GET', profile_path), ('PATCH', profile_path), ('POST', f'{profile_path}/archive'), ('POST', f'{profile_path}/unarchive'),
            ('GET', budget_path), ('PATCH', budget_path), ('GET', report_path),
            ('POST', f'{budget_path}/confirm'), ('POST', f'{budget_path}/cancel'), ('POST', f'{budget_path}/reset-to-draft'),
            ('POST', f'{budget_path}/lines'), ('POST', f'{budget_path}/lines/distribute'), ('PATCH', line_path), ('DELETE', line_path),
            ('GET', analytic_path), ('PATCH', analytic_path),
        )
        for company in (self.company, branch):
            self.switch_company(company)
            for method, path in record_requests:
                with self.subTest(company=company.id, disabled=path, method=method):
                    self.assertModuleDisabled(self.api(method, path, json={}))
            absent = f'{budget_path}/lines/{line.id + 1}'
            self.assertRefused(self.api('PATCH', absent, json={}), 404, 'not_found')

        self.switch(**off)
        self.switch(branch, **on)
        for company in (self.company, branch):
            self.switch_company(company)
            for path in (asset_path, profile_path, budget_path, analytic_path):
                with self.subTest(company=company.id, enabled=path):
                    result = self.api('PATCH', path, json={'name': f'Edited from {company.id}'})
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(result.json()['name'], f'Edited from {company.id}')
            result = self.api('GET', report_path)
            self.assertEqual(result.status_code, 200, result.text)
        self.switch_company(self.company)
        for path in (asset_path, profile_path, budget_path, analytic_path):
            with self.subTest(enabled=path):
                self.assertEqual(self.api('GET', path).status_code, 200)
        self.assertModuleDisabled(self.api('GET', f'{FINANCE}/assets'))

    def test_analytic_plan_visibility_precedes_the_working_company_switch(self):
        self.switch(analytic=False)
        plan_id = self.cost_center.plan_id.id
        for method, payload in (('GET', None), ('PATCH', {'name': 'Must stay unchanged'})):
            with self.subTest(method=method):
                self.assertModuleDisabled(self.api(method, f'{FINANCE}/analytic-plans/{plan_id}', json=payload))
                self.assertRefused(self.api(method, f'{FINANCE}/analytic-plans/{2**31 - 1}', json=payload), 404, 'not_found')

    def test_analytic_report_lines_check_account_visibility_before_the_switch(self):
        branch = self.create_branch()
        branch_analytic = self.cost_center.copy({'company_id': branch.id})
        self.grant_branch(branch)
        self.switch(analytic=False)
        self.switch(branch, analytic=False)
        path = f'{FINANCE}/reports/analytic/lines?date_from=2026-01-01&date_to=2026-12-31&account_id='
        self.assertModuleDisabled(self.api('GET', f'{path}{self.cost_center.id}'))
        for hidden in (branch_analytic.id, 2**31 - 1):
            with self.subTest(account_id=hidden):
                self.assertRefused(self.api('GET', f'{path}{hidden}'), 404, 'not_found')

    def switch_company(self, company):
        result = self.api('POST', '/api/v1/me/company', {'company_id': company.id})
        self.assertEqual(result.status_code, 200, result.text)

    def test_switching_one_section_off_closes_it_alone(self):
        self.switch(budgets=False)
        self.assertModuleDisabled(self.api('GET', f'{FINANCE}/budgets'))
        self.assertEqual(self.api('GET', f'{FINANCE}/assets').status_code, 200)
        self.assertEqual(self.api('GET', f'{FINANCE}/analytic-plans').status_code, 200)

    def test_a_section_reopens_with_its_data(self):
        budget = self.api('POST', f'{FINANCE}/budgets', json={
            'name': 'Budget 2026', 'date_from': '2026-01-01', 'date_to': '2026-12-31',
        })
        self.assertEqual(budget.status_code, 201, budget.text)
        self.switch(budgets=False)
        self.assertModuleDisabled(self.api('GET', f'{FINANCE}/budgets/{budget.json()["id"]}'))
        self.switch(budgets=True)
        self.assertEqual(self.api('GET', f'{FINANCE}/budgets/{budget.json()["id"]}').status_code, 200)

    def test_the_gate_answers_for_the_working_company_only(self):
        self.switch(assets=False)
        self.assertModuleDisabled(self.api('GET', f'{FINANCE}/assets'))
        self.assertTrue(self.env['liwan.finance.settings']._liwan_row(self.other_company).module_assets)

    # --- entitlement first ------------------------------------------------------------------------------

    def test_a_missing_entitlement_answers_feature_not_included_whatever_the_switch(self):
        set_probe_feature(self, key='finance.enabled', enabled=False)
        for switched in (True, False):
            self.switch(assets=switched, budgets=switched, analytic=switched)
            for path in (f'{FINANCE}/assets', f'{FINANCE}/budgets', f'{FINANCE}/analytic-plans', f'{FINANCE}/assets/{2**31 - 1}'):
                with self.subTest(switched=switched, path=path):
                    self.assertRefused(self.api('GET', path), 403, 'feature_not_included')

    # --- ZATCA and the sections without a switch --------------------------------------------------------

    def test_zatca_and_the_core_routes_work_with_every_switch_off(self):
        self.switch(**{key: False for key in MODULE_KEYS})
        for path in OPEN_ROUTES:
            with self.subTest(path=path):
                self.assertEqual(self.quiet_get(path).status_code, 200)

    # --- multi-currency inputs --------------------------------------------------------------------------

    def test_a_foreign_currency_input_needs_the_multi_currency_section(self):
        self.switch(multi_currency=False)
        self.assertModuleDisabled(self.api('POST', f'{FINANCE}/invoices', json=self.invoice_body(currency='USD', invoice_date='2026-10-01')))
        self.assertModuleDisabled(self.api('POST', f'{FINANCE}/accounts', json={
            'code': 'FX0001', 'name': 'Dollar cash', 'account_type': 'asset_current', 'currency': 'USD',
        }))
        self.assertModuleDisabled(self.api('POST', f'{FINANCE}/journals', json={
            'name': 'Dollar bank', 'code': 'BUSD', 'type': 'bank', 'currency': 'USD',
            'default_account_id': self.account('101001').id,
        }))

    def test_the_company_currency_and_no_currency_stay_open_with_the_section_off(self):
        self.switch(multi_currency=False)
        invoice = self.api('POST', f'{FINANCE}/invoices', json=self.invoice_body(currency='SAR'))
        self.assertEqual(invoice.status_code, 201, invoice.text)
        patched = self.api('PATCH', f'{FINANCE}/invoices/{invoice.json()["id"]}', json={'currency': 'SAR'})
        self.assertEqual(patched.status_code, 200, patched.text)
        account = self.api('POST', f'{FINANCE}/accounts', json={
            'code': 'FX0002', 'name': 'Plain cash', 'account_type': 'asset_current', 'currency': None,
        })
        self.assertEqual(account.status_code, 201, account.text)

    def test_a_foreign_currency_input_is_accepted_with_the_section_on(self):
        invoice = self.api('POST', f'{FINANCE}/invoices', json=self.invoice_body(currency='USD', invoice_date='2026-10-01'))
        self.assertEqual(invoice.status_code, 201, invoice.text)
        account = self.api('POST', f'{FINANCE}/accounts', json={
            'code': 'FX0003', 'name': 'Dollar cash', 'account_type': 'asset_current', 'currency': 'USD',
        })
        self.assertEqual(account.status_code, 201, account.text)

    def test_unarchiving_a_foreign_currency_journal_or_account_needs_the_multi_currency_section(self):
        usd = self.env.ref('base.USD')
        journal = self.env['account.journal'].create({
            'name': 'Dollar memo', 'code': 'USDM', 'type': 'general', 'company_id': self.company.id, 'currency_id': usd.id,
        })
        account = self.env['account.account'].create({
            'code': '199903', 'name': 'Dollar cash', 'account_type': 'asset_current',
            'company_ids': [Command.link(self.company.id)], 'currency_id': usd.id,
        })
        journal.active = account.active = False
        self.switch(multi_currency=False)
        for kind, record in (('journals', journal), ('accounts', account)):
            with self.subTest(kind=kind):
                self.assertModuleDisabled(self.api('POST', f'{FINANCE}/{kind}/{record.id}/unarchive', json={}))
                self.assertFalse(record.active)
        self.switch(multi_currency=True)
        for kind, record in (('journals', journal), ('accounts', account)):
            with self.subTest(kind=kind, switch='on'):
                self.assertEqual(self.api('POST', f'{FINANCE}/{kind}/{record.id}/unarchive', json={}).status_code, 200)
                self.assertTrue(record.active)

    def test_a_company_currency_journal_or_account_unarchives_with_the_multi_currency_section_off(self):
        journal = self.env['account.journal'].create({
            'name': 'Riyal memo', 'code': 'SARM', 'type': 'general', 'company_id': self.company.id,
        })
        account = self.env['account.account'].create({
            'code': '199904', 'name': 'Riyal cash', 'account_type': 'asset_current',
            'company_ids': [Command.link(self.company.id)],
        })
        journal.active = account.active = False
        self.switch(multi_currency=False)
        for kind, record in (('journals', journal), ('accounts', account)):
            with self.subTest(kind=kind):
                self.assertEqual(self.api('POST', f'{FINANCE}/{kind}/{record.id}/unarchive', json={}).status_code, 200)
                self.assertTrue(record.active)

    def test_a_credit_or_debit_note_of_a_foreign_currency_invoice_needs_the_multi_currency_section(self):
        usd_invoice = self.posted_invoice(self.invoice_body(currency='USD', invoice_date='2026-10-01'))
        riyal_invoice = self.posted_invoice()
        self.switch(multi_currency=False)
        for action in ('credit-note', 'debit-note'):
            with self.subTest(action=action):
                self.assertModuleDisabled(self.api('POST', f'{FINANCE}/invoices/{usd_invoice["id"]}/{action}', json={}))
                self.assertEqual(self.api('POST', f'{FINANCE}/invoices/{riyal_invoice["id"]}/{action}', json={}).status_code, 201)
        self.switch(multi_currency=True)
        for action in ('credit-note', 'debit-note'):
            with self.subTest(action=action, switch='on'):
                self.assertEqual(self.api('POST', f'{FINANCE}/invoices/{usd_invoice["id"]}/{action}', json={}).status_code, 201)

    def test_the_switch_is_read_for_the_company_of_the_record_not_the_working_company(self):
        settings = self.env['liwan.finance.settings']
        branch = self.env['res.company'].create({'name': 'Gate Branch', 'parent_id': self.company.id})
        self.switch(analytic=True, multi_currency=True)
        settings._liwan_ensure(branch).write({'module_analytic': False, 'module_multi_currency': False})
        working = settings.with_company(self.company)
        self.assertTrue(working._liwan_module_enabled('analytic'))
        with self.assertRaises(LiwanAccessRule) as refused:
            working._liwan_require_module('analytic', branch)
        self.assertEqual(refused.exception.code, 'module_disabled')
        with self.assertRaises(LiwanAccessRule):
            working._liwan_require_currency('USD', branch)
        working._liwan_require_currency(branch.currency_id.name, branch)
        # The other way round: a branch with the section on is not closed by its parent's switch.
        self.switch(analytic=False, multi_currency=False)
        settings._liwan_ensure(branch).write({'module_analytic': True, 'module_multi_currency': True})
        working._liwan_require_module('analytic', branch)
        working._liwan_require_currency('USD', branch)

    def test_a_granted_branch_journal_currency_follows_the_branch_switch_not_the_working_company(self):
        branch = self.env['res.company'].create({'name': 'Journal Branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.set((self.company | branch).ids)]
        role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
            'key': 'finance_branch_journal_manager', 'name_ar': 'Branch journal manager',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ['finance.journals.read', 'finance.journals.manage']),
            ]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': role.id, 'company_id': branch.id,
        })
        journal = self.env['account.journal'].create({
            'name': 'Branch memo', 'code': 'BRM', 'type': 'general', 'company_id': branch.id,
        })
        self.switch(multi_currency=True)
        self.env['liwan.finance.settings']._liwan_ensure(branch).write({'module_multi_currency': False})
        self.assertModuleDisabled(self.api('PATCH', f'{FINANCE}/journals/{journal.id}', json={'currency': 'USD'}))
        self.assertFalse(journal.currency_id)
        self.env['liwan.finance.settings']._liwan_ensure(branch).write({'module_multi_currency': True})
        self.assertEqual(self.api('PATCH', f'{FINANCE}/journals/{journal.id}', json={'currency': 'USD'}).status_code, 200)

    # --- asset profile and analytic inputs of a document line -------------------------------------------

    def test_optional_analytic_account_uses_the_document_company_for_gate_and_lookup(self):
        branch = self.create_branch()
        branch_analytic = self.cost_center.copy({'company_id': branch.id})
        parent_request = SimpleNamespace(env=self.env(context={**self.env.context, 'allowed_company_ids': [self.company.id, branch.id]}))
        with (
            patch.object(analytic_support, 'request', parent_request),
            patch.object(common, 'request', parent_request),
            patch.object(write_support, 'request', parent_request),
        ):
            self.switch(branch, analytic=False)
            for value in (branch_analytic.id, None):
                with self.assertRaises(LiwanAccessRule) as refused:
                    analytic_support.optional_analytic_account(value, 'analytic_account_id', branch)
                self.assertEqual(refused.exception.code, 'module_disabled')
            self.switch(analytic=False)
            self.switch(branch, analytic=True)
            chosen = analytic_support.optional_analytic_account(branch_analytic.id, 'analytic_account_id', branch)
            self.assertEqual(chosen, branch_analytic)
            with self.assertRaises(ApiError) as refused:
                analytic_support.optional_analytic_account(self.cost_center.id, 'analytic_account_id', branch)
            self.assertEqual(refused.exception.field, 'analytic_account_id')

    def capital_bill(self, **line):
        return self.bill_body(lines=[{
            'name': 'Meeting table', 'quantity': 1, 'price_unit': 12000, 'account_id': self.account('106002').id, **line,
        }])

    def split_invoice(self, distribution):
        body = self.invoice_body()
        body['lines'][0]['analytic_distribution'] = distribution
        return body

    def entry_body(self, distribution):
        expense = self.env['account.account'].with_company(self.company).search([
            ('company_ids', 'in', self.company.id), ('account_type', '=', 'expense'),
        ], limit=1)
        income = self.env['account.account'].with_company(self.company).search([
            ('company_ids', 'in', self.company.id), ('account_type', '=', 'income'),
        ], limit=1)
        debit = {'account_id': expense.id, 'name': 'Rent', 'debit': 500}
        if distribution is not None:
            debit['analytic_distribution'] = distribution
        return {
            'journal_id': self._journal(self.company, 'general').id, 'date': '2026-10-18',
            'lines': [debit, {'account_id': income.id, 'name': 'Rent', 'credit': 500}],
        }

    def test_an_asset_profile_on_a_line_needs_the_assets_section(self):
        self.switch(assets=False)
        self.assertModuleDisabled(self.api('POST', f'{FINANCE}/invoices', json=self.capital_bill(asset_profile_id=self.depreciation_profile.id)))
        self.switch(assets=True)
        created = self.api('POST', f'{FINANCE}/invoices', json=self.capital_bill(asset_profile_id=self.depreciation_profile.id))
        self.assertEqual(created.status_code, 201, created.text)
        self.switch(assets=False)
        self.assertModuleDisabled(self.api(
            'PATCH', f'{FINANCE}/invoices/{created.json()["id"]}',
            json={'lines': self.capital_bill(asset_profile_id=self.depreciation_profile.id)['lines']},
        ))

    def test_a_line_without_an_asset_profile_stays_open_with_the_assets_section_off(self):
        self.switch(assets=False)
        for body in (self.capital_bill(), self.capital_bill(asset_profile_id=None)):
            created = self.api('POST', f'{FINANCE}/invoices', json=body)
            self.assertEqual(created.status_code, 201, created.text)
            patched = self.api('PATCH', f'{FINANCE}/invoices/{created.json()["id"]}', json={'lines': body['lines']})
            self.assertEqual(patched.status_code, 200, patched.text)

    def test_an_analytic_distribution_on_an_invoice_line_needs_the_analytic_section(self):
        distribution = {str(self.cost_center.id): 100}
        self.switch(analytic=False)
        self.assertModuleDisabled(self.api('POST', f'{FINANCE}/invoices', json=self.split_invoice(distribution)))
        self.switch(analytic=True)
        created = self.api('POST', f'{FINANCE}/invoices', json=self.split_invoice(distribution))
        self.assertEqual(created.status_code, 201, created.text)
        self.switch(analytic=False)
        self.assertModuleDisabled(self.api(
            'PATCH', f'{FINANCE}/invoices/{created.json()["id"]}',
            json={'lines': self.split_invoice({str(self.cost_center.id): 50})['lines']},
        ))

    def test_an_empty_analytic_distribution_stays_open_with_the_analytic_section_off(self):
        self.switch(analytic=False)
        for body in (self.invoice_body(), self.split_invoice({})):
            created = self.api('POST', f'{FINANCE}/invoices', json=body)
            self.assertEqual(created.status_code, 201, created.text)
            patched = self.api('PATCH', f'{FINANCE}/invoices/{created.json()["id"]}', json={'lines': body['lines']})
            self.assertEqual(patched.status_code, 200, patched.text)

    def test_an_analytic_distribution_on_an_entry_line_needs_the_analytic_section(self):
        distribution = {str(self.cost_center.id): 100}
        self.switch(analytic=False)
        self.assertModuleDisabled(self.api('POST', f'{FINANCE}/entries', json=self.entry_body(distribution)))
        for open_body in (self.entry_body(None), self.entry_body({})):
            created = self.api('POST', f'{FINANCE}/entries', json=open_body)
            self.assertEqual(created.status_code, 201, created.text)
            self.assertModuleDisabled(self.api(
                'PATCH', f'{FINANCE}/entries/{created.json()["id"]}', json={'lines': self.entry_body(distribution)['lines']},
            ))
        self.switch(analytic=True)
        created = self.api('POST', f'{FINANCE}/entries', json=self.entry_body(distribution))
        self.assertEqual(created.status_code, 201, created.text)
        patched = self.api('PATCH', f'{FINANCE}/entries/{created.json()["id"]}', json={'lines': self.entry_body(distribution)['lines']})
        self.assertEqual(patched.status_code, 200, patched.text)

    def test_a_draft_keeps_saving_the_distribution_its_lines_already_hold_with_the_analytic_section_off(self):
        distribution = {str(self.cost_center.id): 100}
        other = self.env['account.analytic.account'].create({
            'name': 'Jeddah', 'plan_id': self.cost_center.plan_id.id, 'company_id': self.company.id,
        })
        changed = {str(self.cost_center.id): 60, str(other.id): 40}
        created = self.api('POST', f'{FINANCE}/invoices', json=self.split_invoice(distribution))
        self.assertEqual(created.status_code, 201, created.text)
        entry = self.api('POST', f'{FINANCE}/entries', json=self.entry_body(distribution))
        self.assertEqual(entry.status_code, 201, entry.text)
        self.switch(analytic=False)
        invoice_path = f'{FINANCE}/invoices/{created.json()["id"]}'
        entry_path = f'{FINANCE}/entries/{entry.json()["id"]}'
        # The same distribution is saved again, as the web resends what the draft holds.
        for path, body in ((invoice_path, self.split_invoice(distribution)), (entry_path, self.entry_body(distribution))):
            patched = self.api('PATCH', path, json={'lines': body['lines']})
            self.assertEqual(patched.status_code, 200, patched.text)
        # A changed distribution, or one on a new line, is still refused.
        invoice_lines = self.split_invoice(distribution)['lines']
        entry_lines = self.entry_body(distribution)['lines']
        self.assertModuleDisabled(self.api('PATCH', invoice_path, json={'lines': self.split_invoice(changed)['lines']}))
        self.assertModuleDisabled(self.api('PATCH', entry_path, json={'lines': self.entry_body(changed)['lines']}))
        self.assertModuleDisabled(self.api('PATCH', invoice_path, json={
            'lines': [*invoice_lines, {**invoice_lines[0], 'analytic_distribution': {str(other.id): 100}}],
        }))
        extra = {**entry_lines[0], 'analytic_distribution': {str(other.id): 100}}
        self.assertModuleDisabled(self.api('PATCH', entry_path, json={'lines': [*entry_lines, extra, entry_lines[1]]}))
        # A draft that holds none cannot take a new one.
        plain = self.api('POST', f'{FINANCE}/entries', json=self.entry_body(None))
        self.assertEqual(plain.status_code, 201, plain.text)
        self.assertModuleDisabled(self.api(
            'PATCH', f'{FINANCE}/entries/{plain.json()["id"]}', json={'lines': self.entry_body(distribution)['lines']},
        ))

    # --- the budget guard -------------------------------------------------------------------------------

    def orm_budget(self, company=None):
        company = company or self.company
        return self.env['mis.budget.by.account'].with_company(company).create({
            'name': 'ORM', 'date_from': '2026-01-01', 'date_to': '2026-12-31', 'company_id': company.id,
        })

    def orm_item(self, budget):
        expense = self.env['account.account'].with_company(self.company).create({
            'code': '600911', 'name': 'Guarded expense', 'account_type': 'expense',
        })
        return self.env['mis.budget.by.account.item'].create({
            'budget_id': budget.id, 'account_id': expense.id, 'debit': 5, 'company_id': self.company.id,
            'date_from': '2026-01-01', 'date_to': '2026-12-31',
        })

    def test_the_budget_guard_blocks_whatever_the_section(self):
        budget = self.orm_budget()
        item = self.orm_item(budget)
        budget.action_confirm()
        for section_on in (True, False):
            self.switch(budgets=section_on)
            with self.assertRaisesRegex(UserError, 'cannot be changed this way'):
                budget.action_confirm()
            with self.assertRaisesRegex(UserError, 'only be changed while it is a draft'):
                item.write({'debit': 9})
            with self.assertRaisesRegex(UserError, 'only be changed while it is a draft'):
                item.unlink()
