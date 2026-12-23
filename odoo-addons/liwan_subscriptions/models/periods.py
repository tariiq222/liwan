# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Pure date arithmetic of a subscription's billing periods: no record, no clock.

Anchor A is the first billing day. Period k starts on ``A + k * months`` and ends the day before period ``k + 1`` starts;
every start is computed from A, never from the previous start, so a series anchored on the 31st or on 29 February
returns to its own day whenever the month allows it.
"""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

CYCLE_MONTHS = {'monthly': 1, 'quarterly': 3, 'yearly': 12}
CYCLES = tuple(CYCLE_MONTHS)


def period_start(anchor, months, index):
    return anchor + relativedelta(months=index * months)


def period_end(anchor, months, index):
    """The last day included in period ``index``."""
    return period_start(anchor, months, index + 1) - timedelta(days=1)


def period_index(anchor, months, start):
    """The index of the period that starts on ``start``, or None when no period of the series starts that day."""
    guess = ((start.year - anchor.year) * 12 + start.month - anchor.month) // months
    for index in (guess - 1, guess, guess + 1):
        if index >= 0 and period_start(anchor, months, index) == start:
            return index
    return None


def next_period(anchor, months, paid_until):
    """``(start, end)`` of the period after the coverage: the first one while nothing is paid, else the one that starts the
    day after ``paid_until``. None when ``paid_until`` does not end a period of the series."""
    if paid_until is None:
        return anchor, period_end(anchor, months, 0)
    start = paid_until + timedelta(days=1)
    index = period_index(anchor, months, start)
    if index is None:
        return None
    return start, period_end(anchor, months, index)
