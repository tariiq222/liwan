# Part of Odoo. See LICENSE file for full copyright and licensing details.
import itertools
import re
from datetime import UTC, date, datetime, time, timedelta

import pytz

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int

ISO_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
UTC_FORMAT = '%Y-%m-%dT%H:%M:%SZ'
# The longest window one slots request may name. A full booking horizon (up to 365 days) in one answer would hand out the
# company's whole occupancy and make every request a long calendar search; a month is what a page ever asks for, and the
# requester's page already moves a week at a time.
MAX_SLOT_WINDOW_DAYS = 31
# The window a public slots request gets when it names none: the week the requester's page shows.
PUBLIC_DEFAULT_WINDOW_DAYS = 7
# The most slots one answer lists. A short slot of a long day could still be thousands, so the answer stops on a day
# boundary once the next whole day would pass this: the day it stopped at is the answer's ``next_date``, and a requester
# asks again from there. An answer always keeps at least one day of slots, so a day that alone holds more is listed whole.
MAX_SLOT_ITEMS = 500


def parse_slot_query(args, today, horizon_days, *, max_window_days=MAX_SLOT_WINDOW_DAYS, default_window_days=None):
    """Validate ``from``/``to`` (inclusive YYYY-MM-DD) and the optional ``combination_id`` of a slots request.

    A request without ``from``/``to`` is refused unless ``default_window_days`` gives it a window, which then starts
    today. ``to`` may not pass ``today`` plus the company's booking horizon, and the range may not be longer than
    ``max_window_days``: one answer never lists a whole horizon.
    """
    if default_window_days and 'from' not in args and 'to' not in args:
        first, last = today, today + timedelta(days=default_window_days - 1)
    else:
        first = parse_iso_date(args.get('from'), 'from')
        last = parse_iso_date(args.get('to'), 'to')
    if last < first:
        raise ApiError(422, 'invalid', 'to must not be before from', field='to')
    if max_window_days and (last - first).days + 1 > max_window_days:
        raise ApiError(422, 'invalid', 'ask for at most %d days at a time' % max_window_days, field='to')
    if last > today + timedelta(days=horizon_days):
        raise ApiError(422, 'invalid', 'to is beyond the %d-day booking horizon' % horizon_days, field='to')
    combination_id = parse_positive_int(args['combination_id'], 'combination_id') if 'combination_id' in args else None
    return first, last, combination_id


def parse_iso_date(value, field):
    """A YYYY-MM-DD string as a date; 422 naming ``field`` otherwise."""
    if not value or not ISO_DATE.fullmatch(value):
        raise ApiError(422, 'invalid', 'must be a date as YYYY-MM-DD', field=field)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(422, 'invalid', 'must be a real calendar date', field=field) from None


def dump_slot(start, stop):
    """One slot as UTC ISO strings; ``start`` and ``stop`` are timezone-aware datetimes."""
    return {'start': start.strftime(UTC_FORMAT), 'stop': stop.strftime(UTC_FORMAT)}


def parse_type_slot_query(booking_type, args, settings, now, *, max_window_days=MAX_SLOT_WINDOW_DAYS, default_window_days=None):
    """``parse_slot_query`` with today taken in the type's calendar timezone; ``now`` is timezone-aware."""
    return parse_slot_query(args, type_today(booking_type, now), settings['horizon_days'],
                            max_window_days=max_window_days, default_window_days=default_window_days)


def type_today(booking_type, now):
    """Today in the type's calendar timezone; ``now`` is timezone-aware."""
    return now.astimezone(_type_timezone(booking_type)).date()


def type_timezone_name(booking_type):
    """The IANA name of the zone ``type_day`` reads, for a client to print and collect times in.

    None for a caller who may not read the type's working calendar.
    """
    if not booking_type.resource_calendar_id.has_access('read'):
        return None
    return _type_timezone(booking_type).zone


def type_day(booking_type, start):
    """The calendar day of ``start`` (naive UTC) in the type's timezone, as the day filter of the list reads it."""
    return pytz.UTC.localize(start).astimezone(_type_timezone(booking_type)).date().isoformat()


def type_day_bounds(booking_type, first, last):
    """UTC ``(lower, upper)`` of the type's calendar days ``first``..``last`` inclusive, as naive datetimes.

    The bounds are the same local midnights the slot search uses; a missing day gives ``None`` for its bound.
    """
    tz = _type_timezone(booking_type)

    def midnight_utc(day):
        return tz.localize(datetime.combine(day, time.min)).astimezone(UTC).replace(tzinfo=None) if day else None

    return midnight_utc(first), midnight_utc(last + timedelta(days=1) if last else None)


def last_bookable_date(booking_type, settings, now):
    """The last day a slots request may name: today in the type's calendar timezone plus the booking horizon."""
    return type_today(booking_type, now) + timedelta(days=settings['horizon_days'])


def type_slot_items(booking_type, combination, first, last, settings, now, origin=None, honour_deadline=True):
    """The free slots of ``booking_type`` (on ``combination`` when given) from ``first`` to ``last`` inclusive, and the
    day the answer stopped before (None when it lists the whole window).

    Only slots a booking route would accept are listed: the same notice and horizon bounds ``parse_start``
    applies. ``origin`` is the booking being rescheduled: the engine then leaves its own meeting out
    of the busy intervals. The engine reads other bookings in the environment of ``booking_type``, so that environment
    decides which of them count as taken.

    The engine's slot search also hides everything inside the type's modification deadline. A requester must keep to
    it; a staff member booking for them does not (``parse_start`` accepts those starts), so staff pass
    ``honour_deadline=False`` and the search runs on an unsaved copy of the type that follows no deadline.

    The answer stops on a day boundary once the next whole day would pass ``MAX_SLOT_ITEMS``; the caller reports that
    day as ``next_date`` so the same window is asked for again from there and no day is silently dropped.
    """
    tz = _type_timezone(booking_type)
    searched_type = booking_type if honour_deadline else booking_type.new(
        {'inherits_company_deadline': False, 'own_deadline_hours': 0}, origin=booking_type,
    )
    # The engine's public slot search on an unsaved booking, anchored to the type's calendar days.
    booking = booking_type.env['resource.booking'].new({
        'type_id': searched_type.id, 'combination_id': combination.id or False,
    }, origin=origin)
    slots = booking._get_available_slots(
        tz.localize(datetime.combine(first, time.min)),
        tz.localize(datetime.combine(last + timedelta(days=1), time.min)),
    )
    earliest = now + timedelta(hours=settings['min_notice_hours'])
    latest = now + timedelta(days=settings['horizon_days'])
    duration = timedelta(hours=booking.duration)
    starts = sorted(start.astimezone(UTC) for day_slots in slots.values() for start in day_slots)
    bounded = [start for start in starts if earliest <= start <= latest]
    return _slot_items_by_day(bounded, duration, tz)


def _slot_items_by_day(starts, duration, tz):
    """``starts`` as slot dicts, and the first day of the ``tz`` calendar the answer left out (None when it lists them all).

    The cap counts whole days: a day is listed entirely or not at all, so a client never sees a day that looks empty only
    because the answer stopped in its middle. The first day is always listed, even when it alone passes the cap.
    """
    items, next_date = [], None
    for day, day_starts in itertools.groupby(starts, key=lambda start: start.astimezone(tz).date()):
        day_items = [dump_slot(start, start + duration) for start in day_starts]
        if items and len(items) + len(day_items) > MAX_SLOT_ITEMS:
            next_date = day
            break
        items.extend(day_items)
    return items, next_date


def require_slot_alignment(start, booking_type):
    """422 on ``start`` unless it falls on the type's slot grid: a whole minute, and a whole multiple of ``slot_duration``
    from the beginning of one of the working-day intervals of that weekday, in the type's own calendar time zone.

    The engine's slot search steps from each interval's start, so a start off the grid would create an uneven schedule that
    overlaps it; it is refused rather than truncated. A type with no slot duration, or a day the calendar does not work,
    accepts any start: the engine's own fit check refuses the booking then.
    """
    minutes = round(booking_type.slot_duration * 60)
    if minutes <= 0:
        return
    if start.second or start.microsecond:
        raise ApiError(422, 'invalid', 'must fall on a whole minute of this type', field='start')
    tz = _type_timezone(booking_type)
    local = pytz.UTC.localize(start).astimezone(tz).replace(tzinfo=None)
    minute_of_day = local.hour * 60 + local.minute
    starts = [
        round(attendance.hour_from * 60) for attendance in booking_type.resource_calendar_id.attendance_ids
        if attendance.dayofweek == str(local.weekday())
    ]
    if starts and not any(minute_of_day >= low and (minute_of_day - low) % minutes == 0 for low in starts):
        raise ApiError(422, 'invalid', 'must fall on a %d-minute slot of this type' % minutes, field='start')


def _type_timezone(booking_type):
    return pytz.timezone(booking_type.resource_calendar_id.tz or 'UTC')
