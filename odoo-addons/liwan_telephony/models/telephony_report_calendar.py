# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Civil calendar scheduling. One occurrence per local day even at a repeated clock time."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def next_run(frequency, clock, zone_name, after):
    zone = ZoneInfo(zone_name)
    aware = after.replace(tzinfo=timezone.utc)
    day = aware.astimezone(zone).date()
    hour, minute = map(int, clock.split(':'))
    for _index in range(370):
        if frequency == 'daily' or (frequency == 'weekly' and day.weekday() == 0) or (frequency == 'monthly' and day.day == 1):
            # fold=0 chooses the first occurrence. A spring gap moves forward by the gap on roundtrip.
            moment = datetime.combine(day, time(hour, minute), tzinfo=zone).replace(fold=0).astimezone(timezone.utc)
            if moment > aware:
                return moment.replace(tzinfo=None)
        day += timedelta(days=1)
    message = 'No report occurrence within a year'
    raise ValueError(message)


def report_period(frequency, run_at, zone_name):
    day = run_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone_name)).date()
    end = day - timedelta(days=1)
    if frequency == 'monthly':
        end = day.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if frequency == 'weekly':
        end = day - timedelta(days=day.weekday() + 1)
        return end - timedelta(days=6), end
    return end, end
