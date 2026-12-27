# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from datetime import date
from decimal import Decimal
from pathlib import Path

from odoo.tests import tagged

from .payroll_common import PayrollCase
from odoo.addons.liwan_hr.rules import LiwanHrRule

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.26.0' / 'post-statutory-benefits.py'
PREVIOUS = '19.0.1.25.0'
RUNS = '/api/v1/hr/payroll/runs'
EOS = '/api/v1/hr/payroll/eos'
MONTH = '2026-11'
DEPARTURE = date(2026, 11, 30)
IBAN_ONE = 'SA0380000000608010167519'
IBAN_TWO = 'SA4420000001234567891234'
GOSI_CODES = (
    'GOSI_WAGE', 'GOSI_EE_ANN', 'GOSI_EE_SANED', 'GOSI_ER_ANN', 'GOSI_ER_SANED', 'GOSI_ER_OH',
)
EARNING_CODES = ('BASIC', 'HOUSING', 'TRANSPORT', 'OTHER')


def load_migration():
    spec = importlib.util.spec_from_file_location('post_statutory_benefits', MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollStatutoryBenefits(PayrollCase):
    """``statutory_benefits_apply`` is the one fact GOSI, the settlement award and the provision read."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer = cls.payroll_user(cls, 'stat_officer', [
            'hr.payroll.read', 'hr.payroll.manage', 'hr.payroll.finance.manage', 'hr.employees.read',
        ])
        cls.approver = cls.payroll_user(cls, 'stat_approver', ['hr.payroll.read', 'hr.payroll.approve', 'hr.employees.read'])
        registered = date(2020, 1, 1)
        cls.staff = cls.make_employee(cls, 'Stat Staff')
        cls.set_compensation(cls, cls.staff, 10000, 2500, 1000, iban=IBAN_ONE, gosi_registration_date=registered)
        cls.twin = cls.make_employee(cls, 'Stat Twin')
        cls.set_compensation(
            cls, cls.twin, 10000, 2500, 1000, iban=IBAN_TWO, gosi_registration_date=registered,
            relationship_type='consultant', statutory_benefits_apply=True,
        )
        cls.excluded_employee = cls.make_employee(cls, 'Stat Excluded Employee')
        cls.set_compensation(
            cls, cls.excluded_employee, 10000, 2500, 1000, iban=IBAN_ONE, gosi_registration_date=registered,
            statutory_benefits_apply=False,
        )
        # A Saudi with no GOSI registration: payroll would refuse them if GOSI applied.
        cls.freelancer = cls.make_employee(cls, 'Stat Freelancer')
        cls.set_compensation(
            cls, cls.freelancer, 8000, 1000, iban=IBAN_TWO, relationship_type='independent_contractor',
        )

    def _login(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def _compensation(self, employee):
        return self.env['liwan.hr.compensation'].search([('employee_id', '=', employee.id)])

    def _computed_run(self):
        self._login(self.officer)
        created = self.api('POST', RUNS, json={'month': MONTH})
        self.assertEqual(created.status_code, 201, created.text)
        run_id = created.json()['id']
        computed = self.api('POST', f'{RUNS}/{run_id}/compute')
        self.assertEqual(computed.status_code, 200, computed.text)
        return self.env['hr.payslip.run'].browse(run_id)

    def _approve(self, run):
        self._login(self.approver)
        return self.api('POST', f'{RUNS}/{run.id}/approve')

    def _approved_run(self):
        run = self._computed_run()
        res = self._approve(run)
        self.assertEqual(res.status_code, 200, res.text)
        return run

    def _lines(self, run, employee):
        slip = run.slip_ids.filtered(lambda row: row.employee_id == employee)
        return {line.code: line.total for line in slip.line_ids}

    def _gross(self, lines):
        return sum(lines.get(code, 0) for code in EARNING_CODES)

    # Migration

    def test_the_migration_gives_every_relationship_type_its_default(self):
        Compensation = self.env['liwan.hr.compensation']
        by_type = {
            relationship: Compensation.create({
                'employee_id': self.make_employee(f'Migrated {relationship}').id,
                'basic_wage': 1, 'relationship_type': relationship,
            })
            for relationship in ('employee', 'independent_contractor', 'consultant', 'other_cooperation')
        }
        self.env.cr.execute('UPDATE liwan_hr_compensation SET statutory_benefits_apply = NULL')
        self.env.invalidate_all()
        load_migration().migrate(self.env.cr, PREVIOUS)
        self.env.invalidate_all()
        self.assertEqual(
            {relationship: record.statutory_benefits_apply for relationship, record in by_type.items()},
            {'employee': True, 'independent_contractor': False, 'consultant': False, 'other_cooperation': False},
        )
        self.assertIs(self._compensation(self.staff).statutory_benefits_apply, True)
        self.assertIs(self._compensation(self.freelancer).statutory_benefits_apply, False)

    def test_the_migration_leaves_a_fresh_install_alone(self):
        self.env.cr.execute('UPDATE liwan_hr_compensation SET statutory_benefits_apply = NULL')
        load_migration().migrate(self.env.cr, False)
        self.env.cr.execute('SELECT count(*) FROM liwan_hr_compensation WHERE statutory_benefits_apply IS NOT NULL')
        self.assertEqual(self.env.cr.fetchone()[0], 0)

    # Calculator

    def test_an_excluded_person_has_no_gosi_class_and_no_registration_refusal(self):
        calculator = self.env['liwan.hr.payroll.calculator']
        compensation = self._compensation(self.freelancer)
        version = self.freelancer.version_id
        self.assertIs(calculator._liwan_gosi_class(version, compensation, DEPARTURE), False)
        result = calculator._liwan_gosi(version, compensation, DEPARTURE, Decimal(1))
        self.assertEqual(
            (result['nationality_class'], result['contributory_wage'], result['branches'], result['employee_total'], result['employer_total']),
            (False, Decimal(0), {}, Decimal(0), Decimal(0)),
        )

    def test_the_same_person_with_the_switch_on_still_needs_a_registration(self):
        compensation = self._compensation(self.freelancer)
        compensation.statutory_benefits_apply = True
        with self.assertRaises(LiwanHrRule) as refusal:
            self.env['liwan.hr.payroll.calculator']._liwan_gosi_class(self.freelancer.version_id, compensation, DEPARTURE)
        self.assertEqual(refusal.exception.code, 'gosi_registration_missing')

    def test_an_excluded_payslip_has_no_gosi_lines_and_keeps_every_wage_line(self):
        run = self._computed_run()
        staff = self._lines(run, self.staff)
        excluded = self._lines(run, self.excluded_employee)
        self.assertLess(staff['GOSI_EE_ANN'], 0)
        self.assertEqual({code: excluded.get(code, 0) for code in GOSI_CODES}, dict.fromkeys(GOSI_CODES, 0))
        for code in (*EARNING_CODES, 'ABSENCE', 'UNPAID'):
            self.assertEqual(excluded.get(code, 0), staff.get(code, 0), code)
        self.assertEqual(excluded['NET'], self._gross(excluded))
        slip = run.slip_ids.filtered(lambda row: row.employee_id == self.excluded_employee)
        self.assertFalse(slip.liwan_gosi_class)
        self.assertTrue(run.slip_ids.filtered(lambda row: row.employee_id == self.staff).liwan_gosi_class)

    def test_a_contractor_with_the_switch_on_matches_an_employee_line_for_line(self):
        run = self._computed_run()
        self.assertEqual(self._lines(run, self.twin), self._lines(run, self.staff))
        slips = {slip.employee_id: slip for slip in run.slip_ids}
        self.assertEqual(slips[self.twin].liwan_gosi_class, slips[self.staff].liwan_gosi_class)

    def test_a_contractor_with_the_switch_on_and_no_registration_is_refused_like_an_employee(self):
        self._compensation(self.freelancer).statutory_benefits_apply = True
        self._login(self.officer)
        run_id = self.api('POST', RUNS, json={'month': MONTH}).json()['id']
        res = self.api('POST', f'{RUNS}/{run_id}/compute')
        self.assertEqual((res.status_code, res.json()['code']), (422, 'gosi_registration_missing'), res.text)

    # Payslip run

    def test_a_run_with_excluded_people_is_computed_and_approved(self):
        run = self._approved_run()
        self.assertEqual(run.liwan_state, 'approved')
        freelancer = self._lines(run, self.freelancer)
        self.assertEqual({code: freelancer.get(code, 0) for code in GOSI_CODES}, dict.fromkeys(GOSI_CODES, 0))
        self.assertEqual(freelancer['NET'], 9000)

    def test_switching_a_person_after_compute_makes_the_run_stale_until_it_is_computed_again(self):
        run = self._computed_run()
        self._compensation(self.staff).statutory_benefits_apply = False
        res = self._approve(run)
        self.assertEqual((res.status_code, res.json()['code']), (422, 'run_stale'), res.text)
        self.assertEqual(res.json()['details'], {'employee_ids': [self.staff.id]})
        self._login(self.officer)
        self.assertEqual(self.api('POST', f'{RUNS}/{run.id}/compute').status_code, 200)
        self.assertEqual(self._approve(run).status_code, 200)
        self.assertEqual(self._lines(run, self.staff)['GOSI_EE_ANN'], 0)

    def test_switching_an_excluded_person_on_after_compute_makes_the_run_stale_too(self):
        run = self._computed_run()
        self._compensation(self.excluded_employee).statutory_benefits_apply = True
        res = self._approve(run)
        self.assertEqual((res.status_code, res.json()['code']), (422, 'run_stale'), res.text)
        self.assertEqual(res.json()['details'], {'employee_ids': [self.excluded_employee.id]})

    def test_an_approved_run_never_changes_when_the_switch_does(self):
        run = self._approved_run()
        before = {employee.id: self._lines(run, employee) for employee in (self.staff, self.excluded_employee)}
        self._compensation(self.staff).statutory_benefits_apply = False
        self._compensation(self.excluded_employee).statutory_benefits_apply = True
        self.env.invalidate_all()
        after = {employee.id: self._lines(run, employee) for employee in (self.staff, self.excluded_employee)}
        self.assertEqual(before, after)
        self._login(self.officer)
        statement = self.api('GET', f'{RUNS}/{run.id}/gosi-statement')
        self.assertEqual(statement.status_code, 200, statement.text)
        names = {line['employee']['id'] for line in statement.json()['lines']}
        self.assertIn(self.staff.id, names)
        self.assertNotIn(self.excluded_employee.id, names)

    # Export

    def test_the_gosi_statement_lists_only_the_people_it_covers(self):
        run = self._approved_run()
        self._login(self.officer)
        res = self.api('GET', f'{RUNS}/{run.id}/gosi-statement')
        self.assertEqual(res.status_code, 200, res.text)
        listed = {line['employee']['id']: line for line in res.json()['lines']}
        self.assertEqual(set(listed), {self.staff.id, self.twin.id})
        self.assertEqual(listed[self.twin.id]['contributory_wage'], listed[self.staff.id]['contributory_wage'])
        self.assertEqual(listed[self.twin.id]['employee_amount'], listed[self.staff.id]['employee_amount'])

    def test_the_salary_files_keep_the_excluded_people_at_their_wages(self):
        run = self._approved_run()
        export = self.env['liwan.hr.payroll.export']
        lines = {line.employee_id: line for line in export._liwan_salary_lines(run)}
        self.assertEqual(set(lines), {self.staff.id, self.twin.id, self.excluded_employee.id, self.freelancer.id})
        for employee in (self.excluded_employee, self.freelancer):
            line = lines[employee.id]
            self.assertEqual(line.net, line.basic + line.housing + line.other_allowances, employee.name)
            self.assertEqual(line.deductions, 0, employee.name)
        self.assertEqual(lines[self.excluded_employee.id].net, Decimal('13500.00'))
        self.assertEqual(lines[self.twin.id].net, lines[self.staff.id].net)
        export._liwan_check_totals(list(lines.values()))
        self._login(self.officer)
        for route, profile in (('bank-file', 'liwan_hr.profile_generic_csv'), ('wps-file', 'liwan_hr.profile_mudad_wps')):
            with self.subTest(route=route):
                res = self.api('POST', f'{RUNS}/{run.id}/{route}', json={'profile_id': self.env.ref(profile).id})
                self.assertEqual(res.status_code, 200, res.text)

    # Settlement

    def _leaver(self, name, **extra):
        leaver = self.make_employee(name, start=date(2023, 12, 1))
        self.set_compensation(
            leaver, 8000, 2000, 500, iban=IBAN_ONE, gosi_registration_date=date(2020, 1, 1), **extra,
        )
        leaver.write({'departure_date': DEPARTURE, 'departure_reason_id': self.env.ref('hr.departure_resigned').id})
        self.env['hr.leave.allocation'].create({
            'employee_id': leaver.id,
            'holiday_status_id': self.env.ref('hr_holidays.leave_type_paid_time_off').id,
            'number_of_days': 12.5,
            'date_from': date(2026, 1, 1),
        }).action_approve()
        return leaver

    def _save_settlement(self, leaver):
        self._login(self.officer)
        return self.api('PUT', f'{EOS}/{leaver.id}/settlement', json={
            'case': 'resignation', 'open_deductions': 300, 'revision': self.settlement_revision(leaver),
        })

    def _confirm_settlement(self, leaver):
        self._login(self.approver)
        return self.api('POST', f'{EOS}/{leaver.id}/settlement/confirm', json={'revision': self.settlement_revision(leaver)})

    def test_an_excluded_leaver_has_no_award_but_keeps_encashment_and_deductions(self):
        counted = self._leaver('Stat Leaver On')
        excluded = self._leaver('Stat Leaver Off', relationship_type='independent_contractor')
        on = self._save_settlement(counted).json()
        off = self._save_settlement(excluded).json()
        self.assertEqual((on['award'], on['leave_amount'], on['total']), (5250, 4375, 9325))
        self.assertEqual((off['award'], off['leave_amount'], off['open_deductions'], off['total']), (0, 4375, 300, 4075))
        self.assertEqual(off['eos_wage'], on['eos_wage'])
        estimate = self.api('GET', f'{EOS}/{excluded.id}/estimate?date={DEPARTURE}&case=resignation')
        self.assertEqual(estimate.json()['award'], 0)

    def test_a_contractor_with_the_switch_on_gets_an_employee_award(self):
        contractor = self._leaver('Stat Leaver Contractor', relationship_type='consultant', statutory_benefits_apply=True)
        self.assertEqual(self._save_settlement(contractor).json()['award'], 5250)

    def test_switching_off_behind_a_draft_settlement_refuses_the_confirmation_until_it_is_saved_again(self):
        leaver = self._leaver('Stat Leaver Draft')
        self.assertEqual(self._save_settlement(leaver).json()['award'], 5250)
        self._compensation(leaver).statutory_benefits_apply = False
        res = self._confirm_settlement(leaver)
        self.assertEqual((res.status_code, res.json()['code']), (422, 'settlement_changed'), res.text)
        self.assertEqual(self._save_settlement(leaver).json()['award'], 0)
        res = self._confirm_settlement(leaver)
        self.assertEqual((res.status_code, res.json()['state']), (200, 'confirmed'), res.text)

    def test_a_confirmed_settlement_keeps_its_award_when_the_switch_changes(self):
        leaver = self._leaver('Stat Leaver Confirmed')
        self.assertEqual(self._save_settlement(leaver).json()['award'], 5250)
        self.assertEqual(self._confirm_settlement(leaver).status_code, 200)
        self._compensation(leaver).statutory_benefits_apply = False
        self._login(self.officer)
        kept = self.api('GET', f'{EOS}/{leaver.id}/settlement').json()
        self.assertEqual((kept['state'], kept['award']), ('confirmed', 5250))
        res = self._save_settlement(leaver)
        self.assertEqual((res.status_code, res.json()['code']), (403, 'transition_forbidden'))
