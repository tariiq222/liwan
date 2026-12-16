# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import Command
from odoo.tests import new_test_user, tagged

from .write_common import PASSWORD, LiwanFinanceWriteCase

CURRENCIES = '/api/v1/finance/currencies'
RATES = f'{CURRENCIES}/USD/rates'
SETTINGS = '/api/v1/finance/settings'
FISCAL = '/api/v1/finance/setup/fiscal'
DAY = '2025-01-31'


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
