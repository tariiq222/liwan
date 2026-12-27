# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from datetime import date
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import LockError

from .eos_case import EOS_CASE_SELECTION
from .payroll_calculator import ABSENCE_INPUT
from .payroll_math import (
    absence_service_days,
    continuous_service_start,
    covered_periods,
    day_amount,
    money,
    service_years,
    unpaid_leave_service_days,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.rules import LiwanHrRule

TRANSITION_FORBIDDEN = 'transition_forbidden'
EOS_CASE_MISSING = 'eos_case_missing'
SETTLEMENT_NEGATIVE = 'settlement_negative'
COMPARED_KEYS = ('service_years', 'eos_wage', 'award', 'leave_days', 'leave_amount', 'open_deductions', 'total')


class LiwanHrPayrollEosSettlement(models.Model):
    """The final settlement of one leaver: end-of-service award, leave encashment and open deductions.

    The figures are snapshots. A confirmed settlement is locked and the payslip of the departure month
    reads its award, encashment and deduction from it.
    """

    _name = 'liwan.hr.payroll.eos.settlement'
    _inherit = ['liwan.hr.payroll.revisioned']
    _description = 'LiwanOS HR end-of-service settlement'
    _liwan_scope = 'company'

    employee_id = fields.Many2one('hr.employee', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='employee_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    departure_date = fields.Date(
        help='The departure date of the employee when the settlement was computed: a later edit of the '
             'departure shows as a mismatch.',
    )
    case = fields.Selection(EOS_CASE_SELECTION, required=True)
    service_years = fields.Float(digits=(8, 4))
    eos_wage = fields.Monetary()
    award = fields.Monetary()
    leave_days = fields.Float()
    leave_amount = fields.Monetary()
    open_deductions = fields.Monetary()
    total = fields.Monetary()
    state = fields.Selection([('draft', 'Draft'), ('confirmed', 'Confirmed')], required=True, default='draft')

    _employee_departure_unique = models.Constraint(
        'UNIQUE(employee_id, departure_date)', 'an employee has one final settlement per departure',
    )
    _deductions_valid = models.Constraint('CHECK(open_deductions >= 0)', 'open deductions must not be negative')

    @api.constrains('total')
    def _liwan_check_total(self):
        """Refuse a settlement that owes nothing: a negative total is a deduction larger than the award.

        The payroll approval refuses a negative net only after a whole month is computed, with wording that never
        names this settlement. Refusing it here keeps the debt where the officer entered it. The constraint runs on
        ``self.sudo()`` (Odoo's ``_validate_fields``), so no write path can store the figure even when it skips the
        routes.
        """
        for settlement in self.filtered(lambda row: row.total < 0):
            raise LiwanHrRule(
                SETTLEMENT_NEGATIVE,
                self.env._(
                    'The final settlement of %(name)s is negative: the open deductions are larger than the award '
                    'and the leave encashment. Reduce the deductions.',
                    name=settlement.employee_id.name,
                ),
                field='open_deductions', details={'employee_id': settlement.employee_id.id},
            )

    @api.model
    def _liwan_current(self, employee):
        """The settlement of the employee's current departure: the one dated like it, else the draft to recompute.

        A confirmed settlement of an earlier departure (a re-hire) is history: it is never returned, never changed.
        """
        rows = self.search([('employee_id', '=', employee.id)], order='id desc')
        dated = rows.filtered(lambda row: row.departure_date == employee.departure_date)[:1]
        return dated or rows.filtered(lambda row: row.state == 'draft')[:1]

    @api.model
    def _liwan_shown(self, employee):
        """The settlement a reader sees: the current one, else the latest of a departed employee.

        A confirmed settlement whose departure date no longer matches stays visible, flagged by
        ``_liwan_departure_mismatch``, so the date change is not mistaken for a missing settlement.
        """
        current = self._liwan_current(employee)
        if current or not employee.departure_date:
            return current
        return self.search([('employee_id', '=', employee.id)], order='id desc', limit=1)

    @api.model
    def _liwan_confirmed_employee_ids(self, employees):
        """Ids of the employees whose current departure has a confirmed settlement, without reading any figure.

        The archive and approval checks run for callers that hold no payroll read capability, and a search they
        cannot see would read as "no settlement". The query therefore names only the state and the departure date
        columns of the LiwanOS table, never an amount.
        """
        self.flush_model(['employee_id', 'departure_date', 'state'])
        self.env.cr.execute(
            'SELECT employee_id, departure_date FROM liwan_hr_payroll_eos_settlement'
            " WHERE state = 'confirmed' AND employee_id = ANY(%s)",
            [employees.ids],
        )
        confirmed = set(self.env.cr.fetchall())
        return {employee.id for employee in employees if (employee.id, employee.departure_date) in confirmed}

    @api.model
    def _liwan_service_start(self, employee, cutoff):
        """Start of unbroken service as of cutoff, or False without a contract by that date.

        Reads the versions payroll may read (the stock helper is HR-user only) and applies the stock rule
        that a gap of four days or more between two contracts starts a new service.
        """
        versions = self.env['hr.version'].search([
            ('employee_id', '=', employee.id), ('contract_date_start', '!=', False),
            ('contract_date_start', '<=', cutoff),
        ])
        periods = covered_periods(
            date.min, cutoff, [(version.contract_date_start, version.contract_date_end) for version in versions],
        )
        return continuous_service_start(periods) or False

    @api.model
    def _liwan_unpaid_leave_service_days(self, leaves, settings, start, day):
        """Validated unpaid leave days inside ``[start, day]`` that the company's rule takes off the service.

        ``leaves`` are the validated ``hr.leave`` rows of the company's ``unpaid_leave_type_ids`` overlapping
        ``[start, day]``; the rule decides which of their days count (see ``unpaid_leave_service_days``).
        """
        calculator = self.env['liwan.hr.payroll.calculator']
        covered = defaultdict(Decimal)
        for leave in leaves:
            # The leave's days inside the window, in the unit the salary deduction uses: a half-taken edge day is 0.5.
            for leave_day, share in calculator._liwan_leave_day_shares(leave, start, day).items():
                covered[leave_day] += share
        return unpaid_leave_service_days(settings.unpaid_leave_service_rule, covered, start, day)

    @api.model
    def _liwan_absence_service_days(self, employee, leaves, settings, start, day):
        """Approved payslip unpaid absence days inside ``[start, day]`` that the company's rule takes off the service.

        Unpaid absence reads ``WV_ABSENCE_DAYS`` inputs on approved (``done``), non-credit-note, non-refunded
        payslips overlapping ``[start, day]``, clamping each payslip's sum at zero and capping it to the calendar
        days of that payslip inside ``[start, day]`` not covered by the unpaid ``leaves``, whatever the leave rule.
        """
        calculator = self.env['liwan.hr.payroll.calculator']
        inputs = self.env['hr.payslip.input'].search([
            ('code', '=', ABSENCE_INPUT),
            ('amount', '!=', 0),
            ('payslip_id.employee_id', '=', employee.id),
            ('payslip_id.company_id', '=', employee.company_id.id),
            ('payslip_id.state', '=', 'done'),
            ('payslip_id.credit_note', '=', False),
            '|', ('payslip_id.refunded_id', '=', False), ('payslip_id.refunded_id.state', '=', 'cancel'),
            ('payslip_id.date_from', '<=', day),
            ('payslip_id.date_to', '>=', start),
        ])
        by_slip = defaultdict(Decimal)
        for line in inputs:
            by_slip[line.payslip_id] += Decimal(str(line.amount))
        absence_days = Decimal(0)
        for slip, entered in by_slip.items():
            absence = max(entered, Decimal(0))
            if not absence:
                continue
            window_start = max(slip.date_from, start)
            window_end = min(slip.date_to, day)
            window_days = Decimal((window_end - window_start).days + 1)
            slip_leave_days = sum(
                (calculator._liwan_leave_days(leave, window_start, window_end) for leave in leaves), Decimal(0),
            )
            absence_days += min(absence, max(Decimal(0), window_days - slip_leave_days))
        return absence_service_days(settings.absence_service_rule, absence_days)

    @api.model
    def _liwan_service_years(self, employee, start, day, settings=None):
        """Effective service years of ``employee`` over ``[start, day]``, less unpaid leave and absence days."""
        settings = settings or self.env['liwan.hr.payroll.settings']._liwan_for_company(employee.company_id)
        leaves = self.env['liwan.hr.payroll.calculator']._liwan_unpaid_leaves(employee, settings, [(start, day)])
        unpaid_days = (
            self._liwan_unpaid_leave_service_days(leaves, settings, start, day)
            + self._liwan_absence_service_days(employee, leaves, settings, start, day)
        )
        return service_years(start, day, unpaid_days)

    def _liwan_estimate(self, employee, day, case):
        """The settlement figures of ``employee`` leaving on ``day`` in ``case``, as Decimals."""
        calculator = self.env['liwan.hr.payroll.calculator']
        start = self._liwan_service_start(employee, day)
        if not start:
            future = self.env['hr.version'].search([
                ('employee_id', '=', employee.id), ('contract_date_start', '>', day),
            ], order='contract_date_start', limit=1)
            if future:
                code = 'invalid'
                raise LiwanHrRule(
                    code, self.env._('The departure date is before the service start.'), field='date',
                    details={'start_date': future.contract_date_start.isoformat()},
                )
            code = 'contract_missing'
            raise LiwanHrRule(
                code, self.env._('%(name)s has no contract starting on a date.', name=employee.name),
                field='employee_id', details={'employee_id': employee.id},
            )
        compensation = calculator._liwan_compensation(employee)
        wage = compensation._liwan_fixed_wage()
        settings = self.env['liwan.hr.payroll.settings']._liwan_for_company(employee.company_id)
        years = self._liwan_service_years(employee, start, day, settings=settings)
        leave_days = self._liwan_leave_days(employee, settings, day)
        return {
            'start_date': start,
            'end_date': day,
            'service_years': years,
            'eos_wage': wage,
            'case': case,
            'award': compensation._liwan_eos_award(years, case),
            'leave_days': leave_days,
            'leave_amount': day_amount(wage, leave_days, settings.day_divisor),
        }

    def _liwan_leave_days(self, employee, settings, day):
        """The annual leave balance on ``day`` including requested leave; a negative balance pays nothing."""
        leave_type = settings.annual_leave_type_id
        if not leave_type:
            code = 'annual_leave_type_missing'
            raise LiwanHrRule(
                code, self.env._('Choose the annual leave type in the payroll settings first.'),
                field='annual_leave_type_id',
            )
        data = leave_type.with_context(allowed_company_ids=[employee.company_id.id]).get_allocation_data(
            employee, target_date=day,
        )[employee]
        remaining = next((info['virtual_remaining_leaves'] for _name, info, _req, type_id in data if type_id == leave_type.id), 0)
        return max(Decimal(str(remaining)), Decimal(0))

    def _liwan_resolve_case(self, employee, case):
        """The explicit case, else the one the departure reason maps to; neither → 422 ``eos_case_missing``."""
        resolved = case or self.env['liwan.hr.payroll.eos.case']._liwan_case_for(
            employee.departure_reason_id, employee.company_id,
        )
        if not resolved:
            raise LiwanHrRule(
                EOS_CASE_MISSING,
                self.env._('Choose the end-of-service case: the departure reason of %(name)s has no mapping.', name=employee.name),
                field='case', details={'employee_id': employee.id},
            )
        return resolved

    def _liwan_values(self, employee, case, open_deductions):
        """Field values of a settlement of ``employee`` on the day they leave."""
        if not employee.departure_date:
            code = 'departure_missing'
            raise LiwanHrRule(
                code, self.env._('%(name)s has no departure date.', name=employee.name),
                field='departure_date', details={'employee_id': employee.id},
            )
        deductions = money(Decimal(str(open_deductions)))
        estimate = self._liwan_estimate(employee, employee.departure_date, case)
        return {
            'departure_date': employee.departure_date,
            'case': case,
            'service_years': float(estimate['service_years']),
            'eos_wage': float(estimate['eos_wage']),
            'award': float(estimate['award']),
            'leave_days': float(estimate['leave_days']),
            'leave_amount': float(estimate['leave_amount']),
            'open_deductions': float(deductions),
            'total': float(estimate['award'] + estimate['leave_amount'] - deductions),
        }

    def _liwan_save_draft(self, employee, case, open_deductions):
        """Create or recompute the draft settlement of ``employee``; a confirmed one is locked (403)."""
        settlement = self._liwan_current(employee)
        if settlement.state == 'confirmed':
            raise LiwanHrRule(
                TRANSITION_FORBIDDEN, self.env._('A confirmed settlement cannot be changed.'), field='state', status=403,
            )
        if open_deductions is None:
            open_deductions = settlement.open_deductions
        values = self._liwan_values(employee, self._liwan_resolve_case(employee, case or settlement.case), open_deductions)
        if settlement:
            settlement.write(values)
            return settlement
        self._liwan_lock_departure(employee)
        return self.create({'employee_id': employee.id, 'revision': self._liwan_last_revision(employee) + 1, **values})

    @api.model
    def _liwan_lock_departure(self, employee):
        """Hold the departure date a new settlement is made for: the employee row and its current version.

        Two first saves at the same moment then either read the same date, and the UNIQUE key refuses the second, or
        the date changed in between, and Odoo replays the request that read the older one.
        """
        try:
            employee.lock_for_update(allow_referencing=True)
            employee.current_version_id.lock_for_update(allow_referencing=True)
        except LockError:
            raise ApiError(409, 'conflict', 'another change to this employee is in progress; try again') from None

    @api.model
    def _liwan_last_revision(self, employee):
        """The highest revision any settlement of ``employee`` has reached, 0 without one.

        The routes find a settlement by its employee, so a revision read on an earlier settlement must never match a
        later one. The query names only the revision of the LiwanOS table, never an amount: a settlement the caller's
        record rules hide counts too, where a search would skip it and hand its revision out again.
        """
        self.flush_model(['employee_id', 'revision'])
        self.env.cr.execute(
            'SELECT COALESCE(MAX(revision), 0) FROM liwan_hr_payroll_eos_settlement WHERE employee_id = %s',
            [employee.id],
        )
        return self.env.cr.fetchone()[0]

    def _liwan_can_confirm(self):
        """Whether the caller may confirm this draft now, short of the figures ``_liwan_confirm`` recomputes."""
        self.ensure_one()
        access = self.env['liwan.access.service']
        return (
            self.state == 'draft' and access._liwan_has_capability(self.env.user, 'hr.payroll.approve')
            and access._liwan_may_decide() and self.employee_id.user_id != self.env.user
        )

    def _liwan_confirm(self):
        """Recompute against today's balance and departure, then lock. The caller never settles their own pay."""
        self.env['liwan.access.service']._liwan_require_decider()
        self.ensure_one()
        if self.state == 'confirmed':
            raise LiwanHrRule(
                TRANSITION_FORBIDDEN, self.env._('The settlement is already confirmed.'), field='state', status=403,
            )
        if self.employee_id.user_id == self.env.user:
            raise LiwanHrRule(
                TRANSITION_FORBIDDEN, self.env._('You cannot confirm your own settlement.'),
                field='employee_id', status=403, details={'employee_id': self.employee_id.id},
            )
        values = self._liwan_values(self.employee_id, self.case, self.open_deductions)
        if self._liwan_differs(values):
            code = 'settlement_changed'
            raise LiwanHrRule(
                code, self.env._('The settlement figures changed since the draft: review and save the draft again.'),
                field='state', details={
                    'draft': {key: self[key] for key in COMPARED_KEYS},
                    'recomputed': {key: values[key] for key in COMPARED_KEYS},
                },
            )
        self.write({'state': 'confirmed'})

    def _liwan_differs(self, values):
        """Whether recomputed ``values`` differ from the saved figures (floats compared at four places)."""
        self.ensure_one()
        return self.departure_date != values['departure_date'] or self.case != values['case'] or any(
            round(self[key], 4) != round(values[key], 4) for key in COMPARED_KEYS
        )

    def _liwan_departure_mismatch(self):
        self.ensure_one()
        return self.departure_date != self.employee_id.departure_date
