# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One shared box (the team module off) opens a company's conversations to its own readers, and to nobody else."""
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .automation_common import BASE
from .common import PASSWORD, LiwanInboxCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.models.access_service import EXPORT, READ, REPLY
from odoo.addons.liwan_inbox.models.constants import TEAM_FEATURE
from odoo.addons.liwan_inbox.models.notification_types import KIND


@tagged('post_install', '-at_install', 'liwan')
class TestTeamOffVisibility(LiwanInboxCase):
    """Each company hides by the `team` policy and keeps its one conversation in a team that no user of the test is in."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tenant = cls.env.company
        branch, other = cls.env['res.company'].create([
            {'name': 'Riyadh branch', 'parent_id': tenant.id}, {'name': 'Another company'},
        ])
        # No assign capability: it would show every conversation under any policy, with the team module on or off.
        cls.agent_role = cls.env['liwan.access.role'].create({
            'key': 'inbox_exporting_agent', 'name_ar': 'inbox_exporting_agent', 'name_en': 'inbox_exporting_agent', 'type': 'built_in',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', 'in', (READ, REPLY, EXPORT))]).ids)],
        })
        cls.companies = {'tenant': tenant, 'branch': branch, 'other': other}
        cls.held = {name: cls._hold(company, number) for number, (name, company) in enumerate(cls.companies.items(), start=1)}
        cls.agents = {name: cls._agent(name, company) for name, company in cls.companies.items()}
        # A member of the branch without a role in it.
        cls.agents['tenant'].company_ids = [Command.link(branch.id)]

    @classmethod
    def _agent(cls, name, company):
        user = new_test_user(
            cls.env, login=f'shared_box_{name}', password=PASSWORD, name=name, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        cls.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': cls.agent_role.id, 'company_id': company.id})
        return user

    @classmethod
    def _hold(cls, company, number):
        """One conversation of `company` with an order and a form answer."""
        cls.env['liwan.inbox.settings']._get_for_company(company).visibility_policy = 'team'
        channel = cls.make_channel(phone_id=f'10000000010{number}', owner_company_id=company.id)
        team = cls.env['liwan.inbox.team'].create({'name': f'Team {number}', 'company_id': company.id})
        conversation = cls.make_conversation(channel=channel, team_id=team.id)
        conversation.contact_id.name = f'Shared box customer {number}'
        flow = cls.env['liwan.inbox.flow'].create({
            'channel_id': channel.id, 'name': f'Form {number}', 'category': 'other', 'status': 'published',
            'provider_flow_id': f'81100000{number}',
        })
        answer = cls.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'company_id': company.id, 'direction': 'in', 'kind': 'flow_response',
            'body': 'Form answer', 'delivery_state': 'received',
        })
        submission = cls.env['liwan.inbox.flow.submission'].create({
            'conversation_id': conversation.id, 'flow_id': flow.id, 'message_id': answer.id, 'submitted_at': answer.date,
        })
        order = cls.env['liwan.inbox.order'].create({'company_id': company.id, 'conversation_id': conversation.id})
        return conversation, submission, order

    def listed_ids(self, path, key='id'):
        response = self.get(path)
        return [row.get(key) for row in response.json()['items']] if response.status_code == 200 else []

    def seen_by(self, user, held):
        """Where `user` meets the conversation: the list, its pages, the export, the orders, the form answers and a stored bell row."""
        conversation, submission, order = held
        self.env['liwan.notify.service']._liwan_deliver(
            conversation._name, conversation.id, KIND, user.partner_id, 'A conversation was assigned to you',
            values={'liwan_inbox_conversation_id': conversation.id, 'liwan_inbox_contact_name': conversation.contact_id.name},
        )
        self.login(user)
        base = f'{BASE}/conversations/{conversation.id}'
        exported = self.get(f'{BASE}/conversations/export.csv')
        return {
            'list': conversation.id in self.listed_ids(f'{BASE}/conversations?limit=200'),
            'detail': self.get(base).status_code == 200,
            'messages': self.get(f'{base}/messages').status_code == 200,
            'contact': self.get(f'{BASE}/contacts/{conversation.contact_id.id}').status_code == 200,
            'export': exported.status_code == 200 and conversation.contact_id.name in exported.text,
            'orders': order.id in self.listed_ids(f'{BASE}/orders?limit=200'),
            'order': self.get(f'{BASE}/orders/{order.id}').status_code == 200,
            'conversation_orders': order.id in self.listed_ids(f'{base}/orders'),
            'form_answers': submission.id in self.listed_ids(f'{BASE}/flows/{submission.flow_id.id}/submissions'),
            'conversation_form_answers': submission.id in self.listed_ids(f'{base}/flow-submissions'),
            'bell': conversation.id in self.listed_ids('/api/v1/notifications', 'conversation_id'),
        }

    def assertSeen(self, user, held, everywhere):
        seen = self.seen_by(user, held)
        self.assertEqual(seen, dict.fromkeys(seen, everywhere))

    def test_the_shared_box_ends_at_the_company(self):
        self.assertSeen(self.agents['tenant'], self.held['tenant'], False)  # the policy hides another team's conversation
        set_probe_feature(self, key=TEAM_FEATURE, enabled=False, retained=True)
        for reader, user in self.agents.items():
            for owner, held in self.held.items():
                with self.subTest(reader=reader, owner=owner):
                    self.assertSeen(user, held, reader == owner)

    def test_the_shared_box_needs_the_read_capability(self):
        set_probe_feature(self, key=TEAM_FEATURE, enabled=False, retained=True)
        for user in (self.templates_only, self.outsider):
            with self.subTest(user=user.login):
                self.assertSeen(user, self.held['tenant'], False)
