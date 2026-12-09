# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError
from odoo.tools import html2plaintext

from .access_service import BOOKINGS_WRITE
from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    refuse_incomplete,
)

OWNER = 'liwan_appointments'
BOOKING_KEY = 'appointment_bookings'
MEETING_KEY = 'appointment_meetings'
ATTENDEE_KEY = 'appointment_attendees'
# Personal fields copied onto a booking that an erase clears while keeping slot, resource, state and order accounting.
BOOKING_PERSONAL_FIELDS = ('name', 'liwan_requester_national_id', 'description', 'access_token')
EXPORT_HEADER = (
    'id', 'reference', 'customer_id', 'type', 'state', 'attendance', 'walk_in', 'start', 'stop',
    'duration_hours', 'requester_name', 'requester_email', 'requester_phone', 'national_id', 'notes',
    'visit_reason', 'cancel_reason',
)


def booking_domain(partners):
    """The bookings whose attendees include any of ``partners``."""
    return [('partner_ids', 'in', partners.ids)]


def meeting_domain(partners):
    """The calendar events linked to ``partners``' bookings."""
    return [('resource_booking_ids.partner_ids', 'in', partners.ids)]


def attendee_domain(partners):
    """The calendar attendee rows for ``partners`` on booking events."""
    return [('partner_id', 'in', partners.ids), ('event_id.resource_booking_ids', '!=', False)]


class LiwanAppointmentsPrivacyHooks(models.AbstractModel):
    """What Appointments holds about a customer: bookings, their synced calendar events and attendee rows.

    Erasing clears booking-level personal data (``name``, ``liwan_requester_national_id``, ``description``,
    ``access_token``) and attendee invitation tokens, and resyncs scheduled calendar event titles to the anonymised
    customer placeholder while preserving slot times, resource combinations, attendance states, references and online
    order links.

    Reads and writes run as the caller. A caller without ``appointments.bookings.write`` misses other users' bookings
    under the view rule (making ``appointment_bookings`` incomplete) and is refused with 409 ``erase_incomplete`` before
    any hook writes when they cannot write a booking's company.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {
            **super()._liwan_subject_coverage(),
            BOOKING_KEY: ('resource.booking', booking_domain),
            MEETING_KEY: ('calendar.event', meeting_domain),
            ATTENDEE_KEY: ('calendar.attendee', attendee_domain),
        }

    @api.model
    def _liwan_appointments_search(self, model_name, domain):
        """The records of ``model_name`` matching ``domain`` as the caller (archived included); none without an ACL."""
        try:
            return self.env[model_name].with_context(active_test=False).search(domain)
        except AccessError:
            return self.env[model_name]

    @api.model
    def _liwan_appointments_subject(self, partners):
        bookings = self._liwan_appointments_search('resource.booking', booking_domain(partners))
        meetings = self._liwan_appointments_search('calendar.event', meeting_domain(partners))
        attendees = self._liwan_appointments_search('calendar.attendee', attendee_domain(partners))
        return {BOOKING_KEY: bookings, MEETING_KEY: meetings, ATTENDEE_KEY: attendees}

    @api.model
    def _liwan_subject_export(self, partners):
        service = self.env['liwan.access.service']
        bookings = self._liwan_appointments_search('resource.booking', booking_domain(partners)).filtered(
            lambda booking: service._liwan_has_capability(
                self.env.user, BOOKINGS_WRITE, company=booking.type_id.company_id,
            ),
        )
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': BOOKING_KEY, 'title': 'Appointments', 'header': list(EXPORT_HEADER),
                'rows': [
                    [
                        booking.id, booking.liwan_reference or None, booking.partner_id.id or None,
                        booking.type_id.name, booking.state, booking.liwan_attendance or None,
                        booking.liwan_walk_in, booking.start, booking.stop, booking.duration,
                        booking.partner_id.name or None, booking.partner_id.email or None,
                        booking.partner_id.phone or None, booking.liwan_requester_national_id or None,
                        (html2plaintext(booking.description).strip() or None) if booking.description else None,
                        booking.liwan_visit_reason_id.name or None, booking.liwan_cancel_reason_id.name or None,
                    ]
                    for booking in bookings
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        subject = self._liwan_appointments_subject(partners)
        return [
            *super()._liwan_subject_erase_preview(partners),
            *(
                {'key': key, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(subject[key])}
                for key in (BOOKING_KEY, MEETING_KEY, ATTENDEE_KEY)
            ),
        ]

    @api.model
    def _liwan_subject_erase(self, partners):
        subject = self._liwan_appointments_subject(partners)
        bookings = subject[BOOKING_KEY]
        meetings = subject[MEETING_KEY]
        attendees = subject[ATTENDEE_KEY]
        service = self.env['liwan.access.service']
        incomplete = []
        if bookings and (
            not all(
                service._liwan_has_capability(self.env.user, BOOKINGS_WRITE, company=company)
                for company in bookings.mapped('type_id.company_id')
            )
            or not bookings.has_access('write')
        ):
            incomplete.append({'key': BOOKING_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'})
        if meetings and not meetings.has_access('write'):
            incomplete.append({'key': MEETING_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'})
        if attendees and (not attendees.has_access('write') or not attendees.event_id.has_access('write')):
            incomplete.append({'key': ATTENDEE_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'})
        if incomplete:
            # Before the writes of any other hook: a refusal leaves nothing changed.
            refuse_incomplete(incomplete)
        counts = super()._liwan_subject_erase(partners)
        quiet = {
            'active_test': False, 'tracking_disable': True,
            'no_mail_to_attendees': True, 'mail_auto_subscribe_no_notify': True,
        }
        # super() already anonymised and archived the parties. Passing ``syncing_booking_ids`` skips ``_sync_meeting``,
        # which would otherwise rewrite ``meeting.partner_ids`` and recompute a confirmed booking's state while its
        # partner is archived; we then refresh each calendar event's title and description directly without touching
        # slot times, attendees or booking state.
        bookings.with_context(**quiet, syncing_booking_ids=bookings.ids).write(
            dict.fromkeys(BOOKING_PERSONAL_FIELDS, False),
        )
        for event in meetings.with_context(**quiet):
            booking = event.resource_booking_ids[:1]
            vals = {'description': (booking.type_id.requester_advice or False) if booking else False}
            if booking and booking.partner_ids:
                vals['name'] = booking._get_name_formatted(booking.partner_ids[:1], booking.type_id)
            event.write(vals)
        attendees.with_context(**quiet).write({'access_token': False})
        return {**counts, **{key: len(records) for key, records in subject.items()}}
