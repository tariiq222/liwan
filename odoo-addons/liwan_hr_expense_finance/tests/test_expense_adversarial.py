# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import API, DAY, ExpenseFinanceCase
from odoo.addons.liwan_hr.tests.common import set_hr_feature


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseAdversarial(ExpenseFinanceCase):
    """Attacks on the booking of claims and custody that the feature tests do not make: overdraw, stale steps, switches."""

    def _post(self, claim, user=None):
        return self.book(user or self.officer, f'claims/{claim.id}/post', claim)

    def _pay(self, claim, user=None):
        return self.book(user or self.officer, f'claims/{claim.id}/payment', claim, journal_id=self.bank_journal.id, date=DAY.isoformat())

    def _return(self, custody, amount):
        return self.book(self.officer, f'custody/{custody.id}/returns', custody, journal_id=self.bank_journal.id, date=DAY.isoformat(), amount=amount)

    def test_two_approved_custody_claims_cannot_spend_more_than_the_custody_holds(self):
        custody = self.issued_custody(300.0)
        first = self.claim((200.0,), funding='custody', custody=custody)
        second = self.claim((200.0,), funding='custody', custody=custody)
        self.assertEqual(self._post(first).status_code, 200)
        refused = self._post(second)
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'custody_insufficient'), refused.text)
        second.invalidate_recordset()
        custody.invalidate_recordset()
        self.assertEqual((second.state, bool(second.liwan_move_id), custody.balance), ('approved', False, 100.0))
        fits = self.claim((100.0,), funding='custody', custody=custody)
        self.assertEqual(self._post(fits).status_code, 200)
        custody.invalidate_recordset()
        self.assertEqual(custody.balance, 0.0)

    def test_a_closed_custody_takes_no_more_claims(self):
        custody = self.issued_custody(100.0)
        spent = self.claim((100.0,), funding='custody', custody=custody)
        self.assertEqual(self._post(spent).status_code, 200)
        self.assertEqual(self.book(self.officer, f'custody/{custody.id}/close', custody).status_code, 200)
        late = self.claim((1.0,), funding='custody', custody=custody)
        refused = self._post(late)
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'custody_insufficient'), refused.text)

    def test_a_custody_with_a_return_waiting_for_finance_does_not_close_at_zero(self):
        custody = self.issued_custody(300.0)
        self.draft_payments()
        waiting = self._return(custody, 100.0)
        self.assertEqual(waiting.status_code, 200, waiting.text)
        self.assertEqual(custody.return_ids.mapped('state'), ['draft'])
        spend = self.claim((300.0,), funding='custody', custody=custody)
        self.assertEqual(self._post(spend).status_code, 200)
        custody.invalidate_recordset()
        self.assertEqual(custody.balance, 0.0)
        refused = self.book(self.officer, f'custody/{custody.id}/close', custody)
        self.assertEqual((refused.status_code, refused.json()['code'], refused.json()['field']), (422, 'invalid', 'state'), refused.text)
        custody.invalidate_recordset()
        self.assertEqual(custody.state, 'issued')

    def test_a_return_never_takes_the_balance_below_zero_even_after_claims(self):
        custody = self.issued_custody(300.0)
        self.assertEqual(self._post(self.claim((250.0,), funding='custody', custody=custody)).status_code, 200)
        over = self._return(custody, 100.0)
        self.assertEqual((over.status_code, over.json()['code']), (422, 'custody_insufficient'), over.text)
        self.assertEqual(self._return(custody, 50.0).status_code, 200)
        custody.invalidate_recordset()
        self.assertEqual(custody.balance, 0.0)

    def test_every_booking_step_refuses_a_stale_revision(self):
        claim = self.claim()
        stale = self.book(self.officer, f'claims/{claim.id}/post', revision=claim.revision + 3)
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(self._post(claim).status_code, 200)
        claim.invalidate_recordset()
        pay = self.book(self.officer, f'claims/{claim.id}/payment', revision=claim.revision + 3, journal_id=self.bank_journal.id, date=DAY.isoformat())
        self.assertEqual(pay.status_code, 409, pay.text)
        custody = self.custody(200.0)
        body = {'journal_id': self.bank_journal.id, 'date': DAY.isoformat()}
        self.assertEqual(self.book(self.officer, f'custody/{custody.id}/issue', revision=custody.revision + 3, **body).status_code, 409)
        issued = self.issued_custody(200.0)
        self.assertEqual(self.book(self.officer, f'custody/{issued.id}/returns', revision=issued.revision + 3, amount=10.0, **body).status_code, 409)
        self.assertEqual(self.book(self.officer, f'custody/{issued.id}/close', revision=issued.revision + 3).status_code, 409)
        for record in (claim, custody, issued):
            record.invalidate_recordset()
        self.assertEqual((claim.state, custody.state, issued.state), ('posted', 'draft', 'issued'))

    def test_a_claim_held_by_a_claim_stage_is_not_paid_before_it_is_posted(self):
        claim = self.claim()
        early = self._pay(claim)
        self.assertEqual((early.status_code, early.json()['code']), (409, 'conflict'), early.text)
        claim.invalidate_recordset()
        self.assertEqual((claim.state, bool(claim.liwan_payment_id)), ('approved', False))

    def test_the_officer_who_holds_a_custody_never_books_a_claim_against_it(self):
        holder_user = self._user('ef_holder_claimant', ['liwan_hr.role_expense_officer'])
        holder = self._employee('Officer With Custody', holder_user)
        custody = self.custody(300.0, employee=holder)
        self.assertEqual(self.book(self.officer, f'custody/{custody.id}/issue', custody, journal_id=self.bank_journal.id, date=DAY.isoformat()).status_code, 200)
        claim = self.claim((50.0,), funding='custody', custody=custody, employee=holder)
        self.assertEqual(self._post(claim, holder_user).status_code, 403)
        self.assertEqual(self.call(holder_user, 'GET', f'{API}/claims/{claim.id}/posting-preview').status_code, 403)
        claim.invalidate_recordset()
        self.assertEqual(claim.state, 'approved')
        self.assertEqual(self._post(claim).status_code, 200)

    def test_without_the_finance_application_nothing_is_offered_or_booked(self):
        claim = self.claim()
        custody = self.custody(100.0)
        set_hr_feature(self, 'finance.enabled', False)
        for path, record in ((f'claims/{claim.id}/post', claim), (f'custody/{custody.id}/issue', custody)):
            with self.subTest(path=path):
                result = self.book(self.officer, path, record, journal_id=self.bank_journal.id, date=DAY.isoformat())
                self.assertNotEqual(result.status_code, 200, result.text)
        shown = self.call(self.officer, 'GET', f'{API}/claims/{claim.id}')
        if shown.status_code == 200:
            self.assertNotIn('post', shown.json()['allowed_actions'])
        claim.invalidate_recordset()
        custody.invalidate_recordset()
        self.assertEqual((claim.state, bool(claim.liwan_move_id), custody.state, bool(custody.liwan_payment_id)), ('approved', False, 'draft', False))
        self.assertFalse(self.env['account.move'].search_count([('liwan_expense_claim_id', '=', claim.id)]))
