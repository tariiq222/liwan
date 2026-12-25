# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one rule between a capture timer's calendar and the RPO: twice the largest interval between two starts fits in it.

``backup_stale`` judges the previous copy's age when the new copy completes, and a run still active at a tick loses that
tick, so a run has one interval to finish: past it the real gap is two intervals plus the capture.
"""
from __future__ import annotations

import re

from deploy.backup.capture import RPO_SECONDS

# The minute-list form the shipped and documented timers use; any other form is refused, never assumed to pass. A calendar
# without a zone (the control timer) is read in the host's zone; the interval between these starts does not depend on it.
CALENDAR = re.compile(r'\*-\*-\* \*:(\d{1,2}(?:,\d{1,2})*):00(?: UTC)?')


def largest_interval(calendars: list[str]) -> int | None:
    """The most seconds between two starts of a timer with these ``OnCalendar=`` values, or None when one is unreadable."""
    minutes: set[int] = set()
    for calendar in calendars:
        match = CALENDAR.fullmatch(calendar)
        listed = [int(minute) for minute in match[1].split(',')] if match else []
        if not listed or max(listed) > 59:
            return None
        minutes.update(listed)
    if not minutes:
        return None
    ordered = sorted(minutes)
    # ``or 60``: a single minute comes round once an hour.
    return 60 * max((later - earlier) % 60 or 60 for earlier, later in zip(ordered, ordered[1:] + ordered[:1]))


def cadence_problem(calendars: list[str]) -> str:
    """Why a timer with these calendars cannot keep the RPO; empty when it can."""
    if not calendars:
        return 'the timer has no OnCalendar= entry'
    interval = largest_interval(calendars)
    if interval is None:
        return f'cannot read the calendar {"; ".join(calendars)}: use the form *-*-* *:15,45:00 UTC'
    if len({calendar.endswith(' UTC') for calendar in calendars}) > 1:
        # In a half-hour zone *:15 UTC and a zoneless *:45 fire together, so the minutes of the two cannot be merged.
        return (f'cannot read the calendars {"; ".join(calendars)} together: some name UTC and some no zone, and in a half-hour '
                'zone two of them can start at the same instant; write every entry with UTC, or none')
    if 2 * interval > RPO_SECONDS:
        return f'{interval} s pass between two starts, and twice that exceeds the RPO of {RPO_SECONDS} s'
    return ''
