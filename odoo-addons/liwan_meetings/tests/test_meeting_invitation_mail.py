# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import LiwanMeetingEngineCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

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

    def test_the_ics_carries_the_online_link(self):
        self._schedule()
        row = self._liwan_rows()[:1]
        self.assertIn(b'https://meet.example.com/x', row.attachment_ids.raw)

    def test_feature_off_sends_nothing(self):
        before = self._liwan_rows()
        feature = 'odoo.addons.liwan_platform.models.entitlement_service.LiwanEntitlementService._liwan_feature_write'
        with patch(feature, return_value=False):
            self._schedule()
        self.assertEqual(self._liwan_rows(), before)

    def test_an_attendee_added_later_gets_the_invitation(self):
        meeting = self._schedule()
        self.outsider.partner_id.email = 'late@example.com'
        before = self._liwan_rows()
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting.with_user(self.organizer).write({'attendee_ids': [(4, self.outsider.id)]})
        self.assertEqual((self._liwan_rows() - before).mapped('email_to'), ['late@example.com'])

    def test_the_time_is_shown_in_the_recipients_timezone(self):
        self.attendee.tz = 'Asia/Tokyo'
        self.secretary.tz = 'Asia/Riyadh'
        meeting = self._schedule()
        start = meeting.calendar_event_id.start
        rows = {row.email_to: row for row in self._liwan_rows().filtered(lambda row: row.res_id == meeting.id)}
        tokyo = (start + timedelta(hours=9)).strftime('%Y-%m-%d %H:%M')
        riyadh = (start + timedelta(hours=3)).strftime('%Y-%m-%d %H:%M')
        self.assertIn(f'{tokyo} - ', rows['attendee@example.com'].body_html)
        self.assertIn('(JST)', rows['attendee@example.com'].body_html)
        self.assertIn(f'{riyadh} - ', rows['secretary@example.com'].body_html)

    def test_update_skips_the_organizer_and_the_acting_user(self):
        self.manager.partner_id.email = 'manager@example.com'
        meeting = self._schedule(attendee_ids=[(6, 0, [self.attendee.id, self.manager.id])])
        start = meeting.start_datetime + timedelta(days=1)
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting.with_user(self.manager).write({'start_datetime': start, 'end_datetime': start + timedelta(hours=1)})
        updates = self.env['mail.mail'].sudo().search([('liwan_kind', '=', 'meetings.update')])
        recipients = updates.mapped('email_to')
        self.assertIn('attendee@example.com', recipients)
        self.assertNotIn('organizer@example.com', recipients)
        self.assertNotIn('manager@example.com', recipients)

    def test_a_series_sends_one_invitation_even_when_its_first_meeting_has_started(self):
        series = self.env['liwan.meeting.series'].with_user(self.organizer).create({
            'name': 'Weekly ops', 'recurrence': 'weekly', 'until_count': 3, 'organizer_id': self.organizer.id,
            'attendee_ids': [(6, 0, [self.attendee.id])], 'meeting_url': 'https://meet.example.com/s',
        })
        start = fields.Datetime.now() - timedelta(days=1)
        before = self._liwan_rows()
        with patch(SENDER, return_value='no-reply@example.com'):
            series.action_generate_occurrences(start, start + timedelta(hours=1))
        rows = self._liwan_rows() - before
        self.assertEqual(rows.mapped('email_to'), ['attendee@example.com'])
        self.assertEqual((rows.model, rows.res_id), ('liwan.meeting.series', series.id))
        self.assertIn(f'/meetings/series/{series.id}', rows.body_html)
        self.assertIn(b'RRULE', rows.attachment_ids.raw)

    def _generated_series(self):
        series = self.env['liwan.meeting.series'].with_user(self.organizer).create({
            'name': 'Weekly ops', 'recurrence': 'weekly', 'until_count': 3, 'organizer_id': self.organizer.id,
            'attendee_ids': [(6, 0, [self.attendee.id])],
        })
        start = fields.Datetime.now() + timedelta(days=2)
        with patch(SENDER, return_value='no-reply@example.com'):
            return series, series.action_generate_occurrences(start, start + timedelta(hours=1))

    def test_an_occurrence_invitation_has_no_recurrence_rule(self):
        _series, meetings = self._generated_series()
        self.outsider.partner_id.email = 'late@example.com'
        before = self._liwan_rows()
        with patch(SENDER, return_value='no-reply@example.com'):
            meetings[1].with_user(self.organizer).write({'attendee_ids': [(4, self.outsider.id)]})
        row = self._liwan_rows() - before
        self.assertEqual(row.mapped('email_to'), ['late@example.com'])
        self.assertIn(b'BEGIN:VEVENT', row.attachment_ids.raw)
        self.assertNotIn(b'RRULE', row.attachment_ids.raw)

    def test_editing_a_past_series_occurrence_sends_nothing(self):
        _series, meetings = self._generated_series()
        meeting = meetings[0]
        past = fields.Datetime.now() - timedelta(days=1)
        meeting.calendar_event_id.sudo().with_context(no_mail_to_attendees=True, dont_notify=True).write(
            {'start': past, 'stop': past + timedelta(hours=1)},
        )
        self.outsider.partner_id.email = 'late@example.com'
        before = self.env['mail.mail'].sudo().search([('liwan_kind', 'like', 'meetings.')])
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting.with_user(self.organizer).write({'attendee_ids': [(4, self.outsider.id)]})
        self.assertEqual(self.env['mail.mail'].sudo().search([('liwan_kind', 'like', 'meetings.')]), before)

    def test_a_branch_administrator_mails_no_team_account_they_cannot_read(self):
        operator = self.env['liwan.tenant.profile'].with_context(**{OPERATOR_CONTEXT: True})
        team = operator._liwan_ensure_support_account('Mail team', 'mail_team@vendor.example')
        # The account has no address of its own; the filter must not count on that.
        team.partner_id.email = 'mail_team@vendor.example'
        branch = self.env['res.company'].create({'name': 'Mail branch', 'parent_id': self.company.id})
        admin = self._user('engine_branch_admin', [], company=branch)
        self.env['liwan.access.assignment'].create({
            'user_id': admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': branch.id,
        })
        meeting = self._schedule()
        invitation = self.env['liwan.meeting.invitation'].with_user(admin).with_company(branch)
        partners = (team | self.attendee).partner_id.with_env(invitation.env)
        self.assertFalse(team.with_env(invitation.env).has_access('read'))
        with patch(SENDER, return_value='no-reply@example.com'):
            rows = invitation._liwan_send(
                meeting.with_env(invitation.env).sudo(), meeting.calendar_event_id.with_env(invitation.env).sudo(), partners,
                'meetings.invitation',
            )
        self.assertEqual(rows.sudo().mapped('email_to'), ['attendee@example.com'])

    def test_no_invitation_mail_for_vendor_support(self):
        support = self._user('engine_support', [], groups='liwan_core.group_vendor_support')
        support.partner_id.email = 'support@vendor.example'
        meeting = self._schedule(attendee_ids=[(6, 0, (self.attendee | support).ids)])
        self.assertIn(support.partner_id, meeting.calendar_event_id.partner_ids)
        start = meeting.start_datetime + timedelta(days=1)
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting.with_user(self.organizer).write({'start_datetime': start, 'end_datetime': start + timedelta(hours=1)})
        rows = self.env['mail.mail'].sudo().search([('model', '=', meeting._name), ('res_id', '=', meeting.id)])
        self.assertEqual(sorted((row.liwan_kind, row.email_to) for row in rows), [
            (kind, address) for kind in ('meetings.invitation', 'meetings.update')
            for address in ('attendee@example.com', 'secretary@example.com')
        ])
        # Archived support, and support as the only recipient: nothing is queued and nothing fails.
        support.active = False
        with patch(SENDER, return_value='no-reply@example.com'):
            self.assertFalse(self.env['liwan.meeting.invitation']._liwan_send(
                meeting, meeting.calendar_event_id, support.partner_id, 'meetings.invitation',
            ))
