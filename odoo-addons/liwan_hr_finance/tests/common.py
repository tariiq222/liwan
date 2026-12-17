# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo.addons.liwan_finance.tests.analytic_common import AnalyticCase

RUNS = '/api/v1/hr/payroll/runs'
VALID_IBAN = 'SA0380000000608010167519'
SETTINGS = '/api/v1/hr/payroll/finance-settings'
COST_CENTERS = '/api/v1/hr/payroll/cost-centers'
PAYROLL_PASSWORD = 'finance_write_pass_123'
ACCOUNT_ROLES = {
    'basic_expense': 'expense', 'allowance_expense': 'expense', 'variable_expense': 'expense',
    'gosi_expense': 'expense', 'eos_expense': 'expense',
    'gosi_payable': 'liability_current', 'eos_provision': 'liability_current', 'deduction': 'liability_current',
    'salaries_payable': 'liability_payable', 'advance': 'asset_receivable',
}


class PayrollFinanceCase(AnalyticCase):
    """The analytic fixture plus payroll users, an approved-run builder and the company chart accounts.

    ``accounts`` maps every payroll account role of the settings to a distinct account of the first
    company's chart (``ACCOUNT_ROLES`` gives the type each role takes); ``foreign_account`` belongs to the second.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.accounts = {}
        taken = cls.env['account.account']
        for role, account_type in ACCOUNT_ROLES.items():
            account = cls.env['account.account'].search([
                ('company_ids', 'in', cls.company.ids), ('account_type', '=', account_type), ('id', 'not in', taken.ids),
            ], limit=1)
            cls.accounts[role] = account
            taken |= account
        cls.foreign_account = cls.env['account.account'].search([
            ('company_ids', 'in', cls.other_company.ids), ('account_type', '=', 'expense'),
        ], limit=1)
        cls.general_journal = cls._journal(cls.company, 'general')
        cls._payroll_structure()
        cls.payroll_officer = cls.user_with('pf_officer', [
            'hr.payroll.read', 'hr.payroll.manage', 'hr.employees.read', 'hr.departments.read',
        ])
        cls.payroll_approver = cls.user_with('pf_approver', [
            'hr.payroll.read', 'hr.payroll.approve', 'hr.employees.read', 'hr.departments.read',
        ])

    @classmethod
    def _payroll_structure(cls):
        """The Saudi structure of the main company, copied to the first company and set in its payroll settings."""
        structure = cls.env.ref('liwan_hr.structure_saudi').copy({'company_id': cls.company.id})
        cls.env['liwan.hr.payroll.settings']._liwan_save(cls.company, {'structure_id': structure.id})

    @classmethod
    def make_employee(cls, name, department=None):
        employee = cls.env['hr.employee'].with_company(cls.company).create({
            'name': name, 'company_id': cls.company.id, 'department_id': department.id if department else False,
        })
        employee.version_id.write({
            'contract_date_start': date(2024, 1, 1),
            'country_id': cls.env.ref('base.sa').id,
        })
        cls.env['liwan.hr.compensation'].create({
            'employee_id': employee.id, 'basic_wage': 10000, 'housing_allowance': 2500,
            'transport_allowance': 1000, 'iban': VALID_IBAN, 'gosi_registration_date': date(2020, 1, 1),
        })
        return employee

    @classmethod
    def make_department(cls, name, company=None):
        return cls.env['hr.department'].create({'name': name, 'company_id': (company or cls.company).id})

    def login_as(self, user):
        self.authenticate(user.login, PAYROLL_PASSWORD)

    def _approved_run(self, employees, month):
        """The run of ``month`` ('YYYY-MM') over ``employees``: computed by the officer, approved by the approver.

        A run covers every employee of the company that has compensation, so ``employees`` is the set the
        caller expects it to hold; the builder refuses to go on when the run differs.
        """
        self.login_as(self.payroll_officer)
        created = self.api('POST', RUNS, json={'month': month})
        self.assertEqual(created.status_code, 201, created.text)
        run_id = created.json()['id']
        self.assertEqual(created.json()['employee_count'], len(employees), created.text)
        computed = self.api('POST', f'{RUNS}/{run_id}/compute')
        self.assertEqual(computed.status_code, 200, computed.text)
        self.login_as(self.payroll_approver)
        approved = self.api('POST', f'{RUNS}/{run_id}/approve')
        self.assertEqual(approved.status_code, 200, approved.text)
        return approved.json()

    def account_ids(self, **overrides):
        """The ``accounts`` body of the settings route with every role set (``overrides`` replace ids)."""
        return {**{role: account.id for role, account in self.accounts.items()}, **overrides}

    def configure_payroll_approvals(self, kind='payroll_entry', *, review=False):
        self.reviewer = self.user_with('pf_policy', [
            'hr.employees.read', 'hr.payroll.read', 'finance.setup.read', 'finance.setup.manage',
            'finance.entries.read', 'finance.payments.read', 'finance.invoices.read', 'finance.approvals.review',
        ])
        self.login_as(self.reviewer)
        settings = '/api/v1/finance/settings'
        revision = self.api('GET', settings).json()['revision']
        change = self.api('PATCH', settings, json={
            'revision': revision, 'modules': {'approvals': True}, 'payment_posting_mode': 'draft_then_post',
        })
        self.assertEqual(change.status_code, 200, change.text)
        row = {'segregation': 'creator_cannot_post'}
        if review:
            path = f'/api/v1/finance/approval-processes/{kind}/default'
            process = self.api('POST', path, json={'revision': change.json()['revision']})
            self.assertEqual(process.status_code, 201, process.text)
            row.update(approval='always', segregation='create_approve_post')
        response = self.api('PATCH', settings, json={
            'revision': self.api('GET', settings).json()['revision'], 'policy': {kind: row},
        })
        self.assertEqual(response.status_code, 200, response.text)

    def review_payroll(self, doc, action='approve'):
        self.login_as(self.reviewer)
        family = 'entries' if doc._name == 'account.move' else 'payments'
        path = f'/api/v1/finance/{family}/{doc.id}/approval'
        current = self.api('GET', path)
        self.assertEqual(current.status_code, 200, current.text)
        review = current.json()
        self.assertEqual(review['status'], 'pending')
        result = self.api('POST', f'{path}/{action}', json={
            'request_id': review['request_id'], 'revision': review['revision'], 'comment': 'Checked against payroll',
        })
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['state'], 'draft')
        return review['request_id']

    @classmethod
    def full_settings(cls):
        """A stored settings record with every account, as the finance manager would save it."""
        return cls.env['liwan.hr.payroll.finance.settings'].create({
            'company_id': cls.company.id, 'journal_id': cls.general_journal.id,
            **{f'{role}_account_id': account.id for role, account in cls.accounts.items()},
            'default_analytic_account_id': cls.riyadh.id,
        })
