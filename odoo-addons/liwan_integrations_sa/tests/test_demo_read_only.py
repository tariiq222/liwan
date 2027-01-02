# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo shows Integrations read-only (D15): its read routes answer with the sample rows, its write routes answer
403 ``feature_not_included``, and its one public route changes nothing."""
import base64
import hashlib
import hmac
import ipaddress
import re
import uuid
from urllib.parse import urlsplit

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from .common import META_BODY, PASSWORD, LiwanIntegrationsCase, extend_registry
from odoo.addons.liwan_api.tests.common import OPERATOR_CONTEXT, route_owner_module

OUTWARD_DOMAINS = ('inbox', 'telephony', 'payments', 'integrations')
INTEGRATIONS = '/api/v1/integrations'
HOOK = '/api/v1/public/integrations/hooks/<string:provider>/<int:connection_id>/<string:kind>'
# The provider's status callback: no session and no feature gate, the signature is its whole authentication.
SESSIONLESS = {('POST', HOOK)}
MISSING_ID = '999999999'
TWILIO_SID = 'AC' + 'd' * 32
AUTH_TOKEN = 'demo-test-auth-token-0123456789'
NUMBER = '+15005550006'
MESSAGE_SID = 'SMdemo1'
INVOICE = 'test_demo.invoice.paid'
EVENT_TYPE = {'type': INVOICE, 'owner': 'liwan_integrations_sa', 'feature': 'integrations.enabled', 'personal': {}}
KEY_SCOPE = {
    'key': 'test_demo.echo', 'owner': 'liwan_integrations_sa', 'feature': 'integrations.enabled',
    'browser_safe': False, 'binding_model': None, 'needs_customer': False,
}
CUSTOMER_SCOPE = {**KEY_SCOPE, 'key': 'test_demo.ticket', 'needs_customer': True}
SITE_SCOPE = {**KEY_SCOPE, 'key': 'test_demo.items.read', 'browser_safe': True}
SITE_COMPONENT = {
    'key': 'test_demo.items', 'owner': 'liwan_integrations_sa', 'scopes': (SITE_SCOPE['key'],),
    'manage_capability': 'integrations.manage', 'label': 'test_demo.items',
    'fields': ({'name': 'active', 'type': 'boolean', 'label': 'test_demo.active', 'required': True},),
}


@tagged('post_install', '-at_install', 'liwan')
class TestDemoReadOnly(LiwanIntegrationsCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.log_reader = new_test_user(
            cls.env, login='integrations_log_reader', password=PASSWORD, name='Integration log reader',
            groups='liwan_core.group_employee',
        )
        role = cls.env['liwan.access.role'].create({
            'key': 'integrations_log_reader', 'name_ar': 'قارئ سجلات الربط', 'name_en': 'Integration log reader',
            'type': 'custom', 'permission_ids': [Command.set(
                cls.env['liwan.access.permission'].search([('key', '=', 'integrations.log.read')]).ids,
            )],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(
            cls.log_reader, [{'role_id': role.id, 'company_id': cls.env.company.id}],
        )

    def setUp(self):
        super().setUp()
        registry = type(self.env['liwan.integration.registry'])
        original = registry._liwan_key_scope_definitions
        extend_registry(self, method_overrides={
            '_liwan_event_type_definitions': lambda model: (EVENT_TYPE,),
            '_liwan_key_scope_definitions': lambda model: (*original(model), KEY_SCOPE, CUSTOMER_SCOPE, SITE_SCOPE),
            '_liwan_site_component_definitions': lambda _model: (SITE_COMPONENT,),
        })
        # A fake DNS: the sample endpoint's host is public without asking the network.
        self.patch(
            type(self.env['liwan.integration.webhook']), '_liwan_resolve',
            lambda _model, _host, _port: [ipaddress.ip_address('93.184.216.34')],
        )
        self.login(self.admin)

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
            module = route_owner_module(rule)
            # The machine route test fixtures register their own controllers under tests/, not under controllers/.
            if not module.startswith('odoo.addons.liwan_integrations_sa.controllers.'):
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

    def seeded_connection(self):
        """The connection a demo is seeded with: not connected, and no secret."""
        return self.env['liwan.integration.connection'].create({'provider': 'meta', 'external_id': META_BODY['external_id']})

    def twilio_log(self, connection):
        """A sent message a status callback of `connection` can name."""
        return self.env['liwan.integration.message'].create({
            'channel': 'sms', 'connection_id': connection.id, 'provider': 'twilio', 'account_ref': TWILIO_SID,
            'sender_value': NUMBER, 'to': '+966500000000', 'body': 'Sample', 'origin': 'test',
            'requested_by': self.admin.id, 'state': 'sent', 'provider_message_id': MESSAGE_SID,
            'status_callback_url': (
                f'https://liwan.test/api/v1/public/integrations/hooks/twilio/{connection.id}/message-status'
            ),
        })

    def make_twilio(self):
        return self.env['liwan.integration.connection'].create({'provider': 'twilio', 'external_id': TWILIO_SID})

    def sample_reads(self):
        """One sample row of every kind, and {read route: (url, id the answer must list or be)}."""
        connection = self.seeded_connection()
        twilio = self.make_twilio()
        # A number sender is checked on the provider account except in a demo.
        sender = self.env['liwan.integration.sender'].create({
            'connection_id': twilio.id, 'channel': 'sms', 'kind': 'number', 'value': NUMBER,
        })
        message = self.twilio_log(twilio)
        call = self.env['liwan.integration.call'].create({
            'connection_id': twilio.id, 'sender_id': sender.id, 'provider': 'twilio', 'account_ref': TWILIO_SID,
            'from_value': NUMBER, 'to': '+966500000000', 'mode': 'speak', 'speak_text': 'Sample', 'origin': 'test',
            'requested_by': self.admin.id, 'state': 'completed',
        })
        endpoint, _secret = self.env['liwan.integration.endpoint']._liwan_create_endpoint({
            'name': 'Receiver', 'url': 'https://hooks.example.com/in', 'event_types': [INVOICE],
        })
        event = self.env['liwan.integration.event']._liwan_emit(INVOICE, {'invoice_id': 7}, self.env['res.partner'])
        dispatch = self.env['liwan.integration.dispatch'].search([('event_id', '=', event.id)])
        delivery = self.env['liwan.integration.delivery'].create({
            'dispatch_id': dispatch.id, 'endpoint_id': endpoint.id, 'company_id': self.env.company.id,
            'event_uuid': event.event_uuid or str(uuid.uuid4()), 'event_type': INVOICE, 'attempt': 1,
            'attempted_at': fields.Datetime.now(), 'status': 'delivered',
        })
        dispatch.state = 'delivered'
        key, _value = self.env['liwan.integration.key']._liwan_create_key(
            {'name': 'Website', 'kind': 'secret', 'scopes': [KEY_SCOPE['key']]},
        )
        site, _value = self.env['liwan.integration.site']._liwan_create_site(
            {'name': 'Website'}, allowed_origins=['https://www.example.com'], rate_limit_per_minute=60,
        )

        def same(path, expected=None, query=''):
            """A route with no placeholder."""
            return path, (f'{path}?{query}' if query else path, expected)

        return dict([
            same(f'{INTEGRATIONS}/providers'),
            same(f'{INTEGRATIONS}/connections', connection.id),
            (f'{INTEGRATIONS}/connections/<int:connection_id>',
             (f'{INTEGRATIONS}/connections/{connection.id}', connection.id)),
            same(f'{INTEGRATIONS}/endpoints', endpoint.id),
            same(f'{INTEGRATIONS}/event-types'),
            same(f'{INTEGRATIONS}/deliveries', delivery.id),
            same(f'{INTEGRATIONS}/keys', key.id),
            same(f'{INTEGRATIONS}/key-scopes'),
            (f'{INTEGRATIONS}/key-scopes/<string:scope>/binding-options',
             (f'{INTEGRATIONS}/key-scopes/{KEY_SCOPE["key"]}/binding-options', None)),
            (f'{INTEGRATIONS}/key-scopes/<string:scope>/customer-options',
             (f'{INTEGRATIONS}/key-scopes/{CUSTOMER_SCOPE["key"]}/customer-options', None)),
            same(f'{INTEGRATIONS}/sites', site.id),
            (f'{INTEGRATIONS}/sites/<int:site_id>', (f'{INTEGRATIONS}/sites/{site.id}', site.id)),
            same(f'{INTEGRATIONS}/site-components'),
            (f'{INTEGRATIONS}/site-components/<string:component>/options/<string:path>',
             (f'{INTEGRATIONS}/site-components/{SITE_COMPONENT["key"]}/options/active', None)),
            same(f'{INTEGRATIONS}/messaging/templates', query=f'connection_id={twilio.id}'),
            (f'{INTEGRATIONS}/messaging/test/<int:message_id>', (f'{INTEGRATIONS}/messaging/test/{message.id}', None)),
            same(f'{INTEGRATIONS}/messaging/messages', message.id),
            (f'{INTEGRATIONS}/messaging/messages/<int:message_id>',
             (f'{INTEGRATIONS}/messaging/messages/{message.id}', message.id)),
            same(f'{INTEGRATIONS}/senders', sender.id),
            same(f'{INTEGRATIONS}/senders/available', query=f'connection_id={twilio.id}'),
            same(f'{INTEGRATIONS}/communication-settings'),
            (f'{INTEGRATIONS}/voice/test/<int:call_id>', (f'{INTEGRATIONS}/voice/test/{call.id}', None)),
            same(f'{INTEGRATIONS}/voice/calls', call.id),
            (f'{INTEGRATIONS}/voice/calls/<int:call_id>', (f'{INTEGRATIONS}/voice/calls/{call.id}', call.id)),
        ])

    def test_every_read_route_answers_with_the_sample_rows(self):
        self.make_demo(writable=True)
        reads = self.sample_reads()
        self.assertEqual(
            {path for (method, path), (auth, operation) in self.routes().items()
             if auth == 'user' and method == 'GET' and operation == 'read'},
            set(reads),
        )
        # A read whose whole purpose is a live provider call is refused by the demo fence instead.
        outward = {f'{INTEGRATIONS}/messaging/templates', f'{INTEGRATIONS}/senders/available'}
        # The logs need `integrations.log.read`, which no built-in role carries (owner decision).
        logs = {
            f'{INTEGRATIONS}/deliveries', f'{INTEGRATIONS}/messaging/messages',
            f'{INTEGRATIONS}/messaging/messages/<int:message_id>', f'{INTEGRATIONS}/voice/calls',
            f'{INTEGRATIONS}/voice/calls/<int:call_id>',
        }
        self.make_demo()
        for path, (url, expected) in reads.items():
            with self.subTest(path=path):
                if path in outward:
                    self.assertError(self.url_open(url), 403, 'demo_external_disabled')
                elif path in logs:
                    self.assertError(self.url_open(url), 403, 'forbidden')
                else:
                    self.assertListed(url, expected)
        # The demo policy itself does not close the logs: the capability reads them.
        self.login(self.log_reader)
        for path in sorted(logs):
            with self.subTest(path=path, user='log reader'):
                self.assertListed(*reads[path])

    def assertListed(self, url, expected):
        """``url`` answers 200, and its items hold, or it is, the record ``expected`` (None: any answer)."""
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200, response.text)
        if expected is None:
            return
        body = response.json()
        if 'items' in body:
            self.assertIn(expected, [row['id'] for row in body['items']], response.text)
        else:
            self.assertEqual(body['id'], expected, response.text)

    def test_every_write_route_is_refused_in_a_demo(self):
        self.make_demo()
        calls = self.write_calls()
        self.assertTrue(calls)
        for method, url in calls:
            with self.subTest(method=method, url=url):
                self.assertError(self.call_write(method, url), 403, 'feature_not_included')

    def test_the_same_demo_with_the_features_on_passes_the_gate_and_writes(self):
        self.make_demo(writable=True)
        for method, url in self.write_calls():
            with self.subTest(method=method, url=url):
                self.assertNotIn('feature_not_included', self.call_write(method, url).text)
        written = self.api('PATCH', f'{INTEGRATIONS}/communication-settings', {'daily_message_limit': 250})
        self.assertEqual((written.status_code, written.json().get('daily_message_limit')), (200, 250), written.text)

    def test_no_route_changes_method_while_reading_and_only_the_callback_opens_without_a_session(self):
        routes = self.routes()
        changing = {key for key, (auth, operation) in routes.items() if key[0] != 'GET' and operation != 'write'}
        self.assertEqual(changing, SESSIONLESS)
        self.assertEqual({key for key, (auth, _operation) in routes.items() if auth != 'user'}, SESSIONLESS)
        self.assertIsNone(routes['POST', HOOK][1])
        self.assertEqual(
            {key for key, (auth, operation) in routes.items() if auth == 'user' and operation not in ('read', 'write')},
            set(),
        )

    def callback(self, message, *, connection_id=None, kind='message-status', sid=MESSAGE_SID, token=AUTH_TOKEN):
        url = message.status_callback_url
        params = {'MessageSid': sid, 'MessageStatus': 'delivered', 'AccountSid': TWILIO_SID}
        signed = url + ''.join(f'{name}{params[name]}' for name in sorted(params))
        signature = base64.b64encode(hmac.new(token.encode(), signed.encode(), hashlib.sha1).digest()).decode()
        path = urlsplit(url).path.replace(
            f'/{message.connection_id.id}/message-status', f'/{connection_id or message.connection_id.id}/{kind}',
        )
        response = self.url_open(path, data=params, headers={'X-Twilio-Signature': signature}, method='POST')
        message.invalidate_recordset()
        return response.status_code

    def test_the_public_callback_refuses_unknown_and_badly_signed_calls_and_changes_nothing(self):
        message = self.twilio_log(self.make_twilio())
        self.make_demo()
        before = message.read(['state', 'error_code', 'error_message'])
        # The demo stores no secret, so no signature verifies, whatever key the caller signed with.
        self.assertEqual(self.callback(message), 403)
        self.assertEqual(self.callback(message, connection_id=int(MISSING_ID)), 404)
        self.assertEqual(self.callback(message, kind='fax-status'), 404)
        # A record the callback names that does not exist is acknowledged before any check, and nothing is written.
        self.assertEqual(self.callback(message, sid='SMunknown'), 204)
        self.assertEqual(message.read(['state', 'error_code', 'error_message']), before)

    def test_the_same_callback_applies_once_the_connection_holds_its_secret_and_the_feature_is_on(self):
        connection = self.make_twilio()
        connection._liwan_store_secrets({'auth_token': AUTH_TOKEN})
        message = self.twilio_log(connection)
        self.make_demo(writable=True)
        self.assertEqual(self.callback(message, token='another-token-0123456789'), 403)
        self.assertEqual(message.state, 'sent')
        self.assertEqual(self.callback(message), 204)
        self.assertEqual(message.state, 'delivered')
