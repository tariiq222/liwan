# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from unittest.mock import patch

from odoo.tests import tagged

from .payroll_common import PayrollCase
from odoo.addons.liwan_hr.rules import LiwanHrRule

NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollCompute(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.payroll_user(cls, 'pay_compute', [
            'hr.payroll.read', 'hr.payroll.manage', 'hr.employees.read',
        ])
        cls.structure = cls.env.ref('liwan_hr.structure_saudi')
        cls.unpaid = cls.env.ref('hr_holidays.leave_type_unpaid')

    def _payslip(self, employee, inputs=None, structure=None, period=NOVEMBER):
        slip_model = self.env['hr.payslip'].with_user(self.manager)
        payslip = slip_model.create({
            'employee_id': employee.id,
            'date_from': period[0],
            'date_to': period[1],
            'company_id': employee.company_id.id,
            'struct_id': (structure or self.structure).id,
        })
        payslip.contract_id, _ = payslip._liwan_period_contract()
        payslip.write({'input_line_ids': [
            (0, 0, {**line, 'amount': (inputs or {}).get(line['code'], 0)})
            for line in payslip.get_inputs(payslip.contract_id, *period)
        ]})
        payslip.compute_sheet()
        return payslip

    def _lines(self, payslip):
        return {line.code: line.total for line in payslip.line_ids}

    def _leave(self, employee, start, end):
        leave = self.env['hr.leave'].create({
            'employee_id': employee.id,
            'holiday_status_id': self.unpaid.id,
            'request_date_from': start,
            'request_date_to': end,
        })
        leave.action_approve()
        self.assertEqual(leave.state, 'validate')
        return leave

    def test_full_month_saudi_payslip(self):
        employee = self.make_employee('Full Month')
        self.set_compensation(
            employee, 10000, 2500, 1000, gosi_registration_date=date(2020, 1, 1),
        )
        lines = self._lines(self._payslip(employee))
        self.assertEqual(lines['BASIC'], 10000)
        self.assertEqual(lines['HOUSING'], 2500)
        self.assertEqual(lines['TRANSPORT'], 1000)
        self.assertEqual(lines['GOSI_EE_ANN'], -1125.00)
        self.assertEqual(lines['GOSI_EE_SANED'], -93.75)
        self.assertEqual(
            round(lines['GOSI_ER_ANN'] + lines['GOSI_ER_SANED'] + lines['GOSI_ER_OH'], 2), 1468.75)
        self.assertEqual(lines['NET'], 12281.25)

    def test_joiner_mid_month_with_unpaid_leave(self):
        employee = self.make_employee('Joiner', start=date(2026, 11, 16))
        self.set_compensation(
            employee, 9000, 2250, 750, gosi_registration_date=date(2020, 1, 1),
        )
        self._leave(employee, date(2026, 11, 20), date(2026, 11, 22))
        lines = self._lines(self._payslip(employee))
        self.assertEqual(lines['BASIC'], 4500.00)
        self.assertEqual(lines['HOUSING'], 1125.00)
        self.assertEqual(lines['TRANSPORT'], 375.00)
        self.assertEqual(lines['UNPAID'], -1200.00)
        self.assertEqual(lines['GOSI_WAGE'], 5625.00)
        self.assertEqual(lines['GOSI_EE_ANN'], -506.25)
        self.assertEqual(lines['GOSI_EE_SANED'], -42.19)
        self.assertEqual(lines['NET'], 4251.56)

    def test_full_unpaid_month_cancels_regular_pay_for_every_month_length(self):
        employee = self.make_employee('Fully Unpaid', country='EG')
        self.set_compensation(employee, 4800)
        for period in (
            (date(2027, 2, 1), date(2027, 2, 28)),
            (date(2028, 2, 1), date(2028, 2, 29)),
            NOVEMBER,
            (date(2026, 12, 1), date(2026, 12, 31)),
        ):
            with self.subTest(days=period[1].day):
                self._leave(employee, *period)
                lines = self._lines(self._payslip(employee, period=period))
                self.assertEqual((lines['BASIC'], lines['UNPAID'], lines['NET']), (4800, -4800, 0))

    def test_partial_unpaid_february_keeps_the_configured_day_rate(self):
        employee = self.make_employee('Partially Unpaid', country='EG')
        self.set_compensation(employee, 4800)
        start = date(2027, 2, 1)
        self._leave(employee, start, date(2027, 2, 14))
        lines = self._lines(self._payslip(employee, period=(start, date(2027, 2, 28))))
        self.assertEqual((lines['UNPAID'], lines['NET']), (-2240, 2560))

    def test_unpaid_leave_before_contract_start_is_not_counted(self):
        employee = self.make_employee('Early Leave', start=date(2026, 11, 16))
        self.set_compensation(
            employee, 9000, 2250, 750, gosi_registration_date=date(2020, 1, 1),
        )
        self._leave(employee, date(2026, 11, 10), date(2026, 11, 12))
        self.assertEqual(self._lines(self._payslip(employee))['UNPAID'], 0)

    def test_absence_input_and_cap(self):
        employee = self.make_employee('Absent', start=date(2026, 11, 16))
        self.set_compensation(
            employee, 9000, 2250, 750, gosi_registration_date=date(2020, 1, 1),
        )
        lines = self._lines(self._payslip(employee, {'WV_ABSENCE_DAYS': 40}))
        self.assertEqual(lines['ABSENCE'], -6000.00)
        gosi = lines['GOSI_EE_ANN'] + lines['GOSI_EE_SANED']
        self.assertGreaterEqual(lines['NET'], gosi)
        self.assertAlmostEqual(lines['NET'], gosi, places=2)

    def test_payslip_snapshots_department_of_period_end_version(self):
        first = self.env['hr.department'].create({'name': 'Dept A'})
        second = self.env['hr.department'].create({'name': 'Dept B'})
        employee = self.make_employee('Mover', start=date(2026, 1, 1), department=first)
        self.set_compensation(
            employee, 10000, 2500, 1000, gosi_registration_date=date(2020, 1, 1),
        )
        employee.create_version({'date_version': date(2026, 11, 16), 'department_id': second.id})
        payslip = self._payslip(employee)
        self.assertEqual(payslip.line_ids.filtered(lambda line: line.code == 'BASIC').mapped('total'), [10000])
        self.assertEqual(payslip.liwan_department_id, second)

    def test_engine_does_not_read_hr_version_wage(self):
        employee = self.make_employee('No Wage')
        self.set_compensation(
            employee, 10000, 2500, 1000, gosi_registration_date=date(2020, 1, 1),
        )
        employee.version_id.write({'wage': 0})
        self.assertEqual(employee.version_id.wage, 0)
        self.assertEqual(self._lines(self._payslip(employee))['BASIC'], 10000)

    def test_hour_unpaid_leave_deducts_its_fraction_of_a_day(self):
        hourly = self.env['hr.leave.type'].create({
            'name': 'Unpaid hours', 'requires_allocation': False, 'request_unit': 'hour',
        })
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {
            'unpaid_leave_type_ids': [(4, hourly.id)],
        })
        employee = self.make_employee('Hourly')
        self.set_compensation(
            employee, 9000, 2250, 750, gosi_registration_date=date(2020, 1, 1),
        )
        leave = self.env['hr.leave'].create({
            'employee_id': employee.id, 'holiday_status_id': hourly.id,
            'request_date_from': date(2026, 11, 3), 'request_date_to': date(2026, 11, 3),
            'request_unit_hours': True, 'request_hour_from': 9, 'request_hour_to': 11,
        })
        leave.action_approve()
        self.assertEqual(leave.state, 'validate')
        self.assertEqual(leave.number_of_days, 0.25)
        self.assertEqual(self._lines(self._payslip(employee))['UNPAID'], -100.00)

    def test_long_half_day_type_leave_deducts_its_calendar_days_with_half_edge_days_in_each_month(self):
        half_type = self.env['hr.leave.type'].create({
            'name': 'Unpaid half days', 'requires_allocation': False, 'request_unit': 'half_day',
        })
        self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {
            'unpaid_leave_type_ids': [(4, half_type.id)],
        })
        months = (
            (date(2026, 5, 1), date(2026, 5, 31)), (date(2026, 6, 1), date(2026, 6, 30)),
            (date(2026, 7, 1), date(2026, 7, 31)),
        )
        # 25 May to 3 July: 7 days in May, the whole of June, 3 days in July; a day rate of 200 (6000 / 30).
        variants = (
            ('am', 'pm', (-1400, -6000, -600)),
            ('pm', 'pm', (-1300, -6000, -600)),
            ('am', 'am', (-1400, -6000, -500)),
            ('pm', 'am', (-1300, -6000, -500)),
        )
        for from_period, to_period, deductions in variants:
            with self.subTest(periods=f'{from_period}-{to_period}'):
                employee = self.make_employee(f'Half Edges {from_period} {to_period}', country='EG')
                self.set_compensation(employee, 6000)
                leave = self.env['hr.leave'].create({
                    'employee_id': employee.id, 'holiday_status_id': half_type.id,
                    'request_date_from': date(2026, 5, 25), 'request_date_to': date(2026, 7, 3),
                    'request_date_from_period': from_period, 'request_date_to_period': to_period,
                })
                leave.action_approve()
                self.assertEqual(leave.state, 'validate')
                self.assertEqual(
                    [self._lines(self._payslip(employee, period=month))['UNPAID'] for month in months],
                    list(deductions),
                )

    def test_structure_using_saudi_rules_must_be_the_company_structure(self):
        child = self.env['hr.payroll.structure'].create({
            'name': 'Child of Saudi', 'parent_id': self.structure.id,
        })
        other = self.env['hr.payroll.structure'].create({'name': 'Unrelated'})
        employee = self.make_employee('Mismatch')
        self.set_compensation(
            employee, 10000, 2500, 1000, gosi_registration_date=date(2020, 1, 1),
        )
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee, structure=child)
        self.assertEqual(refused.exception.code, 'payroll_structure_mismatch')
        self.assertEqual(refused.exception.status, 422)
        self.assertEqual(self._payslip(employee, structure=other).state, 'verify')

    def test_a_version_starting_after_the_period_is_refused_before_the_structure_check(self):
        """The old fallback made this a structure mismatch; the missing contract version is now the named refusal."""
        child = self.env['hr.payroll.structure'].create({
            'name': 'Child of Saudi', 'parent_id': self.structure.id,
        })
        employee = self.make_employee('Later Joiner', start=date(2027, 1, 1))
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee, structure=child)
        self.assertEqual(refused.exception.code, 'contract_missing')

    def test_a_saudi_without_a_gosi_registration_date_is_refused_naming_the_employee(self):
        employee = self.make_employee('No Gosi Date')
        self.set_compensation(employee, 9000)
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee)
        self.assertEqual(refused.exception.code, 'gosi_registration_missing')
        self.assertEqual(refused.exception.status, 422)
        self.assertEqual(refused.exception.field, 'employee_id')
        self.assertEqual(refused.exception.details['employee_id'], employee.id)
        self.assertIn('No Gosi Date', refused.exception.message)

    def test_missing_contract_start_is_refused(self):
        employee = self.env['hr.employee'].create({'name': 'No Contract', 'company_id': self.env.company.id})
        employee.version_id.write({'contract_date_start': False})
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee)
        self.assertEqual(refused.exception.code, 'contract_missing')
        self.assertEqual(refused.exception.field, 'employee_id')

    def test_a_future_contract_recorded_earlier_does_not_shadow_the_version_in_force(self):
        """A scheduled contract carries an earlier ``date_version`` than its start date.

        The old selection compared ``date_version`` to the last paid day, so a contract that only starts in 2027
        but was recorded in 2026 was chosen for the 2026-11 payslip: it paid zero days instead of refusing. The
        version in force is the one whose effective window covers the day, and when none does the payslip is
        refused by name.
        """
        employee = self.make_employee('Scheduled', start=date(2024, 1, 1))
        employee.version_id.write({'contract_date_end': date(2026, 12, 31)})
        scheduled = self.env['hr.version'].create({
            'employee_id': employee.id, 'date_version': date(2026, 10, 1),
            'contract_date_start': date(2027, 1, 1),
            'country_id': self.env.ref('base.sa').id,
        })
        self.assertLessEqual(scheduled.date_version, date(2026, 11, 30))
        self.assertGreater(scheduled.contract_date_start, date(2026, 11, 30))
        self.set_compensation(employee, 9000, gosi_registration_date=date(2020, 1, 1))
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee)
        self.assertEqual(refused.exception.code, 'contract_missing')
        self.assertEqual(refused.exception.details['date'], '2026-11-30')

    def test_a_version_starting_after_the_period_is_refused(self):
        """A version that starts after the month must not fall back to the oldest one and pay zero days."""
        employee = self.make_employee('Starts Later', start=date(2027, 3, 1))
        self.set_compensation(employee, 9000, gosi_registration_date=date(2020, 1, 1))
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee)
        self.assertEqual(refused.exception.code, 'contract_missing')
        self.assertEqual(refused.exception.field, 'employee_id')
        self.assertEqual(refused.exception.details['employee_id'], employee.id)

    def test_a_version_ending_before_the_period_is_refused(self):
        """The version ended before the month: the payslip is refused, never computed on a stale version."""
        employee = self.make_employee('Left Earlier', start=date(2024, 1, 1))
        employee.version_id.write({'contract_date_end': date(2026, 6, 30)})
        self.set_compensation(employee, 9000, gosi_registration_date=date(2020, 1, 1))
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee)
        self.assertEqual(refused.exception.code, 'contract_missing')
        self.assertEqual(refused.exception.field, 'employee_id')
        self.assertEqual(refused.exception.details['date'], '2026-11-30')

    def _renewal(self, first_end, *, iban=None):
        employee = self.make_employee('Renewed', country='EG', start=NOVEMBER[0])
        old = employee.version_id
        old.contract_date_end = first_end
        renewal = self.env['hr.version'].create({
            'employee_id': employee.id, 'date_version': date(2026, 11, 15),
            'contract_date_start': date(2026, 11, 15), 'country_id': old.country_id.id,
        })
        self.set_compensation(employee, 9000, iban=iban)
        return employee, old, renewal

    def test_a_mid_period_renewal_pays_both_contracts_once(self):
        employee, old, renewal = self._renewal(date(2026, 11, 14))
        employee.create_version({'date_version': date(2026, 11, 8)})
        self.assertEqual(len(employee.version_ids.filtered(
            lambda version: version.contract_date_start == old.contract_date_start,
        )), 2)
        payslip = self._payslip(employee)
        self.assertEqual(payslip.contract_id, renewal)
        self.assertEqual(payslip.liwan_paid_days, 30)
        self.assertEqual(payslip.line_ids.filtered(lambda line: line.code == 'BASIC').mapped('total'), [9000])

    def test_renewal_gap_is_neither_paid_nor_deducted_for_leave(self):
        employee, _, renewal = self._renewal(date(2026, 11, 13))
        self._leave(employee, date(2026, 11, 12), date(2026, 11, 16))
        payslip = self._payslip(employee)
        self.assertEqual(payslip.contract_id, renewal)
        self.assertEqual(payslip.liwan_paid_days, 29)
        lines = self._lines(payslip)
        self.assertEqual(lines['BASIC'], 8700)
        self.assertEqual(lines['UNPAID'], -1200)
        self.assertEqual(lines['NET'], 7500)

    def test_coverage_change_blocks_approval_and_recompute_refreshes_the_tail(self):
        employee, first, renewal = self._renewal(date(2026, 11, 14), iban='SA0380000000608010167519')
        run = self.env['hr.payslip.run']._liwan_create_month(NOVEMBER[0])
        run._liwan_compute()
        slip = run.slip_ids
        self.assertEqual(slip.contract_id, renewal)
        # Correcting the earlier contract must block approval even when the tail has not changed.
        first.contract_date_end = date(2026, 11, 13)
        with self.assertRaises(LiwanHrRule) as refused:
            run._liwan_approve()
        self.assertEqual((refused.exception.status, refused.exception.code), (422, 'run_stale'))
        first.contract_date_end = date(2026, 11, 14)
        renewal.contract_date_end = date(2026, 11, 28)
        tail = self.env['hr.version'].create({
            'employee_id': employee.id, 'date_version': NOVEMBER[1],
            'contract_date_start': NOVEMBER[1], 'country_id': renewal.country_id.id,
        })
        # The full period still has a tail; the earlier gap alone drops one day of pay.
        with self.assertRaises(LiwanHrRule) as refused:
            run._liwan_approve()
        self.assertEqual((refused.exception.status, refused.exception.code), (422, 'run_stale'))
        run._liwan_compute()
        self.assertEqual(run.slip_ids, slip)
        self.assertEqual(slip.contract_id, tail)
        self.assertEqual(slip.liwan_paid_days, 29)
        self.assertEqual(self._lines(slip)['BASIC'], 8700)
        run._liwan_approve()
        self.assertEqual(run.liwan_state, 'approved')

    def test_a_version_covering_the_period_is_the_one_the_payslip_carries(self):
        employee = self.make_employee('In Force', start=date(2024, 1, 1))
        self.set_compensation(employee, 9000, gosi_registration_date=date(2020, 1, 1))
        payslip = self._payslip(employee)
        self.assertEqual(payslip.contract_id, employee.version_id)
        self.assertEqual(self._lines(payslip)['BASIC'], 9000)

    def test_a_contract_ending_mid_month_pays_the_days_it_covered(self):
        """The month is still owed for the days the contract ran: a mid-month end is prorated, never refused."""
        employee = self.make_employee('Ends Mid Month', start=date(2024, 1, 1))
        employee.version_id.write({'contract_date_end': date(2026, 11, 15)})
        self.assertFalse(employee.departure_date)
        self.set_compensation(employee, 9000, gosi_registration_date=date(2020, 1, 1))
        payslip = self._payslip(employee)
        self.assertEqual(payslip.contract_id, employee.version_id)
        self.assertEqual(payslip.liwan_paid_days, 15)
        # 15 of the 30-capped divisor: 9000 * 15 / 30. The old last-paid-day rule refused the whole run instead.
        self.assertEqual(self._lines(payslip)['BASIC'], 4500.00)

    def test_a_contract_ending_before_the_month_is_still_refused(self):
        """A contract that ended before the period overlaps no paid day: no version, no silent zero."""
        employee = self.make_employee('Ended In October', start=date(2024, 1, 1))
        employee.version_id.write({'contract_date_end': date(2026, 10, 31)})
        self.set_compensation(employee, 9000, gosi_registration_date=date(2020, 1, 1))
        with self.assertRaises(LiwanHrRule) as refused:
            self._payslip(employee)
        self.assertEqual(refused.exception.code, 'contract_missing')

    def test_the_period_version_reads_only_the_employees_versions_in_the_payslip_company(self):
        """The selection searches this employee and company, never the computed ``date_end``.

        Stock derives ``hr.version.date_end`` from the employee's whole version history, and its search handler
        loads the versions of every company in ``env.companies``: a domain on it made one payroll run load the
        versions of the whole directory once per payslip. The guard therefore never names it.
        """
        employee = self.make_employee('Query Pin', start=date(2024, 1, 1))
        self.set_compensation(employee, 9000, gosi_registration_date=date(2020, 1, 1))
        payslip = self._payslip(employee)
        Version = self.env['hr.version']
        domains = []
        real_search = type(Version)._search

        def recording(recordset, domain, *args, **kwargs):
            if recordset._name == Version._name:
                domains.append(domain)
            return real_search(recordset, domain, *args, **kwargs)

        with patch.object(type(Version), '_search', recording):
            payslip._liwan_period_contract()
        self.assertEqual(len(domains), 1, domains)
        named = repr(domains[0])
        self.assertIn(repr(('employee_id', '=', employee.id)), named)
        self.assertIn(repr(('company_id', '=', payslip.company_id.id)), named)
        self.assertIn('contract_date_start', named)
        self.assertNotIn("'date_end'", named)
