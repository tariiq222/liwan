# Part of Odoo. See LICENSE file for full copyright and licensing details.
from decimal import Decimal

from odoo import api, models

from .payroll_math import (
    GOSI_REGISTRATION_MISSING,
    PayrollMathError,
    calendar_days,
    effective_registration_date,
    gosi_amounts,
    leave_day_shares,
    money,
    nationality_class,
    paid_days,
    regular_deductions,
    reported_gosi_wage,
)
from odoo.addons.liwan_hr.rules import LiwanHrRule

ABSENCE_INPUT = 'WV_ABSENCE_DAYS'
NO_AMOUNTS = (Decimal(0), Decimal(0))
SETTLEMENT_KEYS = ('award', 'leave_amount', 'open_deductions')
NO_GOSI = {
    'nationality_class': False,
    'contributory_wage': Decimal(0),
    'branches': {},
    'employee_total': Decimal(0),
    'employer_total': Decimal(0),
}


class LiwanHrPayrollCalculator(models.AbstractModel):
    """The Saudi payroll arithmetic applied to ORM records. Pure rules live in ``payroll_math``."""

    _name = 'liwan.hr.payroll.calculator'
    _description = 'LiwanOS HR payroll calculator'

    @api.model
    def _liwan_gosi_class(self, nationality_source, compensation, day):
        """Classify the supplied nationality and registration effective on ``day``; False when GOSI does not apply.

        This is the one place payroll reads ``statutory_benefits_apply`` for GOSI: a person it excludes has no
        class, no rate lookup and none of the registration or nationality refusals.
        """
        if not compensation.statutory_benefits_apply:
            return False
        registration_date = effective_registration_date(compensation.gosi_registration_date, day)
        try:
            return nationality_class(nationality_source.country_id.code, registration_date)
        except PayrollMathError as error:
            employee = compensation.employee_id
            if error.code == GOSI_REGISTRATION_MISSING:
                message = self.env._(
                    'Payroll cannot compute GOSI for %(employee)s: no GOSI registration is effective on %(day)s.',
                    employee=employee.display_name, day=day.isoformat(),
                )
            else:
                message = self.env._(
                    'Payroll cannot compute GOSI for %(employee)s: the nationality is missing.',
                    employee=employee.display_name,
                )
            raise LiwanHrRule(
                error.code, message, field='employee_id', details={'employee_id': employee.id},
            ) from error

    @api.model
    def _liwan_gosi(self, nationality_source, compensation, day, ratio, *, covered_through=None):
        """Value coverage using the supplied nationality, at rates effective at period end; ``NO_GOSI`` when excluded."""
        gosi_class = self._liwan_gosi_class(nationality_source, compensation, covered_through or day)
        if not gosi_class:
            return NO_GOSI
        rates = self.env['liwan.hr.gosi.rate']._liwan_rates_for(gosi_class, day)
        if not rates:
            employee = compensation.employee_id
            code = 'gosi_rate_missing'
            raise LiwanHrRule(
                code,
                self.env._('No GOSI rate is defined for the class %(cls)s on %(day)s.', cls=gosi_class, day=day),
                field='employee_id',
                details={'employee_id': employee.id, 'nationality_class': gosi_class},
            )
        base = compensation._liwan_gosi_base()
        table = {branch: row._liwan_as_rate() for branch, row in rates.items()}
        branches = gosi_amounts(base, table, ratio)
        return {
            'nationality_class': gosi_class,
            'contributory_wage': reported_gosi_wage(base, table, ratio),
            'branches': branches,
            'employee_total': sum((employee_part for employee_part, _ in branches.values()), Decimal(0)),
            'employer_total': sum((employer_part for _, employer_part in branches.values()), Decimal(0)),
        }

    @api.model
    def _liwan_payslip_values(self, payslip, version, periods):
        """Salary rule values and the GOSI class used to calculate them.

        Money is rounded half-up before it leaves as a float; deductions the structure shows as
        negative lines (``absence``, ``unpaid``) are already negative, GOSI shares are positive.
        """
        payslip.ensure_one()
        calculator = self.with_company(payslip.company_id)
        employee = payslip.employee_id
        settings = calculator.env['liwan.hr.payroll.settings']._liwan_for_company(payslip.company_id)
        divisor = settings.day_divisor
        compensation = calculator._liwan_compensation(employee)
        covered_days = calendar_days(periods)
        days = paid_days(payslip.date_from, payslip.date_to, covered_days, divisor)
        unpaid_days = calculator._liwan_unpaid_days(employee, settings, periods)
        absence_days = calculator._liwan_absence_days(payslip)
        regular = {
            'basic': self._liwan_earning(compensation.basic_wage, days, divisor),
            'housing': self._liwan_earning(compensation.housing_allowance, days, divisor),
            'transport': self._liwan_earning(compensation.transport_allowance, days, divisor),
            'other': self._liwan_earning(compensation.other_allowance, days, divisor),
        }
        unpaid, absence = regular_deductions(
            compensation._liwan_fixed_wage(), sum(regular.values()), covered_days, days,
            unpaid_days, absence_days, divisor,
        )
        gosi_result = calculator._liwan_gosi(
            version, compensation, payslip.date_to, Decimal(days) / divisor, covered_through=periods[-1][1],
        )
        gosi = gosi_result['branches']
        settlement = calculator._liwan_settlement_amounts(payslip)
        amounts = {
            **regular,
            'absence': -absence,
            'unpaid': -unpaid,
            'gosi_wage': gosi_result['contributory_wage'],
            'gosi_ee_annuities': gosi.get('annuities', NO_AMOUNTS)[0],
            'gosi_ee_saned': gosi.get('saned', NO_AMOUNTS)[0],
            'gosi_er_annuities': gosi.get('annuities', NO_AMOUNTS)[1],
            'gosi_er_saned': gosi.get('saned', NO_AMOUNTS)[1],
            'gosi_er_hazards': gosi.get('hazards', NO_AMOUNTS)[1],
            'eos': settlement['award'],
            'leave_encashment': settlement['leave_amount'],
            'settlement_deduction': settlement['open_deductions'],
            'paid_days': days,
        }
        return {**{key: float(value) for key, value in amounts.items()}, 'gosi_class': gosi_result['nationality_class']}

    @api.model
    def _liwan_settlement_amounts(self, payslip):
        """Award, leave encashment and open deductions of the confirmed settlement that falls in the payslip's month.

        Only the settlement dated like the employee's current departure is read: another one is history, and
        approval refuses a leaver whose current departure has none.
        """
        employee = payslip.employee_id
        settlement = self.env['liwan.hr.payroll.eos.settlement'].search([
            ('employee_id', '=', employee.id),
            ('state', '=', 'confirmed'),
            ('departure_date', '=', employee.departure_date),
            ('departure_date', '>=', payslip.date_from),
            ('departure_date', '<=', payslip.date_to),
        ], limit=1)
        if not settlement:
            return dict.fromkeys(SETTLEMENT_KEYS, 0)
        return {key: money(Decimal(str(settlement[key]))) for key in SETTLEMENT_KEYS}

    @api.model
    def _liwan_earning(self, monthly, days, divisor):
        return money(Decimal(str(monthly)) * days / divisor)

    @api.model
    def _liwan_compensation(self, employee):
        compensation = self.env['liwan.hr.compensation'].search([('employee_id', '=', employee.id)], limit=1)
        if not compensation:
            code = 'compensation_missing'
            raise LiwanHrRule(
                code,
                self.env._('%(name)s has no compensation record.', name=employee.name),
                field='employee_id', details={'employee_id': employee.id},
            )
        return compensation

    @api.model
    def _liwan_unpaid_leaves(self, employee, settings, periods):
        """Validated unpaid leaves of ``employee`` overlapping ``periods``."""
        if not periods or not settings.unpaid_leave_type_ids:
            return self.env['hr.leave']
        return self.env['hr.leave'].search([
            ('employee_id', '=', employee.id),
            ('state', '=', 'validate'),
            ('holiday_status_id', 'in', settings.unpaid_leave_type_ids.ids),
            ('request_date_from', '<=', periods[-1][1]),
            ('request_date_to', '>=', periods[0][0]),
        ])

    @api.model
    def _liwan_unpaid_days(self, employee, settings, periods):
        """Calendar days of validated unpaid leave on covered days only."""
        leaves = self._liwan_unpaid_leaves(employee, settings, periods)
        return sum((self._liwan_leave_days(leave, start, end) for leave in leaves for start, end in periods), Decimal(0))

    @api.model
    def _liwan_leave_days(self, leave, window_start, window_end):
        """Calendar days of a leave in the window: the sum of its per-day shares."""
        return sum(self._liwan_leave_day_shares(leave, window_start, window_end).values(), Decimal(0))

    @api.model
    def _liwan_leave_day_shares(self, leave, window_start, window_end):
        """``{day: share}`` of a leave in the window; a part-day hour leave counts its own fraction of its day."""
        part_day = (
            leave.request_unit_hours and not leave.request_unit_half
            and leave.request_date_from == leave.request_date_to and leave.number_of_days < 1
        )
        if part_day:
            inside = window_start <= leave.request_date_from <= window_end
            return {leave.request_date_from: Decimal(str(leave.number_of_days))} if inside else {}
        half_first_day, half_last_day = self._liwan_leave_half_edges(leave)
        return leave_day_shares(
            leave.request_date_from, leave.request_date_to, window_start, window_end, half_first_day, half_last_day,
        )

    @api.model
    def _liwan_leave_half_edges(self, leave):
        """Whether the first and the last day of a half-day-unit leave are only half taken (stock am/pm periods).

        One day is a half day when both periods are the same; an afternoon start or a morning end halves the
        first or the last day of a longer leave.
        """
        if not leave.request_unit_half:
            return False, False
        if leave.request_date_from == leave.request_date_to:
            return leave.request_date_from_period == leave.request_date_to_period, False
        return leave.request_date_from_period == 'pm', leave.request_date_to_period == 'am'

    @api.model
    def _liwan_absence_days(self, payslip):
        entered = sum(
            Decimal(str(line.amount)) for line in payslip.input_line_ids if line.code == ABSENCE_INPUT
        )
        return max(entered, Decimal(0))
