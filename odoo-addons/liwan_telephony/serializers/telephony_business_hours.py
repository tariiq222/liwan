# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .telephony_destination import dump_destination
from odoo.addons.liwan_telephony.models.telephony_business_hours import default_timezone


def dump_business_hours(hours):
    if not hours:
        return {'timezone': default_timezone(hours.env), 'weekly': [], 'exceptions': [], 'closedDestination': None}
    return {
        'timezone': hours.timezone,
        'weekly': [{'day': row.day, 'startMinute': row.start_minute, 'endMinute': row.end_minute} for row in hours.weekly_ids],
        'exceptions': [{'date': row.date.isoformat(), 'windows': [{'startMinute': window.start_minute, 'endMinute': window.end_minute} for window in row.window_ids]} for row in hours.exception_ids],
        'closedDestination': dump_destination(hours.closed_type, extension=hours.closed_extension_id, queue=hours.closed_queue_id, announcement=hours.closed_announcement) if hours.closed_type else None,
    }
