# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Pure date arithmetic of a subscription's billing periods: no record, no clock.

Anchor A is the first billing day. Period k starts on ``A + k * months`` and ends the day before period ``k + 1`` starts;
every start is computed from A, never from the previous start, so a series anchored on the 31st or on 29 February
returns to its own day whenever the month allows it. The calendar ends with the year 9999: a period exists only when the
one after it starts within it.
"""
from datetime import MAXYEAR, timedelta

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
    index = ((start.year - anchor.year) * 12 + start.month - anchor.month) // months
    return index if index >= 0 and period_start(anchor, months, index) == start else None


def _in_calendar(anchor, months, index):
    """Whether period ``index`` exists: the period after it still starts in the calendar."""
    return anchor.year + (anchor.month - 1 + (index + 1) * months) // 12 <= MAXYEAR


def next_period(anchor, months, paid_until):
    """``(start, end)`` of the period after the coverage: the first one while nothing is paid, else the one that starts the
    day after ``paid_until``. None when ``paid_until`` does not end a period of the series, or the period passes the end
    of the calendar."""
    start = anchor if paid_until is None else paid_until + timedelta(days=1)
    index = period_index(anchor, months, start)
    if index is None or not _in_calendar(anchor, months, index):
        return None
    return start, period_end(anchor, months, index)
