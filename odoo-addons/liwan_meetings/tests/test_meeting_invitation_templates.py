# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message template registration and email rendering for Meetings invitations and updates."""
from datetime import timedelta
from unittest.mock import patch

from markupsafe import Markup

from odoo import fields
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanMeetingEngineCase
from odoo.addons.liwan_meetings.models.meeting_invitation import (
    MAIL_KIND_INVITATION,
    MAIL_KIND_UPDATE,
)

SENDER = 'odoo.addons.liwan_notify.models.mail_send.LiwanMailSend._liwan_sender'
DESCRIPTOR_KEYS = frozenset({
    'key', 'owner', 'app', 'feature_key', 'channels', 'auto_channels',
    'title_ar', 'title_en', 'description_ar', 'description_en', 'variables',
    'default_subject_ar', 'default_subject_en',
    'default_body_ar', 'default_body_en',
    'default_sms_ar', 'default_sms_en',
})
VARIABLE_KEYS = frozenset({'key', 'label_ar', 'label_en', 'sample_ar', 'sample_en'})


@tagged('post_install', '-at_install', 'liwan')
class TestMeetingInvitationTemplates(LiwanMeetingEngineCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.attendee.partner_id.email = 'attendee@example.com'
        cls.secretary.partner_id.email = 'secretary@example.com'
        cls.organizer.partner_id.email = 'organizer@example.com'

    def _schedule(self, offset_days=2, **extra):
        start = fields.Datetime.now() + timedelta(days=offset_days)
        with patch(SENDER, return_value='no-reply@example.com'):
            return self._create_meeting(
                start_datetime=start,
                end_datetime=start + timedelta(hours=1),
                location='Room 1',
                meeting_url='https://meet.example.com/x',
                **extra,
            )

    def _rows(self, kind, meeting=None):
        domain = [('liwan_kind', '=', kind)]
        if meeting:
            domain.extend([('model', '=', meeting._name), ('res_id', '=', meeting.id)])
        return self.env['mail.mail'].search(domain)

    def test_meeting_templates_are_registered_with_expected_descriptors(self):
        descriptors = {
            item['key']: item
            for item in self.env['liwan.message.template.registry']._liwan_message_templates()
        }
        for key in (MAIL_KIND_INVITATION, MAIL_KIND_UPDATE):
            with self.subTest(key=key):
                self.assertIn(key, descriptors)
                item = descriptors[key]
                self.assertEqual(set(item), DESCRIPTOR_KEYS)
                self.assertEqual(item['owner'], 'liwan_meetings')
                self.assertEqual(item['app'], 'meetings')
                self.assertEqual(item['feature_key'], 'meetings.enabled')
                self.assertEqual(item['channels'], ('email', 'sms'))
                self.assertEqual(item['auto_channels'], ('email',))
                self.assertEqual(
                    tuple(var['key'] for var in item['variables']),
                    ('name', 'organizer', 'when'),
                )
                for var in item['variables']:
                    self.assertEqual(set(var), VARIABLE_KEYS)

    def test_customized_invitation_renders_per_recipient_timezone_and_falls_back(self):
        self.attendee.tz = 'Asia/Tokyo'
        self.secretary.tz = 'Asia/Riyadh'
        template = self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': MAIL_KIND_INVITATION,
            'subject_ar': 'دعوة خاصة: {{name}}',
            'subject_en': 'Custom invite: {{name}}',
            'body_ar': 'أرسل {{organizer}} دعوة إلى {{name}} ({{when}}).',
            'body_en': '{{organizer}} invited you to {{name}} at {{when}}.',
            'revision': 1,
        })
        meeting = self._schedule(name='Board <script>x</script>')
        rows = {row.email_to: row for row in self._rows(MAIL_KIND_INVITATION, meeting)}
        self.assertEqual(sorted(rows), ['attendee@example.com', 'secretary@example.com'])
        start = meeting.calendar_event_id.start
        tokyo = (start + timedelta(hours=9)).strftime('%Y-%m-%d %H:%M')
        riyadh = (start + timedelta(hours=3)).strftime('%Y-%m-%d %H:%M')

        for email, expected_time, tz_marker in (
            ('attendee@example.com', tokyo, '(JST)'),
            ('secretary@example.com', riyadh, ''),
        ):
            row = rows[email]
            body = str(row.body_html)
            self.assertIn('دعوة خاصة: Board <script>x</script>', row.subject)
            self.assertIn('Custom invite: Board <script>x</script>', row.subject)
            self.assertIn(f'invited you to Board &lt;script&gt;x&lt;/script&gt; at {expected_time}', body)
            if tz_marker:
                self.assertIn(tz_marker, body)
            self.assertNotIn('<script>x</script>', body)
            self.assertIn('<div dir="rtl">', body)
            self.assertIn('<div dir="ltr">', body)
            self.assertIn('<hr/>', body)
            self.assertNotIn('<p><p>', body)
            self.assertIn('Room 1', body)
            self.assertIn('https://meet.example.com/x', body)
            self.assertIn(f'/meetings/{meeting.id}', body)
            self.assertEqual([att.name for att in row.attachment_ids], ['invitation.ics'])

        template.unlink()
        # A template owned by another company must not affect self.company.
        self.env['liwan.message.template'].create({
            'company_id': self.company_other.id,
            'template_key': MAIL_KIND_INVITATION,
            'subject_ar': 'شركة أخرى: {{name}}',
            'subject_en': 'Other co: {{name}}',
            'body_ar': 'نص شركة أخرى.',
            'body_en': 'Other company body.',
            'revision': 1,
        })
        default_meeting = self._schedule(name='Plain Sync', offset_days=5)
        default_rows = self._rows(MAIL_KIND_INVITATION, default_meeting)
        self.assertEqual(len(default_rows), 2)
        for row in default_rows:
            self.assertEqual(row.subject, 'دعوة إلى اجتماع: Plain Sync / Meeting invitation: Plain Sync')
            self.assertIn('invited you to a meeting.', str(row.body_html))
            self.assertNotIn('Other company body.', str(row.body_html))

    def test_customized_update_template_renders_and_falls_back_after_unlink(self):
        meeting = self._schedule(name='Weekly Sync')
        template = self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': MAIL_KIND_UPDATE,
            'subject_ar': 'تم تعديل الموعد: {{name}}',
            'subject_en': 'Rescheduled: {{name}}',
            'body_ar': 'عدّل {{organizer}} الموعد إلى {{when}}.',
            'body_en': '{{organizer}} moved the meeting to {{when}}.',
            'revision': 1,
        })
        moved = meeting.start_datetime + timedelta(days=1)
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting.with_user(self.organizer).write({
                'start_datetime': moved, 'end_datetime': moved + timedelta(hours=1),
            })
        updates = self._rows(MAIL_KIND_UPDATE, meeting)
        self.assertEqual(sorted(updates.mapped('email_to')), ['attendee@example.com', 'secretary@example.com'])
        for row in updates:
            body = str(row.body_html)
            self.assertIn('تم تعديل الموعد: Weekly Sync', row.subject)
            self.assertIn('Rescheduled: Weekly Sync', row.subject)
            self.assertIn('moved the meeting to', body)
            self.assertNotIn('<p><p>', body)
            self.assertIn('Room 1', body)
            self.assertIn('https://meet.example.com/x', body)
            self.assertIn(f'/meetings/{meeting.id}', body)
            self.assertEqual([att.name for att in row.attachment_ids], ['invitation.ics'])

        template.unlink()
        before = updates.ids
        moved_again = moved + timedelta(days=1)
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting.with_user(self.organizer).write({
                'start_datetime': moved_again, 'end_datetime': moved_again + timedelta(hours=1),
            })
        default_updates = self._rows(MAIL_KIND_UPDATE, meeting).filtered(lambda item: item.id not in before)
        self.assertEqual(len(default_updates), 2)
        for row in default_updates:
            self.assertEqual(row.subject, 'تحديث موعد الاجتماع: Weekly Sync / Meeting updated: Weekly Sync')
            self.assertIn('changed a meeting you are invited to.', str(row.body_html))

    def test_single_language_customized_invitation_omits_empty_section_and_separator(self):
        rendered = {
            'subject': 'Custom EN Invite',
            'subject_ar': '',
            'subject_en': 'Custom EN Invite',
            'body_ar_html': Markup(''),
            'body_en_html': Markup('<p>English only lead.</p>'),
            'body_ar_text': '',
            'body_en_text': 'English only lead.',
        }
        with patch.object(
            type(self.env['liwan.message.template.registry']),
            '_liwan_render_email',
            return_value=rendered,
        ):
            meeting = self._schedule(name='EN Only')
        rows = self._rows(MAIL_KIND_INVITATION, meeting)
        self.assertEqual(len(rows), 2)
        for row in rows:
            body = str(row.body_html)
            self.assertEqual(row.subject, 'Custom EN Invite')
            self.assertIn('<div dir="ltr">', body)
            self.assertNotIn('<div dir="rtl">', body)
            self.assertNotIn('<hr/>', body)
            self.assertNotIn('<p><p>', body)
            self.assertIn('English only lead.', body)
            self.assertIn('Room 1', body)
            self.assertIn(f'/meetings/{meeting.id}', body)
            self.assertEqual([att.name for att in row.attachment_ids], ['invitation.ics'])

    def test_branch_meeting_edited_from_parent_company_uses_branch_template(self):
        branch = self.env['res.company'].create({'name': 'Meetings Branch Co', 'parent_id': self.company.id})
        both = [Command.set((self.company | branch).ids)]
        branch_org = new_test_user(
            self.env, login='branch_tpl_org', groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=both,
        )
        branch_org.partner_id.email = 'branch-org@example.com'
        branch_att = new_test_user(
            self.env, login='branch_tpl_att', groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set([branch.id])],
        )
        branch_att.partner_id.email = 'branch-att@example.com'
        branch_sec = new_test_user(
            self.env, login='branch_tpl_sec', groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set([branch.id])],
        )
        branch_sec.partner_id.email = 'branch-sec@example.com'
        perms = self.env['liwan.access.permission'].search([('key', 'in', ['meetings.read', 'meetings.create', 'meetings.manage'])])
        role = self.env['liwan.access.role'].create({
            'key': 'meeting_tpl_branch_manage', 'type': 'built_in', 'name_ar': 'مدير اجتماعات فرع اختبار',
            'permission_ids': [Command.set(perms.ids)],
        })
        self.env['liwan.access.assignment'].create([
            {'user_id': branch_org.id, 'role_id': role.id, 'company_id': branch.id},
            {'user_id': branch_att.id, 'role_id': role.id, 'company_id': branch.id},
            {'user_id': branch_sec.id, 'role_id': role.id, 'company_id': branch.id},
        ])

        self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': MAIL_KIND_UPDATE,
            'subject_ar': 'تحديث الشركة الأم: {{name}}',
            'subject_en': 'Parent update: {{name}}',
            'body_ar': 'قالب الشركة الأم.',
            'body_en': 'Parent template body.',
            'revision': 1,
        })
        self.env['liwan.message.template'].create({
            'company_id': branch.id,
            'template_key': MAIL_KIND_UPDATE,
            'subject_ar': 'تحديث الفرع: {{name}}',
            'subject_en': 'Branch update: {{name}}',
            'body_ar': 'قالب الفرع المخصص.',
            'body_en': 'Branch template body.',
            'revision': 1,
        })
        start = fields.Datetime.now() + timedelta(days=7)
        with patch(SENDER, return_value='no-reply@example.com'):
            meeting = self.Meeting.with_user(branch_org).with_company(branch).create(self._meeting_vals(
                name='Branch Review',
                company_id=branch.id,
                organizer_id=branch_org.id,
                secretary_id=branch_sec.id,
                attendee_ids=[(6, 0, [branch_att.id])],
                start_datetime=start,
                end_datetime=start + timedelta(hours=1),
            ))
            # Act from a session whose working company is the parent company while allowed to access the branch.
            moved = start + timedelta(days=1)
            parent_session = meeting.with_user(branch_org).with_context(
                allowed_company_ids=[self.company.id, branch.id],
                liwan_capability_scope=((('meetings.read',), 'all'),),
            )
            self.assertEqual(parent_session.env.company, self.company)
            parent_session.write({
                'start_datetime': moved,
                'end_datetime': moved + timedelta(hours=1),
            })
        updates = self._rows(MAIL_KIND_UPDATE, meeting)
        self.assertEqual(sorted(updates.mapped('email_to')), ['branch-att@example.com', 'branch-sec@example.com'])
        for row in updates:
            body = str(row.body_html)
            self.assertIn('تحديث الفرع: Branch Review', row.subject)
            self.assertIn('Branch update: Branch Review', row.subject)
            self.assertIn('Branch template body.', body)
            self.assertNotIn('Parent template body.', body)
