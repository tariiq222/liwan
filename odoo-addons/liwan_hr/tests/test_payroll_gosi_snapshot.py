# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo.tests import tagged

from .payroll_common import PayrollCase

RUNS = '/api/v1/hr/payroll/runs'
MONTH = '2026-11'
IBAN = 'SA0380000000608010167519'
GOSI_NUMBER = '1234567890'
NEW_GOSI_NUMBER = '9876543210'


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollGosiSnapshot(PayrollCase):
    """The GOSI statement of an approved run reads the number stored at approval, never the live one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer = cls.payroll_user(cls, 'gosi_snap_officer', ['hr.payroll.read', 'hr.payroll.manage', 'hr.employees.read'])
        cls.approver = cls.payroll_user(cls, 'gosi_snap_approver', ['hr.payroll.read', 'hr.payroll.approve', 'hr.employees.read'])
        cls.worker = cls.make_employee(cls, 'Gosi Snapshot Worker')
        cls.compensation = cls.set_compensation(
            cls, cls.worker, 10000, 2500, 1000, iban=IBAN, gosi_registration_date=date(2020, 1, 1),
        )
        cls.compensation.gosi_number = GOSI_NUMBER

    def _login(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def _computed_run(self, month=MONTH):
        self._login(self.officer)
        res = self.api('POST', RUNS, json={'month': month})
        self.assertEqual(res.status_code, 201, res.text)
        run = self.env['hr.payslip.run'].browse(res.json()['id'])
        res = self.api('POST', f'{RUNS}/{run.id}/compute')
        self.assertEqual(res.status_code, 200, res.text)
        return run

    def _approve(self, run):
        self._login(self.approver)
        return self.api('POST', f'{RUNS}/{run.id}/approve')

    def _approved_run(self):
        run = self._computed_run()
        res = self._approve(run)
        self.assertEqual(res.status_code, 200, res.text)
        return run

    def _statement(self, run):
        self._login(self.officer)
        res = self.api('GET', f'{RUNS}/{run.id}/gosi-statement')
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()['lines']

    def _statement_numbers(self, run):
        return {line['employee']['id']: line['gosi_number'] for line in self._statement(run)}

    def _egyptian_in_november(self):
        historical = self.worker.version_id
        historical.country_id = self.env.ref('base.eg')
        self.compensation.write({
            'basic_wage': 6000, 'housing_allowance': 0, 'transport_allowance': 0,
            'gosi_registration_date': False, 'gosi_number': False,
        })
        return historical

    def _saudi_in_december(self):
        new = self.worker.create_version({'date_version': date(2026, 12, 1), 'country_id': self.env.ref('base.sa').id})
        self.compensation.write({'gosi_registration_date': date(2026, 12, 1), 'gosi_number': NEW_GOSI_NUMBER})
        # Emulate the December cron irrespective of the date the test runs.
        self.worker.current_version_id = new

    def test_historical_compute_and_statement_use_november_facts_after_december_change(self):
        historical = self._egyptian_in_november()
        self._saudi_in_december()
        november = self._approved_run()
        before, = self._statement(november)
        self.assertEqual(before['nationality_class'], 'non_saudi')
        self.assertEqual((before['contributory_wage'], before['employee_amount']), (6000, 0))
        self.assertEqual(before['branches']['hazards'], {'employee': 0, 'employer': 120})
        self.assertEqual(before['gosi_number'], '')
        december = self._computed_run('2026-12')
        res = self._approve(december)
        self.assertEqual(res.status_code, 200, res.text)
        after, = self._statement(december)
        self.assertEqual(after['nationality_class'], 'saudi_from_2024')
        self.assertEqual((after['contributory_wage'], after['employee_amount']), (6000, 645))
        self.assertEqual(after['gosi_number'], NEW_GOSI_NUMBER)
        historical.country_id = self.env.ref('base.sa')
        self.compensation.gosi_registration_date = date(2020, 1, 1)
        self.assertEqual(self._statement(november), [before])

    def test_december_change_does_not_stale_a_slip_computed_in_november(self):
        self._egyptian_in_november()
        november = self._computed_run()
        self._saudi_in_december()
        res = self._approve(november)
        self.assertEqual(res.status_code, 200, res.text)
        row, = self._statement(november)
        self.assertEqual((row['nationality_class'], row['gosi_number']), ('non_saudi', ''))

    def test_correcting_the_november_version_makes_approval_stale(self):
        historical = self._egyptian_in_november()
        self._saudi_in_december()
        self.compensation.gosi_registration_date = date(2020, 1, 1)
        november = self._computed_run()
        historical.country_id = self.env.ref('base.sa')
        res = self._approve(november)
        self.assertEqual((res.status_code, res.json().get('code')), (422, 'run_stale'), res.text)
        self.assertEqual(res.json()['details'], {'employee_ids': [self.worker.id]})

    def test_approval_compares_frozen_gosi_class_even_if_contributions_match(self):
        run = self._computed_run()
        run.slip_ids.liwan_gosi_class = 'non_saudi'
        res = self._approve(run)
        self.assertEqual((res.status_code, res.json().get('code')), (422, 'run_stale'), res.text)

    def test_approval_compares_frozen_gosi_wage_even_if_contributions_match(self):
        run = self._computed_run()
        wage = run.slip_ids.line_ids.filtered(lambda line: line.code == 'GOSI_WAGE')
        wage.amount -= 0.01
        res = self._approve(run)
        self.assertEqual((res.status_code, res.json().get('code')), (422, 'run_stale'), res.text)

    def test_saudi_registration_after_the_last_covered_day_is_refused(self):
        self.worker.version_id.contract_date_end = date(2026, 11, 14)
        self.compensation.gosi_registration_date = date(2026, 11, 15)
        self._login(self.officer)
        res = self.api('POST', RUNS, json={'month': MONTH})
        self.assertEqual(res.status_code, 201, res.text)
        res = self.api('POST', f"{RUNS}/{res.json()['id']}/compute")
        self.assertEqual((res.status_code, res.json().get('code')), (422, 'gosi_registration_missing'), res.text)
        self.assertEqual(res.json()['field'], 'employee_id')
        self.assertEqual(res.json()['details'], {'employee_id': self.worker.id})

    def test_future_nationality_cannot_fill_a_missing_historical_value(self):
        historical = self._egyptian_in_november()
        self._saudi_in_december()
        historical.country_id = False
        self._login(self.officer)
        res = self.api('POST', RUNS, json={'month': MONTH})
        self.assertEqual(res.status_code, 201, res.text)
        res = self.api('POST', f"{RUNS}/{res.json()['id']}/compute")
        self.assertEqual((res.status_code, res.json().get('code')), (422, 'nationality_missing'), res.text)
        self.assertEqual(res.json()['details'], {'employee_id': self.worker.id})

    def test_the_approval_stores_the_gosi_number_of_the_payslip(self):
        run = self._approved_run()
        payment = self.env['liwan.hr.payslip.payment'].search([('payslip_id', '=', run.slip_ids.id)])
        self.assertEqual(payment.gosi_number, GOSI_NUMBER)

    def test_correcting_the_number_after_approval_keeps_the_statement(self):
        run = self._approved_run()
        before = self._statement_numbers(run)
        self.assertEqual(before, {self.worker.id: GOSI_NUMBER})
        self.compensation.gosi_number = NEW_GOSI_NUMBER
        self.assertEqual(self._statement_numbers(run), before)

    def test_clearing_the_live_number_keeps_the_statement_number(self):
        run = self._approved_run()
        self.compensation.gosi_number = False
        self.assertEqual(self._statement_numbers(run), {self.worker.id: GOSI_NUMBER})

    def test_a_payslip_without_a_live_number_exports_an_empty_one(self):
        self.compensation.gosi_number = False
        run = self._approved_run()
        self.assertEqual(self._statement_numbers(run), {self.worker.id: ''})
