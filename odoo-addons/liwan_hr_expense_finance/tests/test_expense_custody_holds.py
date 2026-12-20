# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo.tests import tagged

from .common import API, DAY, ExpenseFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseCustodyHolds(ExpenseFinanceCase):
    """A custody keeps what its waiting claims hold, and the account it was issued against, until they are settled."""

    def _return(self, custody, amount):
        return self.book(self.officer, f'custody/{custody.id}/returns', custody, journal_id=self.bank_journal.id, date=DAY.isoformat(), amount=amount)

    def _close(self, custody):
        return self.book(self.officer, f'custody/{custody.id}/close', custody)

    def _actions(self, custody):
        return self.call(self.officer, 'GET', f'{API}/custody/{custody.id}').json()['allowed_actions']

    def test_a_return_cannot_take_what_an_approved_claim_holds(self):
        custody = self.issued_custody(1000.0)
        claim = self.claim((800.0,), funding='custody', custody=custody)
        over = self._return(custody, 500.0)
        self.assertEqual((over.status_code, over.json()['code'], over.json()['field']), (422, 'custody_insufficient', 'amount'), over.text)
        self.assertEqual(self._return(custody, 200.0).status_code, 200)
        custody.invalidate_recordset()
        self.assertEqual(custody.balance, 800.0)
        self.assertEqual(self._actions(custody), [])
        again = self._return(custody, 0.01)
        self.assertEqual((again.status_code, again.json()['code']), (422, 'custody_insufficient'), again.text)
        posted = self.book(self.officer, f'claims/{claim.id}/post', claim)
        self.assertEqual(posted.status_code, 200, posted.text)
        custody.invalidate_recordset()
        self.assertEqual((custody.balance, self._actions(custody)), (0.0, ['close']))

    def test_a_submitted_claim_holds_the_custody_too(self):
        custody = self.issued_custody(300.0)
        self.claim((250.0,), funding='custody', custody=custody, state='submitted')
        self.assertEqual(self._return(custody, 100.0).status_code, 422)
        self.assertEqual(self._return(custody, 50.0).status_code, 200)

    def test_a_custody_with_a_waiting_claim_does_not_close_and_a_refused_claim_frees_it(self):
        custody = self.issued_custody(100.0)
        spent = self.claim((100.0,), funding='custody', custody=custody)
        self.assertEqual(self.book(self.officer, f'claims/{spent.id}/post', spent).status_code, 200)
        stuck = self.claim((50.0,), funding='custody', custody=custody)
        custody.invalidate_recordset()
        self.assertEqual(custody.balance, 0.0)
        self.assertNotIn('close', self._actions(custody))
        refused = self._close(custody)
        self.assertEqual((refused.status_code, refused.json()['code'], refused.json()['field']), (422, 'invalid', 'state'), refused.text)
        self.assertIn('refuse', self.call(self.hr_manager, 'GET', f'{API}/claims/{stuck.id}').json()['allowed_actions'])
        out = self.book(self.hr_manager, f'claims/{stuck.id}/refuse', stuck, reason='Custody is spent')
        self.assertEqual((out.status_code, out.json()['state']), (200, 'refused'), out.text)
        self.assertEqual(self._actions(custody), ['close'])
        self.assertEqual(self._close(custody).status_code, 200)

    def test_an_approved_claim_with_an_entry_waiting_for_finance_is_not_refused_and_a_refused_one_has_none(self):
        self.separate_duties('expense_entry')
        claim = self.claim((40.0,))
        staged = self.book(self.officer, f'claims/{claim.id}/post', claim)
        self.assertEqual((staged.status_code, staged.json()['state']), (200, 'approved'), staged.text)
        self.assertTrue(staged.json()['finance']['draft_entry_id'])
        # The HR manager refuses claims but reads no entries: the draft is still found, and the refusal is not offered.
        self.assertNotIn('refuse', self.call(self.hr_manager, 'GET', f'{API}/claims/{claim.id}').json()['allowed_actions'])
        result = self.book(self.hr_manager, f'claims/{claim.id}/refuse', claim, reason='Not ours')
        self.assertEqual((result.status_code, result.json()['code']), (409, 'conflict'), result.text)
        claim.invalidate_recordset()
        self.assertEqual((claim.state, claim.refused_by_id), ('approved', self.env['res.users']))
        finisher = self._user('ef_finisher', ['liwan_hr.role_expense_officer'])
        self.assertEqual(self.book(finisher, f'claims/{claim.id}/post', claim).status_code, 200)

    def test_submitting_a_custody_claim_touches_the_custody_so_a_stale_check_cannot_pass(self):
        custody = self.issued_custody(300.0)
        revision = custody.revision
        claim = self.claim((100.0,), funding='custody', custody=custody, state='draft')
        result = self.book(self.claimant, f'claims/{claim.id}/submit', claim)
        self.assertEqual((result.status_code, result.json()['state']), (200, 'approved'), result.text)
        custody.invalidate_recordset()
        self.assertEqual(custody.revision, revision + 1)

    def test_an_issue_touches_the_settings_so_a_change_of_the_custody_account_cannot_pass_beside_it(self):
        revision = self.settings.revision
        self.issued_custody(200.0)
        self.settings.invalidate_recordset()
        self.assertEqual(self.settings.revision, revision + 1)
        self.assertEqual(self.patch_finance({'custody_account_id': None}, revision=revision).status_code, 409)

    def test_a_posted_claim_is_not_refused(self):
        claim = self.claim((40.0,))
        self.assertEqual(self.book(self.officer, f'claims/{claim.id}/post', claim).status_code, 200)
        result = self.book(self.hr_manager, f'claims/{claim.id}/refuse', claim, reason='Too late')
        self.assertEqual((result.status_code, result.json()['code']), (409, 'conflict'), result.text)
        claim.invalidate_recordset()
        self.assertEqual(claim.state, 'posted')

    def test_a_claim_in_a_locked_period_is_refused_instead_of_staying_stuck(self):
        claim = self.claim((40.0,))
        self.company.hard_lock_date = date(2026, 11, 30)
        locked = self.book(self.officer, f'claims/{claim.id}/post', claim)
        self.assertEqual((locked.status_code, locked.json()['code']), (422, 'period_locked'), locked.text)
        out = self.book(self.hr_manager, f'claims/{claim.id}/refuse', claim, reason='Period is closed')
        self.assertEqual((out.status_code, out.json()['state']), (200, 'refused'), out.text)

    def test_the_custody_account_stays_while_a_custody_is_issued(self):
        other = self._account('liability_payable', (self.payable,))
        self.assertEqual(self.patch_finance({'custody_account_id': other.id}).status_code, 200)
        self.assertEqual(self.patch_finance({'custody_account_id': self.custody_account.id}).status_code, 200)
        custody = self.issued_custody(200.0)
        for body in ({'custody_account_id': other.id}, {'custody_account_id': None}):
            refused = self.patch_finance(body)
            self.assertEqual((refused.status_code, refused.json()['code']), (409, 'custody_open'), refused.text)
        self.settings.invalidate_recordset()
        self.assertEqual(self.settings.custody_account_id, self.custody_account)
        same = self.patch_finance({'custody_account_id': self.custody_account.id, 'employee_payable_account_id': other.id})
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(self._return(custody, 200.0).status_code, 200)
        self.assertEqual(self._close(custody).status_code, 200)
        moved = self.patch_finance({'custody_account_id': other.id})
        self.assertEqual(moved.status_code, 200, moved.text)
