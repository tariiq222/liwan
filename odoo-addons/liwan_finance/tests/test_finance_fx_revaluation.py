# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import Command, fields
from odoo.tests import tagged

from .oca_common import BANK_LINES
from .test_finance_currency import DAY, FISCAL, SETTINGS
from .write_common import PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

RUNS = '/api/v1/finance/fx-revaluations'
LATER = '2025-02-28'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceFxRevaluation(LiwanFinanceWriteCase):
    def setUp(self):
        super().setUp()
        self.usd = self.env.ref('base.USD')
        self.usd.active = True
        self.rate = self.env['res.currency.rate'].create({
            'currency_id': self.usd.id, 'company_id': self.company.id, 'name': DAY, 'rate': 1 / 4,
        })
        self.account = self.partner.with_company(self.company).property_account_receivable_id
        self.item = self.entry(100, 375, '2025-01-01')

    def entry(self, amount, balance, day, partner=None, account=None):
        move = self.env['account.move'].with_company(self.company).create({
            'date': day, 'journal_id': self._journal(self.company, 'general').id,
            'line_ids': [Command.create({
                'account_id': (account or self.account).id, 'partner_id': (partner or self.partner).id,
                'currency_id': self.usd.id, 'amount_currency': amount, 'balance': balance,
                'date_maturity': day,
            }), Command.create({'account_id': self.bank.default_account_id.id, 'balance': -balance})],
        })
        move.action_post()
        return move.line_ids.filtered(lambda line: line.account_id == (account or self.account))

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

    def test_post_reversal_cancel_and_rerun(self):
        other = self.entry(-50, -190, DAY, partner=self.vendor)
        run = self.post()
        self.assertEqual((run['gain'], run['loss']), (25, 10))
        self.assertEqual((self.item.amount_residual_currency, other.amount_residual_currency), (100, -50))
        moves = self.env['account.move'].browse([run['move_id'], run['reversal_move_id']])
        self.assertEqual(self.api('GET', RUNS).json()['total'], 1)
        for move in moves:
            url = f'/api/v1/finance/entries/{move.id}'
            self.assertEqual(self.api('GET', url).status_code, 200)
            for method, endpoint in (('PATCH', url), ('DELETE', url), ('POST', url + '/reset-to-draft')):
                self.assertRefused(self.api(method, endpoint, json={}), 422, 'fx_revaluation_managed')
            self.assertEqual(move.state, 'posted')
            self.assertFalse(move.reversed_entry_id)
            self.assertEqual(move._liwan_posting_kind().name, 'fx_revaluation')
            self.assertFalse(any(move.line_ids.mapped('amount_currency')))
            self.assertTrue(all(move.line_ids.filtered('liwan_fx_line_id').mapped('reconciled')))
            with self.assertRaises(PostingRefused):
                move._reverse_moves()
        self.assertRefused(self.api('POST', RUNS, json={'date': DAY, 'basis_digest': run['basis_digest']}), 409, 'fx_revaluation_exists')
        self.cancel(run)
        self.post()

    def test_methods_and_switches(self):
        self.settings(fx_reversal='none', fx_revaluation_method='account_balances')
        self.assertIsNone(self.post()['move_id'])
        self.settings(fx_revaluation_method='open_items')
        run = self.post(LATER)
        self.assertIsNone(run['reversal_move_id'])
        self.settings(fx_reversal='next_day')
        next_run = self.post('2025-03-31')
        self.assertEqual(next_run['lines']['items'][0]['previous'], 25)
        self.assertTrue(next_run['reversal_move_id'])
        self.assertFalse(self.api('GET', f'{RUNS}/{run["id"]}').json()['can_cancel'])
        self.settings(fx_reversal='none')
        self.assertEqual(self.post('2025-04-30')['gain'], 25)

    def test_preview_refusals_and_empty_run(self):
        payload = {'date': DAY, 'basis_digest': self.preview()['basis_digest']}
        self.rate.rate = 1 / 4.1
        self.assertRefused(self.api('POST', RUNS, json=payload), 409, 'fx_revaluation_changed')
        self.rate.unlink()
        self.assertEqual(self.preview()['blockers'][0]['code'], 'missing_exchange_rate')
        self.assertRefused(self.api('POST', RUNS, json=payload), 422, 'missing_exchange_rate')
        self.company.currency_exchange_journal_id = False
        self.assertRefused(self.api('POST', RUNS, json=payload), 422, 'exchange_config_missing')
        tomorrow = fields.Date.today() + timedelta(days=1)
        self.assertRefused(self.api('GET', f'{RUNS}/preview?date={tomorrow}'), 422, 'invalid')

    def test_no_double_and_undo(self):
        self.settings(fx_reversal='none')
        run = self.post()
        payment = self.entry(-40, -164, LATER)
        (self.item | payment).reconcile()
        self.assertEqual(self.item.amount_residual_currency, 60)
        self.assertEqual(self.preview('2025-03-31')['lines']['items'][0]['previous'], 15)
        self.assertFalse(self.api('GET', f'{RUNS}/{run["id"]}').json()['stale'])
        self.item.remove_move_reconcile()
        self.assertEqual(self.preview('2025-03-31')['lines']['items'][0]['previous'], 25)
        (self.item | payment | self.entry(-60, -246, LATER)).reconcile()
        self.assertEqual(self.item.amount_residual_currency, 0)
        fx = self.env['account.move.line'].search([('liwan_fx_line_id.item_id', '=', self.item.id)])
        self.assertEqual(sum(fx.mapped('balance')), 0)
        self.assertTrue(all(fx.mapped('reconciled')))

    def test_backdated_settlement_blocks_lock(self):
        self.settings(fx_reversal='none')
        run = self.post()
        (self.item | self.entry(-100, -395, DAY)).reconcile()
        self.assertTrue(self.api('GET', f'{RUNS}/{run["id"]}').json()['stale'])
        result = self.setup_api('PATCH', FISCAL, user=self.manager, company=self.company, json={'fiscalyear_lock_date': DAY})
        self.assertRefused(result, 422, 'fx_revaluation_stale')
        self.cancel(run)
        self.assertIsNone(self.post()['move_id'])

    def test_missing_post_and_locked(self):
        self.force_lock(date.fromisoformat(DAY), company=self.company)
        payload = {'date': DAY, 'basis_digest': self.preview()['basis_digest']}
        self.assertRefused(self.api('POST', RUNS, json=payload), 422, 'period_locked')
        self.user_with('currency_no_post', ['finance.currency.read', 'finance.currency.manage'])
        self.authenticate('currency_no_post', PASSWORD)
        self.assertRefused(self.api('POST', RUNS, json=payload), 403, 'forbidden')

    def assert_realized_only(self):
        accounts = self.company.income_currency_exchange_account_id | self.company.expense_currency_exchange_account_id
        profit = self.env['account.move.line'].search([
            ('account_id', 'in', accounts.ids), ('parent_state', '=', 'posted'), ('company_id', '=', self.company.id),
        ])
        self.assertEqual(sum(profit.mapped('balance')), -35)
        self.assertEqual(self.item.amount_residual_currency, 0)

    def test_late_run_on_already_settled_item(self):
        self.settings(fx_reversal='none')
        (self.item | self.entry(-100, -410, LATER)).reconcile()
        self.assert_realized_only()
        run = self.post()
        self.assertEqual(run['gain'], 25)
        self.assertTrue(run['release_move_ids'])
        self.assert_realized_only()

    def test_a1_policy_and_autopost(self):
        self.user_with('fx_checker', ['finance.approvals.review', 'finance.entries.read'])
        self.settings(modules={'approvals': True})
        revision = self.api('GET', SETTINGS).json()['revision']
        process = self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision})
        self.assertEqual(process.status_code, 201, process.text)
        self.settings(policy={'entry': {'approval': 'always', 'segregation': 'create_approve_post'}})
        today = fields.Date.today()
        run = self.post(today.isoformat())
        reversal = self.env['account.move'].browse(run['reversal_move_id'])
        self.assertEqual((reversal.state, reversal.auto_post), ('draft', 'at_date'))
        self.assertEqual(self.env['liwan.finance.fx.revaluation']._liwan_lock_blockers(self.company, reversal.date)[0][0], 'fx_reversal_pending')
        with freeze_time(today + timedelta(days=2)), patch.object(type(self.env['ir.cron']), '_commit_progress'), patch.object(self.env.cr, 'rollback'):
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual(reversal.state, 'posted')
        self.assertTrue(reversal.line_ids.filtered('liwan_fx_line_id').reconciled)

    def test_cancel_removes_scheduled_reversal(self):
        run = self.post(fields.Date.today().isoformat())
        self.cancel(run)
        self.assertFalse(self.env['account.move'].browse(run['reversal_move_id']).exists())

    def test_account_balance_and_open_item_scopes(self):
        account = self.env['account.account'].with_company(self.company).create({
            'code': '11009891', 'name': 'USD cash', 'account_type': 'asset_cash', 'currency_id': self.usd.id,
        })
        self.entry(50, 185, DAY, account=account)
        self.entry(-10, -37, DAY, account=account)
        self.assertEqual(self.preview()['lines']['total'], 2)
        self.settings(fx_revaluation_method='account_balances')
        run = self.post()
        self.assertEqual(run['lines']['total'], 1)
        self.assertIsNone(run['lines']['items'][0]['item_id'])
        self.assertEqual(run['gain'], 12)

    def test_rate_change_marks_stale_and_later_date_refused(self):
        run = self.post()
        self.rate.rate = 1 / 4.05
        self.assertTrue(self.api('GET', f'{RUNS}/{run["id"]}').json()['stale'])
        self.assertRefused(self.api('POST', RUNS, json={'date': '2025-01-01', 'basis_digest': run['basis_digest']}), 422, 'fx_revaluation_later_exists')

    def test_payment_register_releases_carried_gain(self):
        self.settings(fx_reversal='none')
        self.post()
        wizard = self.env['account.payment.register'].with_company(self.company).with_context(
            active_model='account.move.line', active_ids=self.item.ids,
        ).create({'payment_date': LATER, 'journal_id': self.bank.id, 'amount': 100, 'currency_id': self.usd.id})
        wizard.action_create_payments()
        self.assertTrue(self.item.reconciled)
        fx = self.env['account.move.line'].search([('liwan_fx_line_id.item_id', '=', self.item.id)])
        self.assertEqual(sum(fx.mapped('balance')), 0)

    def test_statement_settlement_releases_gain(self):
        self.settings(fx_reversal='none')
        self.post()
        bank_line = self.env['account.bank.statement.line'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': LATER, 'amount': 400, 'foreign_currency_id': self.usd.id,
            'amount_currency': 100, 'partner_id': self.partner.id, 'payment_ref': 'USD payment',
        })
        result = self.api('POST', f'{BANK_LINES}/{bank_line.id}/reconcile', json={'move_line_ids': self.item.ids})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(self.item.reconciled)
        fx = self.env['account.move.line'].search([('liwan_fx_line_id.item_id', '=', self.item.id)])
        self.assertEqual(sum(fx.mapped('balance')), 0)

    def test_module_off_refuses_all_fx_routes(self):
        run = self.post()
        (self.item | self.entry(-100, -410, LATER)).reconcile()
        self.settings(modules={'multi_currency': False})
        url = f'{RUNS}/{run["id"]}'
        for method, path in [('GET', RUNS), ('GET', f'{RUNS}/preview?date={DAY}'), ('GET', url), ('POST', RUNS), ('POST', f'{url}/cancel')]:
            self.assertRefused(self.api(method, path), 403, 'module_disabled')

    def test_managed_guards_and_deactivation(self):
        self.settings(fx_reversal='none')
        run = self.post()
        entry = self.env['account.move'].browse(run['move_id'])
        line = entry.line_ids.filtered('liwan_fx_line_id')
        for call in [entry.button_cancel, entry.button_draft, entry.unlink, lambda: line.write({'name': 'x'}),
                     (line | self.item).reconcile, lambda: self.item.write({'liwan_fx_line_id': line.liwan_fx_line_id.id})]:
            with self.assertRaises(PostingRefused):
                call()
        result = self.api('PATCH', '/api/v1/finance/currencies/USD', json={'active': False, 'expected_active': True})
        self.assertRefused(result, 422, 'currency_in_use')

    def test_cancelling_after_settlement_restores_prior_release(self):
        self.settings(fx_reversal='none')
        self.post()
        self.settings(fx_reversal='next_day')
        second = self.post('2025-02-15')
        (self.item | self.entry(-100, -410, LATER)).reconcile()
        self.assert_realized_only()
        self.cancel(second)
        self.assert_realized_only()
