# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Civil-day filters shared by the call log and queue performance report."""
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError

DATE_PATTERN = re.compile(r'\d{4}-\d{2}-\d{2}')
MAX_REPORT_DAYS = 92


def date_range(*, required=False):
    """Inclusive local days, converted separately to exclusive UTC boundaries (including DST)."""
    args = request.httprequest.args
    days = {}
    for name in ('from', 'to'):
        value = args.get(name)
        if value is None and not required:
            days[name] = None
            continue
        parsed = None
        if isinstance(value, str) and DATE_PATTERN.fullmatch(value):
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                # The shared refusal below also handles syntactically valid but impossible dates.
                parsed = None
        if parsed is None or parsed == date.max:
            raise ApiError(422, 'invalid', request.env._('Use a calendar date in YYYY-MM-DD format.'), field=name)
        days[name] = parsed
    start, end = days['from'], days['to']
    if start and end and (end < start or (required and (end - start).days >= MAX_REPORT_DAYS)):
        raise ApiError(422, 'invalid', request.env._('Choose an ordered period of at most 92 days.'), field='to')
    explicit_zone = args.get('timeZone')
    if explicit_zone is not None and (not isinstance(explicit_zone, str) or not 1 <= len(explicit_zone) <= 80):
        raise ApiError(422, 'invalid', request.env._('Choose a valid IANA timezone.'), field='timeZone')
    zone_name = explicit_zone if explicit_zone is not None else request.env.user.tz or 'Asia/Riyadh'
    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError):
        if explicit_zone is not None:
            raise ApiError(422, 'invalid', request.env._('Choose a valid IANA timezone.'), field='timeZone') from None
        zone_name, zone = 'UTC', ZoneInfo('UTC')
    domain = []
    for day, operator in ((start, '>='), (end + timedelta(days=1) if end else None, '<')):
        if day:
            midnight = datetime.combine(day, time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
            domain.append(('started_at', operator, midnight))
    return domain, start, end, zone_name
