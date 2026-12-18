# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import API, DAY, ExpenseFinanceCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.tests.common import MANAGER_LOGIN, MANAGER_PASSWORD

PREVIEW_KEYS = {'date', 'journal', 'funding', 'lines', 'debit', 'credit', 'warnings'}
PREVIEW_LINE_KEYS = {'account', 'analytic_account', 'employee', 'debit', 'credit'}


@tagged('post_install', '-at_install', 'liwan')
class TestExpensePosting(ExpenseFinanceCase):

    def _post(self, claim, user=None):
        return self.book(user or self.officer, f'claims/{claim.id}/post', claim)

    def _preview(self, claim, user=None):
        return self.call(user or self.officer, 'GET', f'{API}/claims/{claim.id}/posting-preview')

    @staticmethod
    def _shape(move):
        return sorted(
            (line.account_id.id, line.debit, line.credit, tuple(line.analytic_distribution or {}), line.partner_id.id)
            for line in move.line_ids
        )

    def test_an_out_of_pocket_claim_books_a_debit_per_line_and_one_credit_to_the_payable(self):
        claim = self.claim((40.0, 60.5))
        claim.line_ids[1].category_id = self.meals
        result = self._post(claim)
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['state'], body['finance']['entry_name'] is not None), ('posted', True))
        move = self.env['account.move'].browse(body['finance']['entry_id'])
        claim.invalidate_recordset()
        self.assertEqual((claim.state, claim.liwan_move_id, claim.revision), ('posted', move, 2))
        self.assertEqual((move.move_type, move.state, move.date, move.ref), ('entry', 'posted', DAY, claim.name))
        self.assertEqual((move.liwan_expense_origin, move.liwan_expense_claim_id), ('receipt', claim))
        self.assertFalse(move.line_ids.tax_line_id)
        self.assertEqual(
            sorted((line.account_id.code, line.debit, line.credit) for line in move.line_ids),
            sorted([(self.travel_account.code, 40.0, 0.0), (self.meals_account.code, 60.5, 0.0), (self.payable.code, 0.0, 100.5)]),
        )
        credit = move.line_ids.filtered('credit')
        self.assertEqual((credit.account_id, credit.partner_id), (self.payable, self.staff.work_contact_id))
        debit_meals = move.line_ids.filtered(lambda line: line.account_id == self.meals_account)
        self.assertEqual(debit_meals.analytic_distribution, {str(self.riyadh.id): 100})
        self.assertEqual(move._liwan_posting_kind().name, 'expense_receipt')

    def test_a_claim_is_never_booked_as_a_vendor_bill(self):
        claim = self.claim()
        with self.kinds_seen() as seen:
            self.assertEqual(self._post(claim).status_code, 200)
        self.assertEqual(set(seen), {'expense_receipt'})
        move = claim.liwan_move_id
        self.assertEqual(move.move_type, 'entry')
        self.assertFalse(move.is_purchase_document(include_receipts=True))

    def test_the_preview_is_what_posts(self):
        claim = self.claim((40.0, 60.5, 0.07))
        claim.line_ids[1].category_id = self.meals
        preview = self._preview(claim)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertEqual(set(body), PREVIEW_KEYS)
        self.assertTrue(all(set(line) == PREVIEW_LINE_KEYS for line in body['lines']))
        self.assertEqual((body['debit'], body['credit'], body['warnings'], body['funding']), (100.57, 100.57, [], 'out_of_pocket'))
        self.assertEqual((body['date'], body['journal']['id']), (DAY.isoformat(), self.general_journal.id))
        self.assertFalse(claim.liwan_move_id)
        self.assertEqual(self._post(claim).status_code, 200)
        move = claim.liwan_move_id
        shown = sorted((line['account']['id'], line['debit'], line['credit'], (line['analytic_account'] or {}).get('id')) for line in body['lines'])
        booked = sorted(
            (line.account_id.id, line.debit, line.credit, int(next(iter(line.analytic_distribution or {}), 0)) or None)
            for line in move.line_ids
        )
        self.assertEqual(shown, booked)
        credit = next(line for line in body['lines'] if line['credit'])
        self.assertEqual(credit['employee']['id'], self.staff.id)

    def test_a_sum_that_floats_do_not_add_up_still_balances(self):
        claim = self.claim((0.1, 0.2, 0.3, 33.33, 66.67))
        self.assertEqual(self._post(claim).status_code, 200)
        move = claim.liwan_move_id
        self.assertEqual((sum(move.line_ids.mapped('debit')), sum(move.line_ids.mapped('credit'))), (100.6, 100.6))

    def test_posting_twice_books_one_entry(self):
        claim = self.claim()
        revision = claim.revision
        self.assertEqual(self._post(claim).status_code, 200)
        again = self.book(self.officer, f'claims/{claim.id}/post', revision=revision)
        self.assertEqual((again.status_code, again.json()['code']), (409, 'conflict'))
        stale = self.book(self.officer, f'claims/{claim.id}/post', revision=claim.revision + 5)
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(self.env['account.move'].search_count([('liwan_expense_claim_id', '=', claim.id)]), 1)

    def test_only_an_approved_claim_posts(self):
        # The record rules show a post holder neither a draft nor a claim nobody approved, so each is a 404.
        for state in ('draft', 'submitted', 'refused', 'cancelled'):
            with self.subTest(state=state):
                result = self._post(self.claim(state=state))
                self.assertEqual((result.status_code, result.json()['code']), (404, 'not_found'), result.text)
        paid = self.claim(state='posted')
        result = self._post(paid)
        self.assertEqual((result.status_code, result.json()['code']), (409, 'conflict'), result.text)

    def test_a_locked_period_refuses_the_post_and_the_preview_warns(self):
        claim = self.claim()
        self.company.hard_lock_date = date(2026, 11, 30)
        preview = self._preview(claim)
        self.assertEqual((preview.status_code, preview.json()['warnings']), (200, [{'code': 'period_locked'}]), preview.text)
        result = self._post(claim)
        self.assertEqual((result.status_code, result.json()['code'], result.json()['field']), (422, 'period_locked', 'date'), result.text)
        claim.invalidate_recordset()
        self.assertEqual((claim.state, bool(claim.liwan_move_id)), ('approved', False))

    def test_a_missing_mapping_is_refused_by_the_preview_and_the_post(self):
        claim = self.claim((10.0, 20.0))
        claim.line_ids[1].category_id = self.meals
        self.meals.account_id = False
        for call in (self._preview, self._post):
            result = call(claim)
            self.assertEqual((result.status_code, result.json()['code']), (422, 'settings_incomplete'), result.text)
            self.assertEqual(result.json()['details']['categories'], [self.meals.id])
        self.meals.account_id = self.meals_account
        self.settings.journal_id = False
        result = self._post(claim)
        self.assertEqual((result.status_code, result.json()['details']['journal']), (422, False), result.text)
        self.settings.journal_id = self.general_journal
        self.settings.employee_payable_account_id = False
        self.assertEqual(self._post(claim).json()['details']['credit_account'], False)
        self.assertFalse(self.env['account.move'].search_count([('liwan_expense_claim_id', '=', claim.id)]))

    def test_a_refused_entry_leaves_the_claim_approved_and_books_nothing(self):
        claim = self.claim()
        model = type(self.env['account.move'])
        with self.assertRaises(ApiError), self.env.cr.savepoint(), patch.object(model, 'action_post', side_effect=UserError('refused')):
            claim.with_user(self.officer).action_post(claim.revision)
        claim.invalidate_recordset()
        self.assertEqual((claim.state, bool(claim.liwan_move_id), claim.revision), ('approved', False, 1))
        self.assertFalse(self.env['account.move'].search_count([('liwan_expense_claim_id', '=', claim.id)]))

    def test_a_posted_expense_entry_cannot_be_reset_cancelled_or_deleted(self):
        claim = self.claim()
        self.assertEqual(self._post(claim).status_code, 200)
        move = claim.liwan_move_id
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        res = self.api('POST', f'/api/v1/finance/entries/{move.id}/reset-to-draft')
        self.assertEqual(res.status_code, 422, res.text)
        with self.assertRaises(UserError):
            move.button_cancel()
        with self.assertRaises(UserError):
            move.unlink()
        self.assertEqual(move.state, 'posted')

    def test_posting_needs_both_the_expense_and_the_finance_capability(self):
        claim = self.claim()
        accountant = self.user_with('ef_accountant', ['hr.employees.read', 'finance.entries.read', 'finance.entries.manage', 'finance.entries.post'])
        clerk = self.user_with('ef_clerk', ['hr.employees.read', 'hr.expenses.post'])
        for user in (accountant, clerk, self.hr_manager, self.claimant):
            for result in (self._post(claim, user), self._preview(claim, user)):
                self.assertEqual((result.status_code, result.json()['code']), (403, 'forbidden'), result.text)
        claim.invalidate_recordset()
        self.assertEqual(claim.state, 'approved')

    def test_the_claimant_never_books_their_own_claim(self):
        own = self._user_officer_claimant()
        claim = self.claim(employee=own)
        for result in (self._post(claim, own.user_id), self._preview(claim, own.user_id)):
            self.assertEqual(result.status_code, 403, result.text)
        claim.invalidate_recordset()
        self.assertEqual(claim.state, 'approved')
        self.assertEqual(self._post(claim).status_code, 200)

    def _user_officer_claimant(self):
        user = self._user('ef_officer_claimant', ['liwan_hr.role_expense_officer'])
        return self._employee('Officer Claimant', user)

    def test_the_claim_offers_post_only_to_a_poster_with_the_finance_capability(self):
        claim = self.claim()
        offered = {user.login: self.call(user, 'GET', f'{API}/claims/{claim.id}').json() for user in (self.officer, self.hr_manager)}
        self.assertIn('post', offered['ef_officer']['allowed_actions'])
        self.assertNotIn('post', offered['ef_hr']['allowed_actions'])
        self.assertIsNone(offered['ef_officer']['finance'])
        self.assertEqual(self._post(claim).status_code, 200)
        shown = self.call(self.officer, 'GET', f'{API}/claims/{claim.id}').json()
        self.assertEqual((shown['state'], shown['finance']['entry_id'], shown['allowed_actions']), ('posted', claim.liwan_move_id.id, ['pay']))
        hidden = self.call(self.hr_manager, 'GET', f'{API}/claims/{claim.id}').json()
        self.assertEqual((hidden['finance']['entry_id'], hidden['finance']['entry_name']), (claim.liwan_move_id.id, None))

    def test_a_claim_of_another_company_is_a_404(self):
        outsider = self._employee('Other Company Employee', company=self.other_company)
        other_category = self.env['liwan.hr.expense.category'].search([('company_id', '=', self.other_company.id), ('code', '=', 'travel')])
        claim = self.claim(employee=outsider, category=other_category)
        for result in (self._post(claim), self._preview(claim)):
            self.assertEqual(result.status_code, 404, result.text)

    def test_a_staged_entry_keeps_the_claim_approved_until_another_user_posts_it(self):
        self.separate_duties('expense_entry')
        claim = self.claim()
        first = self._post(claim)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()['state'], 'approved')
        draft = self.env['account.move'].browse(first.json()['finance']['draft_entry_id'])
        self.assertEqual((draft.state, draft._liwan_posting_kind().name), ('draft', 'expense_receipt'))
        claim.invalidate_recordset()
        self.assertEqual((claim.state, bool(claim.liwan_move_id), claim.revision), ('approved', False, 2))
        with self.assertRaises(UserError):
            draft.write({'ref': 'Not from the claim'})
        self.assertEqual(self._post(claim).status_code, 403)
        finisher = self._user('ef_finisher', ['liwan_hr.role_expense_officer'])
        finished = self._post(claim, finisher)
        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertEqual((finished.json()['state'], finished.json()['finance']['entry_id']), ('posted', draft.id))
        self.assertEqual(draft.state, 'posted')

    def test_the_expense_kinds_are_registered_and_none_is_a_system_kind(self):
        kinds = self.env['account.move']._liwan_posting_kinds()
        names = {'expense_receipt', 'expense_payment', 'custody_issue', 'custody_return'}
        self.assertEqual(names - set(kinds), set())
        self.assertFalse(any(kinds[name].system for name in names))
        self.assertEqual({name: (kinds[name].policy, kinds[name].family) for name in names}, {
            'expense_receipt': ('expense_entry', 'entries'), 'expense_payment': ('expense_payment', 'payments'),
            'custody_issue': ('expense_payment', 'payments'), 'custody_return': ('expense_payment', 'payments'),
        })
        policies = self.env['liwan.finance.settings']._liwan_effective(self.company).policy_ids.mapped('kind')
        self.assertLessEqual({'expense_entry', 'expense_payment'}, set(policies))
