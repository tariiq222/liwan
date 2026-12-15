# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from datetime import date

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import RUNS, PayrollFinanceCase
from odoo.addons.liwan_finance.tests.common import MANAGER_LOGIN, MANAGER_PASSWORD
from odoo.addons.liwan_finance.tests.write_common import PASSWORD

MONTH = '2026-11'
PERIOD = '?date_from=2026-11-01&date_to=2026-11-30'
# The aged payable balance at the payroll entry's date, when the net pay of the run is still owed.
AGED_QUERY = '?date_to=2026-11-30&kind=payable'
ENTRIES = '/api/v1/finance/entries'
LEDGER = '/api/v1/finance/reports/general-ledger'
ANALYTIC_LINES = '/api/v1/finance/reports/analytic/lines'
AGED = '/api/v1/finance/reports/aged-partner-balance'
BANK_LINES = '/api/v1/finance/bank-statement-lines'
PAYMENT_DAY = date(2026, 12, 5)
# What a payroll entry names besides the run: the employee label of every line and their work contact.
EMPLOYEE_NAMES = ('Visibility Employee One', 'Visibility Employee Two')


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollLedgerVisibility(PayrollFinanceCase):
    """A payroll entry reads to a caller without ``hr.payroll.read`` as the run and the account role.

    The surfaces that emit its journal items (the entry detail, the general ledger, the analytic lines, the aged
    payable balance and the bank reconcile proposals) name no employee and no work contact, and the totals they
    report stay those of the books. A caller holding ``hr.payroll.read`` reads exactly what they read before.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.make_department('Visibility A')
        cls.env['liwan.hr.payroll.cost.center'].create({
            'company_id': cls.company.id, 'department_id': cls.dept.id, 'analytic_account_id': cls.riyadh.id,
        })
        cls.e1 = cls.make_employee(EMPLOYEE_NAMES[0], cls.dept)
        cls.e2 = cls.make_employee(EMPLOYEE_NAMES[1], cls.dept)
        cls.settings = cls.full_settings()
        cls.settings.entry_detail = 'per_employee'
        cls.bank_journal = cls._journal(cls.company, 'bank')
        cls.payroll_finance = cls._role_user('vis_payroll_finance', 'liwan_hr_finance.role_payroll_finance_manager')
        cls.reader = cls.user_with('vis_payroll_reader', [
            'hr.payroll.read', 'hr.employees.read', 'finance.entries.read', 'finance.statements.read',
            'finance.analytic.read', 'finance.bank.read',
        ])

    @classmethod
    def _role_user(cls, login, role_xmlid):
        """A user of the first company whose access is the built-in role ``role_xmlid``."""
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': cls.env.ref(role_xmlid).id, 'company_id': cls.company.id}],
        )
        return user

    # --- fixtures --------------------------------------------------------------------------------------

    def _posted_run(self):
        """The run of ``MONTH`` over the two employees, posted by the payroll finance manager."""
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.authenticate(self.payroll_finance.login, PASSWORD)
        posted = self.api('POST', f"{RUNS}/{run['id']}/post")
        self.assertEqual(posted.status_code, 200, posted.text)
        body = posted.json()
        self.assertTrue(body['finance']['entry_id'])
        self._entry_id = body['finance']['entry_id']
        move = self.env['account.move'].browse(self._entry_id)
        # A hidden line is labelled by the payroll entry's reference and the role its account books.
        self._reference = move.ref or move.name
        return move

    def _entry(self, login, password):
        self.authenticate(login, password)
        result = self.api('GET', f'{ENTRIES}/{self._entry_id}')
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _get(self, path, login, password):
        self.authenticate(login, password)
        result = self.api('GET', path)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _account_lines(self, account_id, login, password):
        report = self._get(f'{LEDGER}{PERIOD}&account_id={account_id}&limit=100', login, password)
        return next(row for row in report['accounts'] if row['account']['id'] == account_id)

    def _aged(self, login, password):
        return self._get(f'{AGED}{AGED_QUERY}', login, password)

    def _payable_ages(self, report):
        """The aged payable row of the salaries payable account, which holds the run's net pay."""
        payable = self.accounts['salaries_payable'].id
        return next(row for row in report['accounts'] if row['account']['id'] == payable)

    def _employees_named(self, payload):
        return [name for name in EMPLOYEE_NAMES if name in json.dumps(payload)]

    def _bank_line(self):
        """A statement line of the salary transfer, so its open payroll items are the proposals."""
        net = sum(self.env['account.move'].browse(self._entry_id).line_ids.filtered(
            lambda line: line.account_id == self.accounts['salaries_payable'],
        ).mapped('credit'))
        statement = self.env['account.bank.statement'].with_company(self.company).create({
            'name': 'VIS/2026/001', 'journal_id': self.bank_journal.id,
            'line_ids': [Command.create({
                'date': PAYMENT_DAY, 'payment_ref': 'Salaries transfer', 'amount': -net,
                'journal_id': self.bank_journal.id,
            })],
        })
        return statement.line_ids

    # --- the entry detail ------------------------------------------------------------------------------

    def test_a_finance_manager_reads_the_payroll_entry_without_the_employee(self):
        self._posted_run()
        hidden = self._entry(MANAGER_LOGIN, MANAGER_PASSWORD)
        intact = self._entry(self.reader.login, PASSWORD)
        self.assertTrue(self._employees_named(intact))
        self.assertEqual(self._employees_named(hidden), [])
        self.assertTrue(hidden['lines'])
        self.assertTrue(all(line['partner'] is None for line in hidden['lines']))
        # One line per account and cost center: the sum stays, the per-employee split does not.
        self.assertLess(len(hidden['lines']), len(intact['lines']))
        expense = next(
            line['account']['id'] for line in intact['lines'] if self.accounts['basic_expense'].id == line['account']['id']
        )
        labels = [line['name'] for line in hidden['lines'] if line['account']['id'] == expense]
        self.assertEqual(labels, [f'{self._reference} basic expense'])
        self.assertEqual(
            sum(line['debit'] for line in hidden['lines']), sum(line['debit'] for line in intact['lines']),
        )
        self.assertEqual(
            sum(line['credit'] for line in hidden['lines']), sum(line['credit'] for line in intact['lines']),
        )
        self.assertEqual(hidden['amount_total'], intact['amount_total'])

    def test_the_payroll_finance_manager_reads_the_entry_detail_intact(self):
        self._posted_run()
        self.authenticate(self.payroll_finance.login, PASSWORD)
        detail = self.api('GET', f'{ENTRIES}/{self._entry_id}').json()
        self.assertEqual(sorted(self._employees_named(detail)), sorted(EMPLOYEE_NAMES))
        contacts = {self.e1.work_contact_id.id, self.e2.work_contact_id.id}
        self.assertTrue(contacts & {line['partner']['id'] for line in detail['lines'] if line['partner']})

    # --- the general ledger ----------------------------------------------------------------------------

    def test_the_general_ledger_names_no_employee_and_keeps_the_account_total(self):
        self._posted_run()
        account = self.accounts['basic_expense'].id
        hidden = self._account_lines(account, MANAGER_LOGIN, MANAGER_PASSWORD)
        intact = self._account_lines(account, self.reader.login, PASSWORD)
        self.assertTrue(intact['lines']['items'])
        self.assertTrue(self._employees_named(intact))
        self.assertEqual(self._employees_named(hidden), [])
        self.assertTrue(all(item['partner'] is None for item in hidden['lines']['items']))
        self.assertLess(len(hidden['lines']['items']), len(intact['lines']['items']))
        for key in ('debit', 'credit', 'ending_balance'):
            self.assertEqual(hidden[key], intact[key])
        self.assertEqual(
            sum(item['debit'] for item in hidden['lines']['items']),
            sum(item['debit'] for item in intact['lines']['items']),
        )

    # --- the analytic lines ----------------------------------------------------------------------------

    def test_the_analytic_lines_name_no_employee_and_keep_the_cost_center_total(self):
        self._posted_run()
        hidden = self._get(f'{ANALYTIC_LINES}{PERIOD}&account_id={self.riyadh.id}', MANAGER_LOGIN, MANAGER_PASSWORD)
        intact = self._get(f'{ANALYTIC_LINES}{PERIOD}&account_id={self.riyadh.id}', self.reader.login, PASSWORD)
        self.assertTrue(intact['items'])
        self.assertTrue(self._employees_named(intact))
        self.assertEqual(self._employees_named(hidden), [])
        self.assertTrue(all(item['partner'] is None for item in hidden['items']))
        self.assertLess(len(hidden['items']), len(intact['items']))
        self.assertAlmostEqual(
            sum(item['amount'] for item in hidden['items']), sum(item['amount'] for item in intact['items']),
        )

    # --- the aged payable balance ----------------------------------------------------------------------

    def test_the_aged_payable_balance_names_no_employee_and_keeps_the_balance(self):
        self._posted_run()
        hidden = self._aged(MANAGER_LOGIN, MANAGER_PASSWORD)
        intact = self._aged(self.reader.login, PASSWORD)
        # the books owe the same at the report's date whatever the caller may read
        for key, value in intact['totals'].items():
            self.assertAlmostEqual(hidden['totals'][key], value, places=2, msg=key)
        hidden_account, intact_account = self._payable_ages(hidden), self._payable_ages(intact)
        for key, value in intact_account.items():
            if key != 'partners':
                self.assertAlmostEqual(hidden_account[key], value, places=2, msg=key)
        # the split by employee is one row of the account without a partner, and no name reaches the payload
        self.assertEqual([row['partner'] for row in hidden_account['partners']], [None])
        self.assertEqual(self._employees_named(hidden), [])
        self.assertTrue(self._employees_named(intact))

    def test_a_payroll_reader_sees_the_aged_payable_split(self):
        self._posted_run()
        account = self._payable_ages(self._aged(self.reader.login, PASSWORD))
        owed = self.env['account.move'].browse(self._entry_id).line_ids.filtered(
            lambda line: line.account_id == self.accounts['salaries_payable'],
        )
        # the report shows what is owed to employees as positive; a payable line's residual is a credit (negative)
        expected = {}
        for line in owed:
            expected[line.partner_id.id] = expected.get(line.partner_id.id, 0.0) - line.amount_residual
        found = {row['partner']['id']: row['total'] for row in account['partners'] if row['partner']}
        self.assertEqual(set(found), {self.e1.work_contact_id.id, self.e2.work_contact_id.id})
        for partner_id, total in expected.items():
            self.assertAlmostEqual(found[partner_id], total, places=2)

    # --- the bank reconcile proposals ------------------------------------------------------------------

    def test_the_bank_reconcile_proposals_name_no_employee_and_keep_their_amounts(self):
        self._posted_run()
        line = self._bank_line()
        hidden = self._get(f'{BANK_LINES}/{line.id}/reconcile-proposals', MANAGER_LOGIN, MANAGER_PASSWORD)
        intact = self._get(f'{BANK_LINES}/{line.id}/reconcile-proposals', self.reader.login, PASSWORD)
        self.assertTrue(intact['items'])
        self.assertTrue(self._employees_named(intact))
        self.assertEqual(self._employees_named(hidden), [])
        self.assertTrue(all(item['partner'] is None for item in hidden['items']))
        self.assertAlmostEqual(
            sum(item['amount_residual'] for item in hidden['items']),
            sum(item['amount_residual'] for item in intact['items']),
        )
