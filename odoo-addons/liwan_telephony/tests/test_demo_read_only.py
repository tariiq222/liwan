# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo shows Telephony read-only (D15): its read routes answer with the sample rows, and its write routes, the
phone system's event route among them, answer 403 ``feature_not_included``."""
import re

from odoo import fields
from odoo.tests import tagged

from .common import (
    MANAGER_PASSWORD,
    PARTNER_NUMBER,
    LiwanTelephonyEventsCase,
    set_feature,
    wav_content,
)
from odoo.addons.liwan_api.tests.common import OPERATOR_CONTEXT, route_owner_module
from odoo.addons.liwan_telephony.models.feature_registry import (
    IVR_FEATURE,
    QUEUES_FEATURE,
    RECORDING_FEATURE,
)

OUTWARD_DOMAINS = ('inbox', 'telephony', 'payments', 'integrations')
TELEPHONY = '/api/v1/telephony'
MISSING_ID = '999999999'
# The events identity, not a session, opens this route.
SESSIONLESS = {('POST', f'{TELEPHONY}/events')}


@tagged('post_install', '-at_install', 'liwan')
class TestDemoReadOnly(LiwanTelephonyEventsCase):

    def setUp(self):
        super().setUp()
        for feature in (QUEUES_FEATURE, RECORDING_FEATURE, IVR_FEATURE):
            set_feature(self, feature)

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
            if not route_owner_module(rule).startswith('odoo.addons.liwan_telephony.controllers.'):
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
            (method, re.sub(r'<int:\w+>', MISSING_ID, path))
            for (method, path), (auth, operation) in sorted(self.routes().items())
            if auth == 'user' and operation == 'write'
        ]

    def sample_reads(self):
        """One sample row of every kind, and {read route: (url, id the answer must list or be)}."""
        queue = self.env['liwan.telephony.queue'].create({
            'name': 'Support', 'number': '7001', 'member_ids': [(0, 0, {'extension_id': self.extension.id})],
        })
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Lunch'})
        self.env['liwan.telephony.business.hours'].create({'company_id': self.company.id, 'closed_type': 'hangup'})
        prompt = self.env['liwan.telephony.prompt']._liwan_upload('Welcome', 'welcome.wav', wav_content())
        self.env['liwan.telephony.ivr']._liwan_current(create=True)._liwan_save(0, {
            'menus': [{
                'key': 'main', 'name': 'Main', 'promptId': prompt.id, 'timeoutSeconds': 8, 'attempts': 2,
                'options': [{'digit': '1', 'destination': {'type': 'queue', 'queueId': queue.id}}],
                'fallback': {'type': 'hangup'},
            }],
            'bindings': [],
            'closedPromptId': None,
        })
        recorded = self.env['liwan.telephony.call'].create({
            'linkedid': '1764200000.1', 'direction': 'out', 'state': 'ended', 'recording_state': 'available',
            'started_at': fields.Datetime.now(), 'ended_at': fields.Datetime.now(),
        })

        today = fields.Date.today()

        def same(path, expected=None, query=''):
            """A route with no placeholder."""
            return path, (f'{path}?{query}' if query else path, expected)

        return dict([
            same(f'{TELEPHONY}/agent-status'),
            same(f'{TELEPHONY}/agents', self.extension.id),
            same(f'{TELEPHONY}/break-reasons', reason.id),
            same(f'{TELEPHONY}/business-hours'),
            same(f'{TELEPHONY}/calls', self.call.id),
            (f'{TELEPHONY}/calls/<int:call_id>', (f'{TELEPHONY}/calls/{self.call.id}', self.call.id)),
            (f'{TELEPHONY}/calls/<int:call_id>/recording', (f'{TELEPHONY}/calls/{recorded.id}/recording', None)),
            same(f'{TELEPHONY}/lookup', query=f'number=%2B{PARTNER_NUMBER[1:]}'),
            same(f'{TELEPHONY}/prompts', prompt.id),
            (f'{TELEPHONY}/prompts/<int:prompt_id>/preview', (f'{TELEPHONY}/prompts/{prompt.id}/preview', None)),
            same(f'{TELEPHONY}/ivr'),
            same(f'{TELEPHONY}/lines', self.line.id),
            same(f'{TELEPHONY}/lines/host-info'),
            (f'{TELEPHONY}/lines/<int:line_id>', (f'{TELEPHONY}/lines/{self.line.id}', self.line.id)),
            same(f'{TELEPHONY}/extensions', self.extension.id),
            same(f'{TELEPHONY}/queues', queue.id),
            (f'{TELEPHONY}/queues/<int:queue_id>', (f'{TELEPHONY}/queues/{queue.id}', queue.id)),
            same(f'{TELEPHONY}/report-schedules'),
            same(f'{TELEPHONY}/report-schedules/recipients'),
            same(f'{TELEPHONY}/queue-report', query=f'from={today}&to={today}'),
            same(f'{TELEPHONY}/my-routing'),
            same(f'{TELEPHONY}/settings'),
            same(f'{TELEPHONY}/settings/options'),
            same(f'{TELEPHONY}/supervision'),
        ])

    def test_every_read_route_answers_with_the_sample_rows(self):
        reads = self.sample_reads()
        self.assertEqual(
            {path for (method, path), (auth, operation) in self.routes().items()
             if auth == 'user' and method == 'GET' and operation == 'read'},
            set(reads),
        )
        refused = {
            # A read whose whole purpose is a live call to the phone system is refused by the demo fence.
            f'{TELEPHONY}/calls/<int:call_id>/recording': 'demo_external_disabled',
            # The schedule routes drop the retained-read allowance (`_liwan_check_access(retained=False)`) by design.
            f'{TELEPHONY}/report-schedules': 'feature_not_included',
            f'{TELEPHONY}/report-schedules/recipients': 'feature_not_included',
        }
        self.make_demo()
        self.sign_in(self.manager, MANAGER_PASSWORD)
        for path, (url, expected) in reads.items():
            with self.subTest(path=path):
                response = self.api('GET', url)
                if path in refused:
                    self.assertEqual(
                        (response.status_code, response.json().get('code')), (403, refused[path]), response.text,
                    )
                    continue
                self.assertEqual(response.status_code, 200, response.text)
                if expected is None:
                    continue
                body = response.json()
                if 'items' in body:
                    # An agent row is named by its extension.
                    listed = [row.get('id') or row['extension']['id'] for row in body['items']]
                    self.assertIn(expected, listed, response.text)
                else:
                    self.assertEqual(body['id'], expected, response.text)

    def test_every_write_route_is_refused_in_a_demo(self):
        self.make_demo()
        self.sign_in(self.manager, MANAGER_PASSWORD)
        calls = self.write_calls()
        self.assertTrue(calls)
        for method, url in calls:
            with self.subTest(method=method, url=url):
                response = self.api(method, url, json={})
                self.assertEqual(
                    (response.status_code, response.json().get('code')), (403, 'feature_not_included'), response.text,
                )

    def test_the_same_demo_with_the_features_on_passes_the_gate_and_writes(self):
        self.make_demo(writable=True)
        self.sign_in(self.manager, MANAGER_PASSWORD)
        for method, url in self.write_calls():
            with self.subTest(method=method, url=url):
                self.assertNotIn('feature_not_included', self.api(method, url, json={}).text)
        reasons = self.env['liwan.telephony.break.reason']
        written = self.api('POST', f'{TELEPHONY}/break-reasons', {'name': 'Written'})
        self.assertEqual(written.status_code, 200, written.text)
        self.assertTrue(reasons.search_count([('name', '=', 'Written')]))

    def test_a_signed_event_is_refused_in_a_demo_and_changes_nothing(self):
        self.make_demo()
        before = self.env['liwan.telephony.call'].search_count([])
        response = self.post_event(self.make_envelope('demo-event'))
        self.assertEqual((response.status_code, response.json().get('code')), (403, 'feature_not_included'), response.text)
        self.assertEqual(self.env['liwan.telephony.call'].search_count([]), before)
        self.assertFalse(self.env['liwan.telephony.event'].search([('event_id', '=', 'demo-event')]))

    def test_the_same_event_applies_in_a_demo_with_the_feature_on(self):
        self.make_demo(writable=True)
        response = self.post_event(self.make_envelope('demo-event'))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(self.env['liwan.telephony.event'].search([('event_id', '=', 'demo-event')]))

    def test_no_route_changes_method_while_reading_and_only_the_events_open_without_a_session(self):
        routes = self.routes()
        self.assertEqual({key for key, (_auth, operation) in routes.items() if key[0] != 'GET' and operation != 'write'}, set())
        self.assertEqual({key for key, (auth, _operation) in routes.items() if auth != 'user'}, SESSIONLESS)
        self.assertEqual(
            {key for key, (auth, operation) in routes.items() if auth == 'user' and operation not in ('read', 'write')},
            set(),
        )
