# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Acceptance of M1: a revaluation never books the same gain or loss twice.

Every scenario runs in two identical companies: the first one revalues, the second one never does. At every step
the revalued company's gain/loss accounts differ from the never-revalued company's only by the posted carrying
adjustments; once the items are settled those adjustments are zero and the total gain/loss is exactly the realised
difference. Every item keeps both of its residuals, the currency statement is untouched by the generated entries,
and no generated entry sets ``reversed_entry_id`` or carries a foreign amount.
"""
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields
from odoo.tests import tagged

from .fx_common import CLOSING, FxRevaluationCase
from .oca_common import BANK_LINES

# One calendar per mode so the one-run-per-company-and-date and no-earlier-run rules never cross scenarios.
# The next-day calendar is older: a run dated after a posted run is allowed, the other way round is refused.
SCENARIOS = {
    'next_day': ('2024-01-31', '2024-02-15', '2024-02-28', '2024-03-31', '2024-01-01'),
    'none': ('2025-01-31', '2025-02-15', '2025-02-28', '2025-03-31', '2025-01-01'),
}
QUOTATIONS = (4.00, 4.05, 4.10, 4.20)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceFxNoDouble(FxRevaluationCase):
    fixture_item = False

    def setUp(self):
        super().setUp()
        for day, day2, s1, s2, _item_day in SCENARIOS.values():
            for company in (self.company, self.other_company):
                for date, quotation in zip((day, day2, s1, s2), QUOTATIONS):
                    if company == self.company and date == '2025-01-31':
                        continue  # the shared fixture already placed the 2025 closing rate
                    self.rate_row(company, date, quotation)

    def pair(self, item_day='2025-01-01'):
        """The same 100 USD receivable booked at 3.75 in the revaluing company and in the never-revalued one."""
        return self.entry(100, 375, item_day), self.entry(100, 375, item_day, company=self.other_company)

    def settle(self, item, amount, balance, day):
        """A posted settlement in USD at an explicit company-currency amount, reconciled against ``item``."""
        line = self.entry(-amount, -balance, day, company=item.company_id)
        (item | line).reconcile()

    def pnl(self, company):
        accounts = company.income_currency_exchange_account_id | company.expense_currency_exchange_account_id
        lines = self.env['account.move.line'].search([
            ('account_id', 'in', accounts.ids), ('parent_state', '=', 'posted'), ('company_id', '=', company.id),
        ])
        return company.currency_id.round(sum(lines.mapped('balance'))) + 0.0

    def fx_lines_of(self, item, state=None):
        domain = [('liwan_fx_line_id.item_id', '=', item.id)]
        if state:
            domain.append(('parent_state', '=', state))
        return self.env['account.move.line'].search(domain)

    def pnl_now(self):
        """The gain/loss balance of both companies before a scenario starts."""
        return self.pnl(self.company), self.pnl(self.other_company)

    def assert_no_double(self, item, base_item, expected, before, *, settled=True):
        """The revalued P&L equals the never-revalued one less the posted carrying adjustments.

        ``expected`` is the realised change of the never-revalued company since ``before``. When ``settled``
        the carrying adjustments are zero too, so both companies report exactly that realised change.
        """
        posted = sum(self.fx_lines_of(item, 'posted').mapped('balance'))
        own, base = self.pnl(self.company) - before[0], self.pnl(self.other_company) - before[1]
        self.assertEqual(base, expected)
        self.assertEqual(own, expected - posted)
        for field in ('amount_residual', 'amount_residual_currency'):
            self.assertEqual(item[field], base_item[field], f'{field} moved')
        if settled:
            self.assertEqual(posted, 0)
            self.assertEqual((own, base), (expected, expected))
            self.assertTrue(all(self.fx_lines_of(item).mapped('reconciled')), 'an FX line stayed unmatched')
        fx = self.fx_lines()
        if fx:
            moves = fx.move_id
            self.assertFalse(any(moves.line_ids.mapped('amount_currency')), 'an FX entry carries a foreign amount')
            self.assertFalse(any(moves.mapped('reversed_entry_id')), 'an FX entry sets reversed_entry_id')
            self.assertTrue(all(moves.mapped('liwan_fx_role')), 'a manual entry was taken for an FX entry')

    def partner_statement(self, partner, day):
        result = self.api('GET', f'/api/v1/finance/reports/partner-statement?partner_id={partner.id}&type=outstanding&date_to={day}')
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_full_settlement_after_the_run_in_both_modes(self):
        for mode, (day, _d2, s1, _s2, item_day) in SCENARIOS.items():
            with self.subTest(mode=mode):
                self.settings(fx_reversal=mode)
                before = self.pnl_now()
                item, base_item = self.pair(item_day)
                self.post(day)
                self.settle(item, 100, 410, s1)
                self.settle(base_item, 100, 410, s1)
                self.assert_no_double(item, base_item, -35, before)

    def test_partial_then_full_settlement_matches_the_never_revalued_company(self):
        for mode, (day, _d2, s1, s2, item_day) in SCENARIOS.items():
            with self.subTest(mode=mode):
                self.settings(fx_reversal=mode)
                before = self.pnl_now()
                item, base_item = self.pair(item_day)
                self.post(day)
                self.settle(item, 40, 164, s1)
                self.settle(base_item, 40, 164, s1)
                self.assert_no_double(item, base_item, -14, before, settled=False)
                self.settle(item, 60, 246, s2)
                self.settle(base_item, 60, 246, s2)
                self.assert_no_double(item, base_item, -35, before)

    def test_two_runs_before_settlement_match_the_never_revalued_company(self):
        for mode, (day, day2, _s1, s2, item_day) in SCENARIOS.items():
            with self.subTest(mode=mode):
                self.settings(fx_reversal=mode)
                before = self.pnl_now()
                item, base_item = self.pair(item_day)
                self.post(day)
                self.post(day2)
                self.settle(item, 100, 420, s2)
                self.settle(base_item, 100, 420, s2)
                self.assert_no_double(item, base_item, -45, before)

    def test_none_to_next_day_switch_never_double_counts(self):
        day, day2, s1, s2, item_day = SCENARIOS['none']
        before = self.pnl_now()
        item, base_item = self.pair(item_day)
        self.settings(fx_reversal='none')
        self.post(day)
        self.settle(item, 40, 164, s1)
        self.settle(base_item, 40, 164, s1)
        self.assert_no_double(item, base_item, -14, before, settled=False)
        self.settings(fx_reversal='next_day')
        second = self.post(day2)
        self.assertTrue(second['reversal_move_id'])
        self.settle(item, 60, 246, s2)
        self.settle(base_item, 60, 246, s2)
        self.assert_no_double(item, base_item, -35, before)

    def test_next_day_to_none_switch_keeps_the_target_until_settlement(self):
        day, day2, _s1, s2, item_day = SCENARIOS['next_day']
        before = self.pnl_now()
        item, base_item = self.pair(item_day)
        self.settings(fx_reversal='next_day')
        self.post(day)
        self.settings(fx_reversal='none')
        self.post(day2)
        self.settle(item, 100, 420, s2)
        self.settle(base_item, 100, 420, s2)
        self.assert_no_double(item, base_item, -45, before)

    def test_unreconcile_and_reconcile_again_match_the_never_revalued_company(self):
        day, _d2, s1, s2, item_day = SCENARIOS['none']
        before = self.pnl_now()
        self.settings(fx_reversal='none')
        item, base_item = self.pair(item_day)
        self.post(day)
        self.settle(item, 40, 164, s1)
        self.settle(base_item, 40, 164, s1)
        self.assert_no_double(item, base_item, -14, before, settled=False)
        item.remove_move_reconcile()
        base_item.remove_move_reconcile()
        self.assert_no_double(item, base_item, 0, before, settled=False)
        self.assertEqual((item.amount_residual_currency, item.amount_residual), (100, 375))
        self.settle(item, 40, 164, s1)
        self.settle(base_item, 40, 164, s1)
        self.assert_no_double(item, base_item, -14, before, settled=False)
        self.settle(item, 60, 246, s2)
        self.settle(base_item, 60, 246, s2)
        self.assert_no_double(item, base_item, -35, before)

    def test_payment_register_settlement_matches_the_never_revalued_company(self):
        day, _d2, s1, _s2, item_day = SCENARIOS['none']
        before = self.pnl_now()
        self.settings(fx_reversal='none')
        item, base_item = self.pair(item_day)
        self.post(day)
        for target in (item, base_item):
            company = target.company_id
            wizard = self.env['account.payment.register'].with_company(company).with_context(
                active_model='account.move.line', active_ids=target.ids,
            ).create({
                'payment_date': s1, 'journal_id': self._journal(company, 'bank').id,
                'amount': 100, 'currency_id': self.usd.id,
            })
            wizard.action_create_payments()
        self.assert_no_double(item, base_item, -35, before)

    def test_bank_statement_settlement_matches_the_never_revalued_company(self):
        day, _d2, _s1, s2, item_day = SCENARIOS['none']
        before = self.pnl_now()
        self.settings(fx_reversal='none')
        item, base_item = self.pair(item_day)
        self.post(day)
        line = self.env['account.bank.statement.line'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': s2, 'amount': 420, 'foreign_currency_id': self.usd.id,
            'amount_currency': 100, 'partner_id': self.partner.id, 'payment_ref': 'USD payment',
        })
        result = self.api('POST', f'{BANK_LINES}/{line.id}/reconcile', json={'move_line_ids': item.ids})
        self.assertEqual(result.status_code, 200, result.text)
        self.settle(base_item, 100, 420, s2)
        self.assert_no_double(item, base_item, -45, before)

    def test_backdated_settlement_goes_stale_then_rerun_matches(self):
        day, _d2, _s1, _s2, item_day = SCENARIOS['none']
        before = self.pnl_now()
        self.settings(fx_reversal='none')
        item, base_item = self.pair(item_day)
        run = self.post(day)
        # Settled on a day inside the revalued period after the run: the as-of-D basis has changed.
        self.settle(item, 100, 395, '2025-01-20')
        self.settle(base_item, 100, 395, '2025-01-20')
        self.assertTrue(self.api('GET', f'/api/v1/finance/fx-revaluations/{run["id"]}').json()['stale'])
        locked = self.setup_api('PATCH', '/api/v1/finance/setup/fiscal', user=self.manager, company=self.company,
                                json={'fiscalyear_lock_date': day})
        self.assertRefused(locked, 422, 'fx_revaluation_stale')
        self.cancel(run)
        self.assert_no_double(item, base_item, -20, before)
        rerun = self.post(day)
        self.assertIsNone(rerun['move_id'])
        self.assert_no_double(item, base_item, -20, before)

    def test_pending_reversal_posts_before_the_realised_difference_is_compared(self):
        today = fields.Date.today()
        for company in (self.company, self.other_company):
            self.rate_row(company, today.isoformat(), CLOSING)
        before = self.pnl_now()
        self.settings(fx_reversal='next_day')
        item, base_item = self.pair(today.isoformat())
        run = self.post(today.isoformat())
        reversal = self.env['account.move'].browse(run['reversal_move_id'])
        self.assertEqual((reversal.state, reversal.auto_post), ('draft', 'at_date'))
        self.settle(item, 100, 410, today.isoformat())
        self.settle(base_item, 100, 410, today.isoformat())
        # The reversal is still pending: the posted revaluation is not yet a second gain.
        self.assertEqual((self.pnl(self.company) - before[0], self.pnl(self.other_company) - before[1]), (-60, -35))
        with freeze_time(today + timedelta(days=2)), patch.object(type(self.env['ir.cron']), '_commit_progress'), \
                patch.object(self.env.cr, 'rollback'):
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual(reversal.state, 'posted')
        self.assert_no_double(item, base_item, -35, before)

    def test_the_currency_statement_is_unchanged_by_revaluation_entries(self):
        day, _d2, _s1, s2, item_day = SCENARIOS['none']
        before = self.pnl_now()
        self.settings(fx_reversal='none')
        item, base_item = self.pair(item_day)
        statement = self.partner_statement(self.partner, s2)
        usd = [block for block in statement['currencies'] if block['currency'] == 'USD']
        self.assertEqual((len(usd), len(usd[0]['lines'])), (1, 1))
        run = self.post(day)
        self.assertEqual(self.partner_statement(self.partner, s2), statement)
        self.assert_no_double(item, base_item, 0, before, settled=False)
        self.cancel(run)
        self.assertEqual(self.partner_statement(self.partner, s2), statement)
        self.assert_no_double(item, base_item, 0, before)
