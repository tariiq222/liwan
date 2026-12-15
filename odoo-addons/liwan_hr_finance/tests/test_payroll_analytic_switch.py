# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The analytic section of Finance reaches payroll: switched off, the cost centers are hidden, refused and never booked."""
from datetime import date

from odoo.tests import tagged

from .common import COST_CENTERS, RUNS, SETTINGS, PayrollFinanceCase

MONTH = '2026-11'
PROVISIONS = '/api/v1/hr/payroll/eos-provisions'
PAYROLL_READ = ('hr.payroll.read', 'hr.employees.read')
POSTING = ('finance.entries.read', 'finance.entries.manage', 'finance.entries.post')


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollAnalyticSwitch(PayrollFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.make_department('Switch A')
        cls.env['liwan.hr.payroll.cost.center'].create({
            'company_id': cls.company.id, 'department_id': cls.dept.id, 'analytic_account_id': cls.riyadh.id,
        })
        cls.employee = cls.make_employee('Switch E1', cls.dept)
        cls.employee.version_id.contract_date_start = date(2021, 12, 1)
        cls.settings = cls.full_settings()
        cls.poster = cls.user_with('ps_poster', [*PAYROLL_READ, *POSTING])
        cls.payroll_finance_manager = cls.user_with('ps_finance_manager', [
            'hr.payroll.finance.manage', 'hr.payroll.read', 'hr.employees.read',
        ])
        cls.cost_center_manager = cls.user_with('ps_cc_manager', [
            'hr.departments.read', 'finance.analytic.read', 'finance.analytic.manage',
        ])

    def switch_analytic(self, enabled):
        self.env['liwan.finance.settings']._liwan_ensure(self.company).module_analytic = enabled

    def posted_move(self):
        run = self._approved_run([self.employee], MONTH)
        self.login_as(self.poster)
        posted = self.api('POST', f"{RUNS}/{run['id']}/post")
        self.assertEqual(posted.status_code, 200, posted.text)
        return self.env['account.move'].browse(posted.json()['finance']['entry_id'])

    # --- reads ------------------------------------------------------------------------------------------

    def test_the_settings_read_shows_no_default_cost_center_while_the_switch_is_off(self):
        self.login_as(self.payroll_finance_manager)
        self.assertEqual(self.api('GET', SETTINGS).json()['default_analytic_account']['id'], self.riyadh.id)
        self.switch_analytic(False)
        body = self.api('GET', SETTINGS).json()
        self.assertIsNone(body['default_analytic_account'])
        self.assertEqual(set(body), {'journal', 'accounts', 'default_analytic_account', 'entry_detail'})
        self.switch_analytic(True)
        self.assertEqual(self.api('GET', SETTINGS).json()['default_analytic_account']['id'], self.riyadh.id)

    def test_the_cost_center_list_keeps_its_shape_with_no_account_while_the_switch_is_off(self):
        self.login_as(self.cost_center_manager)
        mapped = {item['department']['id']: item['analytic_account'] for item in self.api('GET', COST_CENTERS).json()['items']}
        self.assertEqual(mapped[self.dept.id]['id'], self.riyadh.id)
        self.switch_analytic(False)
        body = self.api('GET', COST_CENTERS).json()
        self.assertEqual(set(body), {'items', 'total'})
        self.assertEqual(body['total'], len(body['items']))
        self.assertIn(self.dept.id, [item['department']['id'] for item in body['items']])
        self.assertTrue(all(set(item) == {'department', 'analytic_account'} for item in body['items']))
        self.assertTrue(all(item['analytic_account'] is None for item in body['items']))
        self.assertEqual(self.env['liwan.hr.payroll.cost.center'].search_count([('department_id', '=', self.dept.id)]), 1)

    # --- writes -----------------------------------------------------------------------------------------

    def test_mapping_a_cost_center_is_refused_while_the_switch_is_off(self):
        self.switch_analytic(False)
        self.login_as(self.cost_center_manager)
        for value in (self.jeddah.id, None):
            res = self.api('PUT', f'{COST_CENTERS}/{self.dept.id}', json={'analytic_account_id': value})
            self.assertRefused(res, 403, 'module_disabled')
        mapping = self.env['liwan.hr.payroll.cost.center'].search([('department_id', '=', self.dept.id)])
        self.assertEqual(mapping.analytic_account_id, self.riyadh)

    def test_the_default_cost_center_is_refused_while_the_switch_is_off_and_the_rest_of_the_settings_still_save(self):
        self.switch_analytic(False)
        self.login_as(self.payroll_finance_manager)
        for value in (self.jeddah.id, None):
            self.assertRefused(self.api('PATCH', SETTINGS, json={'default_analytic_account_id': value}), 403, 'module_disabled')
        self.assertEqual(self.settings.default_analytic_account_id, self.riyadh)
        saved = self.api('PATCH', SETTINGS, json={'entry_detail': 'per_employee'})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self.settings.entry_detail, 'per_employee')

    def test_the_switch_of_the_runs_company_decides_not_the_working_company(self):
        branch = self.env['res.company'].create({'name': 'Switch Branch', 'parent_id': self.company.id})
        self.env['liwan.finance.settings']._liwan_ensure(branch).module_analytic = False
        self.switch_analytic(True)
        posting = self.env['liwan.hr.payroll.posting'].with_company(self.company)
        centers = {self.dept.id: self.riyadh}
        # The working company has the section on and the run's company has it off: nothing is booked to a cost center.
        self.assertFalse(posting._liwan_department_analytic(branch, self.dept, self.employee, centers, self.jeddah, []))
        self.assertEqual(posting._liwan_department_centers(branch, self.dept), {})
        self.assertEqual(posting._liwan_department_analytic(self.company, self.dept, self.employee, centers, self.jeddah, []), self.riyadh)
        self.assertEqual(posting._liwan_department_centers(self.company, self.dept), {self.dept.id: self.riyadh})

    # --- side effects -----------------------------------------------------------------------------------

    def test_a_run_posts_without_any_analytic_distribution_while_the_switch_is_off(self):
        self.switch_analytic(False)
        self.settings.default_analytic_account_id = False
        self.env['liwan.hr.payroll.cost.center'].search([]).unlink()
        run = self._approved_run([self.employee], MONTH)
        self.login_as(self.poster)
        preview = self.api('GET', f"{RUNS}/{run['id']}/posting-preview")
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['warnings'], [])
        self.assertTrue(all(line['analytic_account'] is None for line in preview.json()['lines']))
        posted = self.api('POST', f"{RUNS}/{run['id']}/post")
        self.assertEqual(posted.status_code, 200, posted.text)
        move = self.env['account.move'].browse(posted.json()['finance']['entry_id'])
        self.assertEqual(move.state, 'posted')
        self.assertFalse(move.line_ids.filtered('analytic_distribution'))
        self.assertFalse(move.line_ids.analytic_line_ids)

    def test_a_run_posts_with_its_cost_centers_once_the_switch_is_on_again(self):
        self.switch_analytic(False)
        self.switch_analytic(True)
        move = self.posted_move()
        self.assertEqual(
            {line.analytic_distribution and next(iter(line.analytic_distribution)) for line in move.line_ids if line.analytic_distribution},
            {str(self.riyadh.id)},
        )

    def test_the_end_of_service_provision_books_no_cost_center_while_the_switch_is_off(self):
        self.switch_analytic(False)
        self.settings.default_analytic_account_id = False
        self.posted_move()
        res = self.api('POST', PROVISIONS, json={'month': MONTH})
        self.assertEqual(res.status_code, 201, res.text)
        move = self.env['account.move'].browse(res.json()['entry_id'])
        self.assertEqual(move.state, 'posted')
        self.assertFalse(move.line_ids.filtered('analytic_distribution'))
