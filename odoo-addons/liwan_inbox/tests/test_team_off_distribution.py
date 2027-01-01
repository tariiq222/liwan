# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Automatic distribution in the shared box: the company's policy over every agent while the team module is off."""
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from .automation_common import all_day
from .common import PASSWORD
from .test_agent_availability import AgentCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.models.automation import NOTE_ASSIGNED
from odoo.addons.liwan_inbox.models.constants import INBOX_FEATURE, TEAM_FEATURE
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SETTINGS = '/api/v1/settings/inbox'


@tagged('post_install', '-at_install', 'liwan')
class TestSharedBoxDistribution(AgentCase):
    """`agent` and `agent2` are the only people who can reply; the stored team names `agent2` alone."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings_only = cls._capability_user('inbox_settings_only', 'inbox.settings.manage')
        cls.revoke(cls.supervisor | cls.manager)
        cls.team.member_ids = cls.agent2
        cls.channel.team_id = cls.team

    def setUp(self):
        super().setUp()
        self.switch_team(False)

    @classmethod
    def revoke(cls, users):
        for user in users:
            cls.env['liwan.access.service']._liwan_replace_assignments(user, [])

    def switch_team(self, enabled):
        set_probe_feature(self, key=TEAM_FEATURE, enabled=enabled, retained=not enabled)

    def tenant(self, **values):
        self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True}).write(values)

    def assignees(self, *numbers):
        return [self.new_conversation(number).assignee_id for number in numbers]

    def write_again(self, conversation):
        self.deliver('Hi again', wa_id=conversation.identity_id.address)
        return conversation.assignee_id

    def test_round_robin_turns_over_every_agent_with_its_pointer_on_the_settings(self):
        self.settings.assignment_policy = 'round_robin'
        first = self.new_conversation(1)
        self.assertEqual(first._liwan_agents(), self.agent | self.agent2)
        self.assertEqual([first.assignee_id, *self.assignees(2, 3)], [self.agent, self.agent2, self.agent])
        self.assertEqual(self.settings.round_robin_user_id, self.agent)
        self.assertEqual(self.notes(first), [NOTE_ASSIGNED % self.agent.name])
        bell = self.env['mail.message'].search([('liwan_notification_kind', '=', 'inbox.assigned'), ('res_id', '=', first.id)])
        self.assertEqual(bell.partner_ids, self.agent.partner_id)

    def test_least_open_counts_every_agent(self):
        self.settings.assignment_policy = 'least_open'
        self.make_conversation(assignee_id=self.agent.id)
        self.assertEqual(self.assignees(1, 2, 3), [self.agent2, self.agent, self.agent2])

    def test_the_policy_and_the_pointer_of_a_stored_team_do_nothing(self):
        self.team.write({'assignment_policy': 'manual', 'round_robin_user_id': self.agent.id})
        self.settings.assignment_policy = 'round_robin'
        stored = self.make_conversation(team_id=self.team.id)
        self.assertEqual(self.write_again(stored), self.agent)
        self.assertEqual((stored.team_id, self.team.round_robin_user_id, self.settings.round_robin_user_id), (self.team, self.agent, self.agent))
        self.team.assignment_policy = 'round_robin'
        self.settings.assignment_policy = 'manual'
        self.assertFalse(self.write_again(self.make_conversation(team_id=self.team.id)))
        self.assertEqual(self.team.round_robin_user_id, self.agent)

    def test_an_unavailable_agent_outside_the_shift_still_receives(self):
        self.settings.write({'assignment_policy': 'round_robin', 'agent_shifts_enabled': True})
        self.set_available(self.agent, False)
        self.set_shifts(self.agent2, [all_day((self.today_in_riyadh() + 1) % 7)])
        self.assertEqual(self.assignees(1, 2), [self.agent, self.agent2])

    def test_only_active_people_who_can_reply_receive(self):
        self.team.member_ids |= self.reader_only | self.outsider
        self.settings.assignment_policy = 'round_robin'
        self.agent2.active = False
        self.assertEqual(self.assignees(1, 2), [self.agent, self.agent])
        self.revoke(self.agent)
        self.assertEqual(self.assignees(3), [self.env['res.users']])
        self.assertEqual(self.settings.round_robin_user_id, self.agent)

    def test_manual_assigns_nothing(self):
        self.assertEqual(self.settings.assignment_policy, 'manual')
        self.assertEqual(self.assignees(1), [self.env['res.users']])

    def test_a_rule_still_names_nobody_while_the_policy_assigns(self):
        self.settings.assignment_policy = 'round_robin'
        self.make_rule(match_kind='any', reply=None, team_id=self.team.id, assignee_id=self.agent2.id)
        conversation = self.new_conversation(1)
        self.assertEqual((conversation.team_id.id, conversation.assignee_id), (False, self.agent))
        self.assertEqual(self.notes(conversation), [NOTE_ASSIGNED % self.agent.name])

    def test_the_settings_accept_the_policy_and_refuse_the_team_fields(self):
        self.login(self.settings_only)
        for policy in ('round_robin', 'least_open', 'manual'):
            saved = self.api('PATCH', SETTINGS, {'assignment_policy': policy})
            self.assertEqual((saved.status_code, saved.json().get('assignment_policy')), (200, policy), saved.text)
        for refused in ({'agent_shifts_enabled': True}, {'unavailable_release': 'release'}):
            response = self.api('PATCH', SETTINGS, {'assignment_policy': 'round_robin', **refused})
            self.assertError(response, 403, 'feature_not_included')
            self.assertEqual(response.json()['details']['feature'], TEAM_FEATURE)
        self.assertEqual(self.reload(self.settings).assignment_policy, 'manual')

    def test_an_unpaid_or_expired_tenant_gets_no_distribution(self):
        self.settings.assignment_policy = 'round_robin'
        self.login(self.settings_only)
        for number, state in enumerate((
            {'status': 'suspended', 'suspension_reason': 'non_payment'},
            {'status': 'active', 'suspension_reason': False, 'valid_until': fields.Date.today() - timedelta(days=2)},
        ), start=1):
            for team in (False, True):
                with self.subTest(state=state['status'], team=team):
                    self.switch_team(team)
                    self.tenant(**state)
                    self.assertEqual(self.assignees(number), [self.env['res.users']])
                    self.assertEqual(self.api('PATCH', SETTINGS, {'assignment_policy': 'least_open'}).status_code, 403)
        self.switch_team(False)
        self.tenant(valid_until=False)
        self.assertEqual(self.assignees(3), [self.agent])

    def test_the_whole_inbox_off_distributes_nothing(self):
        self.settings.assignment_policy = 'round_robin'
        set_probe_feature(self, key=INBOX_FEATURE, enabled=False, retained=True)
        conversation = self.make_conversation()
        self.env['liwan.inbox.automation']._liwan_run(conversation, conversation.message_ids)
        self.assertFalse(conversation.assignee_id)

    def test_the_returning_module_distributes_by_team_again(self):
        self.settings.assignment_policy = 'round_robin'
        self.assertEqual(self.assignees(1), [self.agent])
        self.switch_team(True)
        returned = self.new_conversation(2)
        self.assertEqual((returned.team_id, returned.assignee_id, self.team.round_robin_user_id), (self.team, self.agent2, self.agent2))
        self.assertEqual(self.settings.round_robin_user_id, self.agent)
        self.set_available(self.agent2, False)
        self.assertEqual(self.assignees(3), [self.env['res.users']])

    def test_each_company_distributes_over_its_own_agents_by_its_own_policy(self):
        root = self.env.company
        branch = self.env['res.company'].create({'name': 'Distribution branch', 'parent_id': root.id})
        other = self.env['res.company'].create({'name': 'Distribution company'})
        people, channels, rows = {}, {}, {}
        for number, company in enumerate((branch, other), start=1):
            people[company] = new_test_user(
                self.env, login=f'distribution_agent_{number}', password=PASSWORD, groups='base.group_user',
                company_id=root.id, company_ids=[Command.set((root | company).ids)],
            )
            self.env['liwan.access.assignment'].create({
                'user_id': people[company].id, 'company_id': company.id, 'role_id': self.env.ref('liwan_inbox.role_inbox_agent').id,
            })
            channels[company] = self.make_channel(phone_id=f'84000000000{number}', owner_company_id=company.id)
            rows[company] = self.env['liwan.inbox.settings']._get_for_company(company)

        def run(company):
            # The event cron runs in the root company, which reaches its branches. Here an independent company runs its distribution in its own session, to prove its pool and pointer are separate; this is not the production cron path.
            session = company if company == other else root
            conversation = self.make_conversation(channel=channels.get(company)).with_company(session)
            self.env['liwan.inbox.automation'].with_company(session)._liwan_run(conversation, conversation.message_ids)
            return conversation.assignee_id

        self.settings.assignment_policy = 'round_robin'
        self.assertEqual([run(root) for _turn in range(3)], [self.agent, self.agent2, self.agent])
        self.assertFalse(run(branch) | run(other), 'the policy of one company moves no other')
        rows[branch].assignment_policy = rows[other].assignment_policy = 'round_robin'
        for company, person in people.items():
            self.assertEqual([run(company), run(company)], [person, person])
            self.assertEqual(rows[company].round_robin_user_id, person)
        self.assertEqual(self.settings.round_robin_user_id, self.agent)
