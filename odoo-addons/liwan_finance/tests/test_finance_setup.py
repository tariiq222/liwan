# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import (
    MANAGER_LOGIN,
    MANAGER_PASSWORD,
    OUTSIDER_LOGIN,
    OUTSIDER_PASSWORD,
    SETUP_EXPECTED_COMPANY_HEADER,
    SETUP_EXPECTED_USER_HEADER,
    LiwanFinanceCase,
    company_values,
)
from odoo.addons.liwan_api.controllers.common import (
    EXPECTED_ID_PATTERN,
    MAX_EXPECTED_ID,
)
from odoo.addons.liwan_api.tests.common import set_probe_feature

SETUP_KEYS = {'chart', 'company', 'fiscal', 'journals', 'taxes', 'zatca', 'ready', 'blockers', 'warnings'}
COMPANY_KEYS = {
    'name', 'vat', 'vat_registered', 'company_registry', 'street', 'city', 'state', 'country', 'currency', 'missing_fields',
}
FISCAL_KEYS = {
    'fiscalyear_last_day', 'fiscalyear_last_month', 'fiscalyear_lock_date', 'tax_lock_date',
    'sale_lock_date', 'purchase_lock_date', 'hard_lock_date', 'transfer_account',
    'currency_exchange_journal', 'income_currency_exchange_account', 'expense_currency_exchange_account',
}
VALID_VAT = '300000000000003'
PASSWORD = 'finance_setup_pass_123'
ADMIN_LOGIN = 'finance_setup_admin'
READER_LOGIN = 'finance_setup_reader'
REPORTER_LOGIN = 'finance_setup_reporter'
MANAGER_NO_ADMIN_LOGIN = 'finance_setup_manager'
BRANCH_READER_LOGIN = 'finance_setup_branch_reader'
DUAL_READER_LOGIN = 'finance_setup_dual_reader'
BRANCH_MANAGER_LOGIN = 'finance_setup_branch_manager'
# The setup identity of the parent company and of its branch, told apart in the read tests by all but the VAT number.
SETUP_VAT = '310000000000003'
SETUP_PARENT_REGISTRY = '1010444444'
SETUP_PARENT_LOCK_DATE = '2026-08-31'
SETUP_PARENT_HARD_LOCK_DATE = '2026-05-31'
SETUP_BRANCH_REGISTRY = '1010555555'
SETUP_BRANCH_LOCK_DATE = '2026-09-30'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceSetup(LiwanFinanceCase):
    """The setup status and the fiscal settings, on a Saudi company without a chart."""

    @classmethod
    def _user(cls, login, company, groups, keys):
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups=groups,
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        role = cls.env['liwan.access.role'].with_company(company).create({
            'key': login, 'name_ar': login, 'name_en': login, 'type': 'custom',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', 'in', keys)]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': role.id, 'company_id': company.id}],
        )
        return user

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        saudi_arabia = cls.env.ref('base.sa')
        cls.fresh = cls.env['res.company'].create(company_values(
            'Finance Fresh', country_id=saudi_arabia.id, currency_id=cls.env.ref('base.SAR').id,
        ))
        cls.state = cls.env['res.country.state'].search([('country_id', '=', saudi_arabia.id)], limit=1)
        cls._user(ADMIN_LOGIN, cls.fresh, 'liwan_core.group_employee',
                  ['finance.setup.read', 'finance.setup.manage'])
        cls._user(READER_LOGIN, cls.fresh, 'liwan_core.group_employee', ['finance.setup.read'])
        cls._user(REPORTER_LOGIN, cls.fresh, 'liwan_core.group_employee', ['finance.reports.read'])

    def authenticate(self, login, password):
        """Sign in, and remember which user the session belongs to so the precondition headers can state it."""
        self.signed_in = self.env['res.users'].sudo().search([('login', '=', login)], limit=1)
        return super().authenticate(login, password)

    def _api(self, method, path, json=None, *, user=None, company=None, headers=None):
        """A setup call as the signed-in user; `headers` states a missing or malformed context on purpose."""
        identity = self.signed_in
        return self.setup_api(
            method, path, json=json, headers=headers,
            user=identity if user is None else user,
            company=identity.company_id if company is None else company,
        )

    def _get(self):
        result = self._api('GET', '/api/v1/finance/setup')
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _write(self, method, route, body, **kwargs):
        return self._api(method, f'/api/v1/finance/setup/{route}', body, **kwargs)

    def _identity(self, **overrides):
        return {
            'vat': VALID_VAT, 'company_registry': '1010000000', 'street': 'King Fahd Road', 'city': 'Riyadh',
            'country_id': self.env.ref('base.sa').id, 'state_id': self.state.id, **overrides,
        }

    def test_a_company_with_a_chart_reports_it_and_the_missing_identity(self):
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        body = self._get()
        self.assertEqual(set(body), SETUP_KEYS)
        self.assertEqual(set(body['company']), COMPANY_KEYS)
        self.assertEqual(set(body['fiscal']), FISCAL_KEYS)
        self.assertEqual(body['chart']['template'], 'sa')
        self.assertTrue(body['chart']['loaded'])
        self.assertGreater(body['chart']['accounts_count'], 100)
        self.assertEqual(body['company']['name'], 'Finance Company A')
        self.assertEqual(body['company']['currency'], 'SAR')
        self.assertTrue(body['taxes']['vat_15_present'])
        self.assertGreaterEqual(body['journals']['sale'], 1)
        self.assertEqual(set(body['journals']), {'sale', 'purchase', 'bank', 'cash'})
        self.assertEqual(body['blockers'], ['company_registry_missing', 'company_address_incomplete', 'zatca_not_onboarded'])
        self.assertFalse(body['ready'])

    def test_a_company_without_a_chart_is_blocked_on_its_vat(self):
        self.authenticate(READER_LOGIN, PASSWORD)
        body = self._get()
        self.assertEqual(body['chart'], {'loaded': False, 'template': None, 'accounts_count': 0})
        self.assertEqual(body['company']['name'], 'Finance Fresh')
        self.assertEqual(body['blockers'][0], 'vat_15_tax_missing')
        self.assertEqual(body['journals'], {'sale': 0, 'purchase': 0, 'bank': 0, 'cash': 0})
        self.assertFalse(body['taxes']['vat_15_present'])

    def test_the_company_identity_clears_its_blockers(self):
        self.env['account.chart.template'].try_loading('sa', self.fresh)
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        body = self._get()
        self.assertEqual(body['chart']['template'], 'sa')
        self.assertTrue(body['taxes']['vat_15_present'])
        self.assertEqual(body['blockers'], ['company_registry_missing', 'company_address_incomplete'])
        # The company identity is written by the company profile (/admin/company); setup only reads it.
        self.fresh.write(self._identity())
        body = self._get()
        self.assertEqual((body['company']['vat'], body['company']['city']), (VALID_VAT, 'Riyadh'))
        self.assertEqual(body['company']['country']['name'], self.env.ref('base.sa').name)
        # The company is not registered for VAT, so a complete identity is all it needs.
        self.assertEqual((body['company']['missing_fields'], body['blockers'], body['ready']), ([], [], True))
        self.assertEqual(self._get(), body)

    def test_only_a_vat_registered_company_is_blocked_on_its_vat_number_and_zatca(self):
        self.env['account.chart.template'].try_loading('sa', self.fresh)
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        vat_duties = {'company_vat_missing', 'zatca_not_onboarded'}
        self.assertFalse(self.fresh.vat)
        self.assertFalse(self.fresh._liwan_vat_registered())
        body = self._get()
        self.assertIs(body['company']['vat_registered'], False)
        self.assertFalse(vat_duties & set(body['blockers']))
        # The registration itself refuses a company without a number, so only its answer is replaced here.
        with patch.object(type(self.fresh), '_liwan_vat_registered', return_value=True):
            self.assertLessEqual(vat_duties, set(self._get()['blockers']))
        self.fresh.write(self._identity(liwan_vat_registered=True))
        body = self._get()
        self.assertIs(body['company']['vat_registered'], True)
        self.assertEqual(body['blockers'], ['zatca_not_onboarded'])

    def test_the_fiscal_year_and_lock_dates_are_written(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        result = self._write('PATCH', 'fiscal', {
            'fiscalyear_last_day': 30, 'fiscalyear_last_month': 6, 'tax_lock_date': '2026-06-30',
        })
        self.assertEqual(result.status_code, 200, result.text)
        fiscal = result.json()['fiscal']
        self.assertEqual((fiscal['fiscalyear_last_day'], fiscal['fiscalyear_last_month']), (30, 6))
        self.assertEqual((fiscal['tax_lock_date'], fiscal['hard_lock_date']), ('2026-06-30', None))
        later = self._write('PATCH', 'fiscal', {'tax_lock_date': '2026-07-31'})
        self.assertEqual(later.json()['fiscal']['tax_lock_date'], '2026-07-31')

    def test_the_soft_locks_move_both_ways_and_can_be_cleared(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        for field in ('fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date'):
            with self.subTest(field=field):
                for value in ('2026-06-30', '2026-05-31', None, '2026-07-31'):
                    result = self._write('PATCH', 'fiscal', {field: value})
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(result.json()['fiscal'][field], value)
                    self.assertNotIn('Odoo', result.text)
        self.assertEqual(self._get()['fiscal']['sale_lock_date'], '2026-07-31')

    def _lock_events(self):
        events = self.env['liwan.finance.audit.event'].search([
            ('company_id', '=', self.fresh.id), ('action', 'in', ('lock_date_changed', 'hard_lock_set')),
        ], order='id')
        return [(event.action, event.fields_written, event.outcome, event.res_model, event.res_id, event.create_uid) for event in events]

    def test_each_lock_date_change_is_audited_with_its_old_and_new_day_and_actor(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        actor = self.signed_in
        company = ('res.company', self.fresh.id, actor)
        steps = (
            ({'fiscalyear_lock_date': '2026-06-30'}, ('lock_date_changed', 'fiscalyear_lock_date', '>2026-06-30')),
            ({'fiscalyear_lock_date': '2025-01-01'}, ('lock_date_changed', 'fiscalyear_lock_date', '2026-06-30>2025-01-01')),
            ({'fiscalyear_lock_date': '2026-09-30'}, ('lock_date_changed', 'fiscalyear_lock_date', '2025-01-01>2026-09-30')),
            ({'fiscalyear_lock_date': None}, ('lock_date_changed', 'fiscalyear_lock_date', '2026-09-30>')),
            ({'sale_lock_date': '2026-03-31'}, ('lock_date_changed', 'sale_lock_date', '>2026-03-31')),
        )
        expected = []
        for body, event in steps:
            with self.subTest(body=body):
                self.assertEqual(self._write('PATCH', 'fiscal', body).status_code, 200)
                expected.append((*event, *company))
                self.env.invalidate_all()
                self.assertEqual(self._lock_events(), expected)
        # A save that changes no lock date, or only the year end, adds no lock event.
        self.assertEqual(self._write('PATCH', 'fiscal', {'sale_lock_date': '2026-03-31', 'fiscalyear_last_day': 30}).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self._lock_events(), expected)
        # The generic event keeps naming fields only.
        generic = self.env['liwan.finance.audit.event'].search([('company_id', '=', self.fresh.id), ('action', '=', 'company_written')])
        self.assertFalse(any(event.outcome for event in generic))

    def test_the_transfer_account_comes_from_the_chart_and_can_be_changed(self):
        self.env['account.chart.template'].try_loading('sa', self.fresh)
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        default = self._get()['fiscal']['transfer_account']
        self.assertEqual(default['id'], self.fresh.transfer_account_id.id)
        other = self.env['account.account'].with_company(self.fresh).create({
            'name': 'Cash in transit', 'code': '100099', 'account_type': 'asset_current', 'reconcile': True,
        })
        changed = self._write('PATCH', 'fiscal', {'transfer_account_id': other.id})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()['fiscal']['transfer_account']['id'], other.id)
        receivable = self.env['account.account'].search([
            ('account_type', '=', 'asset_receivable'), ('company_ids', 'in', self.company.ids),
        ], limit=1)
        for value in (receivable.id, 0, 'x'):
            with self.subTest(value=value):
                result = self._write('PATCH', 'fiscal', {'transfer_account_id': value})
                self.assertEqual((result.status_code, result.json()['field']), (422, 'transfer_account_id'), result.text)

    def test_unreconciled_bank_lines_block_the_fiscal_lock_with_a_stable_code(self):
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'bank')], limit=1)
        self.env['account.bank.statement.line'].with_company(self.company).create({
            'journal_id': journal.id, 'amount': 100, 'date': '2026-01-10', 'payment_ref': 'unreconciled',
        })
        result = self._write('PATCH', 'fiscal', {'fiscalyear_lock_date': '2026-06-30'})
        self.assertEqual((result.status_code, result.json()['code']), (422, 'unreconciled_bank_lines'), result.text)
        self.assertEqual((result.json()['field'], result.json()['details']), ('fiscalyear_lock_date', {'count': 1}))
        self.assertNotIn('Odoo', result.json()['message'])
        self.assertNotIn('action', result.text.lower().replace('unreconciled', ''))
        self.assertFalse(self.company.fiscalyear_lock_date)

    def test_invalid_fiscal_payloads_are_422(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        for body, field in (
            ({}, None),
            ({'fiscalyear_last_day': 32}, 'fiscalyear_last_day'),
            ({'fiscalyear_last_day': True}, 'fiscalyear_last_day'),
            ({'fiscalyear_last_month': 13}, 'fiscalyear_last_month'),
            ({'tax_lock_date': 'tomorrow'}, 'tax_lock_date'),
            ({'tax_lock_date': 20261031}, 'tax_lock_date'),
            ({'hard_lock_date': '2026-01-01'}, 'hard_lock_date'),
            ({'fiscalyear_last_day': 31, 'fiscalyear_last_month': 2}, None),
        ):
            with self.subTest(body=body):
                result = self._write('PATCH', 'fiscal', body)
                self.assertEqual((result.status_code, result.json()['code']), (422, 'invalid'), result.text)
                if field:
                    self.assertEqual(result.json()['field'], field)

    def test_a_finance_manager_who_is_not_an_administrator_writes_the_fiscal_settings(self):
        manager = self._user(MANAGER_NO_ADMIN_LOGIN, self.fresh, 'liwan_core.group_employee',
                             ['finance.setup.read', 'finance.setup.manage'])
        self.assertFalse(manager.has_group('base.group_system'))
        self.authenticate(MANAGER_NO_ADMIN_LOGIN, PASSWORD)
        self.assertEqual(set(self._get()['company']), COMPANY_KEYS)
        result = self._write('PATCH', 'fiscal', {'fiscalyear_last_day': 30, 'fiscalyear_last_month': 6})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(set(result.json()['fiscal']), FISCAL_KEYS)
        self.assertEqual(result.json()['fiscal']['fiscalyear_last_month'], 6)

    def test_a_user_without_the_manage_capability_changes_nothing(self):
        for login in (READER_LOGIN, OUTSIDER_LOGIN):
            self.authenticate(login, PASSWORD if login == READER_LOGIN else OUTSIDER_PASSWORD)
            with self.subTest(login=login):
                result = self._write('PATCH', 'fiscal', {'fiscalyear_last_day': 30})
                self.assertEqual((result.status_code, result.json()['code']), (403, 'forbidden'), result.text)
        self.env.invalidate_all()
        self.assertFalse(self.fresh.city)
        self.assertEqual(self.fresh.fiscalyear_last_day, 31)
        self.assertFalse(self.company.city)

    def test_the_manager_who_is_not_an_administrator_never_touches_another_company(self):
        self._user(MANAGER_NO_ADMIN_LOGIN, self.fresh, 'liwan_core.group_employee',
                   ['finance.setup.read', 'finance.setup.manage'])
        sibling = self.env['res.company'].create(company_values(
            'Finance Sibling', country_id=self.env.ref('base.sa').id, currency_id=self.env.ref('base.SAR').id,
        ))
        before = sibling.read(['vat', 'city', 'chart_template', 'fiscalyear_last_day', 'tax_lock_date'])
        self.authenticate(MANAGER_NO_ADMIN_LOGIN, PASSWORD)
        self.assertEqual(self._write('PATCH', 'fiscal', {'tax_lock_date': '2026-06-30'}).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(sibling.read(['vat', 'city', 'chart_template', 'fiscalyear_last_day', 'tax_lock_date']), before)
        self.assertFalse(self.other_company.city or self.company.city)

    def test_the_model_methods_refuse_non_whitelisted_fields_and_other_companies(self):
        setup = self.env['liwan.finance.setup'].with_user(
            self._user('finance_setup_direct', self.fresh, 'liwan_core.group_employee', ['finance.setup.read', 'finance.setup.manage']),
        ).with_company(self.fresh)
        for vals in ({'name': 'Hacked'}, {'currency_id': 1}, {'city': 'Riyadh'}, {'vat': VALID_VAT}, {'fiscalyear_last_day': 30, 'email': 'x@y.z'}):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                setup._liwan_write_company(self.fresh, vals)
        with self.assertRaises(AccessError):
            setup._liwan_write_company(self.company, {'fiscalyear_last_day': 30})
        with self.assertRaises(AccessError):
            setup._liwan_write_company(self.fresh | self.company, {'fiscalyear_last_day': 30})
        self.assertEqual((self.fresh.name, self.company.name, self.company.fiscalyear_last_day), ('Finance Fresh', 'Finance Company A', 31))
        self.assertFalse(self.fresh.hard_lock_date)

    def test_the_model_methods_check_the_capability_before_they_elevate(self):
        reader = self._user('finance_setup_direct_reader', self.fresh, 'liwan_core.group_employee', ['finance.setup.read'])
        setup = self.env['liwan.finance.setup'].with_user(reader).with_company(self.fresh)
        with self.assertRaises(AccessError):
            setup._liwan_write_company(self.fresh, {'fiscalyear_last_day': 30})
        self.assertEqual(self.fresh.fiscalyear_last_day, 31)

    def test_the_company_write_leaves_a_log_record_and_an_audit_event(self):
        setup = self.env['liwan.finance.setup'].with_user(
            self._user('finance_setup_audited', self.fresh, 'liwan_core.group_employee', ['finance.setup.read', 'finance.setup.manage']),
        ).with_company(self.fresh)
        with self.assertLogs('odoo.addons.liwan_finance.models.setup_service', 'INFO') as logs:
            setup._liwan_write_company(self.fresh, {'fiscalyear_last_day': 30, 'fiscalyear_last_month': '6'})
        self.assertEqual(len(logs.records), 1)
        self.assertIn(f'finance.setup.company_written company={self.fresh.id}', logs.output[0])
        self.assertIn('fields=fiscalyear_last_day, fiscalyear_last_month', logs.output[0])
        events = self.env['liwan.finance.audit.event'].search([('company_id', '=', self.fresh.id)])
        self.assertEqual(events.mapped('action'), ['company_written'])
        self.assertEqual((events.fields_written, events.res_id), ('fiscalyear_last_day, fiscalyear_last_month', self.fresh.id))

    def test_each_route_needs_its_own_capability(self):
        routes = (
            ('GET', '/api/v1/finance/setup'),
            ('PATCH', '/api/v1/finance/setup/fiscal'),
            ('POST', '/api/v1/finance/setup/fiscal/lock'),
            ('GET', '/api/v1/finance/reports/vat?date_from=2026-10-01&date_to=2026-10-31'),
        )
        allowed = {OUTSIDER_LOGIN: (), READER_LOGIN: (routes[0],), REPORTER_LOGIN: (routes[3],)}
        for login, password in (
            (OUTSIDER_LOGIN, OUTSIDER_PASSWORD), (READER_LOGIN, PASSWORD), (REPORTER_LOGIN, PASSWORD),
        ):
            self.authenticate(login, password)
            for method, route in routes:
                with self.subTest(login=login, route=route):
                    result = self._api(method, route, {'fiscalyear_last_day': 30} if method in ('PATCH', 'POST') else {})
                    if (method, route) in allowed[login]:
                        self.assertEqual(result.status_code, 200, result.text)
                    else:
                        self.assertEqual((result.status_code, result.json()['code']), (403, 'forbidden'))

    def test_writes_touch_only_the_current_company(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        self.assertEqual(self._write('PATCH', 'fiscal', {'fiscalyear_last_day': 30}).status_code, 200)
        self.assertEqual(self.fresh.fiscalyear_last_day, 30)
        self.assertEqual((self.company.fiscalyear_last_day, self.other_company.fiscalyear_last_day), (31, 31))

    def _expected_ids(self):
        """The header pair that states the identity this test's session was read for."""
        return {SETUP_EXPECTED_USER_HEADER: str(self.signed_in.id), SETUP_EXPECTED_COMPANY_HEADER: str(self.fresh.id)}

    def _audit_events(self):
        return self.env['liwan.finance.audit.event'].search_count([])

    def test_only_positive_canonical_ascii_ids_are_accepted(self):
        accepted = ('1', '31', '9007199254740991')
        refused = ('', '0', '01', '007', '+1', '-1', '1.0', '1e3', ' 1', '1 ', '1 2', '١', '1٢', '1' * 17, '9007199254740992')
        for value in accepted:
            with self.subTest(value=value):
                self.assertTrue(EXPECTED_ID_PATTERN.match(value), value)
                self.assertLessEqual(int(value), MAX_EXPECTED_ID)
        for value in refused:
            with self.subTest(value=value):
                within_contract = bool(EXPECTED_ID_PATTERN.match(value)) and len(value) <= 16 and int(value) <= MAX_EXPECTED_ID
                self.assertFalse(within_contract, value)

    def test_a_missing_or_malformed_expected_context_is_refused_before_any_effect(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        fields = ['fiscalyear_last_day', 'fiscalyear_last_month', 'tax_lock_date']
        before = self.fresh.read(fields)
        events_before = self._audit_events()
        valid = self._expected_ids()
        payload = {'fiscalyear_last_day': 30, 'tax_lock_date': '2026-06-30'}
        for headers in (
            {},
            {SETUP_EXPECTED_COMPANY_HEADER: valid[SETUP_EXPECTED_COMPANY_HEADER]},
            {SETUP_EXPECTED_USER_HEADER: valid[SETUP_EXPECTED_USER_HEADER]},
            {**valid, SETUP_EXPECTED_USER_HEADER: ''},
            {**valid, SETUP_EXPECTED_COMPANY_HEADER: ''},
            {**valid, SETUP_EXPECTED_USER_HEADER: '0'},
            {**valid, SETUP_EXPECTED_COMPANY_HEADER: '0'},
            {**valid, SETUP_EXPECTED_USER_HEADER: '01'},
            {**valid, SETUP_EXPECTED_USER_HEADER: '+1'},
            {**valid, SETUP_EXPECTED_USER_HEADER: '1.0'},
            {**valid, SETUP_EXPECTED_USER_HEADER: '9007199254740992'},
            {**valid, SETUP_EXPECTED_COMPANY_HEADER: '9' * 17},
        ):
            with self.subTest(headers=headers):
                result = self._write('PATCH', 'fiscal', payload, headers=headers)
                self.assertEqual((result.status_code, result.json()['code']), (422, 'invalid_request_context'), result.text)
        self.env.invalidate_all()
        self.assertEqual(self.fresh.read(fields), before)
        self.assertEqual(self._audit_events(), events_before)

    def test_a_stale_expected_context_is_refused_before_any_effect_in_either_company(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        reader = self.env['res.users'].sudo().search([('login', '=', READER_LOGIN)], limit=1)
        fields = ['fiscalyear_last_day', 'fiscalyear_last_month', 'tax_lock_date']
        companies = (self.fresh, self.company, self.other_company)
        before = {company.id: company.read(fields) for company in companies}
        events_before = self._audit_events()
        payload = {'fiscalyear_last_day': 30, 'tax_lock_date': '2026-06-30'}
        for headers in (
            {SETUP_EXPECTED_USER_HEADER: str(self.signed_in.id), SETUP_EXPECTED_COMPANY_HEADER: str(self.company.id)},
            {SETUP_EXPECTED_USER_HEADER: str(reader.id), SETUP_EXPECTED_COMPANY_HEADER: str(self.fresh.id)},
            {SETUP_EXPECTED_USER_HEADER: str(self.signed_in.id), SETUP_EXPECTED_COMPANY_HEADER: str(self.other_company.id)},
        ):
            with self.subTest(headers=headers):
                result = self._write('PATCH', 'fiscal', payload, headers=headers)
                self.assertEqual((result.status_code, result.json()['code']), (409, 'request_context_changed'), result.text)
                body = result.json()
                # The refusal names no identity: neither the stated one nor the authenticated one.
                self.assertNotIn('field', body)
                for stated in (str(self.signed_in.id), str(self.company.id), str(reader.id), str(self.fresh.id)):
                    self.assertNotIn(stated, body['message'])
        self.env.invalidate_all()
        for company in companies:
            self.assertEqual(company.read(fields), before[company.id])
        self.assertEqual(self._audit_events(), events_before)

    def test_the_correct_expected_context_is_accepted_and_audited_once(self):
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        events_before = self._audit_events()
        result = self._write('PATCH', 'fiscal', {'fiscalyear_last_day': 30, 'fiscalyear_last_month': 6})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((self.fresh.fiscalyear_last_day, self.fresh.fiscalyear_last_month), (30, '6'))
        self.assertEqual(self._audit_events(), events_before + 1)

    def test_the_capability_is_checked_before_the_expected_context(self):
        # A caller without the capability is refused by authorization even with a malformed context,
        # so a 422 never stands in for a missing grant.
        self.authenticate(READER_LOGIN, PASSWORD)
        for headers in (None, {}, {SETUP_EXPECTED_USER_HEADER: '0'}):
            with self.subTest(headers=headers):
                result = self._write('PATCH', 'fiscal', {'fiscalyear_last_day': 30}, headers=headers)
                self.assertEqual((result.status_code, result.json()['code']), (403, 'forbidden'), result.text)
        self.env.invalidate_all()
        self.assertEqual(self.fresh.fiscalyear_last_day, 31)

    def _setup_manager(self):
        self._user(MANAGER_NO_ADMIN_LOGIN, self.fresh, 'liwan_core.group_employee',
                   ['finance.setup.read', 'finance.setup.manage'])
        self.authenticate(MANAGER_NO_ADMIN_LOGIN, PASSWORD)

    def _post_fresh_company_entry(self):
        self.env['account.chart.template'].try_loading('sa', self.fresh)
        self._setup_manager()
        journal = self.env['account.journal'].search([
            ('company_id', '=', self.fresh.id), ('type', '=', 'general'),
        ], limit=1)
        move = self.env['account.move'].with_company(self.fresh).create({
            'journal_id': journal.id, 'move_type': 'entry', 'date': '2026-10-01',
            'line_ids': [
                Command.create({'name': 'Debit', 'account_id': self.env['account.account'].with_company(self.fresh).search([
                    ('code', '=', '400064'), ('company_ids', 'in', self.fresh.ids),
                ], limit=1).id, 'debit': 1}),
                Command.create({'name': 'Credit', 'account_id': self.env['account.account'].with_company(self.fresh).search([
                    ('code', '=', '101001'), ('company_ids', 'in', self.fresh.ids),
                ], limit=1).id, 'credit': 1}),
            ],
        })
        move.action_post()
        return move

    def test_posted_entries_refuse_a_changed_fiscal_year_end(self):
        self._post_fresh_company_entry()
        before = (self.fresh.fiscalyear_last_day, self.fresh.fiscalyear_last_month)

        result = self._write('PATCH', 'fiscal', {'fiscalyear_last_day': 30, 'fiscalyear_last_month': 6})

        self.assertEqual((result.status_code, result.json()['code']), (422, 'fiscal_year_has_posted_entries'), result.text)
        self.env.invalidate_all()
        self.assertEqual((self.fresh.fiscalyear_last_day, self.fresh.fiscalyear_last_month), before)

    def test_fiscal_year_end_can_change_before_any_posted_entry(self):
        self._setup_manager()

        result = self._write('PATCH', 'fiscal', {'fiscalyear_last_day': 30, 'fiscalyear_last_month': 6})

        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((self.fresh.fiscalyear_last_day, self.fresh.fiscalyear_last_month), (30, '6'))

    def test_posted_entries_allow_unchanged_fiscal_year_values(self):
        self._post_fresh_company_entry()
        self.authenticate(MANAGER_NO_ADMIN_LOGIN, PASSWORD)

        result = self._write('PATCH', 'fiscal', {'fiscalyear_last_day': self.fresh.fiscalyear_last_day,
                                                 'fiscalyear_last_month': int(self.fresh.fiscalyear_last_month)})

        self.assertEqual(result.status_code, 200, result.text)

    def test_posted_entries_do_not_block_lock_date_tightening(self):
        self._post_fresh_company_entry()
        self.authenticate(MANAGER_NO_ADMIN_LOGIN, PASSWORD)

        result = self._write('PATCH', 'fiscal', {'fiscalyear_lock_date': '2026-06-30'})

        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(str(self.fresh.fiscalyear_lock_date), '2026-06-30')

    def _lock(self, day='2025-12-31', **overrides):
        return self._write('POST', 'fiscal/lock', {'hard_lock_date': day, 'confirm': True, **overrides})

    def test_the_hard_lock_is_set_with_an_explicit_confirmation_and_audited(self):
        self._setup_manager()
        result = self._lock()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(set(result.json()['fiscal']), FISCAL_KEYS)
        self.assertEqual(result.json()['fiscal']['hard_lock_date'], '2025-12-31')
        self.assertEqual(self._get()['fiscal']['hard_lock_date'], '2025-12-31')
        self.env.invalidate_all()
        self.assertEqual(str(self.fresh.hard_lock_date), '2025-12-31')
        self.assertEqual(
            self._lock_events(),
            [('hard_lock_set', 'hard_lock_date', '>2025-12-31', 'res.company', self.fresh.id, self.signed_in)],
        )
        self.assertEqual(self._lock('2026-03-31').status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self._lock_events()[-1][:3], ('hard_lock_set', 'hard_lock_date', '2025-12-31>2026-03-31'))

    def test_repeating_the_hard_lock_already_in_force_changes_and_audits_nothing(self):
        self._setup_manager()
        self.assertEqual(self._lock('2025-12-31').status_code, 200)
        self.env.invalidate_all()
        events = self.env['liwan.finance.audit.event'].search_count([('company_id', '=', self.fresh.id)])
        with self.assertNoLogs('odoo.addons.liwan_finance.models.setup_service', 'INFO'):
            again = self._lock('2025-12-31')
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()['fiscal']['hard_lock_date'], '2025-12-31')
        self.env.invalidate_all()
        self.assertEqual(self.env['liwan.finance.audit.event'].search_count([('company_id', '=', self.fresh.id)]), events)
        self.assertEqual(len(self._lock_events()), 1)

    def test_the_hard_lock_needs_the_confirmation_and_a_valid_date(self):
        self._setup_manager()
        for body, field in (
            ({'hard_lock_date': '2025-12-31'}, 'confirm'),
            ({'hard_lock_date': '2025-12-31', 'confirm': False}, 'confirm'),
            ({'hard_lock_date': '2025-12-31', 'confirm': 'true'}, 'confirm'),
            ({'confirm': True}, 'hard_lock_date'),
            ({'hard_lock_date': None, 'confirm': True}, 'hard_lock_date'),
            ({'hard_lock_date': 'tomorrow', 'confirm': True}, 'hard_lock_date'),
            ({'hard_lock_date': '2999-12-31', 'confirm': True}, 'hard_lock_date'),
            ({'hard_lock_date': '2025-12-31', 'confirm': True, 'tax_lock_date': '2025-12-31'}, 'tax_lock_date'),
            ({}, None),
        ):
            with self.subTest(body=body):
                result = self._write('POST', 'fiscal/lock', body)
                self.assertEqual((result.status_code, result.json()['code']), (422, 'invalid'), result.text)
                if field:
                    self.assertEqual(result.json()['field'], field)
        self.env.invalidate_all()
        self.assertFalse(self.fresh.hard_lock_date)

    def test_the_hard_lock_can_only_move_later(self):
        self._setup_manager()
        self.assertEqual(self._lock('2025-12-31').status_code, 200)
        self.assertEqual(self._lock('2025-12-31').status_code, 200)
        self.assertEqual(self._lock('2026-03-31').status_code, 200)
        result = self._lock('2025-12-31')
        self.assertEqual((result.status_code, result.json()['code'], result.json()['field']), (422, 'lock_date_loosening', 'hard_lock_date'), result.text)
        self.assertNotIn('Odoo', result.json()['message'])
        self.env.invalidate_all()
        self.assertEqual(str(self.fresh.hard_lock_date), '2026-03-31')

    def test_nothing_clears_or_lowers_the_hard_lock(self):
        self._setup_manager()
        self.assertEqual(self._lock('2026-03-31').status_code, 200)
        for body in ({'hard_lock_date': None}, {'hard_lock_date': '2025-01-01'}):
            with self.subTest(body=body):
                result = self._write('PATCH', 'fiscal', body)
                self.assertEqual((result.status_code, result.json()['code'], result.json()['field']), (422, 'invalid', 'hard_lock_date'), result.text)
        # A soft lock below the hard lock is allowed and changes nothing about the hard one.
        self.assertEqual(self._write('PATCH', 'fiscal', {'fiscalyear_lock_date': '2025-01-01'}).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(str(self.fresh.hard_lock_date), '2026-03-31')
        with self.assertRaises(UserError):
            self.fresh.sudo().write({'hard_lock_date': False})
        with self.assertRaises(UserError):
            self.fresh.sudo().write({'hard_lock_date': '2025-01-01'})

    def test_an_entry_of_a_hard_locked_year_cannot_be_changed_through_the_orm(self):
        move = self._post_fresh_company_entry()
        self.assertEqual(self._lock('2026-10-31').status_code, 200)
        self.env.invalidate_all()
        with self.assertRaises(UserError):
            move.with_company(self.fresh).button_draft()
        with self.assertRaises(UserError):
            move.with_company(self.fresh).write({'date': '2026-10-02'})
        self.assertEqual((move.state, str(move.date)), ('posted', '2026-10-01'))

    def test_draft_entries_and_unreconciled_lines_block_the_hard_lock(self):
        move = self._post_fresh_company_entry()
        draft = move.copy({'date': '2026-01-10'})
        self.assertEqual(draft.state, 'draft')
        result = self._lock('2026-06-30')
        self.assertEqual((result.status_code, result.json()['code'], result.json()['field']), (422, 'draft_entries_in_period', 'hard_lock_date'), result.text)
        self.assertEqual(result.json()['details'], {'count': 1})
        self.assertNotIn('Odoo', result.json()['message'])
        draft.unlink()
        journal = self.env['account.journal'].search([('company_id', '=', self.fresh.id), ('type', '=', 'bank')], limit=1)
        self.env['account.bank.statement.line'].with_company(self.fresh).create({
            'journal_id': journal.id, 'amount': 100, 'date': '2026-01-10', 'payment_ref': 'unreconciled',
        })
        result = self._lock('2026-06-30')
        self.assertEqual((result.status_code, result.json()['code'], result.json()['field']), (422, 'unreconciled_bank_lines', 'hard_lock_date'), result.text)
        self.assertEqual(result.json()['details'], {'count': 1})
        self.env.invalidate_all()
        self.assertFalse(self.fresh.hard_lock_date)

    def test_the_hard_lock_is_refused_before_any_effect_without_the_capability_or_the_context(self):
        self.authenticate(READER_LOGIN, PASSWORD)
        for headers in (None, {}, {SETUP_EXPECTED_USER_HEADER: '0'}):
            with self.subTest(headers=headers):
                result = self._write('POST', 'fiscal/lock', {'hard_lock_date': '2025-12-31', 'confirm': True}, headers=headers)
                self.assertEqual((result.status_code, result.json()['code']), (403, 'forbidden'), result.text)
        self._setup_manager()
        body = {'hard_lock_date': '2025-12-31', 'confirm': True}
        stale = self._write('POST', 'fiscal/lock', body, headers={
            SETUP_EXPECTED_USER_HEADER: str(self.signed_in.id), SETUP_EXPECTED_COMPANY_HEADER: str(self.company.id),
        })
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'request_context_changed'), stale.text)
        missing = self._write('POST', 'fiscal/lock', body, headers={})
        self.assertEqual((missing.status_code, missing.json()['code']), (422, 'invalid_request_context'), missing.text)
        self.env.invalidate_all()
        self.assertFalse(self.fresh.hard_lock_date)

    def test_a_closed_feature_refuses_every_setup_route(self):
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.authenticate(ADMIN_LOGIN, PASSWORD)
        for method, route in (
            ('GET', '/api/v1/finance/setup'), ('PATCH', '/api/v1/finance/setup/fiscal'),
            ('POST', '/api/v1/finance/setup/fiscal/lock'),
        ):
            with self.subTest(route=route):
                self.assertEqual(self._api(method, route, {'fiscalyear_last_day': 30}).status_code, 403)

    def _setup_branch(self):
        """A branch below the fresh company that states a registry number and a lock date of its own."""
        branch = self.env['res.company'].create({'name': 'Finance Setup Branch', 'parent_id': self.fresh.id})
        self.fresh.write({
            'vat': SETUP_VAT, 'company_registry': SETUP_PARENT_REGISTRY,
            'fiscalyear_lock_date': SETUP_PARENT_LOCK_DATE,
        })
        branch.write({
            'company_registry': SETUP_BRANCH_REGISTRY, 'fiscalyear_lock_date': SETUP_BRANCH_LOCK_DATE,
        })
        return branch

    def _setup_grantee(self, login, branch, granted_companies, keys=('finance.setup.read',)):
        """A member of the fresh company and its branch, granted the ``keys`` capabilities in ``granted_companies``."""
        user = new_test_user(
            self.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=self.fresh.id, company_ids=[Command.set((self.fresh | branch).ids)],
        )
        permissions = self.env['liwan.access.permission'].search([('key', 'in', list(keys))])
        for company in granted_companies:
            role = self.env['liwan.access.role'].with_company(company)._liwan_access_create({
                'key': f'{login}_{company.id}', 'name_ar': login,
                'permission_ids': [Command.set(permissions.ids)],
            })
            self.env['liwan.access.assignment']._liwan_access_create({
                'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
            })
        return user

    def _switch_to(self, company):
        """Move the signed-in session to ``company``, the branch the same reader may work in."""
        result = self._api('POST', '/api/v1/me/company', {'company_id': company.id})
        self.assertEqual(result.status_code, 200, result.text)

    def _read_setup_for(self, company):
        """The setup read of a session that works in ``company``, stating that company in the precondition headers."""
        result = self._api('GET', '/api/v1/finance/setup', company=company)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _setup_identity(self, body):
        return (body['company']['name'], body['company']['vat'], body['company']['company_registry'],
                body['fiscal']['fiscalyear_lock_date'])

    def test_a_branch_only_reader_cannot_read_the_parent_setup(self):
        # The grant lives in the branch; the session works in the parent, so the parent's setup is not authorized:
        # the read is refused and its body carries none of the parent's identity or lock dates.
        branch = self._setup_branch()
        self._setup_grantee(BRANCH_READER_LOGIN, branch, [branch])
        self.authenticate(BRANCH_READER_LOGIN, PASSWORD)

        result = self._api('GET', '/api/v1/finance/setup')

        self.assertEqual(result.status_code, 403, result.text)
        self.assertEqual(result.json()['code'], 'forbidden')
        for value in (SETUP_VAT, SETUP_PARENT_REGISTRY, SETUP_PARENT_LOCK_DATE):
            self.assertNotIn(value, result.text)

    def test_the_same_reader_sees_the_branch_setup_after_switching(self):
        branch = self._setup_branch()
        self._setup_grantee(BRANCH_READER_LOGIN, branch, [branch])
        self.authenticate(BRANCH_READER_LOGIN, PASSWORD)

        self._switch_to(branch)

        self.assertEqual(
            self._setup_identity(self._read_setup_for(branch)),
            (branch.name, SETUP_VAT, SETUP_BRANCH_REGISTRY, SETUP_BRANCH_LOCK_DATE),
        )

    def test_a_branch_reader_of_the_setup_alone_counts_the_taxes_of_the_shared_chart(self):
        self.env['account.chart.template'].try_loading('sa', self.fresh)
        branch = self._setup_branch()
        reader = self._setup_grantee(BRANCH_READER_LOGIN, branch, [branch])
        self.assertFalse(self.env['account.tax'].search_count([('company_id', '=', branch.id)]))
        root_taxes = self.env['account.tax'].search([('company_id', '=', self.fresh.id)])
        self.authenticate(BRANCH_READER_LOGIN, PASSWORD)
        self._switch_to(branch)

        setup = self._read_setup_for(branch)

        self.assertEqual(setup['taxes'], {
            'sale_count': len(root_taxes.filtered(lambda tax: tax.type_tax_use == 'sale')),
            'purchase_count': len(root_taxes.filtered(lambda tax: tax.type_tax_use == 'purchase')),
            'vat_15_present': True,
        })
        self.assertNotIn('vat_15_tax_missing', setup['blockers'])
        # Only reading is widened: the taxes stay the root's to change.
        with self.assertRaises(AccessError):
            root_taxes[:1].with_user(reader).with_company(branch).write({'name': 'Renamed by a branch'})

    def test_a_dual_grant_reader_sees_only_the_selected_company(self):
        branch = self._setup_branch()
        self._setup_grantee(DUAL_READER_LOGIN, branch, [self.fresh, branch])
        self.authenticate(DUAL_READER_LOGIN, PASSWORD)

        self.assertEqual(
            self._setup_identity(self._read_setup_for(self.fresh)),
            (self.fresh.name, SETUP_VAT, SETUP_PARENT_REGISTRY, SETUP_PARENT_LOCK_DATE),
        )
        self._switch_to(branch)
        self.assertEqual(
            self._setup_identity(self._read_setup_for(branch)),
            (branch.name, SETUP_VAT, SETUP_BRANCH_REGISTRY, SETUP_BRANCH_LOCK_DATE),
        )

    def test_a_branch_only_manager_cannot_probe_the_parent_hard_lock(self):
        # The manage grant lives in the branch while the session works in the parent. Posting the parent's own
        # hard lock date must be refused, and the body must carry none of the parent's setup: the branch grant
        # neither lets the request read that setup nor reveals the date through a lock_date_loosening answer.
        branch = self._setup_branch()
        self.fresh.write({'hard_lock_date': SETUP_PARENT_HARD_LOCK_DATE})
        self._setup_grantee(
            BRANCH_MANAGER_LOGIN, branch, [branch], ('finance.setup.read', 'finance.setup.manage'),
        )
        self.authenticate(BRANCH_MANAGER_LOGIN, PASSWORD)

        result = self._write('POST', 'fiscal/lock', {
            'hard_lock_date': SETUP_PARENT_HARD_LOCK_DATE, 'confirm': True,
        })

        self.assertEqual(result.status_code, 403, result.text)
        self.assertEqual(result.json()['code'], 'forbidden')
        for value in (SETUP_VAT, SETUP_PARENT_REGISTRY, SETUP_PARENT_LOCK_DATE, SETUP_PARENT_HARD_LOCK_DATE):
            self.assertNotIn(value, result.text)
