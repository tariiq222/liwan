# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import RUNS, PayrollFinanceCase
from odoo.addons.liwan_api.tests.tenant_export_support import (
    column,
    datasets_by_key,
    rows_of,
)
from odoo.addons.liwan_finance.tests.write_common import PASSWORD

PROVISIONS = '/api/v1/hr/payroll/eos-provisions'
EMPLOYEE_NAMES = ('Export Payroll Employee One', 'Export Payroll Employee Two')


@tagged('post_install', '-at_install', 'liwan')
class TestHrFinanceTenantExport(PayrollFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.make_department('Export Payroll Dept')
        cls.env['liwan.hr.payroll.cost.center'].create({
            'company_id': cls.company.id,
            'department_id': cls.dept.id,
            'analytic_account_id': cls.riyadh.id,
        })
        cls.e1 = cls.make_employee(EMPLOYEE_NAMES[0], cls.dept)
        cls.e2 = cls.make_employee(EMPLOYEE_NAMES[1], cls.dept)
        cls.e1.version_id.contract_date_start = date(2021, 12, 1)
        cls.settings = cls.full_settings()
        cls.settings.entry_detail = 'per_employee'
        cls.payroll_finance = new_test_user(
            cls.env,
            login='export_pf_mgr',
            password=PASSWORD,
            name='export_pf_mgr',
            groups='liwan_core.group_employee',
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(
            cls.payroll_finance,
            [{'role_id': cls.env.ref('liwan_hr_finance.role_payroll_finance_manager').id, 'company_id': cls.company.id}],
        )

    def test_payroll_and_eos_move_lines_are_excluded_while_ordinary_lines_export(self):
        run = self._approved_run([self.e1, self.e2], '2026-11')
        self.authenticate(self.payroll_finance.login, PASSWORD)
        posted = self.api('POST', f"{RUNS}/{run['id']}/post")
        self.assertEqual(posted.status_code, 200, posted.text)
        payroll_move = self.env['account.move'].browse(posted.json()['finance']['entry_id'])
        self.assertEqual(payroll_move.liwan_payroll_origin, 'run')
        self.assertTrue(payroll_move.line_ids)

        provision = self.api('POST', PROVISIONS, json={'month': '2026-11'})
        self.assertEqual(provision.status_code, 201, provision.text)
        eos_move = self.env['account.move'].browse(provision.json()['entry_id'])
        self.assertEqual(eos_move.liwan_payroll_origin, 'eos_provision')
        self.assertTrue(eos_move.line_ids)

        ordinary_move = self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry',
            'journal_id': self.general_journal.id,
            'date': date(2026, 11, 15),
            'ref': 'Ordinary non-payroll entry',
            'line_ids': [
                Command.create({
                    'account_id': self.accounts['basic_expense'].id,
                    'name': 'Ordinary office rent',
                    'debit': 250.0,
                    'credit': 0.0,
                }),
                Command.create({
                    'account_id': self.accounts['salaries_payable'].id,
                    'name': 'Ordinary office rent payable',
                    'debit': 0.0,
                    'credit': 250.0,
                }),
            ],
        })
        ordinary_move.action_post()

        dataset = datasets_by_key(self.env)['finance_move_lines']
        self.assertTrue(dataset['filter'])
        self.assertIn('payroll', dataset['filter']['scope'].lower())

        rows = rows_of(dataset)
        exported_line_ids = set(column(dataset, rows, 'id'))
        exported_move_ids = set(column(dataset, rows, 'move_id'))
        exported_names = [name or '' for name in column(dataset, rows, 'name')]

        for line in ordinary_move.line_ids:
            self.assertIn(line.id, exported_line_ids)

        for guarded_move in (payroll_move, eos_move):
            self.assertNotIn(guarded_move.id, exported_move_ids)
            for line in guarded_move.line_ids:
                self.assertNotIn(line.id, exported_line_ids)

        for employee_name in EMPLOYEE_NAMES:
            self.assertFalse(
                any(employee_name in label for label in exported_names),
                f'payroll employee name {employee_name!r} leaked into finance_move_lines',
            )
