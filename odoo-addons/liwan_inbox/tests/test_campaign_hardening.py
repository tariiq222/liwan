# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
from datetime import timedelta
from unittest.mock import patch

import requests
from psycopg2.errors import SerializationFailure

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import new_test_user, tagged

from . import whatsapp_payloads as wa
from .campaign_common import BASE, FIRST_NAME, CampaignCase
from .common import PASSWORD
from .health_common import meta, meta_error, process
from .media_samples import PNG
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import whatsapp
from odoo.addons.liwan_inbox.models import batch
from odoo.addons.liwan_inbox.models.campaign_constants import PAUSE_REASONS

Message = 'liwan.inbox.message'


@tagged('post_install', '-at_install', 'liwan')
class TestCampaignSendClaim(CampaignCase):
    """A queued campaign message is claimed before it is sent, and the release of a paused campaign never deletes a claimed one."""

    def queued(self, count=1):
        contacts = [self.make_contact() for _ in range(count)]
        campaign = self.launched()
        self.run_campaigns()
        return campaign, [self.recipient_of(campaign, contact) for contact in contacts]

    def test_a_message_the_outbox_cannot_lock_is_not_sent_and_a_locked_one_is_not_released(self):
        campaign, (recipient,) = self.queued()
        message = recipient.message_id
        nothing = lambda records: records.browse()  # noqa: E731
        with patch.object(type(self.env[Message]), '_liwan_lock_available', nothing):
            mock = self.run_outbox()
        self.assertEqual((len(mock.calls), message.delivery_state), (0, 'queued'))
        campaign.action_pause()
        with patch.object(type(self.env[Message]), '_liwan_lock_available', nothing):
            self.run_campaigns()
        self.assertTrue(message.exists())
        self.run_campaigns()
        self.assertFalse(message.exists())
        self.assertEqual((recipient.state, recipient.dispatched_at), ('pending', False))

    def test_a_message_with_a_send_marker_is_left_to_the_interrupted_send_settlement(self):
        campaign, (marked, plain) = self.queued(2)
        marked.message_id.write({'send_token': 'abc', 'send_started_at': fields.Datetime.now() - timedelta(hours=2)})
        campaign.action_pause()
        self.run_campaigns()
        self.assertTrue(marked.message_id.exists())
        self.assertNotEqual(marked.state, 'pending')
        self.assertFalse(plain.message_id.exists())
        self.assertEqual((plain.state, plain.dispatched_at), ('pending', False))
        self.env[Message]._liwan_settle_interrupted_sends()
        self.assertEqual((marked.message_id.delivery_state, marked.message_id.unconfirmed), ('failed', True))
        # Never sent twice: after the settlement a resumed campaign sends the pending recipient, not the settled one.
        marked_address = marked.contact_id.identity_ids.address
        campaign.action_resume()
        self.run_campaigns(2)
        mock = self.run_outbox()
        self.assertEqual(marked.state, 'failed')
        self.assertEqual([call for call in mock.calls if call[2].get('to') == marked_address], [])
        self.assertEqual(plain.state, 'sent')

    def test_a_cancelled_message_whose_recipient_was_purged_is_never_sent_and_is_removed(self):
        campaign, (recipient,) = self.queued()
        message = recipient.message_id
        campaign.action_cancel()
        set_probe_feature(self, key='inbox.campaigns', enabled=False)
        self.run_campaigns()  # the module is off: the dispatcher removes nothing
        campaign.completed_at = fields.Datetime.now() - timedelta(days=800)
        self.env['liwan.inbox.campaign']._liwan_purge_marketing(self.env.company, fields.Datetime.now() - timedelta(days=700))
        self.assertFalse(recipient.exists())
        self.assertEqual(message.delivery_state, 'queued')
        self.assertEqual(self.run_outbox().calls, [])
        set_probe_feature(self, key='inbox.campaigns', enabled=True)
        self.assertEqual(self.run_outbox().calls, [])
        self.assertEqual(message.delivery_state, 'queued')
        self.run_campaigns()
        self.assertFalse(message.exists())

    def test_the_send_rechecks_that_the_campaign_is_still_running(self):
        campaign, (recipient,) = self.queued()
        campaign.action_pause()
        with patch.object(requests, 'request') as request:
            recipient.message_id._liwan_deliver()
        self.assertEqual((request.call_count, recipient.message_id.delivery_state), (0, 'queued'))

    def test_a_message_deleted_while_the_batch_runs_does_not_abort_it(self):
        _campaign, (first, second) = self.queued(2)
        first_message, second_message = first.message_id, second.message_id
        original = type(self.env[Message])._liwan_deliver

        def deliver(message, answered=None):
            if message == first_message:
                second_message.unlink()
            return original(message, answered)

        with patch.object(type(self.env[Message]), '_liwan_deliver', deliver):
            mock = self.run_outbox()
        self.assertEqual((len(mock.calls), first.state), (1, 'sent'))
        self.env[Message]._liwan_unexpected_failure(second_message, RuntimeError())

    def test_a_pause_right_after_the_selection_sends_nothing_more(self):
        campaign, (first, second) = self.queued(2)
        original = type(self.env[Message])._liwan_deliver

        def deliver(message, answered=None):
            original(message, answered)
            if message == first.message_id:
                campaign.action_pause()

        with patch.object(type(self.env[Message]), '_liwan_deliver', deliver):
            mock = self.run_outbox()
        self.assertEqual(len(mock.calls), 1)
        self.assertEqual(second.state, 'queued')

    def test_a_conflict_after_the_provider_answered_never_sends_the_message_again(self):
        _campaign, (recipient,) = self.queued()
        with patch.object(type(self.env[Message]), '_liwan_mark_sent', side_effect=SerializationFailure):
            mock = self.run_outbox()
        self.run_outbox(mock)
        self.assertEqual(len(mock.calls), 1)
        self.assertEqual((recipient.message_id.delivery_state, recipient.message_id.unconfirmed), ('failed', True))


@tagged('post_install', '-at_install', 'liwan')
class TestCampaignCompanies(CampaignCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['res.company'].create({'name': 'Branch', 'parent_id': cls.env.company.id})
        cls.foreign_tag = cls.env['liwan.inbox.tag'].create({'name': 'foreign', 'company_id': cls.branch.id})
        cls.foreign_audience = cls.env['liwan.inbox.audience'].create({'name': 'Foreign', 'company_id': cls.branch.id})
        cls.branch_user = new_test_user(
            cls.env, login='inbox_branch_campaigns', password=PASSWORD, name='branch', groups='liwan_core.group_employee',
        )
        cls.branch_user.company_ids = [Command.link(cls.branch.id)]
        role = cls.env['liwan.access.role'].create({
            'key': 'inbox_branch_campaigns', 'name_ar': 'x', 'name_en': 'x', 'type': 'custom',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', '=', 'inbox.campaigns.manage')]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.branch_user, [{'role_id': role.id, 'company_id': cls.env.company.id}])
        cls.branch_session = new_test_user(
            cls.env, login='inbox_branch_session', password=PASSWORD, name='branch session', groups='liwan_core.group_employee',
            company_id=cls.branch.id, company_ids=[Command.set((cls.env.company | cls.branch).ids)],
        )

    def grant_campaigns(self, user, *companies):
        """`inbox.campaigns.manage` for `user` in exactly `companies`, through one built-in role.

        A built-in role belongs to no company, so it is assignable in the branch; the service replaces the home
        company's assignments only, so another company's row is created directly. The route gate pins every company
        holding the key, so a grant the session company lacks still admits the route.
        """
        role = self.env['liwan.access.role'].create({
            'key': 'inbox_campaigns_' + '_'.join(str(company.id) for company in companies),
            'name_ar': 'x', 'name_en': 'x', 'type': 'built_in',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', '=', 'inbox.campaigns.manage'),
            ]).ids)],
        })
        home = user.company_id
        self.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': role.id, 'company_id': home.id}] if home in companies else [],
        )
        for company in companies:
            if company != home:
                self.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
                })
        return role

    def test_a_campaign_grant_in_a_branch_never_acts_on_the_tenant_s_campaign(self):
        """Every campaign action is decided in the campaign's own company, not the session's.

        The session works in the tenant company and the caller holds `inbox.campaigns.manage` in the branch only, so
        the route gate pins the branch and admits the route. The action is decided in the campaign's own company, where
        the caller holds nothing: 403 `forbidden` on read, patch, launch, cancel, retry, the recipients list and
        delete, and the campaign is untouched. The record rule already answers 403 for the tenant campaign here,
        because the ACL projection carries the pinned scope; the route's own check states the same refusal before any
        record rule is reached.
        """
        self.grant_campaigns(self.branch_user, self.branch)
        campaign = self.make_campaign()
        path = f'{BASE}/campaigns/{campaign.id}'
        self.authenticate(self.branch_user.login, PASSWORD)
        for method, target, body in (
            ('GET', path, None),
            ('PATCH', path, {'name': 'Renamed'}),
            ('POST', f'{path}/launch', {}),
            ('POST', f'{path}/cancel', {}),
            ('POST', f'{path}/retry', {}),
            ('GET', f'{path}/recipients', None),
        ):
            with self.subTest(request=f'{method} {target}'):
                self.assertError(self.api(method, target, body), 403, 'forbidden')
        self.assertError(self.api('DELETE', path), 403, 'forbidden')
        self.assertTrue(campaign.exists())
        self.assertEqual((self.reload(campaign).state, campaign.name), ('draft', 'Spring offer'))

    def test_a_branch_campaign_is_acted_on_in_its_own_company_from_a_tenant_session(self):
        """The same caller, working in the tenant, acts on a branch campaign they manage there.

        The campaign, its channel and its audience are the branch's and the session works in the tenant company.
        Before the fix the patch still resolved its channel and audience in the session company, so it answered 422
        `invalid` for records the caller may use; resolving in the campaign's own company answers 200.
        """
        self.grant_campaigns(self.branch_user, self.branch)
        branch_channel = self.make_channel(phone_id='100000000095', owner_company_id=self.branch.id)
        campaign = self.make_campaign(
            audience=self.env['liwan.inbox.audience'].create({'name': 'Branch', 'company_id': self.branch.id}),
            template=self.make_template(channel=branch_channel, category='marketing', body='Hi {{1}}', company_id=self.branch.id),
            channel=branch_channel, company_id=self.branch.id,
        )
        audience = self.env['liwan.inbox.audience'].create({'name': 'Branch VIP', 'company_id': self.branch.id})
        self.authenticate(self.branch_user.login, PASSWORD)
        path = f'{BASE}/campaigns/{campaign.id}'
        response = self.api('PATCH', path, {'channel_id': branch_channel.id, 'audience_id': audience.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['audience']['id'], audience.id)
        self.assertEqual(self.get(f'{path}/recipients').status_code, 200)

    def test_a_tenant_campaign_grant_never_acts_on_a_branch_campaign(self):
        """The mirror: a grant in the tenant company only, with the session working in the branch.

        The branch is the session company, so the branch campaign is reachable and the route gate admits it; the
        caller holds `inbox.campaigns.manage` in the tenant company only. The action is decided in the campaign's own
        company, where the caller holds nothing: 403 `forbidden`, and the caller granted in the campaign's company
        reads it (200).
        """
        self.grant_campaigns(self.branch_session, self.env.company)
        branch_channel = self.make_channel(phone_id='100000000094', owner_company_id=self.branch.id)
        campaign = self.make_campaign(
            audience=self.env['liwan.inbox.audience'].create({'name': 'Branch', 'company_id': self.branch.id}),
            template=self.make_template(channel=branch_channel, category='marketing', body='Hi {{1}}', company_id=self.branch.id),
            channel=branch_channel, company_id=self.branch.id,
        )
        self.authenticate(self.branch_session.login, PASSWORD)
        path = f'{BASE}/campaigns/{campaign.id}'
        self.assertError(self.get(path), 403, 'forbidden')
        self.assertError(self.api('PATCH', path, {'name': 'Renamed'}), 403, 'forbidden')
        self.assertError(self.api('POST', f'{path}/launch', {}), 403, 'forbidden')
        self.assertEqual(self.reload(campaign).name, 'Spring offer')
        self.grant_campaigns(self.branch_session, self.branch, self.env.company)
        self.assertEqual(self.get(path).status_code, 200)

    def test_create_and_preview_are_judged_in_the_working_company(self):
        """A campaign is created in the working company, so that is where the capability is decided.

        The caller holds `inbox.campaigns.manage` in the branch only while the session works in the tenant company, so
        the gate admits the route and a create would make a tenant campaign the caller does not manage. Before the fix
        the create answered 422 `invalid` on the tenant channel, a payload refusal for a route that was never authorized
        there. Both routes answer 403 `forbidden` now, and the caller who holds the capability in the working company
        still creates (201) and previews (200).
        """
        self.grant_campaigns(self.branch_user, self.branch)
        self.authenticate(self.branch_user.login, PASSWORD)
        body = {
            'name': 'Spring offer', 'channel_id': self.channel.id, 'template_id': self.template.id,
            'audience_id': self.audience.id, 'params': [FIRST_NAME], 'header_attachment_id': None,
            'scheduled_at': None, 'send_within_hours': False, 'daily_cap': 0,
        }
        preview = {'template_id': self.template.id, 'params': [FIRST_NAME]}
        self.assertError(self.api('POST', f'{BASE}/campaigns', body), 403, 'forbidden')
        self.assertError(self.api('POST', f'{BASE}/campaigns/preview', preview), 403, 'forbidden')
        self.assertFalse(self.env['liwan.inbox.campaign'].search([('company_id', '=', self.env.company.id)]))
        self.grant_campaigns(self.branch_user, self.env.company, self.branch)
        self.assertEqual(self.api('POST', f'{BASE}/campaigns', body).status_code, 201)
        self.assertEqual(self.api('POST', f'{BASE}/campaigns/preview', preview).status_code, 200)

    def test_the_import_is_judged_in_the_importing_company(self):
        """The import creates and tags contacts of the importing company, where the capability is decided.

        The caller holds `inbox.campaigns.manage` in the branch only while the session works in the tenant company, so
        before the fix the gate admitted the route and the import ran in the tenant company, where it answered 422
        `invalid` from the settings row it looked up through the pinned scope, instead of refusing a caller who manages
        nothing there. It answers 403 `forbidden` now and changes nothing. The caller who holds the capability in both
        imports into the tenant, and the branch contact holding the same number is left alone: the import resolves its
        contacts in the importing company (created 1, updated 0).
        """
        number = '966501117777'
        branch_contact = self.env['liwan.inbox.contact'].create({
            'name': 'Branch Customer', 'phone': f'+{number}', 'company_id': self.branch.id,
        })
        self.env['liwan.inbox.contact.identity'].create({
            'contact_id': branch_contact.id, 'company_id': self.branch.id, 'channel_kind': 'whatsapp', 'address': number,
        })
        body = {'name': 'a.csv', 'data': base64.b64encode(f'phone\n+{number}\n'.encode()).decode(), 'tag_ids': [], 'consent': 'unknown'}
        self.grant_campaigns(self.branch_user, self.branch)
        self.authenticate(self.branch_user.login, PASSWORD)
        self.assertError(self.api('POST', f'{BASE}/contacts/import', body), 403, 'forbidden')
        self.assertFalse(self.env['liwan.inbox.contact.identity'].search([
            ('company_id', '=', self.env.company.id), ('address', '=', number),
        ]))
        self.grant_campaigns(self.branch_user, self.env.company, self.branch)
        result = self.api('POST', f'{BASE}/contacts/import', body).json()
        self.assertEqual((result['created'], result['updated']), (1, 0))
        self.assertFalse(self.reload(branch_contact).tag_ids)

    def test_the_models_refuse_records_of_another_company(self):
        branch_channel = self.make_channel(phone_id='100000000099', owner_company_id=self.branch.id)
        branch_template = self.make_template(channel=branch_channel, category='marketing', body='Hi {{1}}', company_id=self.branch.id)
        for values in (
            {'audience': self.foreign_audience},
            {'channel': branch_channel, 'template': self.make_template(channel=branch_channel, category='marketing', body='Hi {{1}}', company_id=self.env.company.id)},
            {'template': branch_template, 'channel': self.channel},
        ):
            with self.subTest(values=list(values)), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.make_campaign(**values)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env['liwan.inbox.audience'].create({'name': 'Mixed', 'tag_ids': [Command.set(self.foreign_tag.ids)]})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.make_contact(tags=[self.foreign_tag])

    def test_a_branch_user_cannot_mix_companies_through_the_api(self):
        self.authenticate(self.branch_user.login, PASSWORD)
        body = {
            'name': 'x', 'channel_id': self.channel.id, 'template_id': self.template.id, 'audience_id': self.foreign_audience.id,
            'params': [FIRST_NAME], 'header_attachment_id': None, 'scheduled_at': None, 'send_within_hours': False, 'daily_cap': 0,
        }
        self.assertError(self.api('POST', f'{BASE}/campaigns', body), 422, 'invalid')
        self.assertError(self.api('POST', f'{BASE}/audiences', {
            'name': 'mixed', 'tag_ids': [self.foreign_tag.id], 'tag_match': 'any', 'exclude_tag_ids': [], 'active_within_days': 0,
        }), 422, 'invalid')
        contact = self.make_contact()
        self.assertError(self.api('PATCH', f'{BASE}/contacts/{contact.id}/marketing', {'tag_ids': [self.foreign_tag.id]}), 422, 'invalid')
        data = base64.b64encode(b'phone\n+966501119999\n').decode()
        self.assertError(self.api('POST', f'{BASE}/contacts/import', {
            'name': 'a.csv', 'data': data, 'tag_ids': [self.foreign_tag.id], 'consent': 'unknown'}), 422, 'invalid')

    def test_the_import_stays_in_the_current_company_and_the_send_refuses_a_contact_of_another_company(self):
        foreign = self.env['liwan.inbox.contact'].create({'name': 'Foreign', 'phone': '+966501118888', 'company_id': self.branch.id})
        self.env['liwan.inbox.contact.identity'].create({
            'contact_id': foreign.id, 'company_id': self.branch.id, 'channel_kind': 'whatsapp', 'address': '966501118888',
        })
        self.authenticate(self.branch_user.login, PASSWORD)
        data = base64.b64encode(b'phone,tags\n+966501118888,foreign\n+966501118888x,\n').decode()
        result = self.api('POST', f'{BASE}/contacts/import', {'name': 'a.csv', 'data': data, 'tag_ids': [], 'consent': 'unknown'}).json()
        self.assertEqual((result['created'], result['updated']), (0, 0))
        self.assertIn('unknown tag', result['errors'][0]['message'])
        plain = base64.b64encode(b'phone\n+966501118888\n').decode()
        result = self.api('POST', f'{BASE}/contacts/import', {'name': 'a.csv', 'data': plain, 'tag_ids': [], 'consent': 'unknown'}).json()
        self.assertEqual((result['created'], result['updated']), (1, 0))
        self.assertFalse(foreign.tag_ids)
        campaign = self.make_campaign()
        self.assertError(self.api('POST', f'{BASE}/campaigns/{campaign.id}/test', {'contact_id': foreign.id}), 422, 'invalid')

    def test_a_test_send_never_reaches_a_contact_of_another_company(self):
        """A branch campaign refuses a contact of the tenant company, and the model refuses it before any send work.

        The caller manages campaigns in the tenant company and in the branch (a branch campaign enters the routes'
        capability scope only when the branch holds the grant), so the route reaches the branch campaign; the contact
        belongs to the tenant company. Before the fix the test send resolved the contact in the session company, judged
        the send with the branch consent policy, created a branch identity for the tenant contact and queued the message
        in a branch conversation, which let the branch channel's webhook write consent into the tenant contact. The
        refusal is the existing 422 `invalid` shape, and it leaves the contact, its identities and the branch queue
        untouched.
        """
        self.grant_campaigns(self.branch_user, self.env.company, self.branch)
        branch_channel = self.make_channel(phone_id='100000000098', owner_company_id=self.branch.id)
        campaign = self.make_campaign(
            audience=self.env['liwan.inbox.audience'].create({'name': 'Branch', 'company_id': self.branch.id}),
            template=self.make_template(channel=branch_channel, category='marketing', body='Hi {{1}}', company_id=self.branch.id),
            channel=branch_channel, company_id=self.branch.id,
        )
        contact = self.make_contact()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            campaign._liwan_send_test(contact)
        self.authenticate(self.branch_user.login, PASSWORD)
        self.assertError(self.api('POST', f'{BASE}/campaigns/{campaign.id}/test', {'contact_id': contact.id}), 422, 'invalid')
        self.assertFalse(self.env['liwan.inbox.contact.identity'].search([
            ('company_id', '=', self.branch.id), ('contact_id', '=', contact.id),
        ]))
        self.assertFalse(self.env['liwan.inbox.message'].search_count([
            ('company_id', '=', self.branch.id), ('conversation_id.contact_id', '=', contact.id),
        ]))
        self.assertEqual(self.reload(contact).marketing_consent, 'opted_in')

    def test_a_test_send_from_a_parent_session_reaches_a_branch_contact(self):
        """The test send resolves its contact in the campaign's company, so a branch campaign sends from a parent session.

        The campaign, its channel and its contact are the branch's, and the caller's session works in the tenant company
        while holding `inbox.campaigns.manage` in both. Reverting the resolution in `test_send` to the session company
        would look the branch contact up among the tenant's contacts and answer 422 `invalid`; here the send answers
        200, queues exactly one message in a branch conversation and leaves the tenant contact that holds the same
        number with its own consent and no branch identity or message.
        """
        self.grant_campaigns(self.branch_user, self.env.company, self.branch)
        branch_channel = self.make_channel(phone_id='100000000097', owner_company_id=self.branch.id)
        campaign = self.make_campaign(
            audience=self.env['liwan.inbox.audience'].create({'name': 'Branch', 'company_id': self.branch.id}),
            template=self.make_template(channel=branch_channel, category='marketing', body='Hi {{1}}', company_id=self.branch.id),
            channel=branch_channel, company_id=self.branch.id,
        )
        tenant = self.make_contact(address='966501119000')
        contact = self.env['liwan.inbox.contact'].create({
            'name': 'Branch Customer', 'phone': '+966501119000', 'company_id': self.branch.id,
        })
        contact._liwan_record_consent('opted_in', 'agent', note='test')
        self.env['liwan.inbox.contact.identity'].create({
            'contact_id': contact.id, 'company_id': self.branch.id, 'channel_kind': 'whatsapp', 'address': '966501119000',
        })
        self.authenticate(self.branch_user.login, PASSWORD)
        response = self.api('POST', f'{BASE}/campaigns/{campaign.id}/test', {'contact_id': contact.id})
        self.assertEqual(response.status_code, 200, response.text)
        message = self.env['liwan.inbox.message'].browse(response.json()['message_id'])
        self.assertEqual((message.company_id, message.delivery_state), (self.branch, 'queued'))
        self.assertEqual(message.conversation_id.company_id, self.branch)
        self.assertEqual(message.conversation_id.contact_id, contact)
        self.assertEqual(self.env['liwan.inbox.message'].search_count([
            ('company_id', '=', self.branch.id), ('conversation_id.contact_id', '=', contact.id),
        ]), 1)
        self.assertEqual(self.reload(tenant).marketing_consent, 'opted_in')
        self.assertFalse(self.env['liwan.inbox.contact.identity'].search([
            ('company_id', '=', self.branch.id), ('contact_id', '=', tenant.id),
        ]))
        self.assertFalse(self.env['liwan.inbox.message'].search_count([
            ('company_id', '=', self.branch.id), ('conversation_id.contact_id', '=', tenant.id),
        ]))

    def test_a_legacy_identity_never_writes_consent_onto_another_company_s_contact(self):
        """An identity of the branch that still names a tenant contact is skipped, like an unknown number.

        The row was possible before this branch: the preference webhook resolves the customer by the channel's company,
        kind and address, so an identity carrying the branch's company could name a contact of the tenant company and a
        `stop` there wrote an opt-out onto that contact. The decision belongs to the identity's own company, so the
        tenant contact keeps its consent and gets no `whatsapp` event.
        """
        tenant = self.make_contact(address='966501119001')
        self.env['liwan.inbox.contact.identity'].create({
            'contact_id': tenant.id, 'company_id': self.branch.id, 'channel_kind': 'whatsapp', 'address': '966501119001',
        })
        branch_channel = self.make_channel(phone_id='100000000096', owner_company_id=self.branch.id)
        payload = self.keyword_event('966501119001', 'stop')
        payload['entry'][0]['changes'][0]['value']['metadata']['phone_number_id'] = branch_channel.phone_number_id
        process(self, branch_channel, payload)
        self.assertEqual(self.reload(tenant).marketing_consent, 'opted_in')
        self.assertFalse(self.env['liwan.inbox.contact.consent'].search([
            ('contact_id', '=', tenant.id), ('source', '=', 'whatsapp'),
        ]))

    def branch_session_user(self, login):
        """A user homed in the branch and a member of the tenant too, so the session works in the branch.

        The branch is where that session works and where these audiences live; the assignments `grant_campaigns_to`
        writes are elsewhere, so a route that answers in the session company admits it without the grant.
        """
        return new_test_user(
            self.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=self.branch.id, company_ids=[Command.set((self.branch | self.env.company).ids)],
        )

    def grant_campaigns_to(self, user, *companies):
        """`inbox.campaigns.manage` for `user` in exactly `companies`, through one built-in role.

        A built-in role belongs to no company, so it is assignable outside the home company; the service replaces the
        home company's assignments only, so another company's row is created directly.
        """
        role = self.env['liwan.access.role'].create({
            'key': f'inbox_audiences_{user.login}_' + '_'.join(str(company.id) for company in companies),
            'name_ar': 'x', 'name_en': 'x', 'type': 'built_in',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', '=', 'inbox.campaigns.manage'),
            ]).ids)],
        })
        home = user.company_id
        self.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': role.id, 'company_id': home.id}] if home in companies else [],
        )
        for company in companies:
            if company != home:
                self.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
                })
        return role

    def test_a_campaign_grant_in_the_tenant_never_acts_on_a_branch_audience(self):
        """Every action on an existing audience is decided in the audience's own company, not the session's.

        The session works in the branch and the caller holds `inbox.campaigns.manage` in the tenant company only. The
        current code already answers 403 `forbidden` on read, patch, delete and the members list, because a branch
        session reaches no grant at all; the route now states the same refusal in the audience's own company, before
        a record rule is reached, and the audience keeps its row and its name.
        """
        user = self.branch_session_user('inbox_audience_tenant_grant')
        self.grant_campaigns_to(user, self.env.company)
        self.authenticate(user.login, PASSWORD)
        path = f'{BASE}/audiences/{self.foreign_audience.id}'
        for method, target, body in (
            ('GET', path, None),
            ('PATCH', path, {'name': 'Renamed'}),
            ('GET', f'{path}/members', None),
        ):
            with self.subTest(request=f'{method} {target}'):
                self.assertError(self.api(method, target, body), 403, 'forbidden')
        self.assertError(self.api('DELETE', path), 403, 'forbidden')
        self.assertTrue(self.foreign_audience.exists())
        self.assertEqual(self.reload(self.foreign_audience).name, 'Foreign')

    def test_a_branch_audience_is_acted_on_in_its_own_company_from_a_tenant_session(self):
        """The caller who manages the audience's company acts on it while the session works in the tenant.

        The branch audience and its tag are the branch's, the caller manages campaigns in the branch only and the
        session works in the tenant company. On the current code the patch resolves its tags in the session company,
        so it answers 422 `invalid` that the tag of the audience's own company does not exist; resolving them in the
        audience's company answers 200 with the tag written. The members list reads the branch contacts (200) and
        delete answers 204.
        """
        self.grant_campaigns_to(self.branch_user, self.branch)
        contact = self.env['liwan.inbox.contact'].create({
            'name': 'Branch Customer', 'company_id': self.branch.id, 'tag_ids': [Command.set(self.foreign_tag.ids)],
        })
        self.authenticate(self.branch_user.login, PASSWORD)
        path = f'{BASE}/audiences/{self.foreign_audience.id}'
        response = self.api('PATCH', path, {'name': 'Branch VIP', 'tag_ids': [self.foreign_tag.id]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()['name'], [tag['id'] for tag in response.json()['tags']]), ('Branch VIP', [self.foreign_tag.id]))
        members = self.get(f'{path}/members')
        self.assertEqual(members.status_code, 200, members.text)
        self.assertEqual([item['id'] for item in members.json()['items']], [contact.id])
        # The list is decided per record, in the company of each audience, so it shows the branch's and not the tenant's.
        self.assertEqual([item['id'] for item in self.get(f'{BASE}/audiences').json()['items']], [self.foreign_audience.id])
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        self.assertFalse(self.foreign_audience.exists())

    def test_a_create_is_judged_in_the_working_company(self):
        """An audience is created in the working company, so that is where the capability is decided.

        The session works in the branch and the caller holds `inbox.campaigns.manage` in the tenant company only, so
        the current code refuses the create with 403 `forbidden` (a branch session reaches no grant) and the route now
        decides it in the working company before the payload is parsed; nothing is created. The caller granted in the
        working company creates (201) and the row is the branch's.
        """
        user = self.branch_session_user('inbox_audience_working_company')
        self.grant_campaigns_to(user, self.env.company)
        self.authenticate(user.login, PASSWORD)
        body = {'name': 'Branch picks', 'tag_ids': [], 'tag_match': 'any', 'exclude_tag_ids': [], 'active_within_days': 0}
        self.assertError(self.api('POST', f'{BASE}/audiences', body), 403, 'forbidden')
        self.assertFalse(self.env['liwan.inbox.audience'].search([('name', '=', 'Branch picks')]))
        self.grant_campaigns_to(user, self.env.company, self.branch)
        created = self.api('POST', f'{BASE}/audiences', body)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()['name'], 'Branch picks')
        self.assertEqual(self.env['liwan.inbox.audience'].browse(created.json()['id']).company_id, self.branch)


@tagged('post_install', '-at_install', 'liwan')
class TestCampaignMedia(CampaignCase):

    def media_campaign(self):
        template = self.make_template(category='marketing', body='Hi {{1}}', header_type='image')
        attachment = self.env['ir.attachment'].create({
            'name': 'offer.png', 'raw': PNG, 'mimetype': 'image/png', 'res_model': 'liwan.inbox.campaign', 'res_id': 0,
        })
        campaign = self.launched(template=template, header_attachment_id=attachment.id)
        attachment.res_id = campaign.id  # as the create route leaves it
        return campaign

    def meta_with_media(self, uploads):
        sends = self.sending_meta()

        def answer(method, url, **kwargs):
            if url.endswith('/media'):
                uploads.append(url)
                return meta({'id': f'media-{len(uploads)}'})
            return sends(method, url, **kwargs)

        return answer

    def test_the_media_id_is_uploaded_again_after_25_days(self):
        self.make_contact()
        campaign = self.media_campaign()
        uploads = []
        with patch.object(requests, 'request', side_effect=self.meta_with_media(uploads)):
            self.run_campaigns()
            self.assertEqual((campaign.header_media_id, len(uploads)), ('media-1', 1))
            campaign.header_media_uploaded_at = fields.Datetime.now() - timedelta(days=24)
            campaign._liwan_header_media()
            self.assertEqual(len(uploads), 1)
            campaign.header_media_uploaded_at = fields.Datetime.now() - timedelta(days=26)
            campaign._liwan_header_media()
        self.assertEqual((campaign.header_media_id, len(uploads)), ('media-2', 2))
        self.assertGreater(campaign.header_media_uploaded_at, fields.Datetime.now() - timedelta(minutes=5))

    def test_media_error_codes_release_the_recipient_and_upload_the_file_again(self):
        contact = self.make_contact()
        campaign = self.media_campaign()
        uploads = []
        with patch.object(requests, 'request', side_effect=self.meta_with_media(uploads)):
            self.run_campaigns()
            self.env[Message]._liwan_run_outbox()
            recipient = self.recipient_of(campaign, contact)
            self.assertEqual(recipient.state, 'sent')
            for code in (131052, 131053):
                self.fail_status(recipient.message_id, code, 'media')
                self.assertEqual((recipient.state, recipient.failure, campaign.state, campaign.header_media_id), ('pending', False, 'running', False), code)
                self.run_campaigns()
                self.env[Message]._liwan_run_outbox()
                self.assertEqual(recipient.state, 'sent', code)
        self.assertEqual(len(uploads), 3)

    # refused uploads

    def started(self, contacts=1, media=()):
        """(a media campaign whose first batch was sent on `media-1`, its recipients, the uploads), with Meta mocked until the test ends.

        `media` is what Meta answers (or the exception it ends in) to the first uploads, before it accepts one.
        """
        uploads, failing = [], list(media)
        answer = self.meta_with_media(uploads)

        def respond(method, url, **kwargs):
            if not (failing and url.endswith('/media')):
                return answer(method, url, **kwargs)
            failure = failing.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return failure

        self.enterContext(patch.object(requests, 'request', side_effect=respond))
        for _ in range(contacts):
            self.make_contact()
        campaign = self.media_campaign()
        self.send_round()
        return campaign, self.recipients(campaign), uploads

    def send_round(self):
        self.run_campaigns()
        self.env[Message]._liwan_run_outbox()
        self.env.invalidate_all()

    def refuse(self, recipient, code=131053):
        self.fail_status(recipient.message_id, code, 'media')

    def deliver_status(self, recipient, state='delivered'):
        update = whatsapp.StatusUpdate(recipient.message_id.provider_message_id, state, fields.Datetime.now(), None)
        self.env[Message]._liwan_apply_status(update)
        self.env.invalidate_all()

    def refused_three_times(self, contacts=1):
        """A campaign Meta refused three uploads of: paused, with every recipient pending."""
        campaign, recipients, uploads = self.started(contacts)
        for recipient in recipients:
            self.refuse(recipient)
        for _ in range(2):
            self.send_round()
            self.refuse(recipients[0])
        self.assertEqual((campaign.state, campaign.pause_reason, len(uploads)), ('paused', 'header_media', 3))
        return campaign, recipients, uploads

    def age_sent(self, message, minutes):
        """Move the last change of `message`, which is its send, `minutes` into the past."""
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE liwan_inbox_message SET write_date = %s WHERE id = %s',
            [fields.Datetime.now() - timedelta(minutes=minutes), message.id],
        )
        self.env.invalidate_all()

    def assert_recovers(self, state):
        campaign, recipient, uploads = self.started()
        for failures in (1, 2):
            self.refuse(recipient)
            self.assertEqual((campaign.state, campaign.header_failures), ('running', failures))
            self.send_round()
        self.deliver_status(recipient, state)
        self.assertEqual((campaign.state, campaign.header_failures, recipient.state), ('running', 0, state))
        self.assertEqual((campaign.header_media_id, len(uploads)), ('media-3', 3))

    def test_two_refused_uploads_then_a_delivery_keep_the_campaign_running_with_no_failure_counted(self):
        self.assert_recovers('delivered')

    def test_two_refused_uploads_then_a_read_keep_the_campaign_running_with_no_failure_counted(self):
        self.assert_recovers('read')

    def test_the_third_refused_upload_pauses_removes_the_queue_and_sends_nothing_more(self):
        campaign, recipients, uploads = self.started(contacts=3)
        self.refuse(recipients[0], 131052)
        self.send_round()
        self.refuse(recipients[0], 131053)
        self.send_round()
        for recipient in recipients[1:]:
            self.refuse(recipient)  # the rest of the first batch: the same old upload
        self.run_campaigns()
        queued = recipients.message_id.filtered(lambda message: message.delivery_state == 'queued')
        self.assertEqual((len(uploads), len(queued), campaign.header_failures), (3, 1, 2))
        self.refuse(recipients[0])
        self.assertEqual(
            (campaign.state, campaign.pause_reason, campaign.pause_detail, campaign.header_failures, campaign.header_media_id),
            ('paused', 'header_media', False, 3, False),
        )
        self.send_round()
        self.assertFalse(queued.exists())
        self.assertEqual(set(recipients.mapped('state')), {'pending'})
        sent = self.env[Message].search_count([('campaign_id', '=', campaign.id)])
        for _ in range(3):
            self.send_round()
        self.assertEqual((self.env[Message].search_count([('campaign_id', '=', campaign.id)]), len(uploads)), (sent, 3))

    def test_a_batch_failing_on_one_upload_counts_once(self):
        campaign, recipients, uploads = self.started(contacts=4)
        self.assertEqual(set(recipients.message_id.mapped('media_id')), {'media-1'})
        for recipient in recipients:
            self.refuse(recipient)
        self.assertEqual((campaign.state, campaign.header_failures, len(uploads)), ('running', 1, 1))
        self.assertEqual(set(recipients.mapped('state')), {'pending'})

    def test_a_late_outcome_of_an_older_upload_neither_counts_nor_touches_the_new_file(self):
        campaign, (first, late, delivered), _uploads = self.started(contacts=3)
        self.refuse(first)
        self.send_round()
        self.assertEqual((first.message_id.media_id, campaign.header_media_id, campaign.header_failures), ('media-2', 'media-2', 1))
        uploaded_at = campaign.header_media_uploaded_at
        self.refuse(late)
        self.deliver_status(delivered)
        self.assertEqual(
            (campaign.header_media_id, campaign.header_media_uploaded_at, campaign.header_failures), ('media-2', uploaded_at, 1),
        )
        self.assertEqual((late.state, delivered.state), ('pending', 'delivered'))
        self.deliver_status(first)
        self.assertEqual(campaign.header_failures, 0)

    def test_the_third_refused_upload_of_a_finished_campaign_leaves_it_paused(self):
        campaign, recipient, _uploads = self.started()
        for _ in range(2):
            self.refuse(recipient)
            self.send_round()
        self.run_campaigns()
        self.assertEqual((campaign.state, campaign.header_failures), ('done', 2))
        self.refuse(recipient)
        self.assertEqual(
            (campaign.state, campaign.pause_reason, campaign.completed_at, recipient.state), ('paused', 'header_media', False, 'pending'),
        )

    def test_one_recipient_is_queued_per_run_while_an_upload_was_refused(self):
        campaign, recipients, _uploads = self.started(contacts=4)
        for recipient in recipients:
            self.refuse(recipient)
        for queued in (1, 2):
            self.run_campaigns()
            self.assertEqual(len(recipients.filtered(lambda row: row.state == 'queued')), queued)
        self.env[Message]._liwan_run_outbox()
        self.env.invalidate_all()
        self.deliver_status(recipients[0])
        self.run_campaigns()
        self.assertEqual(recipients.mapped('state'), ['delivered', 'sent', 'queued', 'queued'])
        self.assertEqual(campaign.header_failures, 0)

    def test_a_conflict_while_preparing_changes_neither_failure_counter(self):
        campaign, recipient, uploads = self.started()
        self.refuse(recipient)
        campaign.prepare_failures = 1
        original = type(campaign)._liwan_header_media

        def lose(model):
            original(model)
            raise SerializationFailure

        with patch.object(type(campaign), '_liwan_header_media', lose):
            self.run_campaigns(3)
        self.assertEqual((campaign.header_failures, campaign.prepare_failures, campaign.state), (1, 1, 'running'))
        self.assertEqual((recipient.state, campaign.header_media_id), ('pending', False))
        self.run_campaigns()
        self.assertEqual((recipient.state, campaign.header_failures, campaign.prepare_failures), ('queued', 1, 0))
        self.assertEqual(campaign.header_media_id, f'media-{len(uploads)}')

    def conflicting_once(self, campaign):
        """Make the first write that clears the header file lose a database conflict, as if another transaction had just done it."""
        original, lost = type(campaign).write, []

        def write(model, vals):
            if 'header_failures' in vals and not lost:
                lost.append(model)
                raise SerializationFailure
            return original(model, vals)

        self.enterContext(patch.object(type(campaign), 'write', write))
        return lost

    def test_two_status_webhooks_of_one_upload_in_two_transactions_count_once(self):
        campaign, (winner, loser), _uploads = self.started(contacts=2)
        lost = self.conflicting_once(campaign)
        data = wa.status(loser.message_id.provider_message_id, 'failed', error='media')
        data['entry'][0]['changes'][0]['value']['statuses'][0]['errors'][0]['code'] = 131053
        clock = self.enterContext(patch.object(batch, 'time'))
        # The replay waits for a fresh snapshot: by then the other transaction has committed its own failure.
        clock.sleep.side_effect = lambda _seconds: self.refuse(winner)
        process(self, self.channel, data)
        self.env.invalidate_all()
        self.assertEqual((len(lost), clock.sleep.call_count), (1, 1))
        self.assertEqual((campaign.header_failures, campaign.state, campaign.header_media_id), (1, 'running', False))
        self.assertEqual((winner.state, loser.state), ('pending', 'pending'))

    def test_two_refused_sends_of_one_upload_in_two_transactions_count_once(self):
        for _ in range(2):
            self.make_contact()
        campaign = self.media_campaign()
        with patch.object(requests, 'request', side_effect=self.meta_with_media([])):
            self.run_campaigns()
        loser, winner = self.recipients(campaign)
        lost = self.conflicting_once(campaign)
        refused = {'status': 400, 'body': {'error': {'message': 'media', 'code': 131053}}}
        self.run_outbox(self.sending_meta(**refused))
        self.assertEqual((len(lost), loser.state, winner.state, campaign.header_failures), (1, 'queued', 'pending', 1))
        loser.message_id.next_attempt_at = fields.Datetime.now()
        self.run_outbox(self.sending_meta(**refused))
        self.assertEqual((loser.state, campaign.header_failures, campaign.state), ('pending', 1, 'running'))

    def test_the_upload_after_25_days_is_not_a_failure(self):
        campaign, recipient, uploads = self.started()
        self.refuse(recipient)
        self.send_round()
        campaign.header_media_uploaded_at = fields.Datetime.now() - timedelta(days=26)
        campaign._liwan_header_media()
        self.assertEqual((len(uploads), campaign.header_media_id, campaign.header_failures), (3, 'media-3', 1))

    def test_an_upload_meta_refuses_outright_pauses_as_the_header_file_and_logs_why(self):
        refusal = meta({'error': {'message': 'Unsupported file', 'code': 100}}, 400)
        with self.assertLogs('odoo.addons.liwan_inbox.models.campaign_dispatch', 'WARNING') as logs:
            campaign, recipient, _uploads = self.started(media=[refusal])
        self.assertEqual((campaign.state, campaign.pause_reason, campaign.pause_detail), ('paused', 'header_media', False))
        self.assertEqual((recipient.state, campaign.message_ids.ids), ('pending', []))
        self.assertTrue([line for line in logs.output if f'campaign {campaign.id} ' in line and 'Unsupported file' in line], logs.output)

    def test_an_upload_refused_for_the_account_pauses_with_its_own_reason_and_the_text_of_meta(self):
        for status, code, reason in (
            (401, 190, 'token'), (401, None, 'token'), (403, 200, 'token'), (400, 368, 'account_restricted'),
            (400, 131031, 'account_restricted'), (400, 131042, 'payment'),
        ):
            with self.subTest(status=status, code=code):
                refusal = meta({'error': {'message': 'Meta said no', **({'code': code} if code else {})}}, status)
                with self.assertLogs('odoo.addons.liwan_inbox', 'WARNING') as logs:
                    campaign, recipients, _uploads = self.started(media=[refusal])
                self.assertIn(f'campaign {campaign.id} could not upload its header file: ProviderError ({code})', '\n'.join(logs.output))
                self.assertNotIn('Meta said no', '\n'.join(logs.output))
                self.assertEqual((campaign.state, campaign.pause_reason, campaign.pause_detail), ('paused', reason, 'Meta said no'))
                self.assertEqual((set(recipients.mapped('state')), campaign.message_ids.ids), ({'pending'}, []))

    def test_an_upload_without_a_readable_answer_is_tried_again_and_never_pauses_as_the_header_file(self):
        for label, failure in (
            ('timeout', requests.exceptions.ReadTimeout()), ('not an object', meta([])), ('no media id', meta({})),
            ('an error without a code', meta_error('Bad request')),
        ):
            with self.subTest(label):
                with self.assertLogs('odoo.addons.liwan_inbox', 'WARNING') as logs:
                    campaign, _recipients, uploads = self.started(media=[failure])
                self.assertIn(f'campaign {campaign.id} could not upload its header file: ProviderError (None)', '\n'.join(logs.output))
                self.assertNotIn('Bad request', '\n'.join(logs.output))
                self.assertEqual((campaign.state, campaign.prepare_failures, campaign.header_failures), ('running', 1, 0))
                self.assertFalse(campaign.message_ids)
                self.send_round()
                self.assertEqual(set(self.recipients(campaign).mapped('state')), {'sent'})
                self.assertEqual((campaign.prepare_failures, len(uploads)), (0, 1))
                campaign, _recipients, _uploads = self.started(media=[failure] * 3)
                self.run_campaigns(2)
                self.assertEqual((campaign.state, campaign.pause_reason, campaign.header_failures), ('paused', 'token', 0))

    def test_an_upload_that_may_still_succeed_keeps_the_campaign_running(self):
        campaign, recipient, _uploads = self.started(media=[meta_error('slow down', 429)])
        self.assertEqual((campaign.state, recipient.state, campaign.header_failures, campaign.prepare_failures), ('running', 'pending', 0, 0))

    def test_a_resume_without_a_new_file_sends_one_probe_and_pauses_again_on_its_refusal(self):
        campaign, recipients, uploads = self.refused_three_times(contacts=4)
        for refusals in (4, 5):
            sent = len(campaign.message_ids)
            campaign.action_resume()
            self.send_round()
            self.assertEqual((len(campaign.message_ids), len(uploads), campaign.state), (sent + 1, refusals, 'running'))
            self.refuse(recipients[0])
            self.assertEqual(
                (campaign.state, campaign.pause_reason, campaign.header_failures), ('paused', 'header_media', refusals),
            )
            self.assertEqual(set(recipients.mapped('state')), {'pending'})

    def test_a_resume_whose_probe_is_delivered_sends_to_everyone(self):
        campaign, recipients, _uploads = self.refused_three_times(contacts=4)
        campaign.action_resume()
        self.send_round()
        self.deliver_status(recipients[0])
        self.assertEqual(campaign.header_failures, 0)
        self.run_campaigns()
        self.assertEqual(recipients.mapped('state'), ['delivered', 'queued', 'queued', 'queued'])

    def test_the_one_per_run_pace_ends_when_a_probe_stays_sent_without_a_failure(self):
        campaign, recipients, _uploads = self.started(contacts=7)
        for recipient in recipients:
            self.refuse(recipient)
        self.send_round()
        probe = recipients[0].message_id
        self.assertEqual((probe.delivery_state, probe.media_id, campaign.header_media_id), ('sent', 'media-2', 'media-2'))

        def queued_after(minutes, held=False):
            probe.held_for_quality = held
            self.age_sent(probe, minutes)
            self.run_campaigns()
            return len(recipients.filtered(lambda row: row.state == 'queued'))

        self.assertEqual(queued_after(29), 1)
        self.assertEqual(queued_after(31, held=True), 2)  # Meta has not processed a held message yet
        self.assertEqual(queued_after(31), 6)
        self.assertEqual((campaign.state, campaign.header_failures), ('running', 1))
        # A refusal that still comes later counts, and the pace is back.
        self.env[Message]._liwan_run_outbox()
        self.env.invalidate_all()
        for recipient in recipients:
            self.refuse(recipient)
        self.assertEqual((campaign.state, campaign.header_failures), ('running', 2))
        self.run_campaigns()
        self.assertEqual(len(recipients.filtered(lambda row: row.state == 'queued')), 1)

    # a new file while paused

    def new_header(self):
        response = self.api('POST', f'{BASE}/campaigns/uploads', {
            'name': 'second.png', 'mimetype': 'image/png', 'data': base64.b64encode(PNG).decode(),
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['id']

    def test_a_new_file_and_a_resume_send_again_and_the_count_starts_from_zero(self):
        campaign, recipient, uploads = self.refused_three_times()
        self.assertEqual(campaign.pause_reason, 'header_media')
        self.login(self.campaigns_only)
        path = f'{BASE}/campaigns/{campaign.id}'
        attachment_id = self.new_header()
        patched = self.api('PATCH', path, {
            'name': 'Second file', 'send_within_hours': False, 'daily_cap': 0, 'header_attachment_id': attachment_id,
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(
            (patched.json()['name'], patched.json()['header_attachment']['id'], patched.json()['state']),
            ('Second file', attachment_id, 'paused'),
        )
        self.assertEqual(self.reload(campaign).header_failures, 0)
        resumed = self.api('POST', f'{path}/resume', {})
        self.assertEqual((resumed.status_code, resumed.json()['state']), (200, 'running'), resumed.text)
        self.send_round()
        self.assertEqual((recipient.state, campaign.header_media_id, len(uploads)), ('sent', 'media-4', 4))
        self.assertEqual(campaign.header_failures, 0)
        self.refuse(recipient)
        self.assertEqual((campaign.state, campaign.header_failures), ('running', 1))

    def test_a_patch_with_the_same_file_does_not_clear_its_failures(self):
        campaign, _recipient, _uploads = self.refused_three_times()
        attachment = campaign.header_attachment_id
        self.login(self.campaigns_only)
        response = self.api('PATCH', f'{BASE}/campaigns/{campaign.id}', {'header_attachment_id': attachment.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.reload(campaign)
        self.assertEqual((campaign.header_attachment_id, campaign.header_failures), (attachment, 3))

    def test_the_header_file_is_locked_in_every_other_pause(self):
        campaign, _recipient, _uploads = self.started()
        self.login(self.campaigns_only)
        attachment, replacement = campaign.header_attachment_id, self.new_header()
        for reason, _label in PAUSE_REASONS:
            if reason == 'header_media':
                continue
            with self.subTest(reason=reason):
                campaign.write({'state': 'paused', 'pause_reason': reason})
                response = self.api('PATCH', f'{BASE}/campaigns/{campaign.id}', {'header_attachment_id': replacement})
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json().get('field'), 'header_attachment_id')
                self.assertEqual(self.reload(campaign).header_attachment_id, attachment)

    def test_a_header_file_pause_takes_a_file_only_and_never_none(self):
        campaign, _recipient, _uploads = self.refused_three_times()
        self.login(self.campaigns_only)
        attachment = campaign.header_attachment_id
        for body, field in (
            ({'header_attachment_id': None}, 'header_attachment_id'),
            ({'template_id': campaign.template_id.id}, 'template_id'),
            ({'params': [FIRST_NAME]}, 'params'),
            ({'audience_id': campaign.audience_id.id}, 'audience_id'),
        ):
            with self.subTest(field=field):
                response = self.api('PATCH', f'{BASE}/campaigns/{campaign.id}', body)
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json().get('field'), field)
        self.assertEqual(self.reload(campaign).header_attachment_id, attachment)


@tagged('post_install', '-at_install', 'liwan')
class TestCampaignRetention(CampaignCase):

    def setUp(self):
        super().setUp()
        self.cutoff = fields.Datetime.now() + timedelta(minutes=1)
        self.purge = lambda cutoff=None: self.env['liwan.inbox.campaign']._liwan_purge_marketing(self.env.company, cutoff or self.cutoff)

    def finished(self, contacts=1):
        for _ in range(contacts):
            self.make_contact()
        campaign = self.launched()
        self.dispatch_all(campaign)
        for recipient in campaign.recipient_ids:
            recipient.message_id.delivery_state = 'read'
        self.deliver_from(campaign.recipient_ids[0].contact_id, 'thanks')
        self.run_campaigns()
        self.assertEqual(campaign.state, 'done')
        return campaign

    def test_the_outcome_of_a_recipient_outlives_its_message(self):
        campaign = self.finished()
        recipient = campaign.recipient_ids
        recipient.message_id.unlink()
        self.assertEqual((recipient.state, recipient.outcome, bool(recipient.sent_at), bool(recipient.replied_at)), ('read', 'read', True, True))
        self.run_campaigns()
        self.assertEqual(campaign.state, 'done')
        self.assertEqual(self.env['liwan.inbox.campaign']._liwan_stats(campaign)[campaign.id]['read'], 1)

    def test_a_failure_is_frozen_with_its_code_and_text(self):
        self.make_contact()
        campaign = self.launched()
        self.dispatch_all(campaign)
        recipient = campaign.recipient_ids
        self.fail_status(recipient.message_id, 131049, 'Per-user limit')
        recipient.message_id.unlink()
        self.assertEqual((recipient.state, recipient.failure, recipient.error_code, recipient.error), ('failed', 'frequency_capped', 131049, 'Per-user limit'))

    def test_a_finished_campaign_loses_its_recipients_but_keeps_its_statistics(self):
        campaign = self.finished(2)
        live = self.env['liwan.inbox.campaign']._liwan_stats(campaign)[campaign.id]
        campaign.completed_at = fields.Datetime.now() - timedelta(days=800)
        self.purge(fields.Datetime.now() - timedelta(days=700))
        self.assertEqual((campaign.stats_frozen, len(campaign.recipient_ids)), (True, 0))
        self.assertEqual(self.env['liwan.inbox.campaign']._liwan_stats(campaign)[campaign.id], live)
        self.assertEqual(live['read'] + live['skipped'], live['total'])
        self.purge(fields.Datetime.now() - timedelta(days=700))
        self.assertEqual(self.env['liwan.inbox.campaign']._liwan_stats(campaign)[campaign.id], live)

    def test_a_running_campaign_is_never_purged(self):
        self.make_contact()
        campaign = self.launched()
        self.run_campaigns()
        self.purge()
        self.assertEqual((campaign.stats_frozen, len(campaign.recipient_ids)), (False, 1))
        self.assertTrue(campaign.recipient_ids.contact_id.exists())

    def test_contacts_past_the_window_are_deleted_and_an_opted_out_one_is_reduced_to_a_suppression_record(self):
        plain = self.make_contact(name='Plain Contact')
        recent = self.make_contact(name='Recent Contact')
        out = self.make_contact(name='Opted Out', email='out@example.com', tags=[self.tag])
        out._liwan_record_consent('opted_out', 'keyword', note='stop')
        address = out.identity_ids.address
        old = fields.Datetime.now() - timedelta(days=90)
        (plain | out).write({'last_activity_at': old})
        (plain | out).consent_ids.write({'date': old})
        recent.last_activity_at = fields.Datetime.now()
        self.purge(fields.Datetime.now() - timedelta(days=30))
        self.assertFalse(plain.exists())
        self.assertTrue(recent.exists())
        self.assertEqual((out.name, out.phone, out.email, out.tag_ids.ids, out.identity_ids.address), (out.phone, f'+{address}', False, [], address))
        self.assertEqual((out.marketing_consent, len(out.consent_ids), out.consent_ids.note), ('opted_out', 1, False))
        self.purge(fields.Datetime.now() - timedelta(days=30))
        self.assertEqual(len(out.consent_ids), 1)

    def test_a_recent_consent_decision_or_a_live_recipient_keeps_a_contact(self):
        decided = self.make_contact()
        decided.last_activity_at = fields.Datetime.now() - timedelta(days=90)
        targeted = self.make_contact(consent=None)
        targeted.last_activity_at = fields.Datetime.now() - timedelta(days=90)
        self.launched()
        self.run_campaigns()
        self.purge(fields.Datetime.now() - timedelta(days=30))
        self.assertTrue(decided.exists() and targeted.exists())

    def test_a_purge_pass_deletes_at_most_the_cap_and_the_next_one_continues(self):
        contacts = self.make_contact(consent=None) | self.make_contact(consent=None)
        contacts.write({'last_activity_at': fields.Datetime.now() - timedelta(days=90)})
        cutoff = fields.Datetime.now() - timedelta(days=30)
        with patch('odoo.addons.liwan_inbox.models.campaign_retention.PURGE_BATCH', 1):
            self.purge(cutoff)
            self.assertEqual(len(contacts.exists()), 1)
            self.purge(cutoff)
        self.assertFalse(contacts.exists())

    def test_suppression_anonymization_advances_past_completed_rows(self):
        contacts = self.make_contact(consent='opted_out') | self.make_contact(consent='opted_out')
        contacts.write({'last_activity_at': fields.Datetime.now() - timedelta(days=90)})
        contacts.consent_ids.write({'date': fields.Datetime.now() - timedelta(days=90)})
        cutoff = fields.Datetime.now() - timedelta(days=30)
        with patch('odoo.addons.liwan_inbox.models.campaign_retention.PURGE_BATCH', 1):
            self.purge(cutoff)
            # The first pass reduced the first contact; it must leave the aged set so the second one is reached.
            self.purge(cutoff)
        for contact in contacts:
            self.assertEqual((contact.name, contact.email, contact.tag_ids), (contact.phone, False, self.env['liwan.inbox.tag']))

    def test_finished_campaign_recipients_are_purged_a_batch_per_run(self):
        campaign = self.finished(2)
        campaign.completed_at = fields.Datetime.now() - timedelta(days=800)
        cutoff = fields.Datetime.now() - timedelta(days=700)
        recipients = self.env['liwan.inbox.campaign.recipient']

        def remaining():
            return recipients.search_count([('campaign_id', '=', campaign.id)])

        with patch('odoo.addons.liwan_inbox.models.campaign_retention.PURGE_BATCH', 1):
            self.purge(cutoff)
            self.assertEqual((campaign.stats_frozen, remaining()), (True, 1))
            # The campaign was frozen by the pass before: its remaining recipients still go on the next one.
            self.purge(cutoff)
        self.assertEqual(remaining(), 0)

    def test_a_pass_purges_only_the_recipients_of_its_own_company(self):
        branch = self.env['res.company'].create({'name': 'Branch', 'parent_id': self.env.company.id})
        channel = self.make_channel(phone_id='100000000077', owner_company_id=branch.id)
        audience = self.env['liwan.inbox.audience'].create({'name': 'Branch audience', 'company_id': branch.id})
        campaign = self.env['liwan.inbox.campaign'].create({
            'name': 'Branch offer', 'company_id': branch.id, 'channel_id': channel.id, 'audience_id': audience.id,
            'state': 'done', 'completed_at': fields.Datetime.now() - timedelta(days=800), 'stats_frozen': True,
        })
        contact = self.env['liwan.inbox.contact'].create({'name': 'Branch customer', 'company_id': branch.id})
        self.env['liwan.inbox.campaign.recipient'].create({'campaign_id': campaign.id, 'contact_id': contact.id})
        cutoff = fields.Datetime.now() - timedelta(days=700)
        self.purge(cutoff)
        self.assertEqual(campaign.recipient_ids.contact_id, contact, 'company A purged company B\'s recipients')
        self.env['liwan.inbox.campaign']._liwan_purge_marketing(branch, cutoff)
        self.assertFalse(campaign.recipient_ids)

    def test_the_maintenance_cron_applies_the_company_retention_window(self):
        old = self.make_contact(consent=None)
        old.last_activity_at = fields.Datetime.now() - timedelta(days=60)
        fresh = self.make_contact(consent=None)
        self.settings.retention_months = 1
        self.env['liwan.inbox.conversation']._liwan_run_maintenance()
        self.assertEqual((old.exists().id, fresh.exists().id), (False, fresh.id))
        self.settings.retention_months = 24

    def test_an_import_counts_as_activity(self):
        contact = self.make_contact(consent=None, address='966501117777')
        contact.last_activity_at = fields.Datetime.now() - timedelta(days=90)
        self.login(self.campaigns_only)
        data = base64.b64encode(b'phone\n+966501117777\n').decode()
        self.api('POST', f'{BASE}/contacts/import', {'name': 'a.csv', 'data': data, 'tag_ids': [], 'consent': 'unknown'})
        self.purge(fields.Datetime.now() - timedelta(days=30))
        self.assertTrue(contact.exists())


@tagged('post_install', '-at_install', 'liwan')
class TestCampaignRobustness(CampaignCase):

    def setUp(self):
        super().setUp()
        patcher = patch.object(batch, 'CONFLICT_WAIT_SECONDS', 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_unknown_dispatch_error_is_retried_then_the_recipient_is_skipped(self):
        contact = self.make_contact()
        campaign = self.launched()
        with patch.object(type(campaign), '_liwan_queue', side_effect=RuntimeError('boom')):
            self.run_campaigns()
            recipient = self.recipient_of(campaign, contact)
            self.assertEqual((recipient.state, recipient.dispatch_attempts), ('pending', 1))
            self.run_campaigns(2)
        self.assertEqual((recipient.state, recipient.skip_reason, recipient.dispatch_attempts), ('skipped', 'invalid_number', 3))

    def test_a_recipient_that_keeps_losing_conflicts_stays_pending_with_no_attempt_counted(self):
        contact = self.make_contact()
        campaign = self.launched()
        with patch.object(type(campaign), '_liwan_queue', side_effect=SerializationFailure) as queue:
            self.run_campaigns()
            self.assertEqual(queue.call_count, 1 + batch.CONFLICT_REPLAYS)
            self.run_campaigns(2)
        recipient = self.recipient_of(campaign, contact)
        self.assertEqual((recipient.state, recipient.skip_reason, recipient.dispatch_attempts), ('pending', False, 0))
        self.run_campaigns()
        self.assertEqual((recipient.state, recipient.dispatch_attempts), ('queued', 0))

    def test_a_recipient_that_loses_one_conflict_is_queued_once_in_the_same_run(self):
        contact = self.make_contact()
        campaign = self.launched()
        original, calls = type(campaign)._liwan_queue, []

        def queue(model, *args, **kwargs):
            message = original(model, *args, **kwargs)
            calls.append(message)
            if len(calls) == 1:
                raise SerializationFailure
            return message

        with patch.object(type(campaign), '_liwan_queue', queue):
            self.run_campaigns()
        recipient = self.recipient_of(campaign, contact)
        self.assertEqual((recipient.state, recipient.dispatch_attempts), ('queued', 0))
        conversation = recipient.message_id.conversation_id
        self.assertEqual(conversation.message_ids.filtered(lambda row: row.direction == 'out'), recipient.message_id)

    def test_a_conflict_while_preparing_never_pauses_the_campaign_nor_stops_the_others(self):
        contact = self.make_contact()
        held, other = self.launched(), self.launched()
        original = type(held)._liwan_prepare

        def prepare(campaign, run):
            if campaign == held:
                raise SerializationFailure
            return original(campaign, run)

        with patch.object(type(held), '_liwan_prepare', prepare):
            self.run_campaigns(3)
        self.assertEqual((held.state, held.prepare_failures), ('running', 0))
        self.assertEqual(self.recipient_of(other, contact).state, 'queued')
        self.run_campaigns()
        self.assertEqual(self.recipient_of(held, contact).state, 'queued')

    def test_a_known_refusal_skips_the_recipient_at_once(self):
        contact = self.make_contact()
        campaign = self.launched()
        with patch.object(type(campaign), '_liwan_queue', side_effect=ValidationError('closed')):
            self.run_campaigns()
        self.assertEqual(self.recipient_of(campaign, contact).skip_reason, 'invalid_number')

    def test_a_limit_reached_mid_batch_leaves_the_recipient_pending(self):
        contact = self.make_contact()
        campaign = self.launched()
        with patch.object(type(campaign), '_liwan_queue', side_effect=LiwanAccessRule('feature_not_included', 'limit', status=403)):
            self.run_campaigns()
        recipient = self.recipient_of(campaign, contact)
        self.assertEqual((recipient.state, recipient.dispatch_attempts), ('pending', 0))

    def test_a_campaign_that_keeps_failing_pauses_instead_of_failing_forever(self):
        self.make_contact()
        campaign = self.launched()
        with patch.object(type(campaign), '_liwan_prepare', side_effect=RuntimeError('boom')):
            self.run_campaigns(2)
            self.assertEqual((campaign.state, campaign.prepare_failures), ('running', 2))
            self.run_campaigns()
        self.assertEqual((campaign.state, campaign.pause_reason, campaign.prepare_failures), ('paused', 'token', 0))
        self.assertIn('RuntimeError', campaign.pause_detail)

    def test_a_successful_step_resets_the_failure_count(self):
        self.make_contact()
        campaign = self.launched()
        with patch.object(type(campaign), '_liwan_prepare', side_effect=RuntimeError('boom')):
            self.run_campaigns()
        self.assertEqual(campaign.prepare_failures, 1)
        self.run_campaigns()
        self.assertEqual(campaign.prepare_failures, 0)

    def test_an_unreadable_csv_and_a_long_name_are_handled(self):
        self.login(self.campaigns_only)
        broken = base64.b64encode(b'phone\n"+9665').decode()
        response = self.api('POST', f'{BASE}/contacts/import', {'name': 'a.csv', 'data': broken, 'tag_ids': [], 'consent': 'unknown'})
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json().get('field'), 'data')
        long_name = base64.b64encode(('phone,name\n+966501116666,' + 'n' * 400 + '\n').encode()).decode()
        self.api('POST', f'{BASE}/contacts/import', {'name': 'a.csv', 'data': long_name, 'tag_ids': [], 'consent': 'unknown'})
        contact = self.env['liwan.inbox.contact.identity'].search([('address', '=', '966501116666')]).contact_id
        self.assertEqual(len(contact.name), 255)

    def test_the_channel_references_pair_each_capability_with_its_feature(self):
        path = f'{BASE}/automation/channels'

        def ids(user):
            self.login(user)
            return [item['id'] for item in self.get(path).json()['items']]

        self.assertIn(self.channel.id, ids(self.automation_user))
        self.assertIn(self.channel.id, ids(self.campaigns_only))
        set_probe_feature(self, key='inbox.campaigns', enabled=False)
        self.assertIn(self.channel.id, ids(self.automation_user))
        self.assertEqual(ids(self.campaigns_only), [])
        set_probe_feature(self, key='inbox.campaigns', enabled=True)
        set_probe_feature(self, key='inbox.automation', enabled=False)
        self.assertEqual(ids(self.automation_user), [])
        self.assertIn(self.channel.id, ids(self.campaigns_only))

    def test_a_campaigns_only_role_cannot_reply_note_assign_or_read_conversations(self):
        conversation = self.make_conversation()
        self.login(self.campaigns_only)
        base = f'{BASE}/conversations/{conversation.id}'
        for method, path, body in (
            ('GET', base, None), ('GET', f'{base}/messages', None), ('POST', f'{base}/messages', {'body': 'hi'}),
            ('POST', f'{base}/notes', {'body': 'note'}), ('PATCH', base, {'priority': 'high'}), ('POST', f'{base}/read', None),
            ('GET', f'{BASE}/conversations', None), ('GET', f'{BASE}/channels', None),
        ):
            with self.subTest(method=method, path=path):
                self.assertError(self.api(method, path, body), 403, 'forbidden')
