# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import API, DAY, ExpenseFinanceCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.tests.write_common import PASSWORD
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestCustodyPosting(ExpenseFinanceCase):

    def _issue(self, custody, user=None, **body):
        return self.book(user or self.officer, f'custody/{custody.id}/issue', custody, **{
            'journal_id': self.bank_journal.id, 'date': DAY.isoformat(), **body,
        })

    def _return(self, custody, amount, **body):
        return self.book(self.officer, f'custody/{custody.id}/returns', custody, **{
            'journal_id': self.bank_journal.id, 'date': DAY.isoformat(), 'amount': amount, **body,
        })

    def _close(self, custody):
        return self.book(self.officer, f'custody/{custody.id}/close', custody)

    def _spend(self, custody, amount):
        claim = self.claim((amount,), funding='custody', custody=custody)
        result = self.book(self.officer, f'claims/{claim.id}/post', claim)
        self.assertEqual(result.status_code, 200, result.text)
        custody.invalidate_recordset()
        return claim

    def test_issuing_pays_the_employee_into_the_custody_account(self):
        custody = self.custody(500.0)
        result = self._issue(custody)
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['state'], body['balance'], body['allowed_actions']), ('issued', 500.0, ['return']))
        custody.invalidate_recordset()
        payment = custody.liwan_payment_id
        self.assertEqual(body['finance']['payment_id'], payment.id)
        self.assertEqual((payment.amount, payment.payment_type, payment.state, payment.destination_account_id), (500.0, 'outbound', 'in_process', self.custody_account))
        self.assertEqual((payment.partner_id, payment.liwan_custody_id, payment.move_id.liwan_expense_origin), (self.staff.work_contact_id, custody, 'custody_issue'))
        self.assertEqual((custody.state, custody.revision, bool(custody.issued_at)), ('issued', 2, True))
        self.assertEqual(payment._liwan_posting_kind().name, 'custody_issue')

    def test_a_custody_is_issued_once(self):
        custody = self.custody()
        revision = custody.revision
        self.assertEqual(self._issue(custody).status_code, 200)
        again = self.book(self.officer, f'custody/{custody.id}/issue', journal_id=self.bank_journal.id, date=DAY.isoformat(), revision=revision)
        self.assertEqual((again.status_code, again.json()['code']), (409, 'conflict'))
        self.assertEqual(self.env['account.payment'].search_count([('liwan_custody_id', '=', custody.id)]), 1)

    def test_issuing_respects_the_limit_per_employee(self):
        self.settings.custody_limit_per_employee = 600.0
        first = self.custody(400.0)
        self.assertEqual(self._issue(first).status_code, 200)
        second = self.custody(300.0)
        result = self._issue(second)
        self.assertEqual((result.status_code, result.json()['code']), (422, 'custody_limit_exceeded'), result.text)
        second.invalidate_recordset()
        self.assertEqual(second.state, 'draft')
        self._spend(first, 150.0)
        first_balance = first.balance
        self.assertEqual(first_balance, 250.0)
        self.assertEqual(self._issue(second).status_code, 200)

    def test_issuing_needs_custody_on_the_account_and_a_bank_journal(self):
        custody = self.custody()
        self.settings.custody_account_id = False
        result = self._issue(custody)
        self.assertEqual((result.status_code, result.json()['code']), (422, 'settings_incomplete'), result.text)
        self.settings.custody_account_id = self.custody_account
        refused = self._issue(custody, journal_id=self.general_journal.id)
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'journal_id'), refused.text)
        self.settings.custody = 'off'
        off = self._issue(custody)
        self.assertEqual((off.status_code, off.json()['code']), (409, 'custody_off'), off.text)
        self.assertFalse(self.env['account.payment'].search_count([('liwan_custody_id', '=', custody.id)]))

    def test_a_custody_claim_credits_the_custody_account_and_lowers_the_balance(self):
        custody = self.issued_custody(500.0)
        claim = self._spend(custody, 120.0)
        move = claim.liwan_move_id
        credit = move.line_ids.filtered('credit')
        self.assertEqual((claim.state, credit.account_id, credit.credit, credit.partner_id), ('posted', self.custody_account, 120.0, self.staff.work_contact_id))
        self.assertEqual(custody.balance, 380.0)
        self.assertNotIn('pay', self.call(self.officer, 'GET', f'{API}/claims/{claim.id}').json()['allowed_actions'])
        shown = self.call(self.officer, 'GET', f'{API}/custody/{custody.id}').json()
        self.assertEqual((shown['balance'], shown['returns']), (380.0, []))

    def test_a_custody_claim_cannot_exceed_the_balance_or_use_an_unissued_custody(self):
        custody = self.issued_custody(100.0)
        self._spend(custody, 70.0)
        over = self.claim((40.0,), funding='custody', custody=custody)
        result = self.book(self.officer, f'claims/{over.id}/post', over)
        self.assertEqual((result.status_code, result.json()['code']), (422, 'custody_insufficient'), result.text)
        draft = self.custody(100.0)
        unissued = self.claim((10.0,), funding='custody', custody=draft)
        self.assertEqual(self.book(self.officer, f'claims/{unissued.id}/post', unissued).json()['code'], 'custody_insufficient')
        over.invalidate_recordset()
        self.assertEqual((over.state, custody.balance), ('approved', 30.0))

    def test_a_return_takes_money_back_and_never_past_the_balance(self):
        custody = self.issued_custody(500.0)
        self._spend(custody, 200.0)
        result = self._return(custody, 100.0, note='Change from the trip')
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['balance'], len(body['returns']), body['returns'][0]['note']), (200.0, 1, 'Change from the trip'))
        entry = custody.return_ids
        self.assertEqual((entry.state, entry.amount, entry.liwan_payment_id.payment_type), ('posted', 100.0, 'inbound'))
        self.assertEqual((entry.liwan_payment_id.liwan_custody_return_id, entry.liwan_payment_id.move_id.liwan_expense_origin), (entry, 'custody_return'))
        self.assertEqual(body['returns'][0]['finance']['payment_id'], entry.liwan_payment_id.id)
        custody.invalidate_recordset()
        over = self._return(custody, 200.01)
        self.assertEqual((over.status_code, over.json()['code'], over.json()['field']), (422, 'custody_insufficient', 'amount'), over.text)
        self.assertEqual(self._return(custody, 0.0).status_code, 422)
        self.assertEqual(custody.balance, 200.0)

    def test_a_custody_closes_only_at_zero(self):
        custody = self.issued_custody(300.0)
        early = self._close(custody)
        self.assertEqual((early.status_code, early.json()['field']), (422, 'balance'), early.text)
        self.assertNotIn('close', self.call(self.officer, 'GET', f'{API}/custody/{custody.id}').json()['allowed_actions'])
        self._spend(custody, 100.0)
        self.assertEqual(self._return(custody, 200.0).status_code, 200)
        shown = self.call(self.officer, 'GET', f'{API}/custody/{custody.id}').json()
        self.assertEqual((shown['balance'], shown['allowed_actions']), (0.0, ['close']))
        closed = self._close(custody)
        self.assertEqual((closed.status_code, closed.json()['state']), (200, 'closed'), closed.text)
        self.assertEqual(self._close(custody).status_code, 409)
        again = self._return(custody, 1.0)
        self.assertEqual(again.status_code, 409)

    def test_custody_actions_need_the_custody_and_the_finance_capability(self):
        custody = self.custody()
        keeper = self.user_with('ef_keeper', ['hr.employees.read', 'hr.custody.manage'])
        payer = self.user_with('ef_custody_payer', ['hr.employees.read', 'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post'])
        for user in (keeper, payer, self.hr_manager, self.claimant):
            self.assertEqual(self._issue(custody, user).status_code, 403)
        self.assertEqual(self._close(custody).status_code, 409)
        for user in (payer, self.hr_manager, self.claimant):
            result = self.book(user, f'custody/{custody.id}/close', custody)
            self.assertEqual(result.status_code, 403, result.text)
        owner_view = self.call(self.claimant, 'GET', f'{API}/custody/{custody.id}')
        self.assertEqual(owner_view.status_code, 200, owner_view.text)
        self.assertNotIn('issue', owner_view.json()['allowed_actions'])
        self.assertIn('issue', self.call(self.officer, 'GET', f'{API}/custody/{custody.id}').json()['allowed_actions'])

    def test_the_holder_never_issues_takes_back_or_closes_their_own_custody(self):
        holder = self._user('ef_holder_officer', ['liwan_hr.role_expense_officer'])
        mine = self.custody(300.0, employee=self._employee('Officer Holder', holder))
        self.assertEqual(self._issue(mine, holder).status_code, 403)
        self.assertNotIn('issue', self.call(holder, 'GET', f'{API}/custody/{mine.id}').json()['allowed_actions'])
        self.assertEqual(self._issue(mine).status_code, 200)
        mine.invalidate_recordset()
        body = {'journal_id': self.bank_journal.id, 'date': DAY.isoformat(), 'amount': 50.0}
        self.assertEqual(self.book(holder, f'custody/{mine.id}/returns', mine, **body).status_code, 403)
        self.assertEqual(self.book(holder, f'custody/{mine.id}/close', mine).status_code, 403)
        self.assertEqual(self.call(holder, 'GET', f'{API}/custody/{mine.id}').json()['allowed_actions'], [])
        self.assertEqual(self._return(mine, 50.0).status_code, 200)

    def test_a_custody_of_another_company_is_a_404(self):
        outsider = self._employee('Other Custody Employee', company=self.other_company)
        custody = self.custody(employee=outsider)
        self.assertEqual(self._issue(custody).status_code, 404)

    def test_an_issue_awaiting_finance_leaves_the_custody_a_draft_and_another_officer_finishes_it(self):
        self.separate_duties('expense_payment')
        custody = self.custody(250.0)
        first = self._issue(custody)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual((first.json()['state'], first.json()['allowed_actions']), ('draft', ['edit', 'cancel', 'issue']))
        draft = self.env['account.payment'].browse(first.json()['finance']['draft_payment_id'])
        self.assertEqual((draft.state, draft._liwan_posting_kind().name), ('draft', 'custody_issue'))
        custody.invalidate_recordset()
        self.assertEqual((custody.state, bool(custody.liwan_payment_id), custody.revision), ('draft', False, 2))
        self.assertEqual(self._issue(custody).status_code, 403)
        finisher = self._user('ef_finisher', ['liwan_hr.role_expense_officer'])
        done = self._issue(custody, finisher)
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual((done.json()['state'], done.json()['finance']['payment_id']), ('issued', draft.id))

    def test_a_draft_custody_with_a_payment_waiting_for_finance_is_not_cancelled(self):
        self.separate_duties('expense_payment')
        custody = self.custody(250.0)
        self.assertEqual(self._issue(custody).status_code, 200)
        custody.invalidate_recordset()
        refused = self.book(self.officer, f'custody/{custody.id}/cancel', custody)
        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'conflict'), refused.text)
        self.assertEqual(custody.state, 'draft')

    def test_a_return_awaiting_finance_is_rebuilt_not_doubled(self):
        custody = self.issued_custody(300.0)
        self.draft_payments()
        first = self._return(custody, 100.0)
        self.assertEqual((first.status_code, first.json()['balance'], first.json()['returns']), (200, 300.0, []), first.text)
        self.assertEqual(custody.return_ids.mapped('state'), ['draft'])
        self.assertEqual(self._close(custody).status_code, 422)
        changed = self._return(custody, 80.0)
        self.assertEqual((changed.status_code, changed.json()['balance'], custody.return_ids.mapped('amount')), (200, 300.0, [80.0]), changed.text)
        done = self._return(custody, 80.0)
        self.assertEqual((done.status_code, done.json()['balance'], len(done.json()['returns'])), (200, 220.0, 1), done.text)
        self.assertEqual((len(custody.return_ids), custody.return_ids.state), (1, 'posted'))

    def test_vendor_support_issues_takes_back_and_closes_no_custody(self):
        self.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        support = new_test_user(
            self.env, login='ef_support', password=PASSWORD, groups='liwan_core.group_vendor_support',
            company_id=self.company.id, company_ids=[Command.set(self.company.ids)],
        )
        custody = self.custody(500.0)
        as_support = custody.with_user(support).with_company(self.company)

        def assert_support_refused(step, *args):
            with self.assertRaises(LiwanAccessRule) as caught:
                getattr(as_support, step)(custody.revision, *args)
            self.assertEqual((caught.exception.code, caught.exception.status), ('support_cannot_decide', 403))

        def assert_route_refused(path, **body):
            refused = self.book(support, f'custody/{custody.id}/{path}', custody, **body)
            self.assertEqual((refused.status_code, refused.json()['code']), (403, 'support_cannot_decide'), refused.text)

        def shown_actions():
            return self.call(support, 'GET', f'{API}/custody/{custody.id}').json()['allowed_actions']

        self.assertEqual(shown_actions(), ['edit'])
        assert_support_refused('action_issue', self.bank_journal, DAY)
        # Support holds no finance permission either: the routes still answer why it is refused.
        booking = {'journal_id': self.bank_journal.id, 'date': DAY.isoformat()}
        assert_route_refused('issue', **booking)
        self.assertEqual(self._issue(custody).status_code, 200)
        custody.invalidate_recordset()
        self.assertEqual(shown_actions(), [])
        assert_support_refused('action_return', self.bank_journal, DAY, 500.0)
        assert_route_refused('returns', **booking, amount=500.0)
        self.assertEqual(self._return(custody, 500.0).status_code, 200)
        custody.invalidate_recordset()
        self.assertEqual(shown_actions(), [])
        assert_support_refused('action_close')
        assert_route_refused('close')
        closed = self._close(custody)
        self.assertEqual((closed.status_code, closed.json()['state']), (200, 'closed'), closed.text)
