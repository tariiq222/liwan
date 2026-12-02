# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Wire shapes and request parsing of the invited requester's public routes.

The requester sees only their own booking: the requester's own name, phone and email (the company's
field policies decide which are shown), the type, the time and the company's display name. Never other
bookings, resource users, notes, the national id or any partner id.
"""
from datetime import UTC

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_appointments.serializers.appointment_booking import (
    MINUTES_PER_HOUR,
    parse_start,
    timestamp,
    within_deadline,
)
from odoo.addons.liwan_appointments.serializers.appointment_slot import (
    last_bookable_date,
    type_today,
)


def reject_unknown_fields(names, allowed):
    """422 ``unknown_field`` naming the first of ``names`` that is not in ``allowed``."""
    unknown = sorted(set(names) - set(allowed))
    if unknown:
        raise ApiError(422, 'unknown_field', 'field %r is not accepted' % unknown[0], field=unknown[0])


def parse_guest_start(payload, settings, now):
    """The ``start`` of a schedule body (after ``reject_unknown_fields``) as a naive UTC datetime."""
    if 'start' not in payload:
        raise ApiError(422, 'invalid', 'field is required', field='start')
    return parse_start(payload['start'], settings, now)


def parse_guest_cancel(payload, settings):
    """The ``reason_id`` of a cancel body (after ``reject_unknown_fields``) as an id or None.

    The company's ``cancel_reason_required`` binds this route too: with it on, a cancel that names no reason is refused.
    """
    reason_id = payload.get('reason_id')
    if reason_id is None:
        if settings['cancel_reason_required']:
            raise ApiError(422, 'invalid', 'field is required', field='reason_id')
        return {'reason_id': None}
    return {'reason_id': parse_positive_int(reason_id, 'reason_id')}


def is_modifiable(booking, now):
    """Whether the requester may still change the booking: no manager bypass applies to them."""
    return not booking.meeting_id or within_deadline(booking, now)


def awaits_confirmation(booking):
    """Whether the scheduled booking waits for the requester's confirmation. A booking that scheduling already
    confirms does not, whatever the company setting says: a booking held by an online order is confirmed on schedule
    and the engine then holds it until its order is paid."""
    return booking.state == 'scheduled' and not booking._liwan_confirms_on_schedule()


def dump_guest_booking(booking, settings, cancel_reasons, now):
    """The requester's view of the booking; ``booking`` is elevated, so everything shown is listed here.

    ``now`` is a naive UTC datetime. ``first_bookable_date`` and ``last_bookable_date`` are the calendar days of the
    type that a slots request may name, and ``awaits_confirmation`` whether the page should offer the confirm action.
    ``cancel_reasons`` is the company's active cancel-reason list (``{id, name}``), shown while the company requires one
    and empty otherwise; ``cancel_reason_required`` says whether a cancel must name one of them.
    """
    requester = booking.partner_ids[:1]
    aware_now = now.replace(tzinfo=UTC)
    requires_reason = bool(settings['cancel_reason_required'])
    booking_type = booking.type_id
    company = booking_type.company_id
    return {
        'id': booking.id,
        'reference': booking.liwan_reference or None,
        'state': booking.state,
        'type_name': booking_type.name,
        'duration_minutes': round(booking.duration * MINUTES_PER_HOUR),
        'location': booking.location or None,
        'videocall_location': booking_type.videocall_location or None,
        'timezone': booking_type.resource_calendar_id.tz or company.partner_id.tz or 'Asia/Riyadh',
        'start': timestamp(booking.start),
        'stop': timestamp(booking.stop),
        'is_modifiable': is_modifiable(booking, now),
        'first_bookable_date': type_today(booking_type, aware_now).isoformat(),
        'last_bookable_date': last_bookable_date(booking_type, settings, aware_now).isoformat(),
        'awaits_confirmation': awaits_confirmation(booking),
        'company_name': company.name,
        'company_contact': {
            'phone': company.phone or None,
            'email': company.email or None,
        },
        'cancel_reason_required': requires_reason,
        'cancel_reasons': cancel_reasons if requires_reason else [],
        'requester': {
            'name': requester.name or '',
            'phone': (requester.phone or None) if settings['phone_field'] != 'hidden' else None,
            'email': (requester.email or None) if settings['email_field'] != 'hidden' else None,
        },
    }
