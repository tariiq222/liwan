# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import UTC, datetime, timedelta

from odoo.tests import new_test_user, tagged

from .common import LiwanAppointmentsCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

BOOKINGS = '/api/v1/appointments/bookings'
SUPPORT = 'appointments_support'


@tagged('post_install', '-at_install', 'liwan')
class TestSupportOrganizer(LiwanAppointmentsCase):
    """Whoever creates a booking is its organizer, whom the engine subscribes once someone gives it a time."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': True,
        })
        cls.support = new_test_user(
            cls.env, login=SUPPORT, password='%s_pass_123' % SUPPORT, groups='base.group_user,liwan_core.group_vendor_support',
        )

    def _sign_in(self, user):
        self.authenticate(user.login, '%s_pass_123' % user.login)

    def _pending(self, organizer):
        self._sign_in(organizer)
        created = self.api('POST', BOOKINGS, json={
            'type_id': self.booking_type.id, 'requester': {'name': 'Sara Ali', 'phone': '+966500000001'}, 'create_new': True,
        })
        self.assertEqual((created.status_code, created.json()['start']), (200, None), created.text)
        booking = self.env['resource.booking'].browse(created.json()['id'])
        self.assertEqual(booking.user_id, organizer)
        return booking

    def _schedule_as_guest(self, booking):
        booking._portal_ensure_token()
        self.env.flush_all()
        self.authenticate(None, None)
        path = '/api/v1/public/appointments/bookings/%d' % booking.id
        today = datetime.now(UTC).date()
        slots = self.api('GET', '%s/slots?access_token=%s&from=%s&to=%s' % (
            path, booking.access_token, today + timedelta(days=2), today + timedelta(days=9),
        ))
        return self.api('POST', path + '/schedule', json={
            'access_token': booking.access_token, 'start': slots.json()['items'][0]['start'],
        })

    def _schedule_as_staff(self, booking):
        self._sign_in(self.booker)
        today = datetime.now(UTC).date()
        slots = self.api('GET', '/api/v1/appointments/types/%d/slots?from=%s&to=%s' % (
            self.booking_type.id, today + timedelta(days=2), today + timedelta(days=9),
        ))
        return self.api('POST', '%s/%d/schedule' % (BOOKINGS, booking.id), json={'start': slots.json()['items'][0]['start']})

    def test_support_follows_no_meeting_of_a_booking_it_created(self):
        for organizer, follows in ((self.support, False), (self.manager, True)):
            for schedule in (self._schedule_as_guest, self._schedule_as_staff):
                with self.subTest(organizer=organizer.login, by=schedule.__name__):
                    booking = self._pending(organizer)
                    scheduled = schedule(booking)
                    self.assertEqual(scheduled.status_code, 200, scheduled.text)
                    self.env.invalidate_all()
                    meeting = booking.meeting_id
                    self.assertEqual(meeting.user_id, organizer)
                    self.assertEqual(organizer.partner_id in meeting.message_partner_ids, follows)
                    self.assertEqual(organizer.partner_id in booking.message_partner_ids, follows)
