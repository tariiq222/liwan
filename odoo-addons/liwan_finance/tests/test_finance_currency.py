# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from unittest.mock import patch

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import OUTSIDER_LOGIN, OUTSIDER_PASSWORD
from .fx_common import CURRENCIES, DAY, FISCAL, LATER, RATES, SETTINGS
from .write_common import PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.serializers.currency import parse_rate


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceCurrency(LiwanFinanceWriteCase):
    def setUp(self):
        super().setUp()
        self.usd = self.env.ref('base.USD')
        self.usd.active = True

    def test_rate_direction_conflict_and_delete(self):
        payload = {'date': DAY, 'rate': 3.75}
        for rate in (True, 0, -1, '1.5'):
            self.assertRefused(self.api('POST', RATES, json={**payload, 'rate': rate}), 422, 'invalid')
        response = self.api('POST', RATES, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        rate_id = response.json()['id']
        self.assertEqual(self.usd._convert(100, self.company.currency_id, self.company, date.fromisoformat(DAY)), 375)
        self.assertRefused(self.api('POST', RATES, json=payload), 409, 'rate_exists')
        url = f'/api/v1/finance/currency-rates/{rate_id}'
        change = {'expected_rate': 3.75, 'rate': 3.8}
        self.assertEqual(self.api('PATCH', url, json=change).json()['rate'], 3.8)
        self.assertRefused(self.api('PATCH', url, json=change), 409, 'conflict')
        self.assertAlmostEqual(self.api('GET', RATES).json()['items'][0]['rate'], 3.8)
        self.assertEqual(self.api('DELETE', url).status_code, 204)
        self.assertRefused(self.api('DELETE', url), 404, 'not_found')

    def test_activation_and_scope(self):
        currency = self.env.ref('base.JPY')
        currency.active = False
        url = f'{CURRENCIES}/JPY'
        body = {'active': True, 'expected_active': False}
        self.assertTrue(self.api('PATCH', url, json=body).json()['active'])
        self.assertRefused(self.api('PATCH', url, json=body), 409, 'conflict')
        self.assertFalse(self.api('PATCH', url, json={'active': False, 'expected_active': True}).json()['active'])
        self.assertRefused(self.api('PATCH', f'{CURRENCIES}/SAR', json={'active': False, 'expected_active': True}), 422, 'invalid')
        foreign = self.env['res.currency.rate'].create({
            'currency_id': self.usd.id, 'company_id': self.other_company.id, 'name': DAY, 'rate': 1,
        })
        self.assertRefused(self.api('DELETE', f'/api/v1/finance/currency-rates/{foreign.id}'), 404, 'not_found')
        self.user_with('currency_reader', ['finance.currency.read'])
        self.authenticate('currency_reader', PASSWORD)
        self.assertEqual(self.api('GET', CURRENCIES).status_code, 200)
        self.assertRefused(self.api('POST', RATES, json={'date': DAY, 'rate': 1}), 403, 'forbidden')

    def test_settings_config_and_switch(self):
        values = self.api('GET', SETTINGS).json()
        self.assertEqual((values['fx_revaluation_method'], values['fx_reversal']), ('open_items', 'next_day'))
        patch = {'fx_revaluation_method': 'account_balances', 'fx_reversal': 'none', 'revision': values['revision']}
        result = self.api('PATCH', SETTINGS, json=patch)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['fx_revaluation_method'], 'account_balances')
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'finance_settings_changed')], limit=1)
        self.assertIn('fx_reversal', event.outcome)
        identity = {'user': self.manager, 'company': self.company}
        for journal in (self.bank, self.other_company.currency_exchange_journal_id):
            self.assertRefused(self.setup_api('PATCH', FISCAL, json={'currency_exchange_journal_id': journal.id}, **identity), 422, 'invalid')
        result = self.setup_api('PATCH', FISCAL, json={'income_currency_exchange_account_id': None}, **identity)
        self.assertIsNone(result.json()['fiscal']['income_currency_exchange_account'])
        self.assertEqual(self.api('PATCH', SETTINGS, json={'modules': {'multi_currency': False}, 'revision': 2}).status_code, 200)
        self.assertRefused(self.api('GET', CURRENCIES), 403, 'module_disabled')
        self.assertRefused(self.api('POST', RATES, json={'date': DAY, 'rate': 1}), 403, 'module_disabled')

    def test_global_rate_read_only_and_locked_change(self):
        global_rate = self.env['res.currency.rate'].create({
            'currency_id': self.usd.id, 'company_id': False, 'name': DAY, 'rate': 1 / 3.75,
        })
        self.assertRefused(self.api('DELETE', f'/api/v1/finance/currency-rates/{global_rate.id}'), 403, 'forbidden')
        self.force_lock(date.fromisoformat(DAY), company=self.company)
        self.assertRefused(self.api('POST', RATES, json={'date': DAY, 'rate': 3.9}), 422, 'period_locked')
        self.assertRefused(self.api('POST', f'{CURRENCIES}/SAR/rates', json={'date': DAY, 'rate': 1}), 422, 'invalid')

    def test_settings_branch_copy_and_conflict(self):
        change = {'fx_reversal': 'none', 'fx_revaluation_method': 'account_balances', 'revision': 1}
        self.assertEqual(self.api('PATCH', SETTINGS, json=change).status_code, 200)
        self.assertRefused(self.api('PATCH', SETTINGS, json=change), 409, 'conflict')
        branch = self.env['res.company'].create({'name': 'FX Branch', 'parent_id': self.company.id})
        row = self.env['liwan.finance.settings']._liwan_row(branch)
        self.assertEqual((row.fx_reversal, row.fx_revaluation_method), ('none', 'account_balances'))
        self.assertEqual(self.api('GET', '/api/v1/finance/setup').status_code, 200)

    def test_branch_only_manager_switch_and_root_rate_boundary(self):
        branch = self.env['res.company'].create({'name': 'FX Branch', 'parent_id': self.company.id})
        user = new_test_user(
            self.env, login='fx_branch_manager', password=PASSWORD, name='FX Branch Manager',
            groups='liwan_core.group_employee', company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id,
        }])
        self.authenticate(user.login, PASSWORD)
        self.assertRefused(self.api('POST', RATES, json={'date': DAY, 'rate': 3.8}), 403, 'forbidden')
        self.assertRefused(self.api('PATCH', SETTINGS, json={'revision': 1, 'fx_reversal': 'none'}), 403, 'forbidden')
        path = '/api/v1/finance/fx-revaluations'
        settings = self.env['liwan.finance.settings']
        settings._liwan_row(branch).module_multi_currency = False
        self.assertRefused(self.api('GET', path), 403, 'module_disabled')
        settings._liwan_row(self.company).module_multi_currency = False
        settings._liwan_row(branch).module_multi_currency = True
        self.assertEqual(self.api('GET', path).status_code, 200)
        branch.currency_exchange_journal_id = False
        response = self.api('GET', f'{path}/preview?date={DAY}')
        self.assertEqual(response.json()['blockers'][0]['code'], 'exchange_config_missing')

    def test_every_currency_route_follows_the_root_section_switch(self):
        rate = self.api('POST', RATES, json={'date': DAY, 'rate': 3.75}).json()
        rate_url = f'/api/v1/finance/currency-rates/{rate["id"]}'
        routes = (
            ('GET', CURRENCIES, None), ('GET', RATES, None),
            ('PATCH', f'{CURRENCIES}/JPY', {'active': True, 'expected_active': False}),
            ('POST', RATES, {'date': LATER, 'rate': 3.8}),
            ('PATCH', rate_url, {'rate': 3.9, 'expected_rate': 3.75}),
            ('DELETE', rate_url, None),
        )
        revision = self.api('GET', SETTINGS).json()['revision']
        switched = self.api('PATCH', SETTINGS, json={'modules': {'multi_currency': False}, 'revision': revision})
        self.assertEqual(switched.status_code, 200, switched.text)
        for method, path, body in routes:
            with self.subTest(method=method, path=path):
                self.assertRefused(self.api(method, path, json=body), 403, 'module_disabled')

    def test_capability_matrix_of_the_catalog_routes(self):
        rate = self.api('POST', RATES, json={'date': DAY, 'rate': 3.75}).json()
        rate_url = f'/api/v1/finance/currency-rates/{rate["id"]}'
        self.env.ref('base.JPY').active = False
        writes = (
            ('PATCH', f'{CURRENCIES}/JPY', {'active': True, 'expected_active': False}),
            ('POST', RATES, {'date': LATER, 'rate': 3.8}),
            ('PATCH', rate_url, {'rate': 3.9, 'expected_rate': 3.75}),
            ('DELETE', rate_url, None),
        )
        self.user_with('catalog_reader', ['finance.currency.read'])
        self.authenticate('catalog_reader', PASSWORD)
        for path in (CURRENCIES, RATES):
            self.assertEqual(self.api('GET', path).status_code, 200, path)
        for method, path, body in writes:
            with self.subTest(role='reader', method=method, path=path):
                self.assertRefused(self.api(method, path, json=body), 403, 'forbidden')
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        for method, path, body in (('GET', CURRENCIES, None), ('GET', RATES, None), *writes):
            with self.subTest(role='outsider', method=method, path=path):
                self.assertRefused(self.api(method, path, json=body), 403, 'forbidden')
        self.user_with('catalog_manager', ['finance.currency.read', 'finance.currency.manage'])
        self.authenticate('catalog_manager', PASSWORD)
        for method, path, body in writes:
            with self.subTest(role='manager', method=method, path=path):
                self.assertNotEqual(self.api(method, path, json=body).status_code, 403, path)

    def test_root_capability_is_read_in_the_root_of_a_branch_session(self):
        branch = self.env['res.company'].create({'name': 'FX Root Session Branch', 'parent_id': self.company.id})
        user = new_test_user(
            self.env, login='fx_root_in_branch', password=PASSWORD, name='FX root in branch',
            groups='liwan_core.group_employee', company_id=branch.id,
            company_ids=[Command.set((self.company | branch).ids)],
        )
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': user.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': self.company.id,
        })
        self.authenticate(user.login, PASSWORD)
        self.assertEqual(self.api('GET', CURRENCIES).status_code, 200)
        created = self.api('POST', RATES, json={'date': DAY, 'rate': 3.75})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(self.env['res.currency.rate'].browse(created.json()['id']).company_id, self.company)

    def test_rate_audit_before_and_after_and_currency_status_events(self):
        created = self.api('POST', RATES, json={'date': DAY, 'rate': 3.75})
        self.assertEqual(created.status_code, 201, created.text)
        url = f'/api/v1/finance/currency-rates/{created.json()["id"]}'
        self.assertEqual(self.api('PATCH', url, json={'rate': 3.8, 'expected_rate': 3.75}).status_code, 200)
        self.assertEqual(self.api('DELETE', url).status_code, 204)
        currency = self.env.ref('base.JPY')
        currency.active = False
        for body in ({'active': True, 'expected_active': False}, {'active': False, 'expected_active': True}):
            self.assertEqual(self.api('PATCH', f'{CURRENCIES}/JPY', json=body).status_code, 200)
        events = self.env['liwan.finance.audit.event'].search([
            ('company_id', '=', self.company.id), ('action', 'in', (
                'fx_rate_created', 'fx_rate_updated', 'fx_rate_deleted',
                'fx_currency_activated', 'fx_currency_deactivated',
            )),
        ], order='id')
        self.assertEqual(
            [(event.action, event.fields_written, event.outcome) for event in events],
            [
                ('fx_rate_created', 'date, rate', '3.75'),
                ('fx_rate_updated', 'rate', '3.75>3.8'),
                ('fx_rate_deleted', 'rate', '3.8'),
                ('fx_currency_activated', 'active', False),
                ('fx_currency_deactivated', 'active', False),
            ],
        )

    def test_rates_list_filters_pages_and_global_rows(self):
        self.api('POST', RATES, json={'date': '2025-01-15', 'rate': 3.7})
        self.api('POST', RATES, json={'date': DAY, 'rate': 3.75})
        self.env['res.currency.rate'].create({
            'currency_id': self.usd.id, 'company_id': False, 'name': '2025-01-20', 'rate': 1 / 3.72,
        })
        listed = self.api('GET', f'{RATES}?date_from=2025-01-20&date_to={DAY}').json()
        self.assertEqual(listed['total'], 2)
        self.assertEqual([(row['date'], row['company_id']) for row in listed['items']], [(DAY, self.company.id), ('2025-01-20', None)])
        page = self.api('GET', f'{RATES}?limit=1&offset=1').json()
        self.assertEqual((page['total'], len(page['items']), page['items'][0]['date']), (3, 1, '2025-01-20'))
        self.assertRefused(self.api('GET', f'{RATES}?date_from=2025-02-01&date_to=2025-01-01'), 422, 'invalid', 'date_to')
        self.assertRefused(self.api('GET', f'{CURRENCIES}?active=yes'), 422, 'invalid', 'active')

    def test_rate_payload_validation(self):
        for bad in (float('inf'), float('nan')):
            with self.subTest(bad=bad), self.assertRaises(ApiError) as err:
                parse_rate(bad)
            self.assertEqual((err.exception.status, err.exception.code, err.exception.field), (422, 'invalid', 'rate'))
        for body, field in (
            ({'date': DAY, 'rate': 1e-320}, 'rate'),
            ({'date': DAY, 'rate': 1.0, 'extra': 1}, 'extra'),
            ({'date': '2025-02-30', 'rate': 1.0}, 'date'),
            ({'date': DAY}, 'rate'),
        ):
            with self.subTest(body=body):
                self.assertRefused(self.api('POST', RATES, json=body), 422, 'invalid', field)
        rate = self.api('POST', RATES, json={'date': DAY, 'rate': 3.75}).json()
        url = f'/api/v1/finance/currency-rates/{rate["id"]}'
        self.assertRefused(self.api('PATCH', url, json={'rate': 3.9}), 422, 'invalid', 'expected_rate')
        self.assertRefused(self.api('PATCH', url, json={'rate': 3.9, 'expected_rate': 0}), 422, 'invalid', 'expected_rate')
        self.assertRefused(self.api('DELETE', url, json={'force': True}), 422, 'invalid', 'force')

    def test_deactivation_refuses_a_branch_journal_in_the_currency(self):
        branch = self.env['res.company'].create({'name': 'FX Branch Journal', 'parent_id': self.company.id})
        self.env['account.journal'].with_company(branch).create({
            'name': 'Branch USD bank', 'code': 'FXB', 'type': 'bank', 'currency_id': self.usd.id,
        })
        result = self.api('PATCH', f'{CURRENCIES}/USD', json={'active': False, 'expected_active': True})
        self.assertRefused(result, 422, 'currency_in_use')

    def test_catalog_routes_check_capability_before_lookup_and_module_switch(self):
        rate = self.api('POST', RATES, json={'date': DAY, 'rate': 3.75}).json()
        rate_url = f'/api/v1/finance/currency-rates/{rate["id"]}'
        foreign = self.env['res.currency.rate'].create({
            'currency_id': self.usd.id, 'company_id': self.other_company.id, 'name': DAY, 'rate': 1,
        })
        foreign_url = f'/api/v1/finance/currency-rates/{foreign.id}'
        missing_rate_url = '/api/v1/finance/currency-rates/999999'
        revision = self.api('GET', SETTINGS).json()['revision']
        self.assertEqual(self.api('PATCH', SETTINGS, json={'modules': {'multi_currency': False}, 'revision': revision}).status_code, 200)

        # Authorized user: missing/foreign records answer 404 even while multi_currency is off; existing records answer 403 module_disabled.
        for method, path, body in (
            ('PATCH', f'{CURRENCIES}/ZZZ', {'active': True, 'expected_active': False}),
            ('GET', f'{CURRENCIES}/ZZZ/rates', None),
            ('POST', f'{CURRENCIES}/ZZZ/rates', {'date': LATER, 'rate': 3.8}),
            ('PATCH', missing_rate_url, {'rate': 3.9, 'expected_rate': 3.75}),
            ('DELETE', missing_rate_url, None),
            ('PATCH', foreign_url, {'rate': 3.9, 'expected_rate': 1}),
            ('DELETE', foreign_url, None),
        ):
            with self.subTest(role='manager-missing', method=method, path=path):
                self.assertRefused(self.api(method, path, json=body), 404, 'not_found')
        self.assertRefused(self.api('PATCH', rate_url, json={'rate': 3.9, 'expected_rate': 3.75}), 403, 'module_disabled')

        # Reader on write routes and outsider on all routes must get 403 forbidden even when off or target is missing/invalid.
        self.user_with('catalog_reader_gate', ['finance.currency.read'])
        self.authenticate('catalog_reader_gate', PASSWORD)
        self.assertRefused(self.api('GET', CURRENCIES), 403, 'module_disabled')
        self.assertRefused(self.api('GET', f'{CURRENCIES}/ZZZ/rates'), 404, 'not_found')
        for method, path, body in (
            ('PATCH', f'{CURRENCIES}/ZZZ', {'active': True, 'expected_active': False}),
            ('PATCH', f'{CURRENCIES}/bad', {'active': True, 'expected_active': False}),
            ('POST', f'{CURRENCIES}/ZZZ/rates', {'date': LATER, 'rate': 3.8}),
            ('PATCH', rate_url, {'rate': 3.9, 'expected_rate': 3.75}),
            ('PATCH', missing_rate_url, {'rate': 3.9, 'expected_rate': 3.75}),
            ('DELETE', missing_rate_url, None),
        ):
            with self.subTest(role='reader-write', method=method, path=path):
                self.assertRefused(self.api(method, path, json=body), 403, 'forbidden')

        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        for method, path, body in (
            ('GET', CURRENCIES, None),
            ('GET', RATES, None),
            ('GET', f'{CURRENCIES}/ZZZ/rates', None),
            ('GET', f'{CURRENCIES}/bad/rates', None),
            ('PATCH', f'{CURRENCIES}/ZZZ', {'active': True, 'expected_active': False}),
            ('POST', f'{CURRENCIES}/ZZZ/rates', {'date': LATER, 'rate': 3.8}),
            ('PATCH', rate_url, {'rate': 3.9, 'expected_rate': 3.75}),
            ('PATCH', missing_rate_url, {'rate': 3.9, 'expected_rate': 3.75}),
            ('DELETE', missing_rate_url, None),
        ):
            with self.subTest(role='outsider', method=method, path=path):
                self.assertRefused(self.api(method, path, json=body), 403, 'forbidden')

    def test_deactivation_allows_archived_zeroed_non_reconcilable_and_blocks_branch_company_currency(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        cash = self.env['account.account'].with_company(self.company).create({
            'code': '11009912', 'name': 'EUR cash', 'account_type': 'asset_cash', 'currency_id': eur.id,
        })
        counter = self._journal(self.company, 'bank').default_account_id
        for amount, balance in ((50, 200), (-50, -200)):
            move = self.env['account.move'].with_company(self.company).create({
                'date': DAY, 'journal_id': self._journal(self.company, 'general').id,
                'line_ids': [
                    Command.create({'account_id': cash.id, 'currency_id': eur.id, 'amount_currency': amount, 'balance': balance}),
                    Command.create({'account_id': counter.id, 'balance': -balance}),
                ],
            })
            move.action_post()
        # Active foreign account still blocks deactivation; archiving the zeroed account allows it despite non-reconcilable lines.
        self.assertRefused(self.api('PATCH', f'{CURRENCIES}/EUR', json={'active': False, 'expected_active': True}), 422, 'currency_in_use')
        cash.active = False
        deactivated = self.api('PATCH', f'{CURRENCIES}/EUR', json={'active': False, 'expected_active': True})
        self.assertEqual(deactivated.status_code, 200, deactivated.text)
        self.assertFalse(deactivated.json()['active'])

        # A branch whose own company currency is USD blocks deactivation even for a root-only currency manager.
        companies = self.env['res.company']
        delegated = [key for key in companies._get_company_root_delegated_field_names() if key != 'currency_id']
        with patch.object(type(companies), '_get_company_root_delegated_field_names', return_value=delegated):
            usd_branch = companies.create({
                'name': 'USD Currency Branch', 'parent_id': self.company.id, 'currency_id': self.usd.id,
            })
            self.env.cr.precommit.run()
            self.env.flush_all()
        self.assertEqual(usd_branch.currency_id, self.usd)
        root_only = new_test_user(
            self.env, login='fx_root_only_cur_mgr', password=PASSWORD, name='Root Only Currency Manager',
            groups='liwan_core.group_employee', company_id=self.company.id, company_ids=[Command.set(self.company.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(root_only, [{
            'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': self.company.id,
        }])
        self.authenticate(root_only.login, PASSWORD)
        refused = self.api('PATCH', f'{CURRENCIES}/USD', json={'active': False, 'expected_active': True})
        self.assertRefused(refused, 422, 'currency_in_use')
