# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Pure payroll arithmetic: no ORM, no database, only dates and ``Decimal`` amounts.

The GOSI rates themselves are data (``liwan.hr.gosi.rate``); this module only chooses the
nationality class and applies the rates it is given.
"""
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import NamedTuple

from dateutil.relativedelta import relativedelta

GCC_CODES = frozenset({'AE', 'BH', 'KW', 'OM', 'QA'})
# The date the Saudi social insurance reform took effect: a law date, not a rate.
SAUDI_REFORM_DATE = date(2024, 7, 3)
CENTS = Decimal('0.01')
# A break of this many days or more between two contracts ends the continuous service (as in stock hr).
SERVICE_GAP_DAYS = 4
OPEN_ENDED = date(2100, 1, 1)
# How the contract ended: the Saudi Labor Law articles 84 to 87 decide the award from it.
EOS_CASES = ('termination', 'contract_expiry', 'resignation', 'force_majeure', 'marriage_childbirth', 'no_award')
NATIONALITY_MISSING = 'nationality_missing'
GOSI_REGISTRATION_MISSING = 'gosi_registration_missing'
# Which days of one validated unpaid leave cut the service years of an end-of-service computation.
UNPAID_LEAVE_BEYOND_FREE = 'beyond_20_per_leave'
UNPAID_LEAVE_ALL_DAYS = 'all_days'
UNPAID_LEAVE_NONE = 'none'
UNPAID_LEAVE_RULES = (UNPAID_LEAVE_BEYOND_FREE, UNPAID_LEAVE_ALL_DAYS, UNPAID_LEAVE_NONE)
# Calendar days of one unpaid leave that still count as service under ``beyond_20_per_leave``.
UNPAID_LEAVE_FREE_DAYS = 20
# The precision unpaid leave days are summed to: an hour leave's fraction of a day arrives as an Odoo float
# (``Decimal(str(1 / 3))``), and the decimal residue of such fractions must never reach a threshold comparison
# such as 20 days or an anniversary.
UNPAID_LEAVE_DAY_PRECISION = Decimal('0.0001')
# Whether unpaid absence days (approved payslip inputs) cut the service years: they share the values of the
# unpaid leave rule that mean the same thing.
ABSENCE_ALL_DAYS = UNPAID_LEAVE_ALL_DAYS
ABSENCE_NONE = UNPAID_LEAVE_NONE
ABSENCE_RULES = (ABSENCE_ALL_DAYS, ABSENCE_NONE)


class PayrollMathError(Exception):
    """A payroll input that cannot be computed on; ``code`` is the API error code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class GosiRate(NamedTuple):
    """One branch of one nationality class on one day, in percent."""

    employee_rate: Decimal
    employer_rate: Decimal
    wage_min: Decimal
    wage_max: Decimal


def effective_registration_date(registration_date, day):
    """The recorded registration applies only on or after its effective date."""
    return registration_date if registration_date and registration_date <= day else None


def nationality_class(country_code, registration_date):
    """The GOSI class of an employee: Saudis split on their GOSI registration date."""
    if not country_code:
        raise PayrollMathError(NATIONALITY_MISSING)
    if country_code == 'SA':
        if not registration_date:
            raise PayrollMathError(GOSI_REGISTRATION_MISSING)
        return 'saudi_before_2024' if registration_date < SAUDI_REFORM_DATE else 'saudi_from_2024'
    return 'gcc' if country_code in GCC_CODES else 'non_saudi'


def contributory_wage(base, wage_min, wage_max):
    return min(max(base, wage_min), wage_max)


def money(value):
    return Decimal(value).quantize(CENTS, rounding=ROUND_HALF_UP)


def branch_wage(base, row, ratio):
    """The wage one branch is taken on: the cap bounds the full monthly base, then the ratio prorates."""
    return contributory_wage(base, row.wage_min, row.wage_max) * ratio


def gosi_amounts(base, rates, ratio):
    """Per branch ``(employee, employer)`` on the capped, prorated wage of that branch."""
    amounts = {}
    for branch, row in rates.items():
        wage = branch_wage(base, row, ratio)
        amounts[branch] = (
            money(wage * row.employee_rate / 100),
            money(wage * row.employer_rate / 100),
        )
    return amounts


def reported_gosi_wage(base, rates, ratio):
    """The contributory wage a GOSI statement reports: that of the annuities branch, else the first branch present.

    Non-Saudis pay no annuities, so their statement line shows the wage of the branch they do pay.
    """
    for branch in ('annuities', 'saned', 'hazards'):
        if branch in rates:
            return money(branch_wage(base, rates[branch], ratio))
    return money(0)


def covered_periods(first_day, last_day, contracts):
    """Union of inclusive contract dates in the pay window, with gaps left out."""
    clipped = sorted((max(first_day, start), min(last_day, end or last_day)) for start, end in contracts)
    periods = []
    for start, end in clipped:
        if start > end:
            continue
        if periods and (start - periods[-1][1]).days <= 1:
            start_before, end_before = periods[-1]
            periods[-1] = (start_before, max(end_before, end))
        else:
            periods.append((start, end))
    return periods


def calendar_days(periods):
    return sum((end - start).days + 1 for start, end in periods)


def paid_days(month_start, month_end, covered_days, divisor):
    """A whole month is always the divisor; a part month counts covered days, capped by the divisor."""
    if covered_days == (month_end - month_start).days + 1:
        return divisor
    return min(covered_days, divisor)


def leave_day_shares(leave_from, leave_to, window_start, window_end, half_first_day=False, half_last_day=False):
    """The share of each calendar day of a leave inside a window: ``{day: Decimal}``, a whole day being 1.

    ``half_first_day`` and ``half_last_day`` say the leave's own first or last day is only half taken; each counts
    0.5 only when that edge day lies inside the window (a window that cuts the edge off counts whole days).
    A one-day leave is a single edge: the caller flags it through ``half_first_day`` alone. The days a leave
    covers are the sum of its shares.
    """
    start = max(leave_from, window_start)
    end = min(leave_to, window_end)
    if end < start:
        return {}
    shares = {start + timedelta(days=offset): Decimal(1) for offset in range((end - start).days + 1)}
    if half_first_day and start == leave_from:
        shares[start] = Decimal('0.5')
    if half_last_day and end == leave_to:
        shares[end] = Decimal('0.5')
    return shares


def day_amount(monthly, days, divisor):
    return money(monthly / divisor * days)


def regular_deductions(monthly_wage, regular_pay, covered_days, pay_days, unpaid_days, absence_days, divisor):
    """Return positive unpaid-leave and absence deductions with leave applied first."""
    if unpaid_days >= covered_days:
        return regular_pay, money(0)
    unpaid = min(regular_pay, day_amount(monthly_wage, min(unpaid_days, pay_days), divisor))
    total_days = unpaid_days + absence_days
    # Full calendar coverage cancels rounded earnings. Otherwise keep the configured per-day rate
    # and round the total once, assigning any cent difference to the second deduction.
    total = regular_pay if total_days >= covered_days else min(
        regular_pay, day_amount(monthly_wage, min(total_days, pay_days), divisor),
    )
    return unpaid, total - unpaid


def service_years(start, end, unpaid_days=Decimal(0)):
    """Years of service from ``start`` to ``end`` inclusive, less ``unpaid_days``.

    The remaining days are taken over the length of the service year they fall in (365, or 366 when it holds a
    29 February), so a year counts only once its anniversary is reached. A 29 February start has its anniversary
    on 28 February in a common year. Unpaid days shift the effective service end back by that many days and
    clamp at zero.
    """
    total_days = (end - start).days + 1
    unpaid = max(Decimal(unpaid_days), Decimal(0))
    if total_days <= 0 or unpaid >= total_days:
        return Decimal(0)
    whole_back = int(unpaid.to_integral_value(rounding=ROUND_CEILING))
    extra = Decimal(whole_back) - unpaid
    after = end + timedelta(days=1 - whole_back)
    full = relativedelta(after, start).years
    anniversary = start + relativedelta(years=full)
    year_days = (start + relativedelta(years=full + 1) - anniversary).days
    return Decimal(full) + (Decimal((after - anniversary).days) + extra) / Decimal(year_days)


def _leave_days(total):
    return total.quantize(UNPAID_LEAVE_DAY_PRECISION, rounding=ROUND_HALF_UP)


def _leave_run_totals(shares):
    """Days of each run of consecutive calendar days in ``shares`` (``{day: share of the day}``)."""
    totals = []
    previous = None
    for day in sorted(shares):
        if previous is not None and (day - previous).days == 1:
            totals[-1] += shares[day]
        else:
            totals.append(shares[day])
        previous = day
    return [_leave_days(total) for total in totals]


def unpaid_leave_service_days(rule, covered_days, start, end):
    """The unpaid leave days that cut the service of ``[start, end]`` under ``rule``.

    ``covered_days`` maps a calendar day to the share of it (a half day is 0.5) that validated unpaid leave
    covers; several leaves on one day add up to at most one day. One unpaid leave is a run of consecutive
    covered days (Odoo splits a leave into adjacent records when the contract version changes), so a day
    without leave ends it. Only days inside ``[start, end]`` count: the run is clipped to the window first,
    and under ``beyond_20_per_leave`` its first ``UNPAID_LEAVE_FREE_DAYS`` days stay service.
    """
    if rule not in UNPAID_LEAVE_RULES:
        raise ValueError(f'unknown unpaid leave service rule: {rule}')
    if rule == UNPAID_LEAVE_NONE:
        return Decimal(0)
    inside = {day: min(share, Decimal(1)) for day, share in covered_days.items() if start <= day <= end and share > 0}
    if rule == UNPAID_LEAVE_ALL_DAYS:
        return _leave_days(sum(inside.values(), Decimal(0)))
    return sum((max(total - UNPAID_LEAVE_FREE_DAYS, Decimal(0)) for total in _leave_run_totals(inside)), Decimal(0))


def absence_service_days(rule, absence_days):
    """The unpaid absence days that cut the service under ``rule``: all of them, or none."""
    if rule not in ABSENCE_RULES:
        raise ValueError(f'unknown absence service rule: {rule}')
    return Decimal(0) if rule == ABSENCE_NONE else absence_days


def eos_award(wage, years, case):
    """The end-of-service award: half a month's wage per year for five years, a month's wage per year after."""
    full = wage * (Decimal('0.5') * min(years, 5) + max(years - 5, 0))
    if case == 'no_award':
        return money(0)
    if case != 'resignation':
        return money(full)  # Articles 84 and 87
    if years < 2:
        return money(0)  # Article 85
    factor = Decimal(1) / 3 if years <= 5 else Decimal(2) / 3 if years < 10 else Decimal(1)
    return money(full * factor)


def continuous_service_start(periods):
    """Start of the service that runs unbroken up to the latest of ``periods`` (``(start, end or None)`` pairs).

    Walks back from the latest period while the gap to the one before it is under ``SERVICE_GAP_DAYS``;
    a period without an end counts as open, like the stock ``no_gap`` rule.
    """
    ordered = sorted(set(periods), key=lambda period: (period[0], period[1] or OPEN_ENDED), reverse=True)
    if not ordered:
        return None
    current = ordered[0][0]
    for start, end in ordered[1:]:
        if (current - (end or OPEN_ENDED)).days >= SERVICE_GAP_DAYS:
            break
        current = start
    return current
