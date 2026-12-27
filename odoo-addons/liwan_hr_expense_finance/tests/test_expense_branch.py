# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A branch books its claims and custody to the chart it shares with its parent, by people who work in the branch only."""
from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import API, DAY, PAY_DAY, ExpenseFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseBranch(ExpenseFinanceCase):

    @classmethod
    def setUpClass(cls):
        """The fixture of the parent company, then ``company`` is its branch: every builder works there from here on."""
        super().setUpClass()
        cls.root = cls.company
        cls.company, cls.sibling = cls.env['res.company'].create([
            {'name': name, 'parent_id': cls.root.id} for name in ('Expense Branch', 'Expense Sibling')
        ])
        cls.general_journal = cls._journal(cls.company, 'general')
        cls.bank_journal = cls._journal(cls.company, 'bank')
        cls.settings = cls.env['liwan.hr.expense.settings'].search([('company_id', '=', cls.company.id)])
        cls.settings.write({'custody': 'on', 'claim_approval': 'off', 'receipt_required': 'off'})
        cls.travel = cls.env['liwan.hr.expense.category'].search([('company_id', '=', cls.company.id), ('code', '=', 'travel')])
        cls.officer = cls._user('eb_officer', ['liwan_hr.role_expense_officer'])
        cls.hr_manager = cls._user('eb_hr', ['liwan_hr.role_hr_manager'])
        cls.staff = cls._employee('Branch Claimant', cls._user('eb_claimant', ['liwan_core.role_employee']))

    def _account_of(self, company):
        return self.env['account.account'].with_company(company).create({
            'code': '600980', 'name': 'Own account', 'account_type': 'asset_current', 'reconcile': True,
            'company_ids': [Command.set(company.ids)],
        })

    def _map_the_shared_chart(self):
        saved = self.patch_finance({
            'journal_id': self.general_journal.id, 'employee_payable_account_id': self.payable.id, 'custody_account_id': self.custody_account.id,
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        category = self.call(self.hr_manager, 'PATCH', f'{API}/categories/{self.travel.id}', {
            'revision': self.travel.revision, 'account_id': self.travel_account.id,
        })
        self.assertEqual(category.status_code, 200, category.text)
        self.travel.invalidate_recordset()

    def _booked(self, path, record, state, **body):
        result = self.book(self.officer, path, record, **body)
        self.assertEqual((result.status_code, result.json().get('state')), (200, state), result.text)
        record.invalidate_recordset()

    def test_a_claim_is_posted_and_paid_on_the_shared_chart(self):
        self._map_the_shared_chart()
        claim = self.claim((40.0,))
        self._booked(f'claims/{claim.id}/post', claim, 'posted')
        self._booked(f'claims/{claim.id}/payment', claim, 'paid', journal_id=self.bank_journal.id, date=PAY_DAY.isoformat())
        self.assertEqual(claim.liwan_move_id.company_id, self.company)
        self.assertEqual(claim.liwan_move_id.line_ids.account_id, self.travel_account | self.payable)

    def test_a_custody_is_issued_spent_returned_and_closed_on_the_shared_chart(self):
        self._map_the_shared_chart()
        custody = self.issued_custody(100.0)
        claim = self.claim((60.0,), funding='custody', custody=custody)
        self._booked(f'claims/{claim.id}/post', claim, 'posted')
        custody.invalidate_recordset()
        self._booked(f'custody/{custody.id}/returns', custody, 'issued', journal_id=self.bank_journal.id, date=DAY.isoformat(), amount=40.0)
        self._booked(f'custody/{custody.id}/close', custody, 'closed')
        self.assertEqual(custody.liwan_payment_id.destination_account_id, self.custody_account)

    def test_an_account_of_the_branch_itself_is_accepted_and_one_of_another_company_refused(self):
        own = self.patch_finance({'custody_account_id': self._account_of(self.company).id})
        self.assertEqual(own.status_code, 200, own.text)
        for account in (self._account_of(self.sibling), self._account_of(self.other_company)):
            result = self.patch_finance({'custody_account_id': account.id})
            self.assertRefused(result, 422, 'invalid', 'custody_account_id')
            with self.assertRaises(ValidationError):
                self.settings.custody_account_id = account
            with self.assertRaises(ValidationError):
                self.travel.account_id = account
