# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.tests import new_test_user, tagged

from .common import LiwanMeetingsCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

MEETING_KINDS = [
    'meeting_invite', 'meeting_series_invite', 'meeting_resolution', 'meeting_converted', 'meeting_changed',
    'meeting_cancelled', 'meeting_reminder', 'meeting_resolution_overdue',
]


@tagged('post_install', '-at_install', 'liwan')
class TestMeetingNotificationTypes(LiwanMeetingsCase):

    def test_meetings_register_their_notification_kinds(self):
        registry = self.env['liwan.notify.registry']
        types = registry._liwan_notification_type_map()
        meetings = [kind for kind, item in types.items() if item['owner'] == 'liwan_meetings']
        self.assertEqual(meetings, MEETING_KINDS)
        self.assertEqual({types[kind]['feature_key'] for kind in meetings}, {'meetings.enabled'})
        self.assertEqual({types[kind]['model'] for kind in meetings}, {'liwan.meeting.minute'})
        self.assertIn('meetings.enabled', registry._liwan_notify_feature_keys())
        values = set(self.env['mail.message']._fields['liwan_notification_kind'].get_values(self.env))
        self.assertLessEqual(set(meetings), values)

    def test_meeting_delivery_keys_keep_their_pre_split_format(self):
        Message = self.env['mail.message'].sudo()
        other = new_test_user(self.env, login='meeting_key_nora', name='Nora', groups='liwan_core.group_employee')
        meeting = self.env['liwan.meeting.minute'].create({
            'state': 'draft', 'name': 'Key format meeting', 'organizer_id': self.manager.id,
        })
        partners = other.partner_id | self.employee.partner_id
        expected = sorted(f'meeting-invite:{meeting.id}:{partner.id}' for partner in partners)
        meeting._liwan_notify_partners(partners, 'meeting_invite', 'Key format', key=f'meeting-invite:{meeting.id}')
        count = Message.search_count([('liwan_meeting_id', '=', meeting.id)])
        meeting._liwan_notify_partners(partners, 'meeting_invite', 'Key format', key=f'meeting-invite:{meeting.id}')
        self.assertEqual(Message.search_count([('liwan_meeting_id', '=', meeting.id)]), count)
        self.assertEqual(sorted(Message.search([('liwan_notification_key', 'in', expected)]).mapped('liwan_notification_key')), expected)
        meeting._liwan_notify_partners(other.partner_id, 'meeting_changed', 'Moved')
        meeting._liwan_notify_partners(other.partner_id, 'meeting_changed', 'Moved')
        changed = Message.search([('liwan_meeting_id', '=', meeting.id), ('liwan_notification_kind', '=', 'meeting_changed')])
        self.assertEqual(len(changed), 2, 'meeting_changed has no idempotency key')
        self.assertEqual(set(changed.mapped('liwan_notification_key')), {False})

    def test_support_as_organizer_gets_no_meeting_bell(self):
        support = new_test_user(self.env, login='meeting_bell_support', groups='liwan_core.group_vendor_support')
        soon = fields.Datetime.now() + timedelta(hours=1)

        def meeting_of(attendees, start):
            meeting = self.env['liwan.meeting.minute'].with_user(support).create({
                'name': 'By support', 'attendee_ids': [(6, 0, attendees.ids)],
                'start_datetime': start, 'end_datetime': start + timedelta(hours=1),
            })
            self.assertEqual(meeting.organizer_id, support)
            return meeting.with_env(self.env)

        def bells(meeting):
            return self.env['mail.message'].search([('liwan_meeting_id', '=', meeting.id), ('liwan_notification', '=', True)])

        meetings = [meeting_of(self.employee, soon), meeting_of(self.env['res.users'], soon + timedelta(hours=2))]
        for meeting in meetings:
            self.env['liwan.meeting.resolution'].create({
                'meeting_id': meeting.id, 'name': 'Late', 'responsible_id': support.id,
                'deadline': fields.Date.today() - timedelta(days=2),
            })
            meeting.write({'location': 'Room 2'})
        self.env['liwan.meeting.minute']._liwan_run_meeting_reminders()
        for meeting in meetings:
            meeting.write({'state': 'cancelled'})
        shared, alone = meetings
        self.assertEqual(bells(shared).partner_ids, self.employee.partner_id)
        self.assertEqual(
            set(bells(shared).mapped('liwan_notification_kind')),
            {'meeting_invite', 'meeting_changed', 'meeting_reminder', 'meeting_cancelled'},
        )
        self.assertFalse(bells(alone))

    def test_no_caller_reaches_the_team_account_not_even_one_who_cannot_read_it(self):
        root = self.env.company
        branch = self.env['res.company'].create({'name': 'Meeting bell branch', 'parent_id': root.id})
        operator = self.env['liwan.tenant.profile'].with_context(**{OPERATOR_CONTEXT: True})
        team = operator._liwan_ensure_support_account('Meeting team', 'meeting_team@vendor.example')
        self.assertIn(branch, team.company_ids)
        organizer, colleague, admin = (
            new_test_user(
                self.env, login=login, groups='liwan_core.group_employee', company_id=branch.id, company_ids=[(6, 0, branch.ids)],
            ) for login in ('meeting_branch_organizer', 'meeting_branch_colleague', 'meeting_branch_admin')
        )
        manage = self.env['liwan.access.role'].with_company(branch).create({
            'name_ar': 'إدارة الاجتماعات', 'company_id': branch.id,
            'permission_ids': [(6, 0, self.env['liwan.access.permission'].search([
                ('key', 'in', ['meetings.read', 'meetings.create', 'meetings.manage']),
            ]).ids)],
        })
        for user, role in ((organizer, manage), (admin, manage), (admin, self.env.ref('liwan_core.role_system_admin'))):
            self.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': branch.id})
        start = fields.Datetime.now() + timedelta(days=2)
        meeting = self.env['liwan.meeting.minute'].with_company(branch).create({
            'name': 'Branch meeting', 'organizer_id': organizer.id, 'attendee_ids': [(6, 0, (team | colleague).ids)],
            'start_datetime': start, 'end_datetime': start + timedelta(hours=1),
        })
        meeting.with_user(organizer).with_company(branch).write({'location': 'Room 3'})
        # The administrator of a branch reads only the accounts homed there; the organizer reads every colleague.
        for caller, reads in ((organizer, True), (admin, False)):
            with self.subTest(caller=caller.login):
                self.env.invalidate_all()
                self.assertEqual(team.with_user(caller).with_company(branch).has_access('read'), reads)
                seen = meeting.with_user(caller).with_company(branch)
                seen._liwan_notify_partners((team | colleague).partner_id.with_env(seen.env), 'meeting_changed', 'Handed in')
        bells = self.env['mail.message'].search([('liwan_meeting_id', '=', meeting.id), ('liwan_notification', '=', True)])
        self.assertFalse(bells.filtered(lambda row: team.partner_id in row.partner_ids))
        told = bells.filtered(lambda row: colleague.partner_id in row.partner_ids and row.liwan_notification_kind == 'meeting_changed')
        self.assertEqual(len(told), 3)


@tagged('post_install', '-at_install', 'liwan')
class TestMeetingBellVisibility(LiwanMeetingsCase):
    """The bell lists meeting rows without any project: only readable, active, current-company, own rows."""

    def test_meeting_rows_are_listed_only_for_a_recipient_who_can_read_the_meeting(self):
        self.employee.group_ids |= self.env.ref('liwan_meetings.group_cap_meetings_read')
        self.manager.group_ids |= self.env.ref('liwan_meetings.group_cap_meetings_read')
        Meeting = self.env['liwan.meeting.minute']
        visible = Meeting.create({'state': 'draft', 'name': 'Bell visible', 'organizer_id': self.manager.id,
                                  'attendee_ids': [(6, 0, self.employee.ids)]})
        inactive = Meeting.create({'state': 'draft', 'name': 'Bell inactive', 'organizer_id': self.manager.id,
                                   'attendee_ids': [(6, 0, self.employee.ids)]})
        company_b = self.env['res.company'].create({'name': 'Meeting bell company B'})
        self.employee.company_ids |= company_b
        self.manager.company_ids |= company_b
        foreign = Meeting.with_company(company_b).create({
            'state': 'draft', 'name': 'Bell foreign', 'organizer_id': self.manager.id,
            'attendee_ids': [(6, 0, self.employee.ids)],
        })
        rows = self.env['mail.notification'].sudo().search([
            ('res_partner_id', '=', self.employee.partner_id.id),
            ('mail_message_id.model', '=', 'liwan.meeting.minute'),
        ])
        by_meeting = {row.mail_message_id.liwan_meeting_id: row for row in rows}
        self.assertEqual(set(by_meeting), {visible.id, inactive.id, foreign.id})
        inactive.write({'active': False})

        self.authenticate('api_emp', 'api_emp_pass_123')
        body = self.api('GET', '/api/v1/notifications').json()
        self.assertEqual([item['meeting_id'] for item in body['items']], [visible.id])
        self.assertEqual((body['total'], body['unread_count']), (1, 1))
        for meeting in (inactive, foreign):
            response = self.api('POST', f'/api/v1/notifications/{by_meeting[meeting.id].id}/read', {})
            self.assertEqual(response.status_code, 404, meeting.name)

        # another recipient's row is not the caller's to read
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        response = self.api('POST', f'/api/v1/notifications/{by_meeting[visible.id].id}/read', {})
        self.assertEqual(response.status_code, 404)
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('POST', f'/api/v1/notifications/{by_meeting[visible.id].id}/read', {}).json(), {'updated': 1})
