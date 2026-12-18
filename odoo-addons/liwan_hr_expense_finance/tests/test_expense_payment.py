# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo.tests import tagged

from .common import API, DAY, PAY_DAY, ExpenseFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestExpensePayment(ExpenseFinanceCase):

    def _posted(self, amounts=(40.0, 60.5), **kwargs):
        claim = self.claim(amounts, **kwargs)
        result = self.book(self.officer, f'claims/{claim.id}/post', claim)
        self.assertEqual(result.status_code, 200, result.text)
        claim.invalidate_recordset()
        return claim

    def _pay(self, claim, user=None, **body):
        return self.book(user or self.officer, f'claims/{claim.id}/payment', claim, **{
            'journal_id': self.bank_journal.id, 'date': PAY_DAY.isoformat(), **body,
        })

    def _owed(self, claim):
        return claim.liwan_move_id.line_ids.filtered('credit')

    def test_the_payment_clears_the_payable_and_pays_the_employee(self):
        claim = self._posted()
        result = self._pay(claim)
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['state'], body['allowed_actions']), ('paid', []))
        payment = self.env['account.payment'].browse(body['finance']['payment_id'])
        claim.invalidate_recordset()
        self.assertEqual((claim.state, claim.liwan_payment_id, claim.revision), ('paid', payment, 3))
        self.assertEqual((payment.amount, payment.payment_type, payment.state, payment.date), (100.5, 'outbound', 'in_process', PAY_DAY))
        self.assertEqual((payment.partner_id, payment.destination_account_id, payment.memo), (self.staff.work_contact_id, self.payable, claim.name))
        self.assertEqual((payment.liwan_expense_claim_id, payment.move_id.liwan_expense_origin), (claim, 'payment'))
        self.assertEqual(payment._liwan_posting_kind().name, 'expense_payment')
        self.assertTrue(self._owed(claim).reconciled)
        self.assertEqual(body['finance']['payment_name'], payment.name)
        listed = self.call(self.officer, 'GET', '/api/v1/finance/payments').json()['items']
        self.assertIn(payment.id, [row['id'] for row in listed])

    def test_a_claim_is_paid_once(self):
        claim = self._posted()
        revision = claim.revision
        self.assertEqual(self._pay(claim).status_code, 200)
        again = self.book(self.officer, f'claims/{claim.id}/payment', journal_id=self.bank_journal.id, date=PAY_DAY.isoformat(), revision=revision)
        self.assertEqual((again.status_code, again.json()['code']), (409, 'conflict'))
        self.assertEqual(self.env['account.payment'].search_count([('liwan_expense_claim_id', '=', claim.id)]), 1)

    def test_only_a_posted_out_of_pocket_claim_is_paid(self):
        approved = self.claim()
        self.assertEqual(self._pay(approved).status_code, 409)
        issued = self.issued_custody()
        funded = self.claim(funding='custody', custody=issued)
        self.assertEqual(self.book(self.officer, f'claims/{funded.id}/post', funded).status_code, 200)
        funded.invalidate_recordset()
        refused = self._pay(funded)
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'invalid'), refused.text)
        self.assertNotIn('pay', self.call(self.officer, 'GET', f'{API}/claims/{funded.id}').json()['allowed_actions'])

    def test_the_payment_journal_and_day_are_checked(self):
        claim = self._posted()
        cases = [
            ({'journal_id': self.general_journal.id}, 'journal_id'),
            ({'journal_id': self._journal(self.other_company, 'bank').id}, 'journal_id'),
            ({'date': date(2026, 11, 14).isoformat()}, 'date'),
        ]
        for body, field in cases:
            with self.subTest(field=field, body=body):
                result = self._pay(claim, **body)
                self.assertEqual((result.status_code, result.json()['field']), (422, field), result.text)
        self.assertFalse(self.env['account.payment'].search_count([('liwan_expense_claim_id', '=', claim.id)]))

    def test_a_locked_period_refuses_the_payment(self):
        claim = self._posted()
        self.company.hard_lock_date = date(2026, 11, 30)
        result = self._pay(claim)
        self.assertEqual((result.status_code, result.json()['code']), (422, 'period_locked'), result.text)

    def test_payment_needs_both_capabilities_and_never_the_claimant(self):
        claim = self._posted()
        poster = self.user_with('ef_poster', ['hr.employees.read', 'hr.expenses.post', 'finance.entries.read', 'finance.entries.manage', 'finance.entries.post'])
        payer = self.user_with('ef_payer', ['hr.employees.read', 'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post'])
        for user in (poster, payer, self.hr_manager):
            self.assertEqual(self._pay(claim, user).status_code, 403)
        own = self._employee('Paying Officer', self._user('ef_paying_officer', ['liwan_hr.role_expense_officer']))
        own_claim = self._posted(employee=own)
        self.assertEqual(self._pay(own_claim, own.user_id).status_code, 403)
        self.assertEqual(self._pay(own_claim).status_code, 200)

    def test_a_payment_awaiting_finance_leaves_the_claim_posted_and_resumes_through_the_claim(self):
        claim = self._posted()
        self.draft_payments()
        first = self._pay(claim)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()['state'], 'posted')
        draft = self.env['account.payment'].browse(first.json()['finance']['draft_payment_id'])
        self.assertEqual((draft.state, bool(draft.move_id), draft._liwan_posting_kind().name), ('draft', False, 'expense_payment'))
        claim.invalidate_recordset()
        self.assertEqual((claim.state, bool(claim.liwan_payment_id), claim.revision), ('posted', False, 3))
        self.assertFalse(self._owed(claim).reconciled)
        self.assertIn(self.call(self.officer, 'POST', f'/api/v1/finance/payments/{draft.id}/post').status_code, (403, 422))
        result = self._pay(claim)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()['state'], result.json()['finance']['payment_id']), ('paid', draft.id))
        self.assertTrue(self._owed(claim).reconciled)

    def test_a_posted_claim_survives_a_remapped_payable(self):
        claim = self._posted()
        replacement = self.payable.copy({'name': 'Remapped employee payable', 'code': 'EXPREMAP'})
        self.settings.employee_payable_account_id = replacement
        result = self._pay(claim)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(claim.liwan_payment_id.destination_account_id, self.payable)
        self.assertTrue(self._owed(claim).reconciled)

    def test_the_entry_of_a_paid_claim_keeps_its_date(self):
        claim = self._posted()
        self.assertEqual(self._pay(claim).status_code, 200)
        self.assertEqual(claim.liwan_move_id.date, DAY)
