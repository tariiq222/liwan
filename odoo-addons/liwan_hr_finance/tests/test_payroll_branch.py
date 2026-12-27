# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A branch books its payroll to the chart it shares with its parent, by people who work in the branch only."""
from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import RUNS, SETTINGS, PayrollFinanceCase

MONTH = '2026-11'
PAY_DAY = '2026-12-01'


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollBranch(PayrollFinanceCase):

    @classmethod
    def setUpClass(cls):
        """The fixture of the parent company, then ``company`` is its branch: every builder works there from here on."""
        super().setUpClass()
        cls.root = cls.company
        cls.company, cls.sibling = cls.env['res.company'].create([
            {'name': name, 'parent_id': cls.root.id} for name in ('Payroll Branch', 'Payroll Sibling')
        ])
        cls._payroll_structure()
        cls.general_journal = cls._journal(cls.company, 'general')
        cls.bank_journal = cls._journal(cls.company, 'bank')
        cls.center = cls.env['account.analytic.account'].create({
            'name': 'Branch center', 'plan_id': cls.branches.id, 'company_id': cls.company.id,
        })
        reading = ['hr.payroll.read', 'hr.employees.read', 'hr.departments.read']
        cls.payroll_officer = cls.user_with('pb_officer', [*reading, 'hr.payroll.manage'])
        cls.payroll_approver = cls.user_with('pb_approver', [*reading, 'hr.payroll.approve'])
        cls.accountant = cls.user_with('pb_accountant', [
            *reading, 'hr.payroll.finance.manage', 'finance.accounts.read', 'finance.journals.read', 'finance.analytic.read',
            'finance.entries.read', 'finance.entries.manage', 'finance.entries.post',
            'finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post',
        ])

    def _account_of(self, company):
        return self.env['account.account'].with_company(company).create({
            'code': '600979', 'name': 'Own account', 'account_type': 'expense', 'company_ids': [Command.set(company.ids)],
        })

    def _save(self, **body):
        self.login_as(self.accountant)
        return self.api('PATCH', SETTINGS, json=body)

    def test_the_shared_chart_is_saved_posted_and_paid(self):
        saved = self._save(
            accounts=self.account_ids(), journal_id=self.general_journal.id, default_analytic_account_id=self.center.id,
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual({role: account['id'] for role, account in saved.json()['accounts'].items()}, self.account_ids())
        offered = {item['id'] for item in self.api('GET', '/api/v1/finance/accounts?limit=200').json()['items']}
        self.assertLessEqual({self.accounts['basic_expense'].id, self.accounts['salaries_payable'].id}, offered)
        run_id = self._approved_run([self.make_employee('Branch Worker')], MONTH)['id']
        self.login_as(self.accountant)
        posted = self.api('POST', f'{RUNS}/{run_id}/post')
        self.assertEqual((posted.status_code, posted.json().get('state')), (200, 'posted'), posted.text)
        paid = self.api('POST', f'{RUNS}/{run_id}/payment', json={'journal_id': self.bank_journal.id, 'date': PAY_DAY})
        self.assertEqual((paid.status_code, paid.json().get('state')), (200, 'paid'), paid.text)
        move = self.env['hr.payslip.run'].browse(run_id).liwan_move_id
        owed = move.line_ids.filtered(lambda line: line.account_id == self.accounts['salaries_payable'])
        self.assertEqual((move.company_id, move.state, owed.reconciled), (self.company, 'posted', True))

    def test_an_account_of_the_branch_itself_is_accepted_and_one_of_another_company_refused(self):
        own = self._save(accounts={'basic_expense': self._account_of(self.company).id})
        self.assertEqual(own.status_code, 200, own.text)
        settings = self.env['liwan.hr.payroll.finance.settings'].search([('company_id', '=', self.company.id)])
        for account in (self._account_of(self.sibling), self.foreign_account):
            result = self._save(accounts={'basic_expense': account.id})
            self.assertRefused(result, 422, 'invalid', field='accounts.basic_expense')
            with self.assertRaises(ValidationError):
                settings.basic_expense_account_id = account
