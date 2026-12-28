# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Appointments' contribution to the privacy hooks of liwan_customers: bookings, calendar events and attendees."""
import io
from datetime import datetime, timedelta

import openpyxl

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanAppointmentsCase
from odoo.addons.liwan_appointments.models.privacy_hooks import (
    ATTENDEE_KEY,
    BOOKING_KEY,
    MEETING_KEY,
    OWNER,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models import privacy_hooks as core_hooks

CUSTOMER_NAME = 'Khalid Alghamdi'
CUSTOMER_PHONE = '+966501239988'
CUSTOMER_EMAIL = 'khalid@example.test'
NATIONAL_ID = '1098765432'
NOTES_HTML = '<p>Requires ground floor access</p>'


@tagged('post_install', '-at_install', 'liwan')
class TestAppointmentsPrivacy(LiwanAppointmentsCase):
    """The privacy service called as an administrator holding system admin and appointments manager roles."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls._always_open(cls.booking_type, cls.combination)
        cls.admin = new_test_user(
            cls.env, login='appointments_privacy_admin', password='appointments_privacy_admin_pass_123',
            name='Appointments Privacy Admin', groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.admin, [
            {'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id},
            {'role_id': cls.env.ref('liwan_appointments.role_appointments_manager').id, 'company_id': cls.company.id},
        ])
        cls.customer = cls.env['liwan.customers.service']._liwan_create({
            'name': CUSTOMER_NAME, 'phone': CUSTOMER_PHONE, 'email': CUSTOMER_EMAIL, 'is_company': True,
        })
        cls.other_customer = cls.env['liwan.customers.service']._liwan_create({
            'name': 'Other Guest', 'phone': '+966509991122', 'email': 'other@example.test',
        })
        cls.visit_reason = cls.env['liwan.appointment.reason'].create({
            'company_id': cls.company.id, 'kind': 'visit', 'name': 'Follow-up',
        })
        base_start = (datetime.utcnow() + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
        Booking = cls.env['resource.booking'].with_context(mail_auto_subscribe_no_notify=True, no_mail_to_attendees=True)
        # 1. Scheduled booking with synced calendar.event, national ID, notes and portal access token.
        cls.scheduled = Booking.create({
            'type_id': cls.booking_type.id,
            'combination_id': cls.combination.id,
            'combination_auto_assign': False,
            'partner_ids': [(6, 0, cls.customer.ids)],
            'start': base_start,
            'name': f'{CUSTOMER_NAME} Consultation',
            'liwan_requester_national_id': NATIONAL_ID,
            'description': NOTES_HTML,
            'liwan_visit_reason_id': cls.visit_reason.id,
        })
        cls.scheduled._portal_ensure_token()
        # 2. Confirmed booking (scheduled + accepted attendee).
        cls.confirmed = Booking.create({
            'type_id': cls.booking_type.id,
            'combination_id': cls.combination.id,
            'combination_auto_assign': False,
            'partner_ids': [(6, 0, cls.customer.ids)],
            'start': base_start + timedelta(hours=2),
            'liwan_requester_national_id': NATIONAL_ID,
            'description': '<p>Confirmed notes</p>',
        })
        cls.confirmed.action_confirm()
        # 3. Pending booking (unscheduled, no calendar event).
        cls.pending = Booking.create({
            'type_id': cls.booking_type.id,
            'combination_id': cls.combination.id,
            'partner_ids': [(6, 0, cls.customer.ids)],
            'liwan_requester_national_id': NATIONAL_ID,
            'description': '<p>Pending notes</p>',
        })
        cls.pending._portal_ensure_token()
        # 4. Canceled booking (archived, no calendar event).
        cls.canceled = Booking.create({
            'type_id': cls.booking_type.id,
            'combination_id': cls.combination.id,
            'partner_ids': [(6, 0, cls.customer.ids)],
            'liwan_requester_national_id': NATIONAL_ID,
            'description': '<p>Canceled notes</p>',
        })
        cls.canceled.action_cancel()
        # 5. Another customer's booking: must remain untouched.
        cls.other_booking = Booking.create({
            'type_id': cls.booking_type.id,
            'combination_id': cls.combination.id,
            'combination_auto_assign': False,
            'partner_ids': [(6, 0, cls.other_customer.ids)],
            'start': base_start + timedelta(hours=4),
            'liwan_requester_national_id': '2000000001',
            'description': '<p>Keep me</p>',
        })

    @property
    def service(self):
        return self.env['liwan.customers.privacy.service'].with_user(self.admin)

    def plain_admin(self, login):
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id},
        ])
        return user

    def test_preview_is_complete_and_covers_bookings_events_and_attendees(self):
        preview = self.service._liwan_erase_preview(self.customer.id)
        self.assertEqual(preview['incomplete'], [])
        by_key = {item['key']: item for item in preview['items']}
        expected = {
            BOOKING_KEY: (OWNER, 'erase', 4, True),
            MEETING_KEY: (OWNER, 'erase', 2, True),
            ATTENDEE_KEY: (OWNER, 'erase', 2, True),
        }
        self.assertEqual(
            {key: (by_key[key]['owner'], by_key[key]['action'], by_key[key]['count'], by_key[key]['complete']) for key in expected},
            expected,
        )

    def test_export_includes_appointments_sheet_with_metadata(self):
        content, _filename, logged = self.service._liwan_export(self.customer.id, 'PDPL access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertIn('Appointments', workbook.sheetnames)
        rows = list(workbook['Appointments'].values)
        by_id = {row[0]: row for row in rows[1:]}
        self.assertEqual(set(by_id), {self.scheduled.id, self.confirmed.id, self.pending.id, self.canceled.id})
        row = by_id[self.scheduled.id]
        self.assertEqual(
            (row[1], row[2], row[3], row[4], row[10], row[11], row[12], row[13], row[14], row[15]),
            (self.scheduled.liwan_reference, self.customer.id, self.booking_type.name, 'scheduled',
             CUSTOMER_NAME, CUSTOMER_EMAIL, CUSTOMER_PHONE, NATIONAL_ID, 'Requires ground floor access', 'Follow-up'),
        )
        self.assertEqual(logged.counts[BOOKING_KEY], 4)

    def test_erase_clears_pii_refreshes_events_and_preserves_slot_integrity(self):
        scheduled_before = (
            self.scheduled.start, self.scheduled.stop, self.scheduled.combination_id,
            self.scheduled.type_id, self.scheduled.state, self.scheduled.liwan_reference,
        )
        confirmed_before = (
            self.confirmed.start, self.confirmed.stop, self.confirmed.combination_id,
            self.confirmed.state, self.confirmed.liwan_reference,
        )
        scheduled_meeting = self.scheduled.meeting_id
        confirmed_meeting = self.confirmed.meeting_id
        scheduled_meeting.write({'description': '<p>Personal meeting note</p>'})
        old_token = self.scheduled.access_token
        tracking_before = self.env['mail.tracking.value'].search_count([
            ('old_value_char', 'in', (CUSTOMER_NAME, NATIONAL_ID)),
        ])

        preview = self.service._liwan_erase_preview(self.customer.id)
        self.assertEqual(preview['incomplete'], [])
        logged, counts = self.service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'PDPL erasure')
        self.assertEqual((counts[BOOKING_KEY], counts[MEETING_KEY], counts[ATTENDEE_KEY]), (4, 2, 2))
        self.assertEqual(logged.counts[BOOKING_KEY], 4)

        self.env.invalidate_all()
        for booking in (self.scheduled, self.confirmed, self.pending, self.canceled):
            rec = booking.with_context(active_test=False)
            self.assertFalse(rec.name, rec.id)
            self.assertFalse(rec.liwan_requester_national_id, rec.id)
            self.assertFalse(rec.description, rec.id)
            self.assertFalse(rec.access_token, rec.id)
        # Slot, capacity and accounting facts are preserved intact.
        self.assertEqual(
            (self.scheduled.start, self.scheduled.stop, self.scheduled.combination_id,
             self.scheduled.type_id, self.scheduled.state, self.scheduled.liwan_reference),
            scheduled_before,
        )
        self.assertEqual(
            (self.confirmed.start, self.confirmed.stop, self.confirmed.combination_id,
             self.confirmed.state, self.confirmed.liwan_reference),
            confirmed_before,
        )
        self.assertEqual(self.canceled.with_context(active_test=False).state, 'canceled')
        # Synced calendar events and attendees no longer contain the customer's name or tokens.
        for meeting in (scheduled_meeting, confirmed_meeting):
            self.assertNotIn(CUSTOMER_NAME, meeting.name or '')
            self.assertIn(core_hooks.ERASED_NAME % self.customer.id, meeting.name)
            self.assertFalse(meeting.description)
            attendees = meeting.attendee_ids.filtered(lambda att: att.partner_id.id == self.customer.id)
            self.assertEqual(len(attendees), 1)
            self.assertEqual(attendees.common_name, core_hooks.ERASED_NAME % self.customer.id)
            self.assertFalse(attendees.access_token)
        # Revoked booking token can no longer open the public guest route.
        self.assertEqual(
            self.url_open(f'/api/v1/public/appointments/bookings/{self.scheduled.id}?access_token={old_token}').status_code,
            404,
        )
        # Other customer's booking is untouched.
        self.assertEqual(
            (self.other_booking.liwan_requester_national_id, self.other_booking.description),
            ('2000000001', '<p>Keep me</p>'),
        )
        # No tracking entry leaked the old values.
        self.assertEqual(
            self.env['mail.tracking.value'].search_count([('old_value_char', 'in', (CUSTOMER_NAME, NATIONAL_ID))]),
            tracking_before,
        )

    def test_caller_without_bookings_write_sees_incomplete_and_is_refused(self):
        plain = self.plain_admin('appointments_privacy_plain')
        service = self.env['liwan.customers.privacy.service'].with_user(plain)
        preview = service._liwan_erase_preview(self.customer.id)
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual((by_key[BOOKING_KEY]['complete'], by_key[BOOKING_KEY]['count']), (False, 0))
        self.assertIn(
            {'key': BOOKING_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}, preview['incomplete'],
        )
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.env.invalidate_all()
        self.assertEqual((self.customer.name, self.scheduled.liwan_requester_national_id), (CUSTOMER_NAME, NATIONAL_ID))
        content, _filename, logged = service._liwan_export(self.customer.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(workbook.sheetnames[0], 'Not included')
        self.assertIn((BOOKING_KEY, OWNER, 'caller_cannot_reach_all_records'), list(workbook['Not included'].values)[1:])
        self.assertIn(BOOKING_KEY, logged.counts['incomplete'])

    def test_assigned_viewer_without_write_capability_is_refused_before_any_write(self):
        viewer = self.plain_admin('appointments_privacy_viewer')
        assigned_combo = self._create_combination(self.company, 'Viewer Room', user=viewer)
        self.booking_type.combination_rel_ids = [(0, 0, {'combination_id': assigned_combo.id})]
        solo = self.env['liwan.customers.service']._liwan_create({
            'name': 'Solo Guest', 'phone': '+966504443322',
        })
        booking = self.env['resource.booking'].with_context(mail_auto_subscribe_no_notify=True).create({
            'type_id': self.booking_type.id,
            'combination_id': assigned_combo.id,
            'partner_ids': [(6, 0, solo.ids)],
            'liwan_requester_national_id': '1010101010',
        })
        service = self.env['liwan.customers.privacy.service'].with_user(viewer)
        preview = service._liwan_erase_preview(solo.id)
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(solo.id, preview['token'], 'Solo Guest', 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertIn(
            {'key': BOOKING_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'},
            caught.exception.details['incomplete'],
        )
        self.env.invalidate_all()
        self.assertEqual((solo.name, booking.liwan_requester_national_id), ('Solo Guest', '1010101010'))
        self.assertFalse(self.env['liwan.customers.privacy.request'].search([('partner_id', '=', solo.id)]))

    def test_non_booking_calendar_event_and_attendee_stay_unhandled_and_refuse_erase(self):
        """Partial coverage of ``calendar.event`` / ``calendar.attendee`` never silences non-booking meetings."""
        start = (datetime.utcnow() + timedelta(days=5)).replace(hour=9, minute=0, second=0, microsecond=0)
        self.env['calendar.event'].with_context(no_mail_to_attendees=True).create({
            'name': 'Non-booking client meeting',
            'start': start,
            'stop': start + timedelta(hours=1),
            'partner_ids': [Command.set(self.customer.ids)],
        })
        preview = self.service._liwan_erase_preview(self.customer.id)
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual((by_key['calendar.event']['action'], by_key['calendar.event']['complete']), ('unhandled', False))
        self.assertEqual(
            (by_key['calendar.attendee']['action'], by_key['calendar.attendee']['complete']), ('unhandled', False),
        )
        incomplete_keys = {(entry['key'], entry['reason']) for entry in preview['incomplete']}
        self.assertTrue({('calendar.event', 'application_has_no_hook'), ('calendar.attendee', 'application_has_no_hook')} <= incomplete_keys)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.env.invalidate_all()
        self.assertEqual(self.customer.name, CUSTOMER_NAME)

    def test_cross_company_manager_cannot_export_or_erase_bookings_in_other_company(self):
        """Holding ``appointments.bookings.write`` in Company A only neither leaks nor erases Branch B's bookings."""
        branch = self.env['res.company'].create({'name': 'Appointments Privacy Branch', 'parent_id': self.company.id})
        self.env['liwan.tenant.branch'].create({
            'branch_uid': f'privacy-apt-{branch.id}', 'company_id': branch.id, 'operation_id': 'privacy-test',
        })
        branch_type = self.env['resource.booking.type'].create({
            'name': 'Branch Consult', 'duration': 0.5, 'company_id': branch.id,
        })
        branch_combo = self._create_combination(branch, 'Branch Room')
        branch_type.combination_rel_ids = [(0, 0, {'combination_id': branch_combo.id})]
        branch_booking = self.env['resource.booking'].with_context(mail_auto_subscribe_no_notify=True).create({
            'type_id': branch_type.id, 'combination_id': branch_combo.id,
            'partner_ids': [Command.set(self.customer.ids)],
            'liwan_requester_national_id': '9999999999', 'description': '<p>Branch secret note</p>',
        })
        everywhere = self.company | branch
        scoped_admin = new_test_user(
            self.env, login='appointments_privacy_branch_admin', password='appointments_privacy_branch_admin_123',
            name='Company A Only Manager', groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set(everywhere.ids)],
        )
        # System admin in both companies, appointments manager in Company A ONLY.
        for company in everywhere:
            self.env['liwan.access.assignment'].create({
                'user_id': scoped_admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id,
                'company_id': company.id,
            })
        self.env['liwan.access.assignment'].create({
            'user_id': scoped_admin.id, 'role_id': self.env.ref('liwan_appointments.role_appointments_manager').id,
            'company_id': self.company.id,
        })
        gate = ((('customers.erase',), 'all'),)
        service = self.env['liwan.customers.privacy.service'].with_user(scoped_admin).with_context(
            allowed_company_ids=everywhere.ids, liwan_capability_scope=gate,
        )
        preview = service._liwan_erase_preview(self.customer.id)
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual((by_key[BOOKING_KEY]['complete'], by_key[BOOKING_KEY]['count']), (False, 4))
        content, _filename, logged = service._liwan_export(self.customer.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(workbook.sheetnames[0], 'Not included')
        exported_ids = {row[0] for row in list(workbook['Appointments'].values)[1:]}
        self.assertNotIn(branch_booking.id, exported_ids)
        self.assertIn(BOOKING_KEY, logged.counts['incomplete'])
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertEqual(branch_booking.liwan_requester_national_id, '9999999999')

    def test_assigned_reader_in_branch_exports_assigned_booking_and_hides_others(self):
        """Export matches ``_liwan_visible_count`` 1-to-1: an assigned reader in Branch B exports their own booking only."""
        branch = self.env['res.company'].create({'name': 'Appointments Assigned Branch', 'parent_id': self.company.id})
        self.env['liwan.tenant.branch'].create({
            'branch_uid': f'privacy-apt-assigned-{branch.id}', 'company_id': branch.id, 'operation_id': 'privacy-test',
        })
        everywhere = self.company | branch
        caller = new_test_user(
            self.env, login='appointments_privacy_assigned_branch',
            password='appointments_privacy_assigned_branch_123',
            name='Assigned Branch Reader', groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set(everywhere.ids)],
        )
        # System admin in both companies; manager in Company A; employee (bookings.read only) in Branch B.
        self.env['liwan.access.assignment'].create([
            {'user_id': caller.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id},
            {'user_id': caller.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': branch.id},
            {'user_id': caller.id, 'role_id': self.env.ref('liwan_appointments.role_appointments_manager').id, 'company_id': self.company.id},
            {'user_id': caller.id, 'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': branch.id},
        ])
        branch_type = self.env['resource.booking.type'].create({
            'name': 'Branch Assigned Type', 'duration': 0.5, 'company_id': branch.id,
        })
        assigned_combo = self._create_combination(branch, 'Caller Room', user=caller)
        other_combo = self._create_combination(branch, 'Other Staff Room', user=self.manager)
        branch_type.combination_rel_ids = [
            (0, 0, {'combination_id': assigned_combo.id}),
            (0, 0, {'combination_id': other_combo.id}),
        ]
        guest = self.env['liwan.customers.service']._liwan_create({'name': 'Branch Guest', 'phone': '+966507778899'})
        assigned_booking = self.env['resource.booking'].with_context(mail_auto_subscribe_no_notify=True).create({
            'type_id': branch_type.id, 'combination_id': assigned_combo.id,
            'partner_ids': [Command.set(guest.ids)],
        })
        gate = ((('customers.erase',), 'all'),)
        service = self.env['liwan.customers.privacy.service'].with_user(caller).with_context(
            allowed_company_ids=everywhere.ids, liwan_capability_scope=gate,
        )
        # With only the assigned booking in Branch B, preview is complete and export includes it.
        preview = service._liwan_erase_preview(guest.id)
        by_key = {item['key']: item for item in preview['items']}
        self.assertEqual((by_key[BOOKING_KEY]['count'], by_key[BOOKING_KEY]['complete']), (1, True))
        content, _filename, logged = service._liwan_export(guest.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        # A sealing application adds the sheet to every export, with its one fixed row and nothing else.
        if self.env['liwan.customers.privacy.hooks']._liwan_subject_sealed():
            key = core_hooks.RECORDS_KEPT_BY_LAW
            self.assertEqual(list(workbook['Not included'].values), [('key', 'owner', 'reason'), (key, core_hooks.CORE_OWNER, key)])
        else:
            self.assertNotEqual(workbook.sheetnames[0], 'Not included')
        self.assertEqual({row[0] for row in list(workbook['Appointments'].values)[1:]}, {assigned_booking.id})
        self.assertEqual(logged.counts[BOOKING_KEY], 1)
        # Adding an unassigned/other-staff booking in Branch B keeps it hidden from export and marks preview incomplete.
        other_booking = self.env['resource.booking'].with_context(mail_auto_subscribe_no_notify=True).create({
            'type_id': branch_type.id, 'combination_id': other_combo.id,
            'partner_ids': [Command.set(guest.ids)],
        })
        content2, _filename2, logged2 = service._liwan_export(guest.id, 'Access request 2')
        workbook2 = openpyxl.load_workbook(io.BytesIO(content2))
        self.assertEqual(workbook2.sheetnames[0], 'Not included')
        exported_ids = {row[0] for row in list(workbook2['Appointments'].values)[1:]}
        self.assertEqual(exported_ids, {assigned_booking.id})
        self.assertNotIn(other_booking.id, exported_ids)
        self.assertIn(BOOKING_KEY, logged2.counts['incomplete'])

    def test_erase_resets_meeting_description_to_generic_advice_even_when_advice_is_set(self):
        """Personal notes added to a booking event's description are wiped even when ``requester_advice`` is configured."""
        self.booking_type.write({'requester_advice': 'Please arrive 10 minutes early.'})
        meeting = self.scheduled.meeting_id
        meeting.write({'description': '<p>Please arrive 10 minutes early. VIP notes for Khalid Alghamdi</p>'})
        preview = self.service._liwan_erase_preview(self.customer.id)
        self.service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'PDPL erasure')
        self.env.invalidate_all()
        self.assertEqual(meeting.description, '<p>Please arrive 10 minutes early.</p>')
        self.assertNotIn(CUSTOMER_NAME, meeting.description)

    def test_private_booking_calendar_event_refuses_erase_before_any_write(self):
        """A private ``calendar.event`` owned by another user refuses with 409 ``erase_incomplete`` before any write."""
        self.scheduled.meeting_id.write({'user_id': self.manager.id, 'privacy': 'private'})
        preview = self.service._liwan_erase_preview(self.customer.id)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_erase(self.customer.id, preview['token'], CUSTOMER_NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertTrue(
            {MEETING_KEY, ATTENDEE_KEY} & {entry['key'] for entry in caught.exception.details['incomplete']},
        )
        self.env.invalidate_all()
        self.assertEqual((self.customer.name, self.scheduled.liwan_requester_national_id), (CUSTOMER_NAME, NATIONAL_ID))
        self.assertFalse(self.env['liwan.customers.privacy.request'].search([('partner_id', '=', self.customer.id)]))
