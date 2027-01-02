# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The inbox is a base plus modules: each route follows its module's key, and the base answers whatever modules are held."""
import os
import re
from unittest.mock import patch

import requests

from odoo import fields
from odoo.tests import tagged

from . import tiktok_payloads as tt
from .common import LiwanInboxCase
from .health_common import meta
from odoo.addons.liwan_api.tests.common import route_owner_module, set_probe_feature
from odoo.addons.liwan_inbox.models.constants import CHANNEL_FEATURES, HOOK_PATHS

B = '/api/v1/inbox'
ROOT, AUTO, CAMP, TEAM = 'inbox.enabled', 'inbox.automation', 'inbox.campaigns', 'inbox.team'
# One read and one write route of each module; `{wa}` and `{tt}` are the WhatsApp and TikTok channel ids, `{day}` is today.
MODULE_ROUTES = {
    'inbox.whatsapp': (f'{B}/channels/{{wa}}/templates', ('POST', f'{B}/channels/{{wa}}/templates/sync')),
    'inbox.tiktok': (f'{B}/channels/{{tt}}/tiktok/shortcuts', ('POST', f'{B}/channels/{{tt}}/tiktok/sync')),
    TEAM: (f'{B}/teams', ('POST', f'{B}/teams')),
    AUTO: (f'{B}/rules', ('POST', f'{B}/rules')),
    CAMP: (f'{B}/campaigns', ('POST', f'{B}/campaigns')),
    'inbox.catalog': (f'{B}/catalogs', ('POST', f'{B}/catalogs')),
    'inbox.flows': (f'{B}/channels/{{wa}}/flows', ('POST', f'{B}/channels/{{wa}}/flows')),
    'inbox.reports': (f'{B}/reports/overview?from={{day}}&to={{day}}', None),
}


# The routes of the base: `inbox.enabled` alone. A route that is neither here nor matched by a module rule fails the table.
BASE_ROUTES = {
    f'{B}/agents': ('GET',),
    f'{B}/agents/<int:user_id>': ('GET',),
    f'{B}/board/layout': ('GET', 'PATCH', 'DELETE'),
    f'{B}/channels': ('GET', 'POST'),
    f'{B}/channels/accounts': ('GET',),
    f'{B}/channels/work': ('GET',),
    f'{B}/channels/<int:channel_id>': ('GET', 'PATCH', 'DELETE'),
    f'{B}/channels/<int:channel_id>/events': ('GET',),
    f'{B}/channels/<int:channel_id>/test': ('POST',),
    f'{B}/events/<int:event_id>/retry': ('POST',),
    f'{B}/conversations': ('GET',),
    f'{B}/conversations/counts': ('GET',),
    f'{B}/conversations/export.csv': ('GET',),
    f'{B}/conversations/<int:conversation_id>': ('GET', 'PATCH'),
    f'{B}/conversations/<int:conversation_id>/messages': ('GET', 'POST'),
    f'{B}/conversations/<int:conversation_id>/notes': ('POST',),
    f'{B}/conversations/<int:conversation_id>/read': ('POST',),
    f'{B}/conversations/<int:conversation_id>/typing': ('POST',),
    f'{B}/conversations/<int:conversation_id>/uploads': ('POST',),
    f'{B}/messages/<int:message_id>/reaction': ('POST',),
    f'{B}/messages/<int:message_id>/retry': ('POST',),
    f'{B}/messages/<int:message_id>/attachments/<int:attachment_id>/download': ('GET',),
    f'{B}/contacts/<int:contact_id>': ('GET', 'PATCH'),
    f'{B}/contacts/<int:contact_id>/customer': ('POST',),
    f'{B}/canned-replies': ('GET', 'POST'),
    f'{B}/canned-replies/<int:reply_id>': ('PATCH', 'DELETE'),
    f'{B}/tags': ('GET', 'POST'),
    f'{B}/tags/<int:tag_id>': ('PATCH', 'DELETE'),
    '/api/v1/settings/inbox': ('GET', 'PATCH'),
    '/api/v1/settings/inbox/presets/<string:key>': ('GET', 'POST'),
}
# A gate reads for GET and writes for every other method, except on these routes.
OPERATION_EXCEPTIONS = {
    (f'{B}/rules/test', 'POST'): 'read',  # a dry run of the rules: nothing is stored
    (f'{B}/flows/<int:flow_id>/preview', 'GET'): 'write',  # calls Meta for a preview link: an outward call a read-only tenant does not make
    (f'{B}/hooks/whatsapp', 'POST'): 'read',  # a delivery is recorded even for a tenant that may not write
    (f'{B}/hooks/tiktok', 'POST'): 'read',  # a delivery is recorded even for a tenant that may not write
}


def all_of(*keys):
    return {(frozenset(keys), 'all')}


def expected_keys(path, methods):
    """The route-to-module table: the (keys, match) pairs the route at `path` must declare, or None for an unlisted route."""
    if path == f'{B}/hooks/whatsapp':
        return all_of('inbox.whatsapp')
    if path == f'{B}/hooks/tiktok':
        return all_of('inbox.tiktok')
    if path == f'{B}/working-hours':
        return all_of(ROOT) | {(frozenset({AUTO, CAMP, TEAM}), 'any')}
    if path == f'{B}/automation/channels':
        return all_of(ROOT) | {(frozenset({AUTO, CAMP}), 'any')}
    if path == f'{B}/teams/<int:team_id>/working-hours':
        return all_of(ROOT, AUTO, TEAM)
    if path.endswith('/sending/refresh'):
        return all_of(ROOT, 'inbox.whatsapp', CAMP)
    if path.endswith('/tiktok/shortcuts/enable'):
        return all_of(ROOT)  # switching off works without the module; the handler requires it to switch on
    if path.endswith('/checkout'):
        return all_of(ROOT, 'inbox.catalog', 'payments.enabled')
    module = None
    if '/tiktok/' in path:
        module = 'inbox.tiktok'
    elif re.search(r'/channels/<int:channel_id>/(alerts|profile|profile/picture|display-name|two-step-pin|register|template-insights|analytics/sync|ref|templates(/sync|/uploads)?)$', path) \
            or path.startswith((f'{B}/templates/', '/api/v1/public/inbox/twilio/')):
        module = 'inbox.whatsapp'
    elif path in (f'{B}/teams', f'{B}/teams/<int:team_id>') or path.endswith('/shifts') \
            or (path == f'{B}/agents/<int:user_id>' and 'PATCH' in methods):
        module = TEAM
    elif path.startswith(f'{B}/rules') or path == f'{B}/channels/<int:channel_id>/automation':
        module = AUTO
    elif path.startswith((f'{B}/campaigns', f'{B}/audiences', f'{B}/contacts/import', '/api/v1/settings/inbox/campaigns')) \
            or path.endswith(('/marketing', '/sending')):
        module = CAMP
    elif path.startswith((f'{B}/catalog', f'{B}/orders', '/api/v1/public/inbox/catalog/')) \
            or path.endswith(('/commerce', '/catalog-items', '/orders')):
        module = 'inbox.catalog'
    elif path.startswith(f'{B}/flows') or path.endswith(('/flows', '/flows/sync', '/flow-submissions')):
        module = 'inbox.flows'
    elif path.startswith(f'{B}/reports'):
        module = 'inbox.reports'
    if module:
        return all_of(ROOT, module)
    return all_of(ROOT) if set(methods) <= set(BASE_ROUTES.get(path, ())) else None


def declared_gates(endpoint):
    """The (keys, match, operation) of every gate a route declares, from every wrapper around it (some routes stack two)."""
    declared = set()
    while endpoint is not None:
        keys = getattr(endpoint, '_liwan_feature_keys', None)
        if keys:
            declared.add((frozenset(keys), endpoint._liwan_feature_match, endpoint._liwan_feature_operation))
        endpoint = getattr(endpoint, '__wrapped__', None)
    return declared


@tagged('post_install', '-at_install', 'liwan')
class TestInboxModules(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env_patch = patch.dict(os.environ, {
            'LIWAN_TIKTOK_CLIENT_KEY': tt.CLIENT_KEY,
            'LIWAN_TIKTOK_CLIENT_SECRET': tt.CLIENT_SECRET,
            'LIWAN_TIKTOK_REDIRECT_URI': 'https://liwan.test/api/v1/inbox/tiktok/callback',
        })
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        cls.channels = {'whatsapp': cls.channel, 'tiktok': cls.make_tiktok_channel(business_id=tt.BUSINESS_ID)}
        cls.conversations = {
            kind: cls.make_conversation(channel=channel, provider_conversation_id=kind == 'tiktok' and tt.CONVERSATION_ID)
            for kind, channel in cls.channels.items()
        }

    def setUp(self):
        super().setUp()
        for key in MODULE_ROUTES:
            set_probe_feature(self, key=key)
        # No case reaches a provider: the template sync of the WhatsApp module answers an empty list.
        patcher = patch.object(requests, 'request', return_value=meta({'data': []}))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _off(self, key, retained=False):
        set_probe_feature(self, key=key, enabled=False, retained=retained)

    def _routes(self, key):
        values = {'wa': self.channels['whatsapp'].id, 'tt': self.channels['tiktok'].id, 'day': fields.Date.today()}
        read, write = MODULE_ROUTES[key]
        return read.format(**values), write and (write[0], write[1].format(**values))

    def _assert_locked(self, method, path, payload=None):
        response = self.api(method, path, None if method == 'GET' else payload or {})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_not_included'), f'{method} {path}')

    def _assert_reads(self, path):
        response = self.api('GET', path)
        self.assertEqual(response.status_code, 200, f'{path}: {response.text[:200]}')
        return response.json()

    def _assert_writes(self, method, path):
        """The write gets past every gate: it succeeds, or its empty body is what is refused."""
        response = self.api(method, path, {})
        self.assertIn(response.status_code, (200, 201, 204, 422), f'{method} {path}: {response.text[:200]}')

    def _new_channel_payloads(self):
        """A creatable channel of every kind."""
        return {
            'whatsapp': {
                'name': 'Second WhatsApp', 'kind': 'whatsapp', 'connection_id': self.channel.connection_id.id,
                'phone_number_id': '100000000002',
            },
            'tiktok': {
                'name': 'Second TikTok', 'kind': 'tiktok', 'connection_id': self.make_tiktok_connection('business-open-id-2').id,
            },
        }

    def _assert_channel_creation_locked(self):
        payloads = self._new_channel_payloads()
        self.assertEqual(set(payloads), set(CHANNEL_FEATURES))
        before = self.env['liwan.inbox.channel'].search_count([])
        for kind, payload in payloads.items():
            response = self.api('POST', f'{B}/channels', payload)
            self.assertError(response, 403, 'feature_not_included')
            self.assertEqual(response.json()['details']['feature'], CHANNEL_FEATURES[kind])
        self.assertEqual(self.env['liwan.inbox.channel'].search_count([]), before)

    # --- the route table ----------------------------------------------------------------------------------

    def test_every_route_declares_the_key_of_its_own_module(self):
        seen = set()
        for rule in self.env['ir.http'].routing_map().iter_rules():
            if not route_owner_module(rule).startswith('odoo.addons.liwan_inbox.'):
                continue
            gates = declared_gates(rule.endpoint)
            methods = sorted(rule.methods - {'HEAD', 'OPTIONS'})
            with self.subTest(route=rule.rule, methods=methods):
                expected = expected_keys(rule.rule, methods)
                self.assertIsNotNone(expected, f'{rule.rule} {methods} is neither a base route nor matched by a module rule')
                self.assertEqual({(keys, match) for keys, match, _operation in gates}, expected)
                for method in methods:
                    operation = OPERATION_EXCEPTIONS.get((rule.rule, method), 'read' if method == 'GET' else 'write')
                    self.assertEqual({declared for _keys, _match, declared in gates}, {operation}, f'{method} {rule.rule}')
            seen.update(*(keys for keys, _match, _operation in gates))
        self.assertLessEqual(set(MODULE_ROUTES), seen)

    # --- the lock of each module --------------------------------------------------------------------------

    def test_a_module_that_is_off_and_not_retained_closes_reads_and_writes_and_leaves_the_base(self):
        self.login(self.manager)
        for key in MODULE_ROUTES:
            read, write = self._routes(key)
            self._off(key)
            with self.subTest(module=key):
                self._assert_locked('GET', read)
                if write:
                    self._assert_locked(*write)
                self._assert_reads(f'{B}/conversations')
            set_probe_feature(self, key=key)

    def test_a_channel_module_that_is_off_closes_its_channel_actions_retained_or_not(self):
        self.login(self.manager)
        for kind, key in CHANNEL_FEATURES.items():
            for retained in (False, True):
                self._off(key, retained=retained)
                with self.subTest(kind=kind, retained=retained):
                    self._assert_locked('POST', f'{B}/channels/{self.channels[kind].id}/test')
                    self._assert_locked('POST', f'{B}/conversations/{self.conversations[kind].id}/messages', {'body': 'Hi'})
                    self._assert_reads(f'{B}/conversations/{self.conversations[kind].id}')
            set_probe_feature(self, key=key)

    def test_retained_modules_are_read_and_never_written(self):
        self.login(self.manager)
        for key in MODULE_ROUTES:
            read, write = self._routes(key)
            with self.subTest(module=key):
                # With the module on the same write gets past the gates, so the 403 below is the lock.
                if write:
                    self._assert_writes(*write)
                self._off(key, retained=True)
                self._assert_reads(read)
                if write:
                    self._assert_locked(*write)
            set_probe_feature(self, key=key)

    def test_every_module_works_alone(self):
        self.login(self.manager)
        entitlement = self.env['liwan.entitlement.service']
        for key in MODULE_ROUTES:
            for other in MODULE_ROUTES:
                self._off(other)
            set_probe_feature(self, key=key)
            read, write = self._routes(key)
            with self.subTest(module=key):
                self.assertEqual({other for other in MODULE_ROUTES if entitlement._liwan_feature_read(other)}, {key})
                self._assert_reads(read)
                if write:
                    self._assert_writes(*write)

    def test_the_base_works_with_every_module_off(self):
        for key in MODULE_ROUTES:
            self._off(key)
        self.login(self.manager)
        conversation = self.conversations['whatsapp']
        for path in (
            f'{B}/conversations', f'{B}/conversations/counts', f'{B}/contacts/{conversation.contact_id.id}',
            f'{B}/channels', f'{B}/channels/{self.channel.id}', f'{B}/tags', f'{B}/canned-replies', f'{B}/agents',
            '/api/v1/settings/inbox',
        ):
            with self.subTest(path=path):
                self._assert_reads(path)
        created = self.api('POST', f'{B}/tags', {'name': 'Base only'})
        self.assertEqual(created.status_code, 200, created.text)
        self._assert_channel_creation_locked()

    # --- channel kinds ------------------------------------------------------------------------------------

    def test_creating_a_channel_needs_its_kind_writable(self):
        self.login(self.manager)
        # Only the application is writable; a retained kind key is readable and still creates nothing.
        for key in MODULE_ROUTES:
            self._off(key, retained=True)
        self.assertTrue(self.env['liwan.entitlement.service']._liwan_feature_write(ROOT))
        self._assert_channel_creation_locked()

    def test_work_channels_of_a_templates_manager_follow_the_readable_whatsapp_key(self):
        self.login(self.templates_only)

        def work_channels():
            return {item['id'] for item in self._assert_reads(f'{B}/channels/work')['items']}

        self.assertIn(self.channel.id, work_channels())
        self._off('inbox.whatsapp', retained=True)
        self.assertIn(self.channel.id, work_channels())
        self._off('inbox.whatsapp')
        self.assertEqual(work_channels(), set())

    def _assert_webhooks_refused(self):
        calls = [('POST', path) for path in HOOK_PATHS.values()]
        calls.append(('GET', f'{HOOK_PATHS["whatsapp"]}?hub.mode=subscribe&hub.verify_token=x&hub.challenge=1'))
        for method, path in calls:
            with self.subTest(method=method, path=path):
                response = self.url_open(path, data=b'{}' if method == 'POST' else None, method=method, headers={
                    'Content-Type': 'application/json',
                })
                self.assertError(response, 403, 'feature_not_included')

    def test_webhooks_refuse_a_retained_channel_module(self):
        for key in CHANNEL_FEATURES.values():
            self._off(key, retained=True)
        self._assert_webhooks_refused()

    def test_webhooks_refuse_a_retained_application(self):
        self._off(ROOT, retained=True)
        # The kind keys stay readable too, as after a real switch-off: only their current inclusion is left to refuse.
        for key in CHANNEL_FEATURES.values():
            self._off(key, retained=True)
        self._assert_webhooks_refused()
