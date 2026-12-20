# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_finance.tests.analytic_common import AnalyticCase
from odoo.addons.liwan_finance.tests.write_common import PASSWORD
from odoo.addons.liwan_hr.models.expense_constants import WRITE_CONTEXT, WRITE_TOKEN

API = '/api/v1/hr/expenses'
DAY = date(2026, 11, 15)
PAY_DAY = date(2026, 11, 20)
FINANCE_KEYS = ('finance.entries.read', 'finance.entries.manage', 'finance.entries.post', 'finance.payments.read',
                'finance.payments.manage', 'finance.payments.post', 'finance.invoices.read', 'finance.journals.read')


class ExpenseFinanceCase(AnalyticCase):
    """The analytic fixture plus a configured expense mapping, users, an employee, an approved-claim builder and a custody builder.

    ``officer`` is the built-in expense officer, ``hr_manager`` the HR manager and ``claimant`` an employee with an
    employee record (``employee``). The company's settings book to ``general_journal`` and the three accounts.
    """

    @classmethod
    def _account(cls, account_type, taken=()):
        return cls.env['account.account'].search([
            ('company_ids', 'in', cls.company.ids), ('account_type', '=', account_type), ('id', 'not in', [a.id for a in taken]),
        ], limit=1)

    @classmethod
    def _user(cls, login, roles, company=None):
        company = company or cls.company
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': cls.env.ref(role).id, 'company_id': company.id} for role in roles],
        )
        return user

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.general_journal = cls._journal(cls.company, 'general')
        cls.bank_journal = cls._journal(cls.company, 'bank')
        cls.travel_account = cls._account('expense')
        cls.meals_account = cls._account('expense', (cls.travel_account,))
        cls.payable = cls._account('liability_payable')
        cls.custody_account = cls._account('asset_receivable')
        cls.settings = cls.env['liwan.hr.expense.settings'].search([('company_id', '=', cls.company.id)])
        cls.settings.write({
            'journal_id': cls.general_journal.id, 'employee_payable_account_id': cls.payable.id,
            'custody_account_id': cls.custody_account.id, 'custody': 'on', 'claim_approval': 'off', 'receipt_required': 'off',
        })
        categories = cls.env['liwan.hr.expense.category'].search([('company_id', '=', cls.company.id)])
        cls.travel = categories.filtered(lambda row: row.code == 'travel')
        cls.meals = categories.filtered(lambda row: row.code == 'meals')
        cls.travel.write({'account_id': cls.travel_account.id})
        cls.meals.write({'account_id': cls.meals_account.id, 'analytic_account_id': cls.riyadh.id})
        cls.officer = cls._user('ef_officer', ['liwan_hr.role_expense_officer'])
        cls.hr_manager = cls._user('ef_hr', ['liwan_hr.role_hr_manager'])
        cls.claimant = cls._user('ef_claimant', ['liwan_core.role_employee'])
        cls.staff = cls._employee('Expense Claimant', cls.claimant)

    @classmethod
    def _employee(cls, name, user=None, company=None):
        company = company or cls.company
        return cls.env['hr.employee'].with_company(company).create({
            'name': name, 'company_id': company.id, 'user_id': user.id if user else False,
        })

    def login_as(self, user):
        self.authenticate(user.login, PASSWORD)

    def call(self, user, method, path, json=None):
        self.login_as(user)
        return self.api(method, path, json=json)

    def patch_finance(self, body, user=None, revision=None):
        """PATCH the accounting mapping as ``user`` (the HR manager) at ``revision`` (the row's current one by default)."""
        self.settings.invalidate_recordset(['revision'])
        revision = self.settings.revision if revision is None else revision
        return self.call(user or self.hr_manager, 'PATCH', f'{API}/finance-settings', {**body, 'revision': revision})

    def claim(self, amounts=(40.0,), category=None, funding='out_of_pocket', custody=None, employee=None, state='approved', day=DAY):
        """A claim of ``employee`` with a line per amount, moved to ``state`` as an action method does (past the editing gate)."""
        category = category or self.travel
        claim = self.env['liwan.hr.expense.claim'].create({
            'employee_id': (employee or self.staff).id, 'date': day, 'funding': funding,
            'custody_id': custody.id if custody else False,
            'line_ids': [Command.create({'date': day, 'category_id': category.id, 'description': f'Line {amount}', 'amount': amount})
                         for amount in amounts],
        })
        claim.with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).write({'state': state})
        return claim

    def custody(self, amount=500.0, employee=None):
        return self.env['liwan.hr.custody'].create({'employee_id': (employee or self.staff).id, 'amount': amount, 'purpose': 'Site visits'})

    def book(self, user, path, claim=None, **body):
        """POST ``path`` as ``user`` with the current revision of ``claim`` (or of what ``body`` names)."""
        if claim is not None:
            claim.invalidate_recordset()
            body.setdefault('revision', claim.revision)
        return self.call(user, 'POST', f'{API}/{path}', body)

    def issued_custody(self, amount=500.0):
        custody = self.custody(amount)
        result = self.book(self.officer, f'custody/{custody.id}/issue', custody, journal_id=self.bank_journal.id, date=DAY.isoformat())
        self.assertEqual(result.status_code, 200, result.text)
        custody.invalidate_recordset()
        self.assertEqual(custody.state, 'issued')
        return custody

    def _reviewer(self):
        self.reviewer = self.user_with('ef_policy', [
            'hr.employees.read', 'hr.expenses.post', 'finance.setup.read', 'finance.setup.manage', 'finance.entries.read',
            'finance.payments.read', 'finance.invoices.read', 'finance.approvals.review',
        ])
        self.login_as(self.reviewer)

    def draft_payments(self):
        """Have finance post every payment in a second step: the first call leaves a draft payment."""
        self._reviewer()
        settings = '/api/v1/finance/settings'
        change = self.api('PATCH', settings, json={
            'revision': self.api('GET', settings).json()['revision'], 'payment_posting_mode': 'draft_then_post',
        })
        self.assertEqual(change.status_code, 200, change.text)

    def separate_duties(self, kind):
        """Turn finance approvals on and let nobody post a ``kind`` document they created."""
        self._reviewer()
        settings = '/api/v1/finance/settings'
        change = self.api('PATCH', settings, json={
            'revision': self.api('GET', settings).json()['revision'], 'modules': {'approvals': True},
            **({'payment_posting_mode': 'draft_then_post'} if kind.endswith('payment') else {}),
        })
        self.assertEqual(change.status_code, 200, change.text)
        policy = self.api('PATCH', settings, json={
            'revision': self.api('GET', settings).json()['revision'], 'policy': {kind: {'segregation': 'creator_cannot_post'}},
        })
        self.assertEqual(policy.status_code, 200, policy.text)
