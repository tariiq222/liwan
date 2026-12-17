# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from .common import MANAGER_PASSWORD
from .fx_common import DAY, FISCAL, LATER, RUNS, SETTINGS, FxRevaluationCase
from .oca_common import BANK_LINES
from .write_common import PASSWORD
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceFxRevaluation(FxRevaluationCase):

    def test_post_reversal_cancel_and_rerun(self):
        other = self.entry(-50, -190, DAY, partner=self.vendor)
        run = self.post()
        self.assertEqual((run['gain'], run['loss']), (25, 10))
        self.assertEqual((self.item.amount_residual_currency, other.amount_residual_currency), (100, -50))
        moves = self.env['account.move'].browse([run['move_id'], run['reversal_move_id']])
        self.assertEqual(self.api('GET', RUNS).json()['total'], 1)
        for move in moves:
            url = f'/api/v1/finance/entries/{move.id}'
            detail = self.api('GET', url)
            self.assertEqual(detail.status_code, 200)
            self.assertEqual((detail.json()['allowed_actions'], detail.json()['blocked_actions']), ([], []))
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
        blocked = self.preview()
        self.assertEqual(blocked['blockers'], [{'code': 'missing_exchange_rate', 'details': {'currencies': ['USD']}}])
        refused = self.api('POST', RUNS, json=payload)
        self.assertRefused(refused, 422, 'missing_exchange_rate')
        self.assertEqual(refused.json()['details']['currencies'], ['USD'])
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

    def test_exchange_configuration_fields_validation_and_missing_field(self):
        company = self.company
        fiscal = self.api('GET', '/api/v1/finance/setup').json()['fiscal']
        self.assertEqual(fiscal['currency_exchange_journal'], {
            'id': company.currency_exchange_journal_id.id, 'name': company.currency_exchange_journal_id.name,
        })
        self.assertEqual(fiscal['income_currency_exchange_account']['id'], company.income_currency_exchange_account_id.id)
        self.assertEqual(fiscal['expense_currency_exchange_account']['id'], company.expense_currency_exchange_account_id.id)
        income_id = company.income_currency_exchange_account_id.id

        def patch_fiscal(**body):
            return self.setup_api('PATCH', FISCAL, user=self.manager, company=company, json=body)

        for body, field in (
            ({'currency_exchange_journal_id': self._journal(self.other_company, 'general').id}, 'currency_exchange_journal_id'),
            ({'currency_exchange_journal_id': self.bank.id}, 'currency_exchange_journal_id'),
            ({'currency_exchange_journal_id': 'exchange'}, 'currency_exchange_journal_id'),
            ({'income_currency_exchange_account_id': self.other_company.income_currency_exchange_account_id.id}, 'income_currency_exchange_account_id'),
            ({'income_currency_exchange_account_id': company.expense_currency_exchange_account_id.id}, 'income_currency_exchange_account_id'),
            ({'expense_currency_exchange_account_id': company.income_currency_exchange_account_id.id}, 'expense_currency_exchange_account_id'),
            ({'expense_currency_exchange_account_id': True}, 'expense_currency_exchange_account_id'),
        ):
            with self.subTest(body=body):
                self.assertRefused(patch_fiscal(**body), 422, 'invalid', field)
        cleared = patch_fiscal(income_currency_exchange_account_id=None)
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()['fiscal']['income_currency_exchange_account'])
        preview = self.preview()
        self.assertEqual(preview['blockers'], [{
            'code': 'exchange_config_missing', 'details': {'field': 'income_currency_exchange_account_id'},
        }])
        refused = self.api('POST', RUNS, json={'date': DAY, 'basis_digest': preview['basis_digest']})
        self.assertRefused(refused, 422, 'exchange_config_missing', 'income_currency_exchange_account_id')
        self.assertEqual(refused.json()['details'], {'field': 'income_currency_exchange_account_id'})
        restored = patch_fiscal(income_currency_exchange_account_id=income_id)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertFalse(self.preview()['blockers'])

    def test_rounding_gain_loss_split_and_balanced_entries(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        company = self.company
        self.rate.rate = 1 / 4.005
        self.env['res.currency.rate'].create({
            'currency_id': eur.id, 'company_id': company.id, 'name': DAY, 'rate': 1 / 3.7,
        })
        small = self.entry(7, 26.25, '2025-01-01')
        foreign = self.entry(50, 190, '2025-01-01', currency=eur)
        preview = self.preview()
        self.assertEqual([line['currency'] for line in preview['lines']['items']], ['USD', 'USD', 'EUR'])
        rates = {quote['currency']: quote['rate'] for quote in preview['rates']}
        for line in preview['lines']['items']:
            target = company.currency_id.round(line['residual_currency'] * rates[line['currency']] - line['residual_company'])
            self.assertAlmostEqual(line['target'], target, places=2)
            self.assertAlmostEqual(line['adjustment'], target - line['previous'], places=2)
        by_currency = {row['currency']: row for row in preview['by_currency']}
        self.assertEqual(list(by_currency), ['USD', 'EUR'])
        self.assertAlmostEqual(by_currency['USD']['gain'], 25.5 + 1.79, places=2)
        self.assertAlmostEqual((by_currency['USD']['loss'], by_currency['EUR']['gain'], by_currency['EUR']['loss']), (0, 0, 5.0), places=2)
        self.assertAlmostEqual(preview['totals']['gain'], 25.5 + 1.79, places=2)
        self.assertAlmostEqual(preview['totals']['loss'], 5.0, places=2)
        self.assertAlmostEqual(preview['totals']['net'], preview['totals']['gain'] - preview['totals']['loss'], places=2)
        page = self.api('GET', f'{RUNS}/preview?date={DAY}&limit=1&offset=1').json()
        self.assertEqual((page['lines']['total'], len(page['lines']['items'])), (3, 1))
        self.assertEqual(page['totals'], preview['totals'])
        self.assertEqual(page['by_currency'], preview['by_currency'])
        self.assertEqual(page['basis_digest'], preview['basis_digest'])
        run = self.post()
        self.assertAlmostEqual(run['gain'], preview['totals']['gain'], places=2)
        self.assertAlmostEqual(run['loss'], preview['totals']['loss'], places=2)
        move = self.env['account.move'].browse(run['move_id'])
        self.assertTrue(company.currency_id.is_zero(sum(move.line_ids.mapped('debit')) - sum(move.line_ids.mapped('credit'))))
        self.assertFalse(any(move.line_ids.mapped('amount_currency')))
        self.assertEqual(len(move.line_ids.filtered('liwan_fx_line_id')), 3)
        gain_line = move.line_ids.filtered(lambda line: line.account_id == company.income_currency_exchange_account_id)
        loss_line = move.line_ids.filtered(lambda line: line.account_id == company.expense_currency_exchange_account_id)
        self.assertAlmostEqual(gain_line.balance, -(25.5 + 1.79), places=2)
        self.assertAlmostEqual(loss_line.balance, 5.0, places=2)
        self.assertEqual(
            (self.item.amount_residual_currency, small.amount_residual_currency, foreign.amount_residual_currency),
            (100, 7, 50),
        )

    def test_only_the_latest_run_can_be_cancelled(self):
        first = self.post(DAY)
        second = self.post(LATER)
        refused = self.api('POST', f'{RUNS}/{first["id"]}/cancel', json={'revision': 1, 'reason': 'Correction'})
        self.assertRefused(refused, 422, 'fx_revaluation_later_exists')
        self.assertFalse(self.api('GET', f'{RUNS}/{first["id"]}').json()['can_cancel'])
        self.assertTrue(self.api('GET', f'{RUNS}/{second["id"]}').json()['can_cancel'])
        url = f'{RUNS}/{second["id"]}/cancel'
        self.assertRefused(self.api('POST', url, json={'revision': 2, 'reason': 'Correction'}), 409, 'conflict')
        self.assertRefused(self.api('POST', url, json={'revision': 1, 'reason': '  '}), 422, 'invalid', 'reason')
        self.assertRefused(self.api('POST', url, json={'revision': '1', 'reason': 'Correction'}), 422, 'invalid', 'revision')
        self.assertRefused(self.api('POST', url, json={'revision': 1, 'reason': 'Correction', 'extra': 1}), 422, 'invalid', 'extra')
        self.assertRefused(self.api('POST', f'{RUNS}/999999/cancel', json={'revision': 1, 'reason': 'Correction'}), 404, 'not_found')
        cancelled = self.cancel(second)
        self.assertEqual(cancelled['revision'], 2)
        self.assertEqual(cancelled['cancel_reason'], 'Correction')
        self.assertEqual(cancelled['cancelled_by']['id'], self.manager.id)
        self.assertFalse(cancelled['can_cancel'])
        self.assertEqual(self.env['liwan.finance.audit.event'].search_count([
            ('action', '=', 'fx_revaluation_cancelled'), ('res_model', '=', 'liwan.finance.fx.revaluation'),
            ('res_id', '=', second['id']),
        ]), 1)
        self.assertTrue(self.api('GET', f'{RUNS}/{first["id"]}').json()['can_cancel'])

    def test_branch_run_is_judged_by_its_own_company_from_either_session(self):
        branch = self.env['res.company'].create({
            'name': 'FX Branch', 'parent_id': self.company.id,
            'country_id': self.company.country_id.id, 'currency_id': self.company.currency_id.id,
        })
        self._unlink_zatca(branch)
        accounts = self.env['account.account'].with_company(branch)
        receivable = accounts.create({
            'name': 'Branch receivable', 'code': '997100', 'account_type': 'asset_receivable', 'reconcile': True,
            'company_ids': [Command.set(branch.ids)],
        })
        income = accounts.create({
            'name': 'Branch exchange gain', 'code': '997200', 'account_type': 'income',
            'company_ids': [Command.set(branch.ids)],
        })
        expense = accounts.create({
            'name': 'Branch exchange loss', 'code': '997300', 'account_type': 'expense_other',
            'company_ids': [Command.set(branch.ids)],
        })
        branch.write({
            'currency_exchange_journal_id': self._journal(branch, 'general').id,
            'income_currency_exchange_account_id': income.id,
            'expense_currency_exchange_account_id': expense.id,
        })
        self.entry(100, 375, '2025-01-01', company=branch, account=receivable)
        self.manager.company_ids = [Command.link(branch.id)]
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id,
            'company_id': branch.id,
        })
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        self.assertEqual(self.api('POST', '/api/v1/me/company', {'company_id': branch.id}).status_code, 200)
        run = self.post()
        self.assertEqual(run['gain'], 25)
        self.assertEqual(self.api('POST', '/api/v1/me/company', {'company_id': self.company.id}).status_code, 200)
        settings = self.env['liwan.finance.settings']
        root_row, branch_row = settings._liwan_row(self.company), settings._liwan_row(branch)
        url = f'{RUNS}/{run["id"]}'
        # Parent switch on, branch switch off: the branch record is refused by the branch's switch.
        root_row.module_multi_currency, branch_row.module_multi_currency = True, False
        self.assertRefused(self.api('GET', url), 403, 'module_disabled')
        self.assertRefused(self.api('POST', f'{url}/cancel', json={'revision': 1, 'reason': 'Fix'}), 403, 'module_disabled')
        # Parent switch off, branch switch on: the branch record still answers; the root collection follows the root.
        root_row.module_multi_currency, branch_row.module_multi_currency = False, True
        self.assertEqual(self.api('GET', url).status_code, 200)
        self.assertRefused(self.api('GET', RUNS), 403, 'module_disabled')
        # Both on, parent session: lists are per company, and the branch record remains readable by its company.
        root_row.module_multi_currency = True
        self.assertEqual(self.api('GET', RUNS).json()['total'], 0)
        root_run = self.post(DAY)
        self.assertEqual([item['id'] for item in self.api('GET', RUNS).json()['items']], [root_run['id']])
        self.assertEqual(self.api('GET', url).json()['id'], run['id'])
        # Branch-only manager working in the parent session can still inspect and cancel the branch run (not the parent's).
        branch_only = new_test_user(
            self.env, login='fx_branch_record_actor', password=PASSWORD, name='FX branch record actor',
            groups='liwan_core.group_employee', company_id=self.company.id,
            company_ids=[Command.set((self.company | branch).ids)],
        )
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': branch_only.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id,
            'company_id': branch.id,
        })
        self.authenticate(branch_only.login, PASSWORD)
        self.assertEqual(self.api('GET', url).json()['id'], run['id'])
        self.assertRefused(self.api('GET', f'{RUNS}/{root_run["id"]}'), 404, 'not_found')
        cancelled = self.api('POST', f'{url}/cancel', json={'revision': 1, 'reason': 'Branch correction'})
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()['state'], 'cancelled')
        self.assertEqual(self.api('POST', '/api/v1/me/company', {'company_id': branch.id}).status_code, 200)
        listed = self.api('GET', RUNS).json()
        self.assertEqual([(item['id'], item['state']) for item in listed['items']], [(run['id'], 'cancelled')])

    def test_bank_proposals_and_reconcile_exclude_fx_lines(self):
        self.settings(fx_reversal='none')
        run = self.post()
        fx_line = self.env['account.move'].browse(run['move_id']).line_ids.filtered('liwan_fx_line_id')
        self.assertEqual(len(fx_line), 1)
        self.assertFalse(fx_line.reconciled)
        bank_line = self.env['account.bank.statement.line'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': LATER, 'amount': 25,
            'partner_id': self.partner.id, 'payment_ref': 'Match check',
        })
        proposals = self.api('GET', f'{BANK_LINES}/{bank_line.id}/reconcile-proposals')
        self.assertEqual(proposals.status_code, 200, proposals.text)
        proposed_ids = {row['id'] for row in proposals.json()['items']}
        self.assertIn(self.item.id, proposed_ids)
        self.assertNotIn(fx_line.id, proposed_ids)
        refused = self.api('POST', f'{BANK_LINES}/{bank_line.id}/reconcile', json={'move_line_ids': fx_line.ids})
        self.assertRefused(refused, 422, 'invalid', 'move_line_ids')

    def test_closing_preview_and_close_refuse_stale_revaluation(self):
        self.settings(fx_reversal='none')
        run = self.post()
        (self.item | self.entry(-100, -395, DAY)).reconcile()
        preview = self.api('GET', '/api/v1/finance/fiscal-years/2025/closing-preview')
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['blockers'][0]['code'], 'fx_revaluation_stale')
        closed = self.api('POST', '/api/v1/finance/fiscal-years/2025/close', json={})
        self.assertRefused(closed, 422, 'fx_revaluation_stale')
        self.cancel(run)
        self.assertIsNone(self.post()['move_id'])
        after = self.api('GET', '/api/v1/finance/fiscal-years/2025/closing-preview')
        self.assertEqual(after.status_code, 200, after.text)
        self.assertNotIn('fx_revaluation_stale', [b['code'] for b in after.json()['blockers']])
