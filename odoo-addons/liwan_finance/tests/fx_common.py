# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Shared fixture and route helpers of the currency-rate and FX revaluation tests."""
from odoo import Command

from .write_common import LiwanFinanceWriteCase

CURRENCIES = '/api/v1/finance/currencies'
RATES = f'{CURRENCIES}/USD/rates'
SETTINGS = '/api/v1/finance/settings'
FISCAL = '/api/v1/finance/setup/fiscal'
RUNS = '/api/v1/finance/fx-revaluations'
DAY = '2025-01-31'
LATER = '2025-02-28'
# The closing quotation on DAY: company currency units per one USD.
CLOSING = 4.0


class FxRevaluationCase(LiwanFinanceWriteCase):
    """A USD receivable of 100 at 3.75 SAR and the closing rate of 4.00 on 2025-01-31."""

    fixture_item = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usd = cls.env.ref('base.USD')
        cls.usd.active = True

    def setUp(self):
        super().setUp()
        self.rate = self.rate_row(self.company, DAY, CLOSING)
        self.account = self.partner.with_company(self.company).property_account_receivable_id
        if self.fixture_item:
            self.item = self.entry(100, 375, '2025-01-01')

    def rate_row(self, company, day, quotation):
        """A root quotation of the USD at ``quotation`` company-currency units per one USD."""
        return self.env['res.currency.rate'].create({
            'currency_id': self.usd.id, 'company_id': company.id, 'name': day, 'rate': 1 / quotation,
        })

    def entry(self, amount, balance, day, partner=None, account=None, company=None, currency=None):
        """A posted USD journal item on the receivable (negative amount: a credit) and its counterpart."""
        company = company or self.company
        account = account or (partner or self.partner).with_company(company).property_account_receivable_id
        currency = currency or self.usd
        move = self.env['account.move'].with_company(company).create({
            'date': day, 'journal_id': self._journal(company, 'general').id,
            'line_ids': [Command.create({
                'account_id': account.id, 'partner_id': (partner or self.partner).id,
                'currency_id': currency.id, 'amount_currency': amount, 'balance': balance,
                'date_maturity': day,
            }), Command.create({'account_id': self._journal(company, 'bank').default_account_id.id, 'balance': -balance})],
        })
        move.action_post()
        return move.line_ids.filtered(lambda line: line.account_id == account)

    def preview(self, day=DAY):
        result = self.api('GET', f'{RUNS}/preview?date={day}')
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def post(self, day=DAY):
        preview = self.preview(day)
        self.assertFalse(preview['blockers'])
        result = self.api('POST', RUNS, json={'date': day, 'basis_digest': preview['basis_digest']})
        self.assertEqual(result.status_code, 201, result.text)
        self.assertFalse(result.json()['stale'])
        return result.json()

    def settings(self, **values):
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={**values, 'revision': revision})
        self.assertEqual(result.status_code, 200, result.text)

    def cancel(self, run):
        result = self.api('POST', f'{RUNS}/{run["id"]}/cancel', json={'revision': run['revision'], 'reason': 'Correction'})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['state'], 'cancelled')
        return result.json()

    def fx_lines(self, company=None):
        return self.env['account.move.line'].search([
            ('company_id', '=', (company or self.company).id), ('liwan_fx_line_id', '!=', False),
        ])
