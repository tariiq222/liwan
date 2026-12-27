# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied, AccessError
from odoo.tests import new_test_user, tagged

from .common import LiwanHelpdeskCase
from odoo.addons.liwan_helpdesk.models.access_service import PERMISSIONS
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

TICKETS = '/api/v1/helpdesk/tickets'
SETTINGS = '/api/v1/helpdesk/settings'
TEAMS = '/api/v1/helpdesk/settings/teams'
SUPPORT_GROUPS = {
    'liwan_helpdesk.group_cap_helpdesk_tickets_read',
    'liwan_helpdesk.group_cap_helpdesk_tickets_write',
    'liwan_helpdesk.group_cap_helpdesk_tickets_assign',
    'liwan_helpdesk.group_cap_helpdesk_tickets_close',
    'liwan_helpdesk.group_cap_helpdesk_tickets_merge',
    'liwan_helpdesk.group_cap_helpdesk_requests_read',
    'liwan_helpdesk.group_cap_helpdesk_requests_create',
    'liwan_helpdesk.group_cap_helpdesk_reports_read',
    'liwan_helpdesk.group_cap_helpdesk_settings_read',
    'liwan_helpdesk.group_cap_helpdesk_settings_manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestHelpdeskVendorSupport(LiwanHelpdeskCase):
    """Vendor support administers the desk while the tenant keeps support access on, and is never one of its people."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='helpdesk_support_live', password='helpdesk_support_live_pass_123',
            groups='liwan_core.group_vendor_support', company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def refused(self, response, field):
        self.assertEqual((response.status_code, response.json().get('field')), (422, field), response.text)
        return response.json()

    def test_the_role_holds_exactly_the_helpdesk_keys(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_helpdesk'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, set(PERMISSIONS))

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_helpdesk.')}, SUPPORT_GROUPS)
        self.assertFalse(self.support.has_group('helpdesk_mgmt.group_helpdesk_manager'))

    def test_support_changes_the_settings_and_a_team(self):
        self.as_user(self.support)
        current = self.api('GET', SETTINGS).json()
        saved = self.api('PATCH', SETTINGS, {'revision': current['revision'], 'reopen_days': 9})
        self.assertEqual((saved.status_code, saved.json()['reopen_days']), (200, 9), saved.text)
        # Who works in a team and leads it is the tenant's; the rest of the team is administration.
        team = self.api('POST', TEAMS, {'name': 'Second line', 'sequence': 20})
        self.assertEqual((team.status_code, team.json()['sequence']), (200, 20), team.text)

    def test_support_never_gets_the_customers_link(self):
        """Whoever holds the link replies and closes in the customer's name."""
        self.as_user(self.agent)
        ticket_id = self.ticket_body()['id']
        path = f'{TICKETS}/{ticket_id}'
        link = self.api('GET', path).json()['portal_link']
        token = self.env['helpdesk.ticket'].browse(ticket_id).liwan_portal_token
        self.assertTrue(link.endswith(f'?token={token}'))
        self.as_user(self.support)
        answers = (
            self.api('GET', path), self.api('GET', TICKETS), self.api('PATCH', path, {'subject': 'Printer is offline'}),
            self.api('POST', f'{path}/assign', {'assignee_id': self.agent2.id}), self.api('GET', f'{path}/messages'),
        )
        for answer in answers:
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertNotIn(token, answer.text)
        self.assertIsNone(answers[0].json()['portal_link'])
        opened = self.api('GET', f"{TICKETS}/{self.ticket_body()['id']}")
        self.assertIsNone(opened.json()['portal_link'])

    def test_the_ticket_sequence_rule_narrows_no_other_sequence(self):
        Sequence = self.env['ir.sequence']
        values = {'name': 'Another application', 'code': 'test.another.application', 'company_id': self.company.id}
        Sequence.create(values)
        for user in (self.manager, self.support):
            self.assertTrue(Sequence.with_user(user).next_by_code('test.another.application'), user.login)
        with self.assertRaises(AccessError):
            Sequence.with_user(self.manager).create({**values, 'code': 'test.not.the.desk'})
        self.assertTrue(Sequence.with_user(self.support).create({**values, 'code': 'test.by.support'}))

    def test_support_reads_corrects_and_assigns_a_ticket_of_the_desk(self):
        ticket_id = self.as_user(self.agent).ticket_body()['id']
        self.as_user(self.support)
        self.assertIn(ticket_id, [item['id'] for item in self.api('GET', TICKETS).json()['items']])
        corrected = self.api('PATCH', f'{TICKETS}/{ticket_id}', {'subject': 'Printer is offline'})
        self.assertEqual((corrected.status_code, corrected.json()['subject']), (200, 'Printer is offline'), corrected.text)
        assigned = self.api('POST', f'{TICKETS}/{ticket_id}/assign', {'assignee_id': self.agent2.id})
        self.assertEqual((assigned.status_code, assigned.json()['assignee']['id']), (200, self.agent2.id), assigned.text)

    def test_a_ticket_support_opens_waits_unassigned_while_an_agent_takes_theirs(self):
        opened = self.as_user(self.support).ticket_body()
        self.assertIsNone(opened['assignee'])
        named = self.ticket_body(assignee_id=self.agent.id)
        self.assertEqual(named['assignee']['id'], self.agent.id)
        self.assertEqual(self.as_user(self.agent).ticket_body()['assignee']['id'], self.agent.id)

    def test_support_is_nobodys_assignee(self):
        ticket_id = self.as_user(self.agent).ticket_body()['id']
        for user in (self.manager, self.support):
            with self.subTest(user=user.login):
                self.as_user(user)
                refusal = self.refused(self.create_ticket(assignee_id=self.support.id), 'assignee_id')
                self.assertEqual(refusal['details'], {'reason': 'helpdesk_person_not_eligible'})
                self.refused(self.api('PATCH', f'{TICKETS}/{ticket_id}', {'assignee_id': self.support.id}), 'assignee_id')
                self.refused(
                    self.api('POST', f'{TICKETS}/{ticket_id}/assign', {'assignee_id': self.support.id}), 'assignee_id',
                )
        self.assertEqual(self.env['helpdesk.ticket'].browse(ticket_id).user_id, self.agent)

    def test_support_named_by_text_is_refused_like_its_id(self):
        ticket_id = self.as_user(self.agent).ticket_body()['id']
        # One who already names support as a member: only the leader check stands between it and the lead.
        self.team.user_ids = [Command.link(self.support.id)]
        team = {'id': self.team.id, 'name': self.team.name}
        self.as_user(self.manager)
        for named in (self.support.id, str(self.support.id), [str(self.support.id)]):
            with self.subTest(named=named):
                self.refused(self.create_ticket(assignee_id=named), 'assignee_id')
                self.refused(self.api('PATCH', f'{TICKETS}/{ticket_id}', {'assignee_id': named}), 'assignee_id')
                self.refused(self.api('POST', f'{TICKETS}/{ticket_id}/assign', {'assignee_id': named}), 'assignee_id')
                self.refused(self.api('POST', TEAMS, {**team, 'leader_id': named}), 'leader_id')
                members = named if isinstance(named, list) else [named]
                self.refused(self.api('POST', TEAMS, {**team, 'member_ids': members}), 'member_ids')
        self.assertEqual(self.env['helpdesk.ticket'].browse(ticket_id).user_id, self.agent)
        self.assertFalse(self.team.user_id)

    def test_support_is_no_team_member_and_no_leader(self):
        members = self.team.user_ids
        for user in (self.manager, self.support):
            with self.subTest(user=user.login):
                self.as_user(user)
                refusal = self.refused(self.api('POST', TEAMS, {
                    'id': self.team.id, 'name': self.team.name, 'member_ids': [self.agent.id, self.support.id],
                }), 'member_ids')
                self.assertEqual(refusal['details'], {'reason': 'helpdesk_person_not_eligible'})
        self.assertEqual(self.team.user_ids, members)
        # A team that already names support still does not get it as the leader.
        self.team.user_ids = [Command.link(self.support.id)]
        self.refused(self.api('POST', TEAMS, {
            'id': self.team.id, 'name': self.team.name, 'leader_id': self.support.id,
        }), 'leader_id')
        self.assertFalse(self.team.user_id)

    def test_support_receives_no_notice_of_a_ticket_closed_for_inactivity(self):
        ticket = self.env['helpdesk.ticket'].browse(self.as_user(self.support).ticket_body(assignee_id=self.agent.id)['id'])
        self.assertEqual(ticket.liwan_requester_user_id, self.support)
        self.env['liwan.helpdesk.cron']._liwan_close_ticket(ticket)
        notices = self.env['mail.message'].search([
            ('liwan_notification_kind', '=', 'helpdesk.auto_closed'), ('res_id', '=', ticket.id),
        ])
        self.assertEqual(notices.partner_ids, self.agent.partner_id)

    def test_a_reply_of_support_is_not_the_first_response(self):
        ticket = self.env['helpdesk.ticket'].browse(self.as_user(self.agent).ticket_body()['id'])
        url = f'{TICKETS}/{ticket.id}/messages'
        replied = self.as_user(self.support).api('POST', url, {'body': 'We are looking into it.'})
        self.assertEqual(replied.status_code, 200, replied.text)
        message = ticket.message_ids.filtered(lambda item: item.author_id == self.support.partner_id and item.message_type == 'comment')
        self.assertEqual(message.body, '<p>We are looking into it.</p>')
        self.assertFalse(ticket.liwan_first_response_at)
        self.as_user(self.agent).api('POST', url, {'body': 'It is fixed.'})
        self.assertTrue(ticket.liwan_first_response_at)

    def test_support_follows_no_ticket(self):
        opened = self.env['helpdesk.ticket'].browse(self.as_user(self.support).ticket_body()['id'])
        answered = self.env['helpdesk.ticket'].browse(self.as_user(self.agent).ticket_body()['id'])
        self.as_user(self.support)
        for ticket in (opened, answered):
            for body in ({'body': 'Reply'}, {'body': 'Note', 'internal': True}):
                sent = self.api('POST', f'{TICKETS}/{ticket.id}/messages', body)
                self.assertEqual(sent.status_code, 200, sent.text)
            self.assertNotIn(self.support.partner_id, ticket.message_partner_ids)
        self.assertIn(self.agent.partner_id, answered.message_partner_ids)
        self.as_user(self.agent2).api('POST', f'{TICKETS}/{opened.id}/messages', {'body': 'Mine now'})
        self.assertIn(self.agent2.partner_id, opened.message_partner_ids)

    def test_support_follows_no_ticket_it_edits_and_no_policy_it_creates(self):
        ticket = self.env['helpdesk.ticket'].browse(self.as_user(self.agent).ticket_body()['id'])
        self.as_user(self.support)
        stage = self.team._get_applicable_stages().filtered(lambda item: not item.closed and item != ticket.stage_id)[:1]
        for method, path, body in (
            ('PATCH', '', {'subject': 'Corrected'}), ('POST', '/assign', {'assignee_id': self.agent2.id}),
            ('POST', '/stage', {'stage_id': stage.id}), ('POST', '/close', {}), ('POST', '/reopen', {}),
        ):
            with self.subTest(path=path or method):
                answered = self.api(method, f'{TICKETS}/{ticket.id}{path}', body)
                self.assertEqual(answered.status_code, 200, answered.text)
                self.assertNotIn(self.support.partner_id, ticket.message_partner_ids)
        for user, follows in ((self.support, False), (self.manager, True)):
            saved = self.env['liwan.helpdesk.sla'].with_user(user)._liwan_save({
                'name': f'Policy of {user.login}', 'days': 1, 'hours': 0, 'stage_id': stage.id,
            })
            self.assertEqual(user.partner_id in saved.sudo().message_partner_ids, follows)

    def test_support_follows_no_team_it_creates_nor_its_tickets(self):
        for user, follows in ((self.support, False), (self.manager, True)):
            with self.subTest(user=user.login):
                saved = self.as_user(user).api('POST', TEAMS, {'name': f'Team of {user.login}'})
                self.assertEqual(saved.status_code, 200, saved.text)
                team = self.env['helpdesk.ticket.team'].browse(saved.json()['id'])
                self.assertEqual(user.partner_id in team.message_partner_ids, follows)
                ticket = self.env['helpdesk.ticket'].create({
                    'name': 'Routed', 'description': '<p>d</p>', 'company_id': self.company.id, 'team_id': team.id, 'user_id': False,
                })
                self.assertEqual(user.partner_id in ticket.message_partner_ids, follows)

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.as_user(self.support)

    def test_every_approval_field_is_a_field(self):
        for name in ('liwan.helpdesk.settings', 'helpdesk.ticket.team'):
            model = self.env[name]
            self.assertTrue(model._liwan_approval_fields, name)
            self.assertLessEqual(model._liwan_approval_fields, set(model._fields), name)
