# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import set_hr_feature
from .payroll_common import PayrollCase
from odoo.addons.liwan_hr.models.payroll_math import (
    ABSENCE_ALL_DAYS,
    ABSENCE_NONE,
    UNPAID_LEAVE_ALL_DAYS,
    UNPAID_LEAVE_BEYOND_FREE,
    UNPAID_LEAVE_NONE,
    absence_service_days,
    continuous_service_start,
    eos_award,
    service_years,
    unpaid_leave_service_days,
)

ESTIMATE_KEYS = {
    'employee', 'start_date', 'end_date', 'service_years', 'eos_wage', 'case', 'award', 'leave_days', 'leave_amount',
    'currency',
}
SETTLEMENT_KEYS = {
    'id', 'employee', 'state', 'departure_date', 'departure_mismatch', 'case', 'service_years', 'eos_wage', 'award',
    'leave_days', 'leave_amount', 'open_deductions', 'total', 'currency', 'can_confirm', 'revision',
}
CASE_KEYS = {'departure_reason', 'case', 'revision'}
EOS = '/api/v1/hr/payroll/eos'
CASES = '/api/v1/hr/payroll/eos-cases'
RUNS = '/api/v1/hr/payroll/runs'
DEPARTURE = date(2026, 11, 30)
LEAVER_IBAN = 'SA0380000000608010167519'


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollEos(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer = cls.payroll_user(cls, 'eos_officer', ['hr.payroll.read', 'hr.payroll.manage', 'hr.employees.read'])
        cls.approver = cls.payroll_user(cls, 'eos_approver', ['hr.payroll.read', 'hr.payroll.approve', 'hr.employees.read'])
        cls.config = cls.payroll_user(cls, 'eos_config', ['hr.payroll.read', 'hr.payroll.config', 'hr.employees.read'])
        cls.reader = cls.payroll_user(cls, 'eos_reader', ['hr.payroll.read', 'hr.employees.read'])
        cls.offboarder = cls.payroll_user(cls, 'eos_offboarder', [])
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.offboarder, [{
            'role_id': cls.env.ref('liwan_hr.role_hr_manager').id, 'company_id': cls.env.company.id,
        }])
        cls.resigned = cls.env.ref('hr.departure_resigned')
        # Keep the rehire version in the future so stock hr retains the departed version as current.
        cls.future_contract_start = date(max(DEPARTURE.year, date.today().year) + 1, 1, 1)
        cls.leaver = cls.make_employee(cls, 'Eos Leaver', start=date(2023, 12, 1))
        cls.set_compensation(
            cls, cls.leaver, 8000, 2000, 500, iban=LEAVER_IBAN, gosi_registration_date=date(2020, 1, 1),
        )
        cls.leaver.write({'departure_date': DEPARTURE, 'departure_reason_id': cls.resigned.id})
        cls.env['hr.leave.allocation'].create({
            'employee_id': cls.leaver.id,
            'holiday_status_id': cls.env.ref('hr_holidays.leave_type_paid_time_off').id,
            'number_of_days': 12.5,
            'date_from': date(2026, 1, 1),
        }).action_approve()

    def _login(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def _estimate(self, user, employee, query=''):
        self._login(user)
        return self.api('GET', f'{EOS}/{employee.id}/estimate{query}')

    def _put_settlement(self, user, employee, body):
        self._login(user)
        return self.api('PUT', f'{EOS}/{employee.id}/settlement', json={'revision': self.settlement_revision(employee), **body})

    def _confirm(self, user, employee):
        self._login(user)
        return self.api('POST', f'{EOS}/{employee.id}/settlement/confirm', json={'revision': self.settlement_revision(employee)})

    def _confirmed_settlement(self):
        res = self._put_settlement(self.officer, self.leaver, {'case': 'resignation', 'open_deductions': 300})
        self.assertEqual(res.status_code, 200, res.text)
        res = self._confirm(self.approver, self.leaver)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def test_base_departure_can_be_settled_without_offboarding(self):
        set_hr_feature(self, 'hr.offboarding', False)
        employee = self.make_employee('Eos Base Departure', start=date(2023, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN)
        self._login(self.offboarder)
        departure = self.api('POST', f'/api/v1/hr/employees/{employee.id}/departure', json={
            'departure_date': '2026-11-30', 'departure_reason_id': self.resigned.id,
        })
        self.assertEqual(departure.status_code, 201, departure.text)
        draft = self._put_settlement(self.officer, employee, {'case': 'resignation', 'open_deductions': 0})
        self.assertEqual(draft.status_code, 200, draft.text)
        self.assertEqual((draft.json()['state'], draft.json()['departure_date']), ('draft', '2026-11-30'))
        confirmed = self._confirm(self.approver, employee)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()['state'], 'confirmed')
        with patch('odoo.fields.Date.context_today', return_value=DEPARTURE):
            self.assertEqual(employee._liwan_exit_blockers(), [])

    def test_eos_award_boundaries(self):
        wage = Decimal(10000)
        for years, case, expected in (
            ('1.99', 'resignation', '0.00'),
            ('1.99', 'termination', '9950.00'),
            ('2', 'resignation', '3333.33'),
            ('4.99', 'resignation', '8316.67'),
            ('5', 'resignation', '8333.33'),
            ('9.99', 'resignation', '49933.33'),
            ('10', 'resignation', '75000.00'),
            ('10', 'termination', '75000.00'),
            ('3', 'marriage_childbirth', '15000.00'),
            ('3', 'no_award', '0.00'),
        ):
            with self.subTest(years=years, case=case):
                self.assertEqual(eos_award(wage, Decimal(years), case), Decimal(expected))

    def test_resignation_award_at_service_anniversaries(self):
        start = date(2021, 11, 1)
        for end, expected_years, expected_award in (
            (date(2023, 10, 31), Decimal(2), '3333.33'),
            (date(2026, 10, 31), Decimal(5), '8333.33'),
            (date(2026, 11, 1), Decimal(5) + Decimal(1) / Decimal(365), '16684.93'),
            (date(2031, 10, 31), Decimal(10), '75000.00'),
        ):
            with self.subTest(end=end):
                years = service_years(start, end)
                self.assertEqual(years, expected_years)
                self.assertEqual(eos_award(Decimal(10000), years, 'resignation'), Decimal(expected_award))

    def test_service_years_is_anniversary_based(self):
        self.assertEqual(service_years(date(2024, 11, 1), date(2026, 10, 31)), Decimal(2))
        almost = service_years(date(2024, 11, 1), date(2026, 10, 30))
        self.assertEqual(almost, 1 + Decimal(364) / Decimal(365))
        self.assertEqual(eos_award(Decimal(10000), almost, 'resignation'), Decimal('0.00'))
        self.assertEqual(service_years(date(2021, 11, 1), date(2026, 10, 31)), Decimal(5))

    def test_service_year_completes_only_on_its_anniversary_around_leap_days(self):
        for start, end, full, days, year_days in (
            (date(2022, 3, 2), date(2024, 2, 29), 1, 365, 366),
            (date(2022, 3, 2), date(2024, 3, 1), 2, 0, 365),
            (date(2023, 3, 1), date(2024, 2, 29), 1, 0, 365),
            (date(2023, 2, 28), date(2024, 2, 28), 1, 1, 366),
            (date(2023, 1, 31), date(2024, 1, 30), 1, 0, 365),
            (date(2024, 2, 29), date(2025, 2, 26), 0, 364, 365),
            (date(2024, 2, 29), date(2025, 2, 27), 1, 0, 365),
            (date(2024, 2, 29), date(2028, 2, 27), 3, 365, 366),
            (date(2024, 2, 29), date(2028, 2, 28), 4, 0, 365),
        ):
            with self.subTest(start=start, end=end):
                self.assertEqual(service_years(start, end), full + Decimal(days) / Decimal(year_days))
        short = service_years(date(2022, 3, 2), date(2024, 2, 29))
        self.assertEqual(eos_award(Decimal(10000), short, 'resignation'), Decimal('0.00'))

    def test_final_settlement_amounts(self):
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        estimate = res.json()
        self.assertEqual(set(estimate), ESTIMATE_KEYS)
        self.assertEqual(estimate['employee'], {'id': self.leaver.id, 'name': 'Eos Leaver'})
        self.assertEqual((estimate['start_date'], estimate['end_date']), ('2023-12-01', '2026-11-30'))
        self.assertEqual((estimate['service_years'], estimate['eos_wage']), (3, 10500))
        self.assertEqual((estimate['award'], estimate['leave_days'], estimate['leave_amount']), (5250, 12.5, 4375))

        res = self._put_settlement(self.officer, self.leaver, {'case': 'resignation', 'open_deductions': 300})
        self.assertEqual(res.status_code, 200, res.text)
        draft = res.json()
        self.assertEqual(set(draft), SETTLEMENT_KEYS)
        self.assertEqual((draft['state'], draft['case'], draft['departure_date']), ('draft', 'resignation', '2026-11-30'))
        self.assertEqual((draft['award'], draft['leave_amount'], draft['open_deductions'], draft['total']), (5250, 4375, 300, 9325))
        self.assertFalse(draft['departure_mismatch'])
        self.assertFalse(draft['can_confirm'], 'the officer prepares the settlement and does not confirm it')
        self._login(self.approver)
        self.assertTrue(self.api('GET', f'{EOS}/{self.leaver.id}/settlement').json()['can_confirm'])

        confirmed = self._confirm(self.approver, self.leaver).json()
        self.assertEqual((confirmed['state'], confirmed['can_confirm']), ('confirmed', False))
        self.assertEqual(confirmed['total'], 9325)
        res = self._put_settlement(self.officer, self.leaver, {'case': 'termination', 'open_deductions': 0})
        self.assertEqual((res.status_code, res.json()['code']), (403, 'transition_forbidden'))

    def test_confirmed_settlement_stays_visible_after_the_departure_date_changes(self):
        self._confirmed_settlement()
        self.leaver.departure_date = date(2026, 12, 10)
        self._login(self.officer)
        res = self.api('GET', f'{EOS}/{self.leaver.id}/settlement')
        self.assertEqual(res.status_code, 200, res.text)
        shown = res.json()
        self.assertEqual((shown['state'], shown['departure_mismatch']), ('confirmed', True))

    def test_confirm_needs_approve_and_refuses_own_employee(self):
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {'case': 'resignation'}).status_code, 200)
        res = self._confirm(self.officer, self.leaver)
        self.assertEqual((res.status_code, res.json()['code']), (403, 'forbidden'))
        self.leaver.user_id = self.approver
        res = self._confirm(self.approver, self.leaver)
        self.assertEqual((res.status_code, res.json()['code']), (403, 'transition_forbidden'))

    def test_departure_month_payslip_carries_the_settlement(self):
        self._confirmed_settlement()
        self._login(self.officer)
        run = self.api('POST', RUNS, json={'month': '2026-11'}).json()
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        slip = self.env['hr.payslip'].search([('payslip_run_id', '=', run['id']), ('employee_id', '=', self.leaver.id)])
        lines = {line.code: line.total for line in slip.line_ids}
        self.assertEqual(lines['EOS'], 5250.00)
        self.assertEqual(lines['LEAVE_ENC'], 4375.00)
        self.assertEqual(lines['SETTLEMENT_DED'], -300.00)
        self.assertEqual(slip.liwan_paid_days, 30)

    def test_approve_refuses_leaver_without_confirmed_settlement(self):
        self._login(self.officer)
        run = self.api('POST', RUNS, json={'month': '2026-11'}).json()
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        self._login(self.approver)
        res = self.api('POST', f"{RUNS}/{run['id']}/approve")
        self.assertEqual((res.status_code, res.json()['code']), (422, 'settlement_missing'))
        self.assertEqual(res.json()['details'], {'employee_ids': [self.leaver.id]})
        self._confirmed_settlement()
        self._login(self.officer)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        self._login(self.approver)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/approve").status_code, 200)

    def test_unmapped_reason_needs_explicit_case(self):
        other = self.env['hr.departure.reason'].create({'name': 'Retired'})
        self.leaver.departure_reason_id = other
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}')
        self.assertEqual((res.status_code, res.json()['code'], res.json()['field']), (422, 'eos_case_missing', 'case'))
        res = self._put_settlement(self.officer, self.leaver, {'open_deductions': 0})
        self.assertEqual((res.status_code, res.json()['code'], res.json()['field']), (422, 'eos_case_missing', 'case'))
        self._login(self.reader)
        listing = self.api('GET', CASES).json()
        self.assertEqual(set(listing), {'items', 'total'})
        self.assertEqual(set(listing['items'][0]), CASE_KEYS)
        self.assertIsNone(next(item for item in listing['items'] if item['departure_reason']['id'] == other.id)['case'])
        res = self.api('PUT', CASES, json={'departure_reason_id': other.id, 'case': 'termination', 'revision': 0})
        self.assertEqual((res.status_code, res.json()['code']), (403, 'forbidden'))
        self._login(self.config)
        res = self.api('PUT', CASES, json={'departure_reason_id': other.id, 'case': 'termination', 'revision': 0})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['case'], res.json()['revision']), ('termination', 1))
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['case'], 'termination')
        self._login(self.config)
        res = self.api('PUT', CASES, json={'departure_reason_id': other.id, 'case': 'bogus', 'revision': 1})
        self.assertEqual((res.status_code, res.json()['field']), (422, 'case'))

    def test_seeded_case_map(self):
        self._login(self.reader)
        cases = {item['departure_reason']['id']: item['case'] for item in self.api('GET', CASES).json()['items']}
        self.assertEqual(cases[self.env.ref('hr.departure_fired').id], 'termination')
        self.assertEqual(cases[self.resigned.id], 'resignation')

    def test_settlement_visibility(self):
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {'case': 'resignation'}).status_code, 200)
        res = self._estimate(self.offboarder, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 403, res.text)
        self._login(self.offboarder)
        self.assertEqual(self.api('GET', f'{EOS}/{self.leaver.id}/settlement').status_code, 403)
        self.assertEqual(self.api('GET', CASES).status_code, 403)
        self._login(self.reader)
        self.assertEqual(self.api('GET', f'{EOS}/{self.leaver.id}/settlement').status_code, 200)
        self.assertEqual(self.api('GET', f'{EOS}/999999/settlement').status_code, 404)

    def test_run_goes_stale_when_the_settlement_is_confirmed_after_compute(self):
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {'case': 'resignation', 'open_deductions': 300}).status_code, 200)
        self._login(self.officer)
        run = self.api('POST', RUNS, json={'month': '2026-11'}).json()
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        self.assertEqual(self._confirm(self.approver, self.leaver).status_code, 200)
        self._login(self.approver)
        res = self.api('POST', f"{RUNS}/{run['id']}/approve")
        self.assertEqual((res.status_code, res.json()['code']), (422, 'run_stale'))
        self.assertEqual(res.json()['details'], {'employee_ids': [self.leaver.id]})
        self._login(self.officer)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        self._login(self.approver)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/approve").status_code, 200)
        slip = self.env['hr.payslip'].search([('payslip_run_id', '=', run['id']), ('employee_id', '=', self.leaver.id)])
        self.assertEqual({line.code: line.total for line in slip.line_ids}['EOS'], 5250.00)

    def test_service_counts_from_the_last_unbroken_contract(self):
        self.assertEqual(
            continuous_service_start([(date(2015, 1, 1), date(2018, 12, 31)), (date(2024, 1, 1), None)]),
            date(2024, 1, 1),
        )
        self.assertEqual(
            continuous_service_start([(date(2015, 1, 1), date(2018, 12, 31)), (date(2019, 1, 3), None)]),
            date(2015, 1, 1),
        )
        rehired = self.make_employee('Eos Rehired', start=date(2015, 1, 1))
        rehired.version_id.contract_date_end = date(2018, 12, 31)
        self.env['hr.version'].create({
            'employee_id': rehired.id, 'date_version': date(2024, 1, 1), 'contract_date_start': date(2024, 1, 1),
        })
        self.assertEqual(
            self.env['liwan.hr.payroll.eos.settlement']._liwan_service_start(rehired, DEPARTURE), date(2024, 1, 1),
        )

    def test_service_start_deduplicates_nested_contract_intervals(self):
        # Stock hr rejects overlapping contracts, so supply intervals at the version-search boundary.
        versions = [
            SimpleNamespace(contract_date_start=date(2020, 1, 1), contract_date_end=date(2025, 12, 31)),
            SimpleNamespace(contract_date_start=date(2024, 1, 1), contract_date_end=date(2024, 1, 31)),
            SimpleNamespace(contract_date_start=date(2025, 12, 31), contract_date_end=None),
        ]
        model = self.env['hr.version']
        with patch.object(type(model), 'search', return_value=versions):
            start = self.env['liwan.hr.payroll.eos.settlement']._liwan_service_start(self.leaver, DEPARTURE)
        self.assertEqual(start, date(2020, 1, 1))

    def test_estimate_ignores_contract_after_requested_departure(self):
        self.leaver.version_id.contract_date_end = DEPARTURE
        self.env['hr.version'].create({
            'employee_id': self.leaver.id, 'date_version': self.future_contract_start,
            'contract_date_start': self.future_contract_start,
        })
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['start_date'], res.json()['service_years'], res.json()['award']),
                         ('2023-12-01', 3, 5250))

    def test_settlement_ignores_contract_after_departure(self):
        self.leaver.version_id.contract_date_end = DEPARTURE
        self.env['hr.version'].create({
            'employee_id': self.leaver.id, 'date_version': self.future_contract_start,
            'contract_date_start': self.future_contract_start,
        })
        res = self._put_settlement(self.officer, self.leaver, {'case': 'resignation', 'open_deductions': 300})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['service_years'], res.json()['award'], res.json()['total']), (3, 5250, 9325))
        self.assertEqual(self._confirm(self.approver, self.leaver).status_code, 200)

    def test_departure_before_service_start_is_refused(self):
        res = self._estimate(self.reader, self.leaver, '?date=2023-11-30&case=resignation')
        self.assertEqual((res.status_code, res.json()['code'], res.json()['field']), (422, 'invalid', 'date'))

    def test_confirm_refuses_figures_that_changed_since_the_draft(self):
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {'case': 'resignation'}).status_code, 200)
        self.env['liwan.hr.compensation'].search([('employee_id', '=', self.leaver.id)]).basic_wage = 9000
        res = self._confirm(self.approver, self.leaver)
        self.assertEqual((res.status_code, res.json()['code']), (422, 'settlement_changed'))
        details = res.json()['details']
        self.assertEqual((details['draft']['award'], details['recomputed']['award']), (5250, 5750))
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {}).status_code, 200)
        self.assertEqual(self._confirm(self.approver, self.leaver).status_code, 200)

    def test_periods_sharing_a_start_date_sort_without_comparing_none_to_a_date(self):
        # Stock hr refuses such versions on one employee (its overlap check), so only the pure rule can be handed
        # this input; it must still order open and closed periods instead of raising a TypeError.
        same_start = [(date(2020, 1, 1), None), (date(2020, 1, 1), date(2026, 10, 31))]
        self.assertEqual(continuous_service_start(same_start), date(2020, 1, 1))
        self.assertEqual(continuous_service_start(same_start[::-1]), date(2020, 1, 1))

    def test_a_rehired_leaver_gets_a_new_settlement_and_keeps_the_old_one_as_history(self):
        first = self._confirmed_settlement()
        old = self.env['liwan.hr.payroll.eos.settlement'].browse(first['id'])
        self.leaver.write({'departure_date': date(2027, 6, 30), 'departure_reason_id': self.resigned.id})
        # The old settlement stays visible, flagged as no longer matching the new departure.
        shown = self.api('GET', f'{EOS}/{self.leaver.id}/settlement').json()
        self.assertEqual((shown['id'], shown['departure_mismatch']), (first['id'], True))
        # The history is not what a save changes: the client starts a new settlement from revision 0.
        self.assertEqual(shown['revision'], 0)
        res = self._put_settlement(self.officer, self.leaver, {'case': 'resignation', 'open_deductions': 0})
        self.assertEqual(res.status_code, 200, res.text)
        new = res.json()
        self.assertNotEqual(new['id'], first['id'])
        self.assertEqual((new['state'], new['departure_date']), ('draft', '2027-06-30'))
        self.assertEqual((old.state, old.departure_date), ('confirmed', DEPARTURE))
        self.assertEqual(self.api('GET', f'{EOS}/{self.leaver.id}/settlement').json()['id'], new['id'])
        self.assertEqual(self._confirm(self.approver, self.leaver).json()['id'], new['id'])

    def test_a_rehired_leavers_old_settlement_does_not_block_or_pay_the_new_month(self):
        self._confirmed_settlement()
        self.leaver.write({'departure_date': date(2027, 6, 30)})
        self._login(self.officer)
        run = self.api('POST', RUNS, json={'month': '2027-06'}).json()
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        slip = self.env['hr.payslip'].search([('payslip_run_id', '=', run['id']), ('employee_id', '=', self.leaver.id)])
        self.assertEqual({line.code: line.total for line in slip.line_ids}.get('EOS', 0), 0)
        self._login(self.approver)
        res = self.api('POST', f"{RUNS}/{run['id']}/approve")
        self.assertEqual((res.status_code, res.json()['code']), (422, 'settlement_missing'))
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {'case': 'resignation'}).status_code, 200)
        self.assertEqual(self._confirm(self.approver, self.leaver).status_code, 200)
        self._login(self.officer)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        self._login(self.approver)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/approve").status_code, 200)

    def test_the_database_allows_one_settlement_per_employee_and_departure(self):
        Settlement = self.env['liwan.hr.payroll.eos.settlement']
        values = {'employee_id': self.leaver.id, 'case': 'resignation', 'departure_date': DEPARTURE}
        Settlement.create(values)
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            Settlement.create(values)
        Settlement.create({**values, 'departure_date': date(2028, 1, 31)})

    def _create_leave(self, employee, leave_type, start, end, *, approve=True, refuse=False):
        leave = self.env['hr.leave'].create({
            'employee_id': employee.id,
            'holiday_status_id': leave_type.id,
            'request_date_from': start,
            'request_date_to': end,
        })
        if approve:
            leave.action_approve()
            self.assertEqual(leave.state, 'validate')
        elif refuse:
            leave.action_refuse()
            self.assertEqual(leave.state, 'refuse')
        else:
            self.assertEqual(leave.state, 'confirm')
        return leave

    def _create_half_day_leave(self, employee, leave_type, start, end, from_period, to_period):
        leave = self.env['hr.leave'].create({
            'employee_id': employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': start, 'request_date_to': end,
            'request_date_from_period': from_period, 'request_date_to_period': to_period,
        })
        leave.action_approve()
        self.assertEqual(leave.state, 'validate')
        return leave

    def _half_day_type(self, name='Eos half-day unpaid'):
        half_type = self.env['hr.leave.type'].create({
            'name': name, 'request_unit': 'half_day', 'requires_allocation': False,
        })
        self.env['liwan.hr.payroll.settings']._liwan_save(
            self.env.company, {'unpaid_leave_type_ids': [(6, 0, [half_type.id])]},
        )
        return half_type

    def test_service_years_deducts_unpaid_days_across_common_and_leap_years(self):
        self.assertEqual(service_years(date(2021, 11, 1), date(2026, 10, 31), Decimal(0)), Decimal(5))
        self.assertEqual(
            service_years(date(2021, 11, 1), date(2026, 10, 31), Decimal(10)),
            4 + Decimal(355) / Decimal(365),
        )
        self.assertEqual(service_years(date(2021, 11, 1), date(2026, 11, 10), Decimal(10)), Decimal(5))
        self.assertEqual(
            service_years(date(2021, 11, 1), date(2026, 10, 31), Decimal('0.5')),
            4 + Decimal('364.5') / Decimal(365),
        )
        # Leap service year (366 days): deducting whole and fractional days stays on the 366-day divisor.
        self.assertEqual(
            service_years(date(2023, 3, 1), date(2024, 2, 29), Decimal(10)),
            Decimal(356) / Decimal(366),
        )
        self.assertEqual(
            service_years(date(2023, 3, 1), date(2024, 2, 29), Decimal('0.5')),
            Decimal('365.5') / Decimal(366),
        )
        self.assertEqual(
            service_years(date(2024, 2, 29), date(2028, 2, 28), Decimal('0.5')),
            3 + Decimal('365.5') / Decimal(366),
        )
        # Unpaid days equal to or greater than total service clamp cleanly at zero.
        self.assertEqual(service_years(date(2026, 11, 1), date(2026, 11, 10), Decimal(10)), Decimal(0))
        self.assertEqual(service_years(date(2026, 11, 1), date(2026, 11, 10), Decimal(25)), Decimal(0))
        self.assertEqual(
            service_years(date(2026, 11, 1), date(2026, 11, 1), Decimal('0.5')),
            Decimal('0.5') / Decimal(365),
        )

    def test_validated_unpaid_leave_deducts_service_years_and_crosses_five_year_threshold(self):
        # #1102 used a 15-day leave; the default rule keeps the first 20 days of a leave as service, so the
        # leave is now 31 days (June 1 to July 1): 11 days deducted instead of 15.
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        day = date(2026, 12, 10)
        employee = self.make_employee('Eos Five Year', start=date(2021, 12, 1))
        self.set_compensation(employee, 12000, iban=LEAVER_IBAN, gosi_registration_date=date(2020, 1, 1))
        employee.write({'departure_date': day, 'departure_reason_id': self.resigned.id})

        # Baseline with zero unpaid leave: 5 years + 10 days -> above 5-year threshold (resignation factor 2/3).
        raw_years = 5 + Decimal(10) / Decimal(365)
        raw_resignation = eos_award(Decimal(12000), raw_years, 'resignation')
        raw_termination = eos_award(Decimal(12000), raw_years, 'termination')
        res = self._estimate(self.reader, employee, f'?date={day}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(
            (res.json()['service_years'], res.json()['award']),
            (round(float(raw_years), 4), float(raw_resignation)),
        )
        res = self._estimate(self.reader, employee, f'?date={day}&case=termination')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['award'], float(raw_termination))

        # A 31-day validated unpaid leave inside [2021-12-01, 2026-12-10] deducts its 11 days beyond 20:
        # 5 years + 10 days drops to 4 + 364/365 (< 5 years, factor 1/3).
        self._create_leave(employee, unpaid, date(2026, 6, 1), date(2026, 7, 1))
        deducted_years = 4 + Decimal(364) / Decimal(365)
        deducted_resignation = eos_award(Decimal(12000), deducted_years, 'resignation')
        deducted_termination = eos_award(Decimal(12000), deducted_years, 'termination')
        res = self._estimate(self.reader, employee, f'?date={day}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(
            (res.json()['service_years'], res.json()['award']),
            (round(float(deducted_years), 4), float(deducted_resignation)),
        )
        self.assertLess(deducted_resignation, raw_resignation / 2)

        res = self._estimate(self.reader, employee, f'?date={day}&case=termination')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['award'], float(deducted_termination))

        draft = self._put_settlement(self.officer, employee, {'case': 'resignation', 'open_deductions': 0})
        self.assertEqual(draft.status_code, 200, draft.text)
        self.assertEqual(
            (draft.json()['service_years'], draft.json()['award']),
            (round(float(deducted_years), 4), float(deducted_resignation)),
        )

        # A validated unpaid leave straddling the departure date counts only the days inside [start, day]:
        # 21 of its 26 days (November 20 to December 10) are inside, so 1 is beyond 20, not 6.
        self._create_leave(employee, unpaid, date(2026, 11, 20), date(2026, 12, 15))
        straddled_years = 4 + Decimal(363) / Decimal(365)
        res = self._estimate(self.reader, employee, f'?date={day}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(
            (res.json()['service_years'], res.json()['award']),
            (round(float(straddled_years), 4), float(eos_award(Decimal(12000), straddled_years, 'resignation'))),
        )

    def test_unapproved_refused_and_out_of_window_unpaid_leaves_are_not_deducted(self):
        # ``all_days`` so that a leave wrongly counted would show: under the default rule these leaves are
        # short enough to deduct nothing anyway.
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {
            'unpaid_leave_service_rule': UNPAID_LEAVE_ALL_DAYS,
        })
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        employee = self.make_employee('Eos Ignored Unpaid', start=date(2020, 1, 1))
        employee.version_id.contract_date_end = date(2022, 12, 31)
        self.env['hr.version'].create({
            'employee_id': employee.id,
            'date_version': date(2023, 12, 1),
            'contract_date_start': date(2023, 12, 1),
            'country_id': employee.version_id.country_id.id,
            'resource_calendar_id': employee.version_id.resource_calendar_id.id,
        })
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN, gosi_registration_date=date(2020, 1, 1))
        # Unapproved (confirm) and refused unpaid leaves inside [start, day].
        self._create_leave(employee, unpaid, date(2026, 4, 1), date(2026, 4, 10), approve=False)
        self._create_leave(employee, unpaid, date(2026, 5, 1), date(2026, 5, 10), approve=False, refuse=True)
        # Validated unpaid leaves completely outside [start, day] (prior contract and after departure).
        self._create_leave(employee, unpaid, date(2022, 5, 1), date(2022, 5, 20), approve=True)
        self._create_leave(employee, unpaid, date(2026, 12, 5), date(2026, 12, 15), approve=True)

        res = self._estimate(self.reader, employee, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['start_date'], res.json()['service_years'], res.json()['award']),
                         ('2023-12-01', 3, 5250))

    def test_paid_annual_and_sick_leave_are_not_deducted_from_service_years(self):
        annual = self.env.ref('hr_holidays.leave_type_paid_time_off')
        sick = self.env.ref('hr_holidays.leave_type_sick_time_off')
        self._create_leave(self.leaver, annual, date(2026, 3, 1), date(2026, 3, 5), approve=True)
        self._create_leave(self.leaver, sick, date(2026, 4, 1), date(2026, 4, 10), approve=True)

        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['service_years'], res.json()['award']), (3, 5250))

    def test_approved_payslip_absence_days_deduct_service_years_and_draft_does_not(self):
        self._login(self.officer)
        run = self.api('POST', RUNS, json={'month': '2026-09'}).json()
        slip = self.env['hr.payslip'].search([
            ('payslip_run_id', '=', run['id']), ('employee_id', '=', self.leaver.id),
        ])
        res = self.api('PATCH', f"{RUNS}/{run['id']}/payslips/{slip.id}/inputs", json={'absence_days': 5})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)

        # Unapproved (computed) payslip absence days are not deducted yet.
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['service_years'], res.json()['award']), (3, 5250))

        # Once the payroll run is approved, the 5 unpaid absence days are deducted inside [start, day].
        self._login(self.approver)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/approve").status_code, 200)
        deducted_years = 2 + Decimal(360) / Decimal(365)
        expected_award = float(eos_award(Decimal(10500), deducted_years, 'resignation'))
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['service_years'], res.json()['award']),
                         (round(float(deducted_years), 4), expected_award))

        # An estimate dated before the September payslip does not deduct September's absence days.
        before_sept = date(2026, 8, 31)
        expected_before = service_years(date(2023, 12, 1), before_sept)
        res = self._estimate(self.reader, self.leaver, f'?date={before_sept}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['service_years'], round(float(expected_before), 4))

    def test_unpaid_leave_approved_after_draft_blocks_settlement_confirm(self):
        # #1102 used a 10-day leave, which the default rule leaves as service; a 30-day leave (June 1 to
        # June 30) deducts the same 10 days beyond 20, so the figures stay 355/365.
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {'case': 'resignation'}).status_code, 200)
        self._create_leave(self.leaver, unpaid, date(2026, 6, 1), date(2026, 6, 30), approve=True)

        res = self._confirm(self.approver, self.leaver)
        self.assertEqual((res.status_code, res.json()['code']), (422, 'settlement_changed'))
        deducted_years = 2 + Decimal(355) / Decimal(365)
        expected_award = float(eos_award(Decimal(10500), deducted_years, 'resignation'))
        self.assertEqual(res.json()['details']['recomputed']['award'], expected_award)

        self.assertEqual(self._put_settlement(self.officer, self.leaver, {}).status_code, 200)
        confirmed = self._confirm(self.approver, self.leaver)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual((confirmed.json()['service_years'], confirmed.json()['award']),
                         (round(float(deducted_years), 4), expected_award))

    def _approve_month_with_absence(self, employee, month, absence_days):
        self._login(self.officer)
        run = self.api('POST', RUNS, json={'month': month}).json()
        slip = self.env['hr.payslip'].search([
            ('payslip_run_id', '=', run['id']), ('employee_id', '=', employee.id),
        ])
        res = self.api('PATCH', f"{RUNS}/{run['id']}/payslips/{slip.id}/inputs", json={'absence_days': absence_days})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.api('POST', f"{RUNS}/{run['id']}/compute").status_code, 200)
        self._login(self.approver)
        approved = self.api('POST', f"{RUNS}/{run['id']}/approve")
        self.assertEqual(approved.status_code, 200, approved.text)
        return slip

    def test_same_month_unpaid_leave_and_absence_cap_and_straddling_payslip(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        # Non-Saudi employee pays zero employee GOSI so a fully unpaid month has zero net (never negative_net).
        employee = self.make_employee('Eos Capped Absence', country='EG', start=date(2023, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN)
        # 20 validated unpaid leave days + 15 approved absence days in 30-day September: the absence is capped
        # at the 10 days the leave leaves free. The 20 leave days are within the free 20 of one leave, so only
        # the 10 absence days cut the service (#1102 deducted 30, 335/365).
        self._create_leave(employee, unpaid, date(2026, 9, 1), date(2026, 9, 20), approve=True)
        self._approve_month_with_absence(employee, '2026-09', 15)

        capped_years = 2 + Decimal(355) / Decimal(365)
        res = self._estimate(self.reader, employee, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(
            (res.json()['service_years'], res.json()['award']),
            (round(float(capped_years), 4), float(eos_award(Decimal(10500), capped_years, 'resignation'))),
        )

        # Straddling departure on 2026-09-25: 25 calendar days in window, 20 unpaid leave -> absence capped at 5;
        # the leave itself deducts nothing, so only those 5 days cut the service.
        mid = date(2026, 9, 25)
        straddle_years = service_years(date(2023, 12, 1), mid, Decimal(5))
        res = self._estimate(self.reader, employee, f'?date={mid}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(
            (res.json()['service_years'], res.json()['award']),
            (round(float(straddle_years), 4), float(eos_award(Decimal(10500), straddle_years, 'resignation'))),
        )

    def test_refunded_original_and_credit_note_payslips_are_excluded_from_absence_days(self):
        slip = self._approve_month_with_absence(self.leaver, '2026-09', 5)
        deducted_years = 2 + Decimal(360) / Decimal(365)
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['service_years'], round(float(deducted_years), 4))

        slip.refund_sheet()
        refund = slip.refunded_id
        self.assertTrue(refund and refund.credit_note and refund.state == 'done')
        if not refund.input_line_ids.filtered(lambda line: line.code == 'WV_ABSENCE_DAYS'):
            self.env['hr.payslip.input'].create({
                'name': 'Absence days', 'code': 'WV_ABSENCE_DAYS', 'amount': 5,
                'payslip_id': refund.id, 'contract_id': refund.contract_id.id,
            })

        # Both the refunded original payslip and its credit note are excluded.
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['service_years'], res.json()['award']), (3, 5250))

        # Cancelling the refund restores the original payslip's absence days.
        refund.write({'state': 'cancel'})
        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['service_years'], round(float(deducted_years), 4))

    def test_prior_contract_approved_payslip_absence_before_rehire_is_excluded(self):
        employee = self.make_employee('Eos Rehire Slip', start=date(2020, 1, 1))
        employee.version_id.contract_date_end = date(2022, 12, 31)
        self.env['hr.version'].create({
            'employee_id': employee.id,
            'date_version': date(2023, 12, 1),
            'contract_date_start': date(2023, 12, 1),
            'country_id': employee.version_id.country_id.id,
            'resource_calendar_id': employee.version_id.resource_calendar_id.id,
        })
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN, gosi_registration_date=date(2020, 1, 1))
        self._approve_month_with_absence(employee, '2022-10', 7)

        res = self._estimate(self.reader, employee, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(
            (res.json()['start_date'], res.json()['service_years'], res.json()['award']),
            ('2023-12-01', 3, 5250),
        )

    def test_empty_unpaid_leave_types_setting_computes_estimate_cleanly(self):
        # ``all_days`` makes the leave count were its type listed; under the default rule a 10-day leave
        # deducts nothing, so the empty list would prove nothing.
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {
            'unpaid_leave_type_ids': [(6, 0, [])], 'unpaid_leave_service_rule': UNPAID_LEAVE_ALL_DAYS,
        })
        self._create_leave(self.leaver, unpaid, date(2026, 6, 1), date(2026, 6, 10), approve=True)

        res = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual((res.json()['service_years'], res.json()['award']), (3, 5250))

    # --- the unpaid leave service rule: one leave's days beyond 20, all days or none -----------------------

    def _set_rule(self, rule):
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {'unpaid_leave_service_rule': rule})

    def _set_absence_rule(self, rule):
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {'absence_service_rule': rule})

    def _rule_employee(self, name):
        employee = self.make_employee(name, start=date(2023, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN, gosi_registration_date=date(2020, 1, 1))
        return employee

    def _assert_service_cut_by_rule(self, employee, cut_days, day=DEPARTURE, absence_rule=ABSENCE_ALL_DAYS):
        """The estimate of ``employee`` on ``day`` is the service from 2023-12-01 less ``cut_days[rule]`` days."""
        for rule, days in cut_days.items():
            with self.subTest(rule=rule, absence_rule=absence_rule):
                self._set_rule(rule)
                self._set_absence_rule(absence_rule)
                res = self._estimate(self.reader, employee, f'?date={day}&case=termination')
                self.assertEqual(res.status_code, 200, res.text)
                expected = service_years(date(2023, 12, 1), day, Decimal(days))
                self.assertEqual(
                    (res.json()['service_years'], res.json()['award']),
                    (round(float(expected), 4), float(eos_award(Decimal(10500), expected, 'termination'))),
                )

    def test_unpaid_leave_rule_default_is_beyond_20_per_leave(self):
        settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(self.env.company)
        self.assertEqual(settings.unpaid_leave_service_rule, UNPAID_LEAVE_BEYOND_FREE)

    def test_one_25_day_leave_cuts_5_25_or_0_days_by_rule(self):
        employee = self._rule_employee('Eos Rule 25')
        self._create_leave(employee, self.env.ref('hr_holidays.leave_type_unpaid'), date(2026, 6, 1), date(2026, 6, 25))
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_BEYOND_FREE: 5, UNPAID_LEAVE_ALL_DAYS: 25, UNPAID_LEAVE_NONE: 0,
        })

    def test_two_separate_15_day_leaves_cut_nothing_beyond_20_per_leave(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        employee = self._rule_employee('Eos Rule Two Leaves')
        self._create_leave(employee, unpaid, date(2026, 6, 1), date(2026, 6, 15))
        self._create_leave(employee, unpaid, date(2026, 8, 3), date(2026, 8, 17))
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_BEYOND_FREE: 0, UNPAID_LEAVE_ALL_DAYS: 30, UNPAID_LEAVE_NONE: 0,
        })

    def test_adjacent_leave_records_are_one_leave_and_a_gap_day_makes_two(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        adjacent = self._rule_employee('Eos Rule Adjacent')
        self._create_leave(adjacent, unpaid, date(2026, 6, 1), date(2026, 6, 15))
        self._create_leave(adjacent, unpaid, date(2026, 6, 16), date(2026, 6, 25))
        self._assert_service_cut_by_rule(adjacent, {
            UNPAID_LEAVE_BEYOND_FREE: 5, UNPAID_LEAVE_ALL_DAYS: 25, UNPAID_LEAVE_NONE: 0,
        })
        gap = self._rule_employee('Eos Rule Gap')
        self._create_leave(gap, unpaid, date(2026, 6, 1), date(2026, 6, 15))
        self._create_leave(gap, unpaid, date(2026, 6, 17), date(2026, 6, 26))
        self._assert_service_cut_by_rule(gap, {
            UNPAID_LEAVE_BEYOND_FREE: 0, UNPAID_LEAVE_ALL_DAYS: 25, UNPAID_LEAVE_NONE: 0,
        })

    def test_a_long_half_day_type_leave_counts_its_half_edge_days_from_the_periods(self):
        half_type = self._half_day_type()
        long_start, long_end = date(2026, 5, 25), date(2026, 7, 3)
        calculator = self.env['liwan.hr.payroll.calculator']
        months = (
            (date(2026, 5, 1), date(2026, 5, 31)), (date(2026, 6, 1), date(2026, 6, 30)),
            (date(2026, 7, 1), date(2026, 7, 31)),
        )
        # (first period, last period, days in May, June, July, then the service days cut by each rule)
        variants = (
            ('am', 'pm', ('7', '30', '3'), ('40', '20', '0')),
            ('pm', 'pm', ('6.5', '30', '3'), ('39.5', '19.5', '0')),
            ('am', 'am', ('7', '30', '2.5'), ('39.5', '19.5', '0')),
            ('pm', 'am', ('6.5', '30', '2.5'), ('39', '19', '0')),
        )
        for from_period, to_period, month_days, rule_days in variants:
            with self.subTest(periods=f'{from_period}-{to_period}'):
                employee = self._rule_employee(f'Eos Half Edges {from_period} {to_period}')
                leave = self._create_half_day_leave(employee, half_type, long_start, long_end, from_period, to_period)
                self.assertEqual(
                    [calculator._liwan_leave_days(leave, *month) for month in months],
                    [Decimal(days) for days in month_days],
                )
                self._assert_service_cut_by_rule(employee, dict(zip(
                    (UNPAID_LEAVE_ALL_DAYS, UNPAID_LEAVE_BEYOND_FREE, UNPAID_LEAVE_NONE),
                    (Decimal(days) for days in rule_days), strict=True,
                )))

    def test_a_half_edge_cut_off_by_the_window_or_the_leaving_date_counts_whole(self):
        half_type = self._half_day_type()
        employee = self._rule_employee('Eos Half Edges Cut')
        leave = self._create_half_day_leave(employee, half_type, date(2026, 5, 25), date(2026, 7, 3), 'pm', 'am')
        calculator = self.env['liwan.hr.payroll.calculator']
        # Both edge days are outside June: the 30 days of the month, none of them halved.
        self.assertEqual(calculator._liwan_leave_days(leave, date(2026, 6, 1), date(2026, 6, 30)), Decimal(30))
        # Leaving on 30 June keeps the afternoon start (25 May to 30 June is 37 days) and drops the morning end.
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_ALL_DAYS: Decimal('36.5'), UNPAID_LEAVE_BEYOND_FREE: Decimal('16.5'), UNPAID_LEAVE_NONE: 0,
        }, day=date(2026, 6, 30))

    def test_a_single_day_of_a_half_day_type_is_half_for_equal_periods_and_whole_for_different_ones(self):
        half_type = self._half_day_type()
        employee = self._rule_employee('Eos Half Single Day')
        calculator = self.env['liwan.hr.payroll.calculator']
        for day, (from_period, to_period, days) in enumerate((
            ('am', 'am', '0.5'), ('pm', 'pm', '0.5'), ('am', 'pm', '1'), ('pm', 'am', '1'),
        ), start=1):
            with self.subTest(periods=f'{from_period}-{to_period}'):
                leave_day = date(2026, 6, day)
                leave = self._create_half_day_leave(employee, half_type, leave_day, leave_day, from_period, to_period)
                self.assertEqual(calculator._liwan_leave_days(leave, leave_day, leave_day), Decimal(days))

    def test_two_leaves_sharing_a_day_cut_the_service_by_the_days_the_salary_deducts(self):
        half_type = self._half_day_type()
        employee = self._rule_employee('Eos Shared Day')
        # The morning of 3 June ends the first leave and its afternoon starts the second: 2.5 + 0.5 days.
        self._create_half_day_leave(employee, half_type, date(2026, 6, 1), date(2026, 6, 3), 'am', 'am')
        self._create_half_day_leave(employee, half_type, date(2026, 6, 3), date(2026, 6, 3), 'pm', 'pm')
        settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(self.env.company)
        calculator = self.env['liwan.hr.payroll.calculator']
        self.assertEqual(calculator._liwan_unpaid_days(employee, settings, [(date(2026, 6, 1), date(2026, 6, 30))]), 3)
        window = (date(2023, 12, 1), DEPARTURE)
        for rule, days in ((UNPAID_LEAVE_ALL_DAYS, 3), (UNPAID_LEAVE_BEYOND_FREE, 0), (UNPAID_LEAVE_NONE, 0)):
            with self.subTest(rule=rule):
                self._set_rule(rule)
                settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(self.env.company)
                leaves = calculator._liwan_unpaid_leaves(employee, settings, [window])
                self.assertEqual(
                    self.env['liwan.hr.payroll.eos.settlement']._liwan_unpaid_leave_service_days(
                        leaves, settings, *window,
                    ),
                    Decimal(days),
                )
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_ALL_DAYS: 3, UNPAID_LEAVE_BEYOND_FREE: 0, UNPAID_LEAVE_NONE: 0,
        })

    def test_an_hour_leave_and_a_half_day_on_one_day_add_up_the_same_in_salary_and_service(self):
        half_type = self._half_day_type()
        hourly = self.env['hr.leave.type'].create({
            'name': 'Eos hour unpaid', 'request_unit': 'hour', 'requires_allocation': False,
        })
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {
            'unpaid_leave_type_ids': [(6, 0, [half_type.id, hourly.id])], 'unpaid_leave_service_rule': UNPAID_LEAVE_ALL_DAYS,
        })
        employee = self._rule_employee('Eos Hour And Half')
        self._create_half_day_leave(employee, half_type, date(2026, 6, 2), date(2026, 6, 2), 'am', 'am')
        hour = self.env['hr.leave'].create({
            'employee_id': employee.id, 'holiday_status_id': hourly.id,
            'request_date_from': date(2026, 6, 2), 'request_date_to': date(2026, 6, 2),
            'request_unit_hours': True, 'request_hour_from': 14, 'request_hour_to': 16,
        })
        hour.action_approve()
        self.assertEqual((hour.state, hour.number_of_days), ('validate', 0.25))
        settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(self.env.company)
        calculator = self.env['liwan.hr.payroll.calculator']
        window = (date(2023, 12, 1), DEPARTURE)
        leaves = calculator._liwan_unpaid_leaves(employee, settings, [window])
        self.assertEqual(calculator._liwan_unpaid_days(employee, settings, [window]), Decimal('0.75'))
        self.assertEqual(
            self.env['liwan.hr.payroll.eos.settlement']._liwan_unpaid_leave_service_days(leaves, settings, *window),
            Decimal('0.75'),
        )

    def test_a_day_unit_leave_counts_every_calendar_day_whatever_its_period_fields(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        employee = self._rule_employee('Eos Day Unit')
        leave = self._create_half_day_leave(employee, unpaid, date(2026, 11, 20), date(2026, 11, 22), 'pm', 'am')
        self.assertFalse(leave.request_unit_half)
        self.assertEqual(
            self.env['liwan.hr.payroll.calculator']._liwan_leave_days(leave, date(2026, 11, 1), date(2026, 11, 30)),
            Decimal(3),
        )

    def test_a_half_day_counts_half_a_day_in_the_run(self):
        half_type = self.env['hr.leave.type'].create({
            'name': 'Eos half-day unpaid', 'request_unit': 'half_day', 'requires_allocation': False,
        })
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        self.env['liwan.hr.payroll.settings']._liwan_save(
            self.env.company, {'unpaid_leave_type_ids': [(6, 0, [unpaid.id, half_type.id])]},
        )
        employee = self._rule_employee('Eos Rule Half Day')
        half = self.env['hr.leave'].create({
            'employee_id': employee.id, 'holiday_status_id': half_type.id,
            'request_date_from': date(2026, 6, 1), 'request_date_to': date(2026, 6, 1),
            'request_date_from_period': 'am', 'request_date_to_period': 'am',
        })
        half.action_approve()
        self.assertEqual((half.state, half.number_of_days), ('validate', 0.5))
        self._create_leave(employee, unpaid, date(2026, 6, 2), date(2026, 6, 21))
        # 0.5 + 20 days in one run: half a day is beyond 20.
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_BEYOND_FREE: Decimal('0.5'), UNPAID_LEAVE_ALL_DAYS: Decimal('20.5'), UNPAID_LEAVE_NONE: 0,
        })

    def test_leave_days_after_the_leaving_date_are_not_counted(self):
        employee = self._rule_employee('Eos Rule Past Departure')
        # November 20 to December 14 is 25 days, 11 of them up to the leaving date (November 30).
        self._create_leave(employee, self.env.ref('hr_holidays.leave_type_unpaid'), date(2026, 11, 20), date(2026, 12, 14))
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_BEYOND_FREE: 0, UNPAID_LEAVE_ALL_DAYS: 11, UNPAID_LEAVE_NONE: 0,
        })
        # A later leaving date sees the whole leave.
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_BEYOND_FREE: 5, UNPAID_LEAVE_ALL_DAYS: 25, UNPAID_LEAVE_NONE: 0,
        }, day=date(2026, 12, 31))

    def test_absence_days_cut_the_service_the_same_in_every_rule_and_keep_their_cap(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        # Non-Saudi: zero employee GOSI keeps a fully unpaid month's net at zero, never negative.
        employee = self.make_employee('Eos Rule Absence', country='EG', start=date(2023, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN)
        # 20 leave days and 15 absence days in a 30-day September: the absence is capped at the 10 days left
        # after the raw leave days, whatever the rule says about the leave itself.
        self._create_leave(employee, unpaid, date(2026, 9, 1), date(2026, 9, 20))
        self._approve_month_with_absence(employee, '2026-09', 15)
        self._assert_service_cut_by_rule(employee, {
            UNPAID_LEAVE_BEYOND_FREE: 10, UNPAID_LEAVE_ALL_DAYS: 30, UNPAID_LEAVE_NONE: 10,
        })
        # Absence alone is the same in all three rules.
        alone = self.make_employee('Eos Rule Absence Alone', country='EG', start=date(2023, 12, 1))
        self.set_compensation(alone, 8000, 2000, 500, iban=LEAVER_IBAN)
        self._approve_month_with_absence(alone, '2026-08', 5)
        self._assert_service_cut_by_rule(alone, {
            UNPAID_LEAVE_BEYOND_FREE: 5, UNPAID_LEAVE_ALL_DAYS: 5, UNPAID_LEAVE_NONE: 5,
        })

    def test_the_monthly_salary_deduction_ignores_the_service_rule(self):
        employee = self._rule_employee('Eos Rule Monthly')
        self._create_leave(employee, self.env.ref('hr_holidays.leave_type_unpaid'), date(2026, 9, 1), date(2026, 9, 25))
        calculator = self.env['liwan.hr.payroll.calculator']
        for rule in (UNPAID_LEAVE_BEYOND_FREE, UNPAID_LEAVE_ALL_DAYS, UNPAID_LEAVE_NONE):
            with self.subTest(rule=rule):
                self._set_rule(rule)
                settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(self.env.company)
                self.assertEqual(
                    calculator._liwan_unpaid_days(employee, settings, [(date(2026, 9, 1), date(2026, 9, 30))]),
                    Decimal(25),
                )

    def test_a_rule_change_reaches_a_draft_but_never_a_confirmed_settlement(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        self._create_leave(self.leaver, unpaid, date(2026, 6, 1), date(2026, 6, 25))
        # Default rule: 5 of the 25 days cut the service.
        draft = self._put_settlement(self.officer, self.leaver, {'case': 'resignation'})
        self.assertEqual(draft.status_code, 200, draft.text)
        default_years = service_years(date(2023, 12, 1), DEPARTURE, Decimal(5))
        self.assertEqual(draft.json()['service_years'], round(float(default_years), 4))

        self._set_rule(UNPAID_LEAVE_ALL_DAYS)
        res = self._confirm(self.approver, self.leaver)
        self.assertEqual((res.status_code, res.json()['code']), (422, 'settlement_changed'))
        all_days_years = service_years(date(2023, 12, 1), DEPARTURE, Decimal(25))
        self.assertAlmostEqual(res.json()['details']['recomputed']['service_years'], float(all_days_years), places=4)
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {}).status_code, 200)
        confirmed = self._confirm(self.approver, self.leaver)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()['service_years'], round(float(all_days_years), 4))

        self._set_rule(UNPAID_LEAVE_NONE)
        self._login(self.officer)
        shown = self.api('GET', f'{EOS}/{self.leaver.id}/settlement')
        self.assertEqual((shown.json()['state'], shown.json()['service_years']), ('confirmed', round(float(all_days_years), 4)))
        # A new estimate follows the new rule at once.
        estimate = self._estimate(self.reader, self.leaver, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(estimate.json()['service_years'], round(float(service_years(date(2023, 12, 1), DEPARTURE)), 4))

    def test_the_unpaid_leave_rule_rejects_an_unknown_mode_and_counts_by_rule(self):
        covered = {date(2026, 6, 1) + timedelta(days=offset): Decimal(1) for offset in range(25)}
        window = (date(2023, 12, 1), date(2026, 11, 30))
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_BEYOND_FREE, covered, *window), Decimal(5))
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_ALL_DAYS, covered, *window), Decimal(25))
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_NONE, covered, *window), Decimal(0))
        with self.assertRaises(ValueError):
            unpaid_leave_service_days('every_second_day', covered, *window)

    def test_the_unpaid_leave_rule_clips_a_leave_to_the_window_before_counting(self):
        # A 26-day leave from November 15 to December 10 meets a service that starts on December 1:
        # only its 10 days inside the window count, so nothing is beyond 20 (and all_days counts 10).
        covered = {date(2026, 11, 15) + timedelta(days=offset): Decimal(1) for offset in range(26)}
        start, end = date(2026, 12, 1), date(2026, 12, 31)
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_BEYOND_FREE, covered, start, end), Decimal(0))
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_ALL_DAYS, covered, start, end), Decimal(10))
        # The window end clips the same way: a provision up to December 5 sees 5 of the 26 days.
        self.assertEqual(
            unpaid_leave_service_days(UNPAID_LEAVE_ALL_DAYS, covered, date(2026, 11, 1), date(2026, 11, 20)), Decimal(6),
        )

    def test_the_unpaid_leave_rule_adds_several_leaves_on_one_day_up_to_one_day(self):
        covered = {date(2026, 6, 1): Decimal(2), date(2026, 6, 2): Decimal('0.5')}
        window = (date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_ALL_DAYS, covered, *window), Decimal('1.5'))

    # --- the absence service rule: every absence day or none, independent of the unpaid leave rule -----------

    def test_absence_rule_default_is_all_days(self):
        settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(self.env.company)
        self.assertEqual(settings.absence_service_rule, ABSENCE_ALL_DAYS)

    def test_absence_none_deducts_no_absence_day_and_all_days_keeps_today(self):
        employee = self.make_employee('Eos Absence Rule', country='EG', start=date(2023, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN)
        self._approve_month_with_absence(employee, '2026-08', 5)
        for rule, days in ((ABSENCE_ALL_DAYS, 5), (ABSENCE_NONE, 0)):
            with self.subTest(rule=rule):
                self._assert_service_cut_by_rule(employee, {UNPAID_LEAVE_BEYOND_FREE: days}, absence_rule=rule)

    def test_absence_none_keeps_the_cap_on_raw_leave_days_out_of_the_service(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        employee = self.make_employee('Eos Absence Cap', country='EG', start=date(2023, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN)
        self._create_leave(employee, unpaid, date(2026, 9, 1), date(2026, 9, 20))
        self._approve_month_with_absence(employee, '2026-09', 15)
        # all_days: 20 leave days (none beyond 20) + the 10 absence days left in the month; none: no absence.
        self._assert_service_cut_by_rule(employee, {UNPAID_LEAVE_BEYOND_FREE: 10}, absence_rule=ABSENCE_ALL_DAYS)
        self._assert_service_cut_by_rule(employee, {UNPAID_LEAVE_BEYOND_FREE: 0}, absence_rule=ABSENCE_NONE)

    def test_the_leave_rule_and_the_absence_rule_are_independent(self):
        employee = self.make_employee('Eos Both Rules', country='EG', start=date(2023, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN)
        self._create_leave(employee, self.env.ref('hr_holidays.leave_type_unpaid'), date(2026, 6, 1), date(2026, 6, 25))
        self._approve_month_with_absence(employee, '2026-08', 5)
        leave_cut = {UNPAID_LEAVE_BEYOND_FREE: 5, UNPAID_LEAVE_ALL_DAYS: 25, UNPAID_LEAVE_NONE: 0}
        for absence_rule, absence_cut in ((ABSENCE_ALL_DAYS, 5), (ABSENCE_NONE, 0)):
            self._assert_service_cut_by_rule(
                employee, {rule: days + absence_cut for rule, days in leave_cut.items()}, absence_rule=absence_rule,
            )

    def test_an_absence_rule_change_reaches_a_draft_but_never_a_confirmed_settlement(self):
        self._approve_month_with_absence(self.leaver, '2026-09', 5)
        draft = self._put_settlement(self.officer, self.leaver, {'case': 'resignation'})
        self.assertEqual(draft.status_code, 200, draft.text)
        self.assertEqual(draft.json()['service_years'], round(float(service_years(date(2023, 12, 1), DEPARTURE, Decimal(5))), 4))

        self._set_absence_rule(ABSENCE_NONE)
        res = self._confirm(self.approver, self.leaver)
        self.assertEqual((res.status_code, res.json()['code']), (422, 'settlement_changed'))
        full_years = service_years(date(2023, 12, 1), DEPARTURE)
        self.assertAlmostEqual(res.json()['details']['recomputed']['service_years'], float(full_years), places=4)
        self.assertEqual(self._put_settlement(self.officer, self.leaver, {}).status_code, 200)
        confirmed = self._confirm(self.approver, self.leaver)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()['service_years'], round(float(full_years), 4))

        self._set_absence_rule(ABSENCE_ALL_DAYS)
        self._login(self.officer)
        shown = self.api('GET', f'{EOS}/{self.leaver.id}/settlement')
        self.assertEqual((shown.json()['state'], shown.json()['service_years']), ('confirmed', round(float(full_years), 4)))

    def test_the_absence_rule_rejects_an_unknown_mode(self):
        self.assertEqual(absence_service_days(ABSENCE_ALL_DAYS, Decimal(5)), Decimal(5))
        self.assertEqual(absence_service_days(ABSENCE_NONE, Decimal(5)), Decimal(0))
        with self.assertRaises(ValueError):
            absence_service_days('beyond_20_per_leave', Decimal(5))

    def test_a_multi_day_leave_of_a_half_day_type_counts_like_the_salary_deduction(self):
        half_type = self.env['hr.leave.type'].create({
            'name': 'Eos half-day unpaid', 'request_unit': 'half_day', 'requires_allocation': False,
        })
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {
            'unpaid_leave_type_ids': [(6, 0, [half_type.id])], 'unpaid_leave_service_rule': UNPAID_LEAVE_ALL_DAYS,
        })
        employee = self._rule_employee('Eos Rule Half Type')
        self._create_leave(employee, half_type, date(2026, 6, 1), date(2026, 6, 3))
        settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(self.env.company)
        window = (date(2023, 12, 1), DEPARTURE)
        calculator = self.env['liwan.hr.payroll.calculator']
        leaves = calculator._liwan_unpaid_leaves(employee, settings, [window])
        service_days = self.env['liwan.hr.payroll.eos.settlement']._liwan_unpaid_leave_service_days(
            leaves, settings, *window,
        )
        self.assertEqual(service_days, calculator._liwan_unpaid_days(employee, settings, [window]))
        # Three whole days (morning to afternoon) of a half-day type are three days, not half a day.
        self.assertEqual(service_days, Decimal(3))

    def test_a_run_of_exactly_20_leave_days_with_half_edges_never_crosses_the_resignation_threshold(self):
        half_type = self.env['hr.leave.type'].create({
            'name': 'Eos residue half-day unpaid', 'request_unit': 'half_day', 'requires_allocation': False,
        })
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        self.env['liwan.hr.payroll.settings']._liwan_save(
            self.env.company, {'unpaid_leave_type_ids': [(6, 0, [unpaid.id, half_type.id])]},
        )
        # Exactly 2 years of service on the leaving date; the resignation award jumps at 2 years.
        employee = self.make_employee('Eos Residue Two Years', start=date(2024, 12, 1))
        self.set_compensation(employee, 8000, 2000, 500, iban=LEAVER_IBAN, gosi_registration_date=date(2020, 1, 1))
        # One run of 22 calendar days that holds exactly 20 leave days: two single half days (0.5 each), a 3-day
        # leave of a half-day type from an afternoon to a morning (0.5, 1 and 0.5 on its days) and 17 full days.
        # Every day carries its exact share, so no rounding residue can push the run past 20.
        for day, period in ((1, 'am'), (2, 'pm')):
            self._create_half_day_leave(employee, half_type, date(2026, 6, day), date(2026, 6, day), period, period)
        self._create_half_day_leave(employee, half_type, date(2026, 6, 3), date(2026, 6, 5), 'pm', 'am')
        self._create_leave(employee, unpaid, date(2026, 6, 6), date(2026, 6, 22))
        res = self._estimate(self.reader, employee, f'?date={DEPARTURE}&case=resignation')
        self.assertEqual(res.status_code, 200, res.text)
        # Nothing is beyond 20: the service stays 2 years, so the resignation award is a third of the full one.
        self.assertEqual(
            (res.json()['service_years'], res.json()['award']),
            (2, float(eos_award(Decimal(10500), Decimal(2), 'resignation'))),
        )

    def test_the_unpaid_leave_rule_drops_the_float_residue_of_hour_leave_fractions(self):
        # 17 full days, 3 days of an hour leave's float fraction (5 / 6 of a day) and a half day: 20 days, not 20
        # plus a residue of the float (3 x 0.8333333333333334 is 2.5000000000000002).
        covered = {date(2026, 6, 1) + timedelta(days=offset): Decimal(1) for offset in range(17)}
        covered.update({date(2026, 6, 18) + timedelta(days=offset): Decimal(str(5 / 6)) for offset in range(3)})
        covered[date(2026, 6, 21)] = Decimal('0.5')
        self.assertGreater(sum(covered.values(), Decimal(0)), Decimal(20))
        window = (date(2024, 12, 1), date(2026, 11, 30))
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_BEYOND_FREE, covered, *window), Decimal(0))
        self.assertEqual(unpaid_leave_service_days(UNPAID_LEAVE_ALL_DAYS, covered, *window), Decimal(20))
