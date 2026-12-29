# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo shows Customer Messages read-only (D15): its read routes answer with the sample rows, its write routes
answer 403 ``feature_not_included`` and a hook delivery changes nothing."""
import re

from odoo import fields
from odoo.tests import tagged

from . import whatsapp_payloads as wa
from .catalog_common import LiwanCatalogCase
from .common import APP_SECRET
from .flows_common import form_body
from odoo.addons.liwan_api.tests.common import route_owner_module
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

OUTWARD_DOMAINS = ('inbox', 'telephony', 'payments', 'integrations')
INBOX = '/api/v1/inbox'
SETTINGS = '/api/v1/settings/inbox'
HOOK = f'{INBOX}/hooks/whatsapp'
# The routes that change nothing although their method can: the rule dry run and the two inbound hooks.
READING_POSTS = {('POST', f'{INBOX}/rules/test'), ('POST', HOOK), ('POST', f'{INBOX}/hooks/tiktok')}
# The routes no session opens: the hooks and the two token-guarded public files.
SESSIONLESS = {
    ('GET', HOOK), ('POST', HOOK), ('POST', f'{INBOX}/hooks/tiktok'),
    ('GET', '/api/v1/public/inbox/catalog/images/<int:item_id>/<string:token>'),
    ('GET', '/api/v1/public/inbox/twilio/media/<int:message_id>'),
}
MISSING_ID = '999999999'
NUMBER_ID = '100000000000009'


@tagged('post_install', '-at_install', 'liwan')
class TestDemoReadOnly(LiwanCatalogCase):

    def make_demo(self, *, writable=False):
        """The demo policy: the outward keys off in `features` and retained for reads; `writable` turns them on."""
        # Fixture-only classification: the ORM refuses to change it, as it must in production.
        self.env.flush_all()
        self.env.cr.execute("""
            UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane',
                valid_until=NULL, commercial_valid_until=NULL, is_demo=true WHERE id=%s
        """, [self.env.ref('liwan_platform.tenant_profile').id])
        self.env.invalidate_all()
        profile = self.env.ref('liwan_platform.tenant_profile')
        keys = [
            key for key, definition in self.env['liwan.feature.registry']._liwan_feature_map().items()
            if definition['type'] == 'boolean' and key.split('.')[0] in OUTWARD_DOMAINS
        ]
        features = {**profile.features, **dict.fromkeys(keys, writable)}
        retained = sorted({*keys, *(key for key, value in features.items() if value is True)})
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write(
            {'features': features, 'retained_read_features': retained},
        )
        self.env.flush_all()

    def routes(self):
        """{(method, path): (auth, operation)} of the routes the addon's controllers serve, from the routing map."""
        routes = {}
        for rule in self.env['ir.http'].routing_map().iter_rules():
            if not route_owner_module(rule).startswith('odoo.addons.liwan_inbox.controllers.'):
                continue
            operation, current = None, rule.endpoint
            while current is not None and operation is None:
                operation = getattr(current, '_liwan_feature_operation', None)
                current = getattr(current, '__wrapped__', None)
            for method in set(rule.methods) - {'HEAD', 'OPTIONS'}:
                routes[method, rule.rule] = (rule.endpoint.routing['auth'], operation)
        return routes

    def write_calls(self):
        """(method, url) of every session write route, naming records that do not exist so nothing can be reached."""
        return [
            (method, re.sub(r'<string:\w+>', 'missing', re.sub(r'<int:\w+>', MISSING_ID, path)))
            for (method, path), (auth, operation) in sorted(self.routes().items())
            if auth == 'user' and operation == 'write'
        ]

    def call_write(self, method, url):
        return self.api(method, url, json=None if method == 'GET' else {})

    def sample_reads(self):
        """One sample row of every kind, and {read route: (url, id the answer must list or be)}."""
        channel = self.channel
        conversation = self.make_conversation()
        contact = conversation.contact_id
        message = conversation.message_ids
        attachment = self.env['ir.attachment'].create({
            'name': 'note.txt', 'raw': b'sample', 'mimetype': 'text/plain',
            'res_model': message._name, 'res_id': message.id,
        })
        self.store_event(channel, wa.inbound_text())
        event = self.env['liwan.inbox.event'].search([('channel_id', '=', channel.id)])
        alert = self.env['liwan.inbox.channel.alert'].create({
            'owner_company_id': channel.owner_company_id.id, 'channel_id': channel.id, 'kind': 'name_pending',
            'severity': 'info',
        })
        tag = self.env['liwan.inbox.tag'].create({'name': 'Sample tag'})
        canned = self.env['liwan.inbox.canned.reply'].create({'shortcut': 'hello', 'body': 'Hello'})
        template = self.make_template(category='marketing')
        audience = self.env['liwan.inbox.audience'].create({'name': 'Everyone'})
        contact._liwan_record_consent('opted_in', 'agent', note='sample')
        campaign = self.env['liwan.inbox.campaign'].create({
            'name': 'Sample offer', 'channel_id': channel.id, 'template_id': template.id, 'audience_id': audience.id,
        })
        recipient = self.env['liwan.inbox.campaign.recipient'].create({
            'campaign_id': campaign.id, 'contact_id': contact.id,
        })
        rule = self.env['liwan.inbox.rule'].create({'name': 'Prices', 'keyword_ids': [(0, 0, {'value': 'price'})]})
        flow = self.env['liwan.inbox.flow'].create({
            'channel_id': channel.id, 'name': 'Sample form', 'status': 'published', 'provider_flow_id': '800000001',
            'screen_ids': self.env['liwan.inbox.flow']._liwan_screen_commands(form_body()['screens']),
        })
        submission = self.env['liwan.inbox.flow.submission'].create({
            'conversation_id': conversation.id, 'flow_id': flow.id, 'message_id': message.id,
            'submitted_at': fields.Datetime.now(),
        })
        catalog = self.make_catalog()
        item = self.synced(self.make_item(catalog))
        order = self.env['liwan.inbox.order']._liwan_create_for(conversation, [(item.id, 1)])
        tiktok = self.make_tiktok_channel()
        shortcut = self.env['liwan.inbox.tiktok.shortcut'].create({
            'channel_id': tiktok.id, 'kind': 'question', 'question': 'Hours?', 'answer': 'Sunday to Thursday',
        })

        today = fields.Date.today()
        period = f'from={today}&to={today}'
        of_channel = f'{INBOX}/channels/<int:channel_id>'
        of_conversation = f'{INBOX}/conversations/<int:conversation_id>'
        channels = f'{INBOX}/channels/{channel.id}'
        thread = f'{INBOX}/conversations/{conversation.id}'
        agent = f'{INBOX}/agents/{self.manager.id}'

        def same(path, expected=None, query=''):
            """A route with no placeholder."""
            return path, (f'{path}?{query}' if query else path, expected)

        return dict([
            same(f'{INBOX}/agents', self.manager.id),
            (f'{INBOX}/agents/<int:user_id>', (agent, self.manager.id)),
            (f'{INBOX}/agents/<int:user_id>/shifts', (f'{agent}/shifts', None)),
            same(f'{INBOX}/audiences', audience.id),
            (f'{INBOX}/audiences/<int:audience_id>', (f'{INBOX}/audiences/{audience.id}', audience.id)),
            (f'{INBOX}/audiences/<int:audience_id>/members', (f'{INBOX}/audiences/{audience.id}/members', contact.id)),
            same(f'{INBOX}/working-hours'),
            (f'{INBOX}/departments/<int:department_id>/working-hours',
             (f'{INBOX}/departments/{self.department.id}/working-hours', None)),
            same(f'{INBOX}/automation/channels', channel.id),
            (f'{of_channel}/automation', (f'{channels}/automation', None)),
            same(f'{INBOX}/board/layout'),
            same(f'{INBOX}/rules', rule.id),
            (f'{INBOX}/rules/<int:rule_id>', (f'{INBOX}/rules/{rule.id}', rule.id)),
            same(f'{INBOX}/campaigns', campaign.id),
            (f'{INBOX}/campaigns/<int:campaign_id>', (f'{INBOX}/campaigns/{campaign.id}', campaign.id)),
            (f'{INBOX}/campaigns/<int:campaign_id>/recipients',
             (f'{INBOX}/campaigns/{campaign.id}/recipients', recipient.id)),
            same(f'{INBOX}/catalogs', catalog.id),
            (f'{INBOX}/catalogs/<int:catalog_id>', (f'{INBOX}/catalogs/{catalog.id}', catalog.id)),
            (f'{INBOX}/catalogs/<int:catalog_id>/items', (f'{INBOX}/catalogs/{catalog.id}/items', item.id)),
            (f'{INBOX}/catalog-items/<int:item_id>', (f'{INBOX}/catalog-items/{item.id}', item.id)),
            (f'{of_conversation}/catalog-items', (f'{thread}/catalog-items', item.id)),
            (f'{of_channel}/commerce', (f'{channels}/commerce', None)),
            (f'{of_channel}/alerts', (f'{channels}/alerts', alert.id)),
            (f'{of_channel}/profile', (f'{channels}/profile', None)),
            (f'{INBOX}/contacts/<int:contact_id>', (f'{INBOX}/contacts/{contact.id}', contact.id)),
            (f'{INBOX}/contacts/<int:contact_id>/marketing', (f'{INBOX}/contacts/{contact.id}/marketing', None)),
            same(f'{INBOX}/conversations', conversation.id),
            same(f'{INBOX}/conversations/counts'),
            same(f'{INBOX}/conversations/export.csv'),
            (of_conversation, (thread, conversation.id)),
            (f'{of_conversation}/messages', (f'{thread}/messages', message.id)),
            (f'{INBOX}/messages/<int:message_id>/attachments/<int:attachment_id>/download',
             (f'{INBOX}/messages/{message.id}/attachments/{attachment.id}/download', None)),
            same(f'{INBOX}/canned-replies', canned.id),
            (f'{of_channel}/flows', (f'{channels}/flows', flow.id)),
            (f'{INBOX}/flows/<int:flow_id>', (f'{INBOX}/flows/{flow.id}', flow.id)),
            (f'{INBOX}/flows/<int:flow_id>/submissions', (f'{INBOX}/flows/{flow.id}/submissions', submission.id)),
            (f'{of_conversation}/flow-submissions', (f'{thread}/flow-submissions', submission.id)),
            same(f'{INBOX}/orders', order.id),
            (f'{of_conversation}/orders', (f'{thread}/orders', order.id)),
            (f'{INBOX}/orders/<int:order_id>', (f'{INBOX}/orders/{order.id}', order.id)),
            same(f'{INBOX}/reports/overview', query=period),
            same(f'{INBOX}/reports/breakdown', query=f'by=channel&{period}'),
            same(f'{INBOX}/reports/export', query=f'by=channel&{period}'),
            same(f'{INBOX}/reports/costs', query=period),
            same(f'{INBOX}/reports/options', channel.id, 'by=channel'),
            same(f'{INBOX}/reports/templates', query=f'channel_id={channel.id}&{period}'),
            (f'{INBOX}/reports/templates/<int:template_id>',
             (f'{INBOX}/reports/templates/{template.id}?{period}', None)),
            (f'{of_channel}/sending', (f'{channels}/sending', None)),
            same(f'{SETTINGS}/campaigns'),
            same(SETTINGS),
            (f'{SETTINGS}/presets/<string:key>', (f'{SETTINGS}/presets/clinic', None)),
            same(f'{INBOX}/departments', self.department.id),
            same(f'{INBOX}/tags', tag.id),
            same(f'{INBOX}/channels', channel.id),
            same(f'{INBOX}/channels/accounts', channel.connection_id.id, 'kind=whatsapp'),
            same(f'{INBOX}/channels/work', channel.id),
            (f'{of_channel}/events', (f'{channels}/events?state=pending', event.id)),
            (of_channel, (channels, channel.id)),
            (f'{of_channel}/ref', (f'{channels}/ref', channel.id)),
            (f'{of_channel}/templates', (f'{channels}/templates', template.id)),
            (f'{INBOX}/templates/<int:template_id>', (f'{INBOX}/templates/{template.id}', template.id)),
            (f'{of_channel}/tiktok/shortcuts', (f'{INBOX}/channels/{tiktok.id}/tiktok/shortcuts', shortcut.id)),
            (f'{of_channel}/tiktok/sync', (f'{INBOX}/channels/{tiktok.id}/tiktok/sync', None)),
        ])

    def test_every_read_route_answers_with_the_sample_rows(self):
        reads = self.sample_reads()
        self.assertEqual(
            {path for (method, path), (auth, operation) in self.routes().items()
             if auth == 'user' and method == 'GET' and operation == 'read'},
            set(reads),
        )
        # A read whose whole purpose is a live provider call is refused by the demo fence instead.
        outward = {f'{INBOX}/channels/<int:channel_id>/profile'}
        self.make_demo()
        self.login(self.manager)
        for path, (url, expected) in reads.items():
            with self.subTest(path=path):
                response = self.get(url)
                if path in outward:
                    self.assertError(response, 403, 'demo_external_disabled')
                    continue
                self.assertEqual(response.status_code, 200, response.text)
                if expected is None:
                    continue
                body = response.json()
                if 'items' in body:
                    self.assertIn(expected, [row['id'] for row in body['items']], response.text)
                else:
                    self.assertEqual(body['id'], expected, response.text)

    def test_every_write_route_is_refused_in_a_demo(self):
        self.make_demo()
        self.login(self.manager)
        calls = self.write_calls()
        self.assertTrue(calls)
        for method, url in calls:
            with self.subTest(method=method, url=url):
                self.assertError(self.call_write(method, url), 403, 'feature_not_included')

    def test_the_same_demo_with_the_features_on_passes_the_gate_and_writes(self):
        self.make_demo(writable=True)
        self.login(self.manager)
        for method, url in self.write_calls():
            with self.subTest(method=method, url=url):
                self.assertNotIn('feature_not_included', self.call_write(method, url).text)
        created = self.api('POST', f'{INBOX}/tags', {'name': 'Written'})
        self.assertEqual(created.status_code, 200, created.text)

    def test_only_the_named_routes_change_method_while_reading_or_open_without_a_session(self):
        routes = self.routes()
        self.assertEqual(
            {key for key, (_auth, operation) in routes.items() if key[0] != 'GET' and operation != 'write'},
            READING_POSTS,
        )
        self.assertEqual({key for key, (auth, _operation) in routes.items() if auth != 'user'}, SESSIONLESS)
        self.assertEqual(
            {key for key, (auth, operation) in routes.items() if auth == 'user' and operation not in ('read', 'write')},
            set(),
        )

    def seeded_channel(self):
        """The kind of channel a demo is seeded with: WhatsApp, not connected, on a connection with no secret."""
        connection = self.env['liwan.integration.connection'].create({'provider': 'meta', 'external_id': '200000000000009'})
        return self.env['liwan.inbox.channel'].create({
            'name': 'Sample WhatsApp', 'phone_number_id': NUMBER_ID, 'connection_id': connection.id,
        })

    def deliver(self, channel):
        raw = wa.body_of(wa.inbound_text(phone_id=NUMBER_ID))
        headers = {'Content-Type': 'application/json', 'X-Hub-Signature-256': wa.sign(raw)}
        response = self.url_open(HOOK, data=raw, headers=headers, method='POST')
        return response, self.env['liwan.inbox.event'].search([('channel_id', '=', channel.id)])

    def test_a_signed_delivery_to_the_seeded_channel_is_refused_and_changes_nothing(self):
        channel = self.seeded_channel()
        self.make_demo()
        before = (channel.state, channel.last_event_at, len(channel.conversation_ids))
        response, events = self.deliver(channel)
        self.assertError(response, 403, 'feature_not_included')
        self.assertFalse(events)
        channel.invalidate_recordset()
        self.assertEqual((channel.state, channel.last_event_at, len(channel.conversation_ids)), before)

    def test_the_same_delivery_is_stored_once_the_channel_holds_its_secret_and_the_feature_is_on(self):
        channel = self.seeded_channel()
        channel.connection_id._liwan_store_secrets({'app_secret': APP_SECRET})
        self.make_demo(writable=True)
        response, events = self.deliver(channel)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(events), 1)
