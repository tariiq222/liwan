# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import LiwanMeetingEngineCase

SENDER = 'odoo.addons.liwan_notify.models.mail_send.LiwanMailSend._liwan_sender'


@tagged('post_install', '-at_install', 'liwan')
class TestMeetingInvitationMail(LiwanMeetingEngineCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.attendee.partner_id.email = 'attendee@example.com'
        cls.secretary.partner_id.email = 'secretary@example.com'
        cls.organizer.partner_id.email = 'organizer@example.com'

    def _schedule(self, **extra):
        start = fields.Datetime.now() + timedelta(days=2)
        # A complete schedule links the calendar event when the meeting is created.
        with patch(SENDER, return_value='no-reply@example.com'):
            return self._create_meeting(
                start_datetime=start, end_datetime=start + timedelta(hours=1), location='Room 1',
                meeting_url='https://meet.example.com/x', **extra,
            )

    def _liwan_rows(self):
        return self.env['mail.mail'].sudo().search([('liwan_kind', '=', 'meetings.invitation')])

    def test_invitation_goes_through_the_tenant_mail_contract(self):
        before = self._liwan_rows()
        meeting = self._schedule()
        rows = self._liwan_rows() - before
        self.assertEqual(sorted(rows.mapped('email_to')), ['attendee@example.com', 'secretary@example.com'])
        for row in rows:
            self.assertEqual(row.model, 'liwan.meeting.minute')
            self.assertEqual(row.res_id, meeting.id)
            self.assertEqual([a.name for a in row.attachment_ids], ['invitation.ics'])
            self.assertIn(f'/meetings/{meeting.id}', row.body_html)
            self.assertIn('Room 1', row.body_html)
            self.assertIn('https://meet.example.com/x', row.body_html)
            self.assertLess(row.body_html.index('dir="rtl"'), row.body_html.index('dir="ltr"'))
            self.assertNotIn('odoo', f'{row.subject} {row.body_html}'.lower())
        stock = self.env['mail.mail'].sudo().search([('liwan_kind', '=', False), ('model', '=', 'calendar.event')])
        self.assertFalse(stock.filtered(lambda mail: mail.res_id == meeting.calendar_event_id.id))

    def test_the_organizer_is_not_mailed(self):
        self._schedule()
        self.assertNotIn('organizer@example.com', self._liwan_rows().mapped('email_to'))

    def test_a_moved_meeting_sends_an_update_to_existing_participants(self):
        meeting = self._schedule()
        start = meeting.start_datetime + timedelta(days=1)
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting.with_user(self.organizer).write({'start_datetime': start, 'end_datetime': start + timedelta(hours=1)})
        updates = self.env['mail.mail'].sudo().search([('liwan_kind', '=', 'meetings.update')])
        self.assertEqual(sorted(updates.mapped('email_to')), ['attendee@example.com', 'secretary@example.com'])

    def test_no_sender_or_no_valid_address_skips_without_failing(self):
        self.attendee.partner_id.email = 'not an address'
        before = self._liwan_rows()
        with patch(SENDER, return_value=None):
            start = fields.Datetime.now() + timedelta(days=2)
            meeting = self._create_meeting(start_datetime=start, end_datetime=start + timedelta(hours=1))
        self.assertTrue(meeting.calendar_event_id)
        self.assertEqual(self._liwan_rows(), before)
        with patch(SENDER, return_value='no-reply@example.com'):
            self.env['liwan.meeting.invitation']._liwan_send(
                meeting, meeting.calendar_event_id, self.attendee.partner_id, 'meetings.invitation',
            )
        self.assertNotIn('not an address', self._liwan_rows().mapped('email_to'))
