# Part of Odoo. See LICENSE file for full copyright and licensing details.
import csv
import io
import json
from unittest.mock import patch

from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import PASSWORD, LiwanInboxCase
from odoo.addons.liwan_api.serializers import csv_export
from odoo.addons.liwan_inbox.models.access_service import (
    ASSIGN,
    CAMPAIGNS,
    EXPORT,
    READ,
    REPLY,
)

BRANCH_PHONE_ID = '100000000002'


def conversation_notices(env):
    """(partner id, payload) of the conversation notifications stored so far in this transaction."""
    notices = []
    for row in env['bus.bus'].sudo().search([], order='id'):
        channel, message = json.loads(row.channel), json.loads(row.message)
        if message['type'] == 'liwan/inbox' and message['payload'].get('event') == 'conversation':
            notices.append((channel[2], message['payload']))
    return notices


@tagged('post_install', '-at_install', 'liwan')
class TestVisibilityPolicy(LiwanInboxCase):
    """Every policy hides the same way (404) on list, detail, reply, export and attachment download."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mine = cls.make_conversation(assignee_id=cls.agent.id)
        cls.in_department = cls.make_conversation(department_id=cls.department.id)
        cls.unassigned = cls.make_conversation()
        cls.others = cls.make_conversation(assignee_id=cls.agent2.id, department_id=cls.other_department.id)
        cls.other_department_free = cls.make_conversation(department_id=cls.other_department.id)
        cls.everything = cls.mine | cls.in_department | cls.unassigned | cls.others | cls.other_department_free

    def set_policy(self, policy):
        self.settings.visibility_policy = policy

    def listed(self):
        items = self.get('/api/v1/inbox/conversations?limit=200').json()['items']
        return {row['id'] for row in items} & set(self.everything.ids)

    def expected(self, *conversations):
        return {c.id for c in conversations}

    def test_assigned_only(self):
        self.set_policy('assigned_only')
        self.login(self.agent)
        self.assertEqual(self.listed(), self.expected(self.mine))

    def test_department(self):
        self.set_policy('department')
        self.login(self.agent)
        self.assertEqual(self.listed(), self.expected(self.mine, self.in_department, self.unassigned))

    def test_all(self):
        self.set_policy('all')
        self.login(self.agent)
        self.assertEqual(self.listed(), set(self.everything.ids))

    def test_a_user_who_can_assign_sees_everything_in_every_mode(self):
        self.login(self.supervisor)
        for policy in ('assigned_only', 'department', 'all'):
            self.set_policy(policy)
            self.assertEqual(self.listed(), set(self.everything.ids), policy)

    def test_hidden_conversations_answer_404_everywhere(self):
        self.set_policy('assigned_only')
        self.login(self.agent)
        hidden = self.others
        message = hidden.message_ids[0]
        attachment = self.env['ir.attachment'].create({
            'name': 'secret.txt', 'raw': b'secret', 'mimetype': 'text/plain',
            'res_model': 'liwan.inbox.message', 'res_id': message.id,
        })
        base = f'/api/v1/inbox/conversations/{hidden.id}'
        for method, path, body in (
            ('GET', base, None),
            ('PATCH', base, {'state': 'pending'}),
            ('GET', f'{base}/messages', None),
            ('POST', f'{base}/messages', {'body': 'x'}),
            ('POST', f'{base}/notes', {'body': 'x'}),
            ('POST', f'/api/v1/inbox/messages/{message.id}/retry', None),
            ('GET', f'/api/v1/inbox/contacts/{hidden.contact_id.id}', None),
            ('GET', f'/api/v1/inbox/messages/{message.id}/attachments/{attachment.id}/download', None),
        ):
            self.assertError(self.api(method, path, body), 404, 'not_found')
        self.login(self.agent2)
        download = self.get(f'/api/v1/inbox/messages/{message.id}/attachments/{attachment.id}/download')
        self.assertEqual((download.status_code, download.content), (200, b'secret'))

    def test_a_batch_of_conversations_sends_one_notification_per_reader(self):
        self.set_policy('all')
        conversations = self.everything
        conversations._liwan_notify_bus()
        self.env.cr.flush()  # the bus rows wait in precommit; flushing writes them
        notices = conversation_notices(self.env)
        partners = [partner for partner, _payload in notices]
        self.assertEqual(len(partners), len(set(partners)), 'one notification per reader')
        self.assertIn(self.agent.partner_id.id, partners)
        self.assertNotIn(self.outsider.partner_id.id, partners)
        self.assertEqual([payload['event'] for _partner, payload in notices], ['conversation'] * len(notices))
        self.assertEqual(
            {tuple(payload['ids']) for _partner, payload in notices}, {tuple(sorted(conversations.ids))},
        )

    def test_a_mixed_batch_sends_each_reader_only_their_visible_ids(self):
        self.set_policy('department')
        self.everything._liwan_notify_bus()
        self.env.cr.flush()
        notices = dict(conversation_notices(self.env))
        self.assertEqual(
            set(notices[self.agent.partner_id.id]['ids']),
            {self.mine.id, self.in_department.id, self.unassigned.id},
        )
        self.assertEqual(
            set(notices[self.agent2.partner_id.id]['ids']),
            {self.others.id, self.unassigned.id},
        )

    def test_the_reader_capability_is_checked_once_per_reader_not_once_per_conversation(self):
        self.set_policy('all')
        conversations = self.everything
        service_model = type(self.env['liwan.access.service'])
        original = service_model._liwan_has_capability
        checked = []

        def spy(model, user, capability, record=None, company=None):
            checked.append(capability)
            return original(model, user, capability, record=record, company=company)

        with patch.object(service_model, '_liwan_has_capability', autospec=True, side_effect=spy):
            conversations._liwan_notify_bus()
        readers = self.env.ref('liwan_inbox.group_cap_inbox_conversations_read').all_user_ids.filtered('active')
        self.assertGreater(len(readers), 1)
        # One read-capability check per reader, however many conversations the batch carries.
        self.assertEqual(checked.count(READ), len(readers))

    def test_visible_attachment_downloads(self):
        self.set_policy('assigned_only')
        message = self.mine.message_ids[0]
        attachment = self.env['ir.attachment'].create({
            'name': 'photo.txt', 'raw': b'bytes', 'mimetype': 'text/plain',
            'res_model': 'liwan.inbox.message', 'res_id': message.id,
        })
        path = f'/api/v1/inbox/messages/{message.id}/attachments/{attachment.id}/download'
        self.login(self.agent)
        response = self.get(path)
        self.assertEqual((response.status_code, response.content), (200, b'bytes'))
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.assertEqual(self.get(f'/api/v1/inbox/messages/{message.id}/attachments/999999/download').status_code, 404)
        listed = self.get(f'/api/v1/inbox/conversations/{self.mine.id}/messages').json()['items'][0]['attachments']
        self.assertEqual(listed, [{'id': attachment.id, 'name': 'photo.txt', 'mimetype': 'text/plain', 'size': 5}])

    def test_export_applies_the_policy_and_needs_the_capability(self):
        self.set_policy('assigned_only')
        self.login(self.agent)
        self.assertError(self.get('/api/v1/inbox/conversations/export.csv'), 403, 'forbidden')
        self.login(self.supervisor)
        full = self.get('/api/v1/inbox/conversations/export.csv')
        self.assertEqual(full.status_code, 200)
        self.assertTrue(full.headers['Content-Type'].startswith('text/csv'))
        self.assertIn(self.others.contact_id.name, full.text)
        filtered = self.get(f'/api/v1/inbox/conversations/export.csv?assignee={self.agent.id}')
        self.assertIn(self.mine.contact_id.name, filtered.text)
        self.assertNotIn(self.others.contact_id.name, filtered.text)

    def test_export_refuses_more_rows_than_the_limit_and_never_cuts_the_file(self):
        self.login(self.supervisor)
        url = '/api/v1/inbox/conversations/export.csv'
        with patch.object(csv_export, 'EXPORT_MAX_ROWS', 1):
            refused = self.get(url)
            self.assertError(refused, 422, 'export_too_large')
            details = refused.json()['details']
            self.assertEqual(details['max_rows'], 1)
            self.assertGreaterEqual(details['rows'], len(self.everything))
            exactly_at_the_limit = self.get(f'{url}?assignee={self.agent.id}')
            self.assertEqual(exactly_at_the_limit.status_code, 200)
            self.assertIn(self.mine.contact_id.name, exactly_at_the_limit.text)

    def test_export_neutralises_spreadsheet_formulas(self):
        self.set_policy('all')
        self.login(self.supervisor)
        for name in ('=HYPERLINK("http://x")', ' =1+1', '|cmd'):
            with self.subTest(name=name):
                self.mine.contact_id.name = name
                text = self.get('/api/v1/inbox/conversations/export.csv').text
                names = {row[1] for row in csv.reader(io.StringIO(text))}
                self.assertIn(f"'{name}", names)

    def test_form_answers_follow_the_conversation_visibility(self):
        flow = self.env['liwan.inbox.flow'].create({
            'channel_id': self.channel.id, 'name': 'Visible form', 'category': 'other', 'status': 'published',
            'provider_flow_id': '811000001',
        })
        by_conversation = {}
        for conversation in self.everything:
            message = self.env['liwan.inbox.message'].create({
                'conversation_id': conversation.id, 'company_id': conversation.company_id.id, 'direction': 'in',
                'kind': 'flow_response', 'body': 'Visible form', 'delivery_state': 'received',
            })
            by_conversation[conversation.id] = self.env['liwan.inbox.flow.submission'].create({
                'conversation_id': conversation.id, 'flow_id': flow.id, 'message_id': message.id, 'submitted_at': message.date,
            })

        def listed():
            items = self.get(f'/api/v1/inbox/flows/{flow.id}/submissions?limit=200').json()['items']
            return {row['conversation_id'] for row in items}

        def counted():
            return self.get(f'/api/v1/inbox/flows/{flow.id}').json()['submission_count']

        expectations = {
            'assigned_only': (self.agent, [self.mine]),
            'department': (self.agent, [self.mine, self.in_department, self.unassigned]),
            'all': (self.agent, list(self.everything)),
        }
        for policy, (user, visible) in expectations.items():
            self.set_policy(policy)
            self.login(user)
            self.assertEqual(listed(), {c.id for c in visible}, policy)
            self.assertEqual(counted(), len(visible), policy)
            for conversation in self.everything:
                response = self.get(f'/api/v1/inbox/conversations/{conversation.id}/flow-submissions')
                if conversation in visible:
                    self.assertEqual(response.json()['items'][0]['id'], by_conversation[conversation.id].id, policy)
                else:
                    self.assertError(response, 404, 'not_found')
        self.login(self.supervisor)
        for policy in ('assigned_only', 'department', 'all'):
            self.set_policy(policy)
            self.assertEqual(listed(), set(self.everything.ids), policy)


@tagged('post_install', '-at_install', 'liwan')
class TestBranchVisibility(LiwanInboxCase):
    """A branch conversation is visible only through the branch's own policy, never through the session's company policy.

    The tenant company's policy is `all` (narrowed to `assigned_only` in the case that pins the assign capability) and
    the branch's is `assigned_only`, so every difference comes from the company whose policy is applied to the row: a
    session working in the tenant company must not read a branch conversation that the branch policy hides, and a caller
    who may read in both companies reads each company's queue by that company's policy.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['res.company'].create({'name': 'Riyadh branch', 'parent_id': cls.env.company.id})
        cls.branch_channel = cls.make_channel(phone_id=BRANCH_PHONE_ID, owner_company_id=cls.branch.id)
        reader_exporter = cls._role('inbox_branch_reader_exporter', READ, EXPORT)
        branch_assigner = cls._role('inbox_branch_assigner', READ, ASSIGN)
        branch_responder = cls._role('inbox_branch_responder', READ, REPLY)
        cls.manager = cls._member('inbox_branch_manager', {cls.env.company: reader_exporter, cls.branch: reader_exporter})
        cls.branch_manager = cls._member('inbox_branch_supervisor', {cls.env.company: reader_exporter, cls.branch: branch_assigner})
        cls.branch_agent = cls._member('inbox_branch_agent', {cls.branch: branch_responder}, home=cls.branch)
        parent_campaigns = cls._role('inbox_branch_parent_campaigns', READ, CAMPAIGNS)
        parent_reader = cls._role('inbox_branch_parent_reader', READ)
        cls.parent_campaigns = cls._member('inbox_branch_parent_campaigns_manager', {
            cls.env.company: parent_campaigns, cls.branch: parent_reader,
        })
        cls.settings.visibility_policy = 'all'
        cls.branch_settings = cls.env['liwan.inbox.settings'].create({
            'company_id': cls.branch.id, 'visibility_policy': 'assigned_only',
        })
        cls.parent_mine = cls.make_conversation(assignee_id=cls.manager.id)
        cls.parent_others = cls.make_conversation(assignee_id=cls.agent.id)
        cls.branch_mine = cls.make_conversation(channel=cls.branch_channel, assignee_id=cls.manager.id)
        cls.branch_others = cls.make_conversation(channel=cls.branch_channel, assignee_id=cls.branch_agent.id)
        cls.branch_unassigned = cls.make_conversation(channel=cls.branch_channel)
        cls.everything = cls.parent_mine | cls.parent_others | cls.branch_mine | cls.branch_others | cls.branch_unassigned

    @classmethod
    def _role(cls, key, *capabilities):
        """A built-in role holding exactly `capabilities`.

        A built-in role belongs to no company, so one role is assignable in the tenant company and in its branch alike; a
        custom role is owned by the company that creates it and cannot be assigned in another.
        """
        return cls.env['liwan.access.role'].create({
            'key': key, 'name_ar': key, 'name_en': key, 'type': 'built_in',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', 'in', capabilities)]).ids)],
        })

    @classmethod
    def _member(cls, login, roles, home=None):
        """A user homed in `home` (the tenant company by default) and a member of the branch, holding `roles`.

        `roles` maps a company to the one role the user holds there, so the same account reads in both companies.
        """
        home = home or cls.env.company
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=home.id, company_ids=[Command.set((home | cls.branch).ids)],
        )
        for company, role in roles.items():
            cls.env['liwan.access.assignment'].create({
                'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
            })
        return user

    def listed(self):
        """The ids of this fixture's conversations the caller sees, and the route's own total count."""
        body = self.get('/api/v1/inbox/conversations?limit=200').json()
        return {row['id'] for row in body['items']} & set(self.everything.ids), body['total']

    def audience(self, conversation):
        """The partners the bus notifies for `conversation`."""
        conversation._liwan_notify_bus()
        self.env.cr.flush()
        return {partner for partner, payload in conversation_notices(self.env) if conversation.id in payload['ids']}

    def test_a_parent_session_does_not_show_an_assigned_only_branch_conversation_of_another_agent(self):
        self.login(self.manager)
        self.assertIn(self.branch.id, {company['id'] for company in self.get('/api/v1/me').json()['companies']})
        ids, total = self.listed()
        self.assertEqual(ids, {self.parent_mine.id, self.parent_others.id, self.branch_mine.id})
        self.assertEqual(total, 3)
        message = self.branch_others.message_ids[0]
        attachment = self.env['ir.attachment'].create({
            'name': 'branch.txt', 'raw': b'branch', 'mimetype': 'text/plain',
            'res_model': 'liwan.inbox.message', 'res_id': message.id,
        })
        base = f'/api/v1/inbox/conversations/{self.branch_others.id}'
        self.assertError(self.get(base), 404, 'not_found')
        self.assertError(self.get(f'{base}/messages'), 404, 'not_found')
        self.assertError(
            self.get(f'/api/v1/inbox/messages/{message.id}/attachments/{attachment.id}/download'), 404, 'not_found',
        )
        exported = self.get('/api/v1/inbox/conversations/export.csv')
        self.assertEqual(exported.status_code, 200)
        self.assertNotIn(self.branch_others.contact_id.name, exported.text)
        self.assertIn(self.parent_others.contact_id.name, exported.text)

    def test_an_assigned_branch_conversation_is_visible_to_its_agent(self):
        self.login(self.manager)
        ids, _total = self.listed()
        self.assertIn(self.branch_mine.id, ids)
        self.assertEqual(self.get(f'/api/v1/inbox/conversations/{self.branch_mine.id}').status_code, 200)

    def test_a_parent_session_with_the_branch_assignment_capability_sees_the_branch_queue(self):
        """The assign capability opens its own company's queue only.

        The caller holds `inbox.conversations.assign` in the branch, so every branch conversation is visible there, and
        holds only the read capability in the tenant company, whose `assigned_only` policy hides the conversations that
        are not assigned to the caller: no parent conversation appears.
        """
        self.settings.visibility_policy = 'assigned_only'
        self.login(self.branch_manager)
        ids, _total = self.listed()
        self.assertEqual(ids, {self.branch_mine.id, self.branch_others.id, self.branch_unassigned.id})

    def test_revoking_the_branch_read_capability_hides_its_conversations(self):
        self.env['liwan.access.assignment'].search([
            ('user_id', '=', self.manager.id), ('company_id', '=', self.branch.id),
        ]).unlink()
        self.login(self.manager)
        ids, total = self.listed()
        self.assertEqual(ids, {self.parent_mine.id, self.parent_others.id})
        self.assertEqual(total, 2)
        base = f'/api/v1/inbox/conversations/{self.branch_mine.id}'
        self.assertError(self.get(base), 404, 'not_found')
        self.assertError(self.get(f'{base}/messages'), 404, 'not_found')
        exported = self.get('/api/v1/inbox/conversations/export.csv')
        self.assertEqual(exported.status_code, 200)
        self.assertNotIn(self.branch_mine.contact_id.name, exported.text)
        self.assertIn(self.parent_others.contact_id.name, exported.text)

    def test_a_parent_campaign_grant_does_not_open_a_branch_contact_s_marketing(self):
        """`inbox.campaigns.manage` in the parent company is decided in the contact's own company, not the session's.

        The caller reads in both companies and manages campaigns in the tenant company only, so the branch contact is
        readable and the route passes. Before the fix the capability was read in the session company, so the
        conversation visibility test was skipped and the caller read the branch contact's consent and could change it.
        After the fix the capability is decided in the contact's company (the branch, where the caller holds no
        campaigns grant) and the caller falls back to the branch conversation visibility, which hides the contact:
        404 `not_found` on read and on write, and the contact's consent is untouched.
        """
        self.login(self.parent_campaigns)
        base = f'/api/v1/inbox/contacts/{self.branch_others.contact_id.id}/marketing'
        self.assertError(self.get(base), 404, 'not_found')
        self.assertError(self.api('PATCH', base, {'consent': {'state': 'opted_out'}}), 404, 'not_found')
        self.assertEqual(self.reload(self.branch_others.contact_id).marketing_consent, 'unknown')
        # The conversation-visibility fallback itself is unchanged: the branch agent assigned the conversation reads it.
        self.login(self.branch_agent)
        self.assertEqual(self.get(base).status_code, 200)

    def test_the_bus_audience_follows_the_same_per_company_policy(self):
        branch_audience = self.audience(self.branch_others)
        self.assertIn(self.branch_agent.partner_id.id, branch_audience)
        self.assertNotIn(self.manager.partner_id.id, branch_audience)
        parent_audience = self.audience(self.parent_others)
        self.assertIn(self.manager.partner_id.id, parent_audience)
        self.assertNotIn(self.branch_agent.partner_id.id, parent_audience)

    def test_a_parent_all_policy_does_not_make_the_branch_policy_all(self):
        self.login(self.manager)
        ids, _total = self.listed()
        self.assertIn(self.parent_others.id, ids)
        self.assertNotIn(self.branch_others.id, ids)
        self.assertEqual(self.get(f'/api/v1/inbox/conversations/{self.parent_others.id}').status_code, 200)
        self.assertError(
            self.get(f'/api/v1/inbox/conversations/{self.branch_others.id}'), 404, 'not_found',
        )

    def test_switching_to_the_branch_keeps_each_company_s_own_policy(self):
        """A branch-working session reads the branch queue by the branch's policy, and only that queue.

        The parent company sits above the working company, so a switched request is pinned to the branch and its
        descendants and the parent's conversations are outside its scope (`_liwan_branch_company_allowed`).
        """
        self.login(self.manager)
        switched = self.api('POST', '/api/v1/me/company', json={'company_id': self.branch.id})
        self.assertEqual((switched.status_code, switched.json()['company']['id']), (200, self.branch.id))
        ids, _total = self.listed()
        self.assertEqual(ids, {self.branch_mine.id})
        self.assertEqual(self.get(f'/api/v1/inbox/conversations/{self.branch_mine.id}').status_code, 200)
        self.assertError(
            self.get(f'/api/v1/inbox/conversations/{self.branch_others.id}'), 404, 'not_found',
        )

    def test_a_branch_conversation_alerts_the_branch_agents_only(self):
        """The alert names the customer, so its recipients are resolved in the conversation's own company.

        Both branch conversations alert the branch's available agent: the assigned one through its assignee, the
        unassigned one through the branch's readers, which the branch's `department` policy admits. The manager holds no
        reply capability and the tenant company's agents hold theirs in the tenant company only, so neither is a
        recipient; resolved with the session company the alert would name them instead.
        """
        self.branch_settings.visibility_policy = 'department'
        recipients = self.branch_others._liwan_alert_recipients()
        self.assertEqual(recipients, self.branch_agent)
        self.assertNotIn(self.manager, recipients)
        self.assertEqual(self.branch_unassigned._liwan_alert_recipients(), self.branch_agent)
