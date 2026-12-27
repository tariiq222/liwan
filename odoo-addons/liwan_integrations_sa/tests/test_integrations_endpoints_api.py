# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The settings routes of outbound event endpoints, their delivery log and the redeliver (spec section 5)."""
import re
from datetime import timedelta

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import PASSWORD
from .events_common import INVOICE, LEAD, PROFILE, URL, EventsCase
from odoo.addons.liwan_api.tests.common import MembershipCase, set_probe_feature

BASE = '/api/v1/integrations'
ENDPOINT_KEYS = {
    'id', 'company_id', 'name', 'url', 'event_types', 'active', 'state', 'consecutive_failures', 'last_success_at',
    'disabled_at',
}
DELIVERY_KEYS = {
    'id', 'event_id', 'endpoint_id', 'event_type', 'attempt', 'manual', 'attempted_at', 'status', 'http_status',
    'duration_ms', 'error', 'next_attempt_at',
}
SECRET = r'^whsec_[A-Za-z0-9_-]{43}$'
UUID_V4 = r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
UTC = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
SECOND_URL = 'https://second.example.com/in'


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationEndpointsApi(EventsCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The routes of this module were defined after the routing map may have been built.
        cls.env.registry.clear_cache('routing')
        cls.auditor = cls.make_role_user(
            'events_auditor', ('integrations.read', 'integrations.manage', 'integrations.log.read'),
        )
        cls.log_reader = cls.make_role_user('events_log_reader', ('integrations.log.read',))
        cls.nobody = cls.make_role_user('events_nobody', ())

    @classmethod
    def make_role_user(cls, login, keys):
        user = new_test_user(cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee')
        role = cls.env['liwan.access.role'].create({
            'key': login, 'name_ar': login, 'name_en': login, 'type': 'custom',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', 'in', keys)]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': cls.env.company.id}])
        return user

    def setUp(self):
        super().setUp()
        self.other = self.env['res.company'].create({'name': 'Endpoints company B'})
        self.login(self.admin)

    def endpoint_body(self, **body):
        return {'name': 'Receiver', 'url': URL, 'event_types': [INVOICE], **body}

    def post_endpoint(self, **body):
        return self.api('POST', f'{BASE}/endpoints', self.endpoint_body(**body))

    def seed_deliveries(self, outcomes=(200, 500, 200)):
        """One attempted dispatch per outcome on one endpoint; ``(endpoint, [delivery rows oldest first])``."""
        endpoint, _secret = self.make_endpoint()
        self.answers[:] = list(outcomes)
        for _ in outcomes:
            self.attempt(self.dispatch_of(self.emit(), endpoint), self.now())
        return endpoint, self.Delivery.search([('endpoint_id', '=', endpoint.id)], order='id')

    def assertInvalid(self, response, field):
        self.assertEqual((response.status_code, response.json().get('code')), (422, 'invalid'), response.text)
        self.assertEqual(response.json().get('field'), field, response.text)

    def test_create_shows_the_secret_once_and_answers_the_wire_shape(self):
        created = self.post_endpoint()
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual(set(body), {'endpoint', 'secret'})
        self.assertRegex(body['secret'], SECRET)
        endpoint = body['endpoint']
        self.assertEqual(set(endpoint), ENDPOINT_KEYS)
        self.assertEqual(endpoint, {
            'id': endpoint['id'], 'company_id': self.env.company.id, 'name': 'Receiver', 'url': URL,
            'event_types': [INVOICE], 'active': True, 'state': 'active', 'consecutive_failures': 0,
            'last_success_at': None, 'disabled_at': None,
        })
        listed = self.api('GET', f'{BASE}/endpoints')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(set(listed.json()), {'items', 'total'})
        self.assertEqual((listed.json()['total'], listed.json()['items']), (1, [endpoint]))
        self.assertNotIn(body['secret'], listed.text)
        self.assertNotIn('secret', listed.text)

    def test_the_list_holds_every_state_of_the_current_company_only(self):
        active = self.post_endpoint().json()['endpoint']
        disabled = self.post_endpoint(url=SECOND_URL).json()['endpoint']
        self.assertEqual(self.api('PATCH', f'{BASE}/endpoints/{disabled["id"]}', {'active': False}).status_code, 200)
        failing, _secret = self.make_endpoint(url='https://third.example.com/in')
        failing._liwan_set_state('disabled_failing')
        self.make_endpoint(url='https://foreign.example.com/in', company=self.other)
        listed = self.api('GET', f'{BASE}/endpoints').json()
        by_id = {item['id']: item for item in listed['items']}
        self.assertEqual(listed['total'], 3)
        self.assertEqual(set(by_id), {active['id'], disabled['id'], failing.id})
        self.assertEqual((by_id[disabled['id']]['active'], by_id[disabled['id']]['state']), (False, 'disabled'))
        self.assertEqual((by_id[failing.id]['active'], by_id[failing.id]['state']), (False, 'disabled_failing'))
        self.assertTrue(UTC.match(by_id[failing.id]['disabled_at']), by_id[failing.id])
        for item in listed['items']:
            self.assertEqual(set(item), ENDPOINT_KEYS)
            self.assertEqual(item['active'], item['state'] == 'active')

    def test_a_bad_create_body_is_422_invalid_naming_the_field(self):
        self.dns['internal.example.com'] = ['10.0.0.5']
        cases = (
            ({'url': 'https://10.0.0.1/in'}, 'url'),
            ({'url': 'https://internal.example.com/in'}, 'url'),
            ({'url': 'https://169.254.169.254/latest'}, 'url'),
            ({'url': 'http://hooks.example.com/in'}, 'url'),
            ({'url': 'https://user:pass@hooks.example.com/in'}, 'url'),
            ({'url': 'https://hooks.example.com/in#fragment'}, 'url'),
            ({'url': 'not a url'}, 'url'),
            ({'url': 5}, 'url'),
            ({'event_types': ['test_events.nothing.here']}, 'event_types'),
            ({'event_types': []}, 'event_types'),
            ({'event_types': INVOICE}, 'event_types'),
            ({'event_types': [INVOICE, INVOICE]}, 'event_types'),
            ({'event_types': [7]}, 'event_types'),
            ({'name': ''}, 'name'),
            ({'name': 'x' * 129}, 'name'),
            ({'extra': 1}, 'extra'),
        )
        for override, field in cases:
            with self.subTest(override=override):
                self.assertInvalid(self.post_endpoint(**override), field)
        for missing in ('name', 'url', 'event_types'):
            with self.subTest(missing=missing):
                body = {key: value for key, value in self.endpoint_body().items() if key != missing}
                self.assertInvalid(self.api('POST', f'{BASE}/endpoints', body), missing)
        self.assertEqual(self.Endpoint.search_count([]), 0)

    def test_patch_edits_the_fields_and_never_answers_the_secret(self):
        created = self.post_endpoint().json()
        endpoint_id = created['endpoint']['id']
        patched = self.api('PATCH', f'{BASE}/endpoints/{endpoint_id}', {
            'name': 'Renamed', 'url': SECOND_URL, 'event_types': [INVOICE, LEAD],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(set(patched.json()), ENDPOINT_KEYS)
        self.assertEqual(
            (patched.json()['name'], patched.json()['url'], patched.json()['event_types']),
            ('Renamed', SECOND_URL, [INVOICE, LEAD]),
        )
        self.assertNotIn(created['secret'], patched.text)
        self.assertNotIn('secret', patched.text)

    def test_patch_disables_cancels_pending_work_and_reenables_without_replay(self):
        endpoint, _secret = self.make_endpoint()
        dispatch = self.dispatch_of(self.emit(), endpoint)
        disabled = self.api('PATCH', f'{BASE}/endpoints/{endpoint.id}', {'active': False})
        self.assertEqual(
            (disabled.status_code, disabled.json()['active'], disabled.json()['state']), (200, False, 'disabled'),
        )
        self.assertTrue(UTC.match(disabled.json()['disabled_at']), disabled.text)
        self.assertEqual(dispatch.state, 'cancelled')
        endpoint.consecutive_failures = 4
        enabled = self.api('PATCH', f'{BASE}/endpoints/{endpoint.id}', {'active': True})
        self.assertEqual(
            (enabled.json()['active'], enabled.json()['state'], enabled.json()['consecutive_failures'],
             enabled.json()['disabled_at']),
            (True, 'active', 0, None),
        )
        self.assertEqual(dispatch.state, 'cancelled', 'nothing is replayed')

    def test_a_bad_patch_body_is_422_invalid_naming_the_field(self):
        endpoint_id = self.post_endpoint().json()['endpoint']['id']
        cases = (
            ({}, None),
            ({'extra': 1}, 'extra'),
            ({'company_id': self.env.company.id}, 'company_id'),
            ({'secret': 'whsec_x'}, 'secret'),
            ({'state': 'disabled'}, 'state'),
            ({'active': 'yes'}, 'active'),
            ({'name': ' '}, 'name'),
            ({'url': 'https://10.1.2.3/in'}, 'url'),
            ({'url': 'http://hooks.example.com/in'}, 'url'),
            ({'event_types': []}, 'event_types'),
            ({'event_types': ['test_events.nothing.here']}, 'event_types'),
        )
        for body, field in cases:
            with self.subTest(body=body):
                self.assertInvalid(self.api('PATCH', f'{BASE}/endpoints/{endpoint_id}', body), field)
        self.assertEqual(self.api('GET', f'{BASE}/endpoints').json()['items'][0]['url'], URL)

    def test_rotate_shows_the_new_secret_once_and_keeps_the_old_one_signing(self):
        created = self.post_endpoint().json()
        endpoint_id = created['endpoint']['id']
        rotated = self.api('POST', f'{BASE}/endpoints/{endpoint_id}/rotate')
        self.assertEqual(rotated.status_code, 200, rotated.text)
        body = rotated.json()
        self.assertEqual(set(body), {'endpoint', 'secret'})
        self.assertEqual(set(body['endpoint']), ENDPOINT_KEYS)
        self.assertRegex(body['secret'], SECRET)
        self.assertNotEqual(body['secret'], created['secret'])
        self.assertEqual(
            self.Endpoint.browse(endpoint_id)._liwan_signing_secrets(), [body['secret'], created['secret']],
        )
        for later in (
            self.api('GET', f'{BASE}/endpoints'),
            self.api('PATCH', f'{BASE}/endpoints/{endpoint_id}', {'name': 'After'}),
        ):
            self.assertEqual(later.status_code, 200, later.text)
            for secret in (created['secret'], body['secret']):
                self.assertNotIn(secret, later.text)

    def test_delete_removes_the_endpoint_and_its_work(self):
        endpoint, _secret = self.make_endpoint()
        dispatch = self.dispatch_of(self.emit(), endpoint)
        self.assertEqual(self.api('DELETE', f'{BASE}/endpoints/{endpoint.id}').status_code, 204)
        self.assertFalse(endpoint.exists() or dispatch.exists())
        for method, body in (('PATCH', {'name': 'Gone'}), ('DELETE', None)):
            self.assertEqual(self.api(method, f'{BASE}/endpoints/{endpoint.id}', body).status_code, 404)
        self.assertEqual(self.api('POST', f'{BASE}/endpoints/{endpoint.id}/rotate').status_code, 404)

    def test_the_event_types_are_the_registered_open_ones(self):
        listed = self.api('GET', f'{BASE}/event-types')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json(), {
            'items': [
                {'type': INVOICE, 'owner': 'liwan_integrations_sa'},
                {'type': LEAD, 'owner': 'liwan_integrations_sa'},
                {'type': PROFILE, 'owner': 'liwan_integrations_sa'},
            ],
            'total': 3,
        })
        set_probe_feature(self, enabled=False)
        self.assertEqual(self.api('GET', f'{BASE}/event-types').json(), {'items': [], 'total': 0})
        self.assertInvalid(self.post_endpoint(), 'event_types')

    def test_the_delivery_log_is_newest_first_and_answers_the_wire_shape(self):
        endpoint, rows = self.seed_deliveries()
        self.login(self.log_reader)
        listed = self.api('GET', f'{BASE}/deliveries')
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        self.assertEqual(set(body), {'items', 'total'})
        self.assertEqual((body['total'], [item['id'] for item in body['items']]), (3, rows.ids[::-1]))
        for item, row in zip(body['items'], rows[::-1], strict=True):
            self.assertEqual(set(item), DELIVERY_KEYS)
            self.assertRegex(item['event_id'], UUID_V4)
            self.assertRegex(item['attempted_at'], UTC)
            self.assertEqual(
                (item['event_id'], item['endpoint_id'], item['event_type'], item['attempt'], item['manual']),
                (row.event_uuid, endpoint.id, INVOICE, 1, False),
            )
        failed = next(item for item in body['items'] if item['status'] == 'failed')
        self.assertEqual((failed['http_status'], failed['error']), (500, 'http_500'))
        self.assertRegex(failed['next_attempt_at'], UTC)
        delivered = next(item for item in body['items'] if item['status'] == 'delivered')
        self.assertEqual((delivered['http_status'], delivered['error'], delivered['next_attempt_at']), (200, None, None))

    def test_the_delivery_log_filters_and_pages(self):
        endpoint, rows = self.seed_deliveries()
        other_endpoint, _secret = self.make_endpoint(url=SECOND_URL)
        self.attempt(self.dispatch_of(self.emit(), other_endpoint), self.now())
        self.login(self.log_reader)

        def ids(query):
            result = self.api('GET', f'{BASE}/deliveries?{query}')
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()['total'], [item['id'] for item in result.json()['items']]

        self.assertEqual(ids(f'endpoint_id={endpoint.id}'), (3, rows.ids[::-1]))
        self.assertEqual(ids(f'endpoint_id={other_endpoint.id}')[0], 1)
        self.assertEqual(ids(f'endpoint_id={endpoint.id}&event_id={rows[0].event_uuid}'), (1, [rows[0].id]))
        self.assertEqual(ids(f'endpoint_id={endpoint.id}&status=failed'), (1, [rows[1].id]))
        self.assertEqual(ids(f'endpoint_id={endpoint.id}&status=delivered'), (2, [rows[2].id, rows[0].id]))
        self.assertEqual(ids(f'endpoint_id={endpoint.id}&limit=2'), (3, [rows[2].id, rows[1].id]))
        self.assertEqual(ids(f'endpoint_id={endpoint.id}&limit=2&offset=2'), (3, [rows[0].id]))
        for query, field in (
            ('status=pending', 'status'),
            ('event_id=not-a-uuid', 'event_id'),
            ('endpoint_id=abc', 'endpoint_id'),
            ('limit=x', 'limit'),
        ):
            with self.subTest(query=query):
                self.assertInvalid(self.api('GET', f'{BASE}/deliveries?{query}'), field)

    def test_the_log_holds_no_secret_signature_or_body(self):
        endpoint, secret = self.make_endpoint()
        event = self.emit(data={'invoice_id': 7, 'marker': 'BODY-MARKER-4711'})
        self.answers[:] = [500]
        self.attempt(self.dispatch_of(event, endpoint), self.now())
        self.login(self.log_reader)
        text = self.api('GET', f'{BASE}/deliveries').text
        signature = self.opened[0].headers['Liwan-Signature']
        for leaked in (secret, 'whsec_', 'BODY-MARKER-4711', signature.split('v1=')[-1]):
            self.assertNotIn(leaked, text)

    def test_redeliver_sends_again_and_answers_the_new_row(self):
        endpoint, _rows = self.seed_deliveries(outcomes=(500,))
        failed = self.Delivery.search([('endpoint_id', '=', endpoint.id)])
        self.answers[:] = [200]
        redelivered = self.api('POST', f'{BASE}/deliveries/{failed.id}/redeliver')
        self.assertEqual(redelivered.status_code, 201, redelivered.text)
        body = redelivered.json()
        self.assertEqual(set(body), DELIVERY_KEYS)
        self.assertEqual(
            (body['event_id'], body['endpoint_id'], body['attempt'], body['manual'], body['status'], body['http_status'],
             body['error'], body['next_attempt_at']),
            (failed.event_uuid, endpoint.id, 2, True, 'delivered', 200, None, None),
        )
        self.assertNotEqual(body['id'], failed.id)
        self.assertEqual(len(self.opened), 2)
        self.assertEqual(self.opened[1].body, self.opened[0].body, 'the same bytes are sent again')
        self.assertEqual(self.Dispatch.search([('endpoint_id', '=', endpoint.id)]).state, 'delivered')

    def test_redeliver_is_refused_on_an_endpoint_that_is_not_active(self):
        endpoint, rows = self.seed_deliveries(outcomes=(200,))
        for state in ('disabled', 'disabled_failing'):
            with self.subTest(state=state):
                endpoint._liwan_set_state(state)
                self.assertInvalid(self.api('POST', f'{BASE}/deliveries/{rows.id}/redeliver'), None)
        self.assertEqual(len(self.opened), 1)

    def test_redeliver_is_refused_while_sending_is_paused(self):
        _endpoint, rows = self.seed_deliveries(outcomes=(500,))
        service = type(self.env['liwan.entitlement.service'])
        self.patch(service, '_liwan_may_act_outward', lambda model: False)
        self.assertInvalid(self.api('POST', f'{BASE}/deliveries/{rows.id}/redeliver'), None)
        self.assertEqual((len(self.opened), self.Delivery.search_count([])), (1, 1))

    def test_redeliver_is_refused_for_an_event_older_than_thirty_days(self):
        _endpoint, rows = self.seed_deliveries(outcomes=(500,))
        rows.dispatch_id.event_id.occurred_at = self.now() - timedelta(days=31)
        self.assertInvalid(self.api('POST', f'{BASE}/deliveries/{rows.id}/redeliver'), None)
        self.assertEqual((len(self.opened), self.Delivery.search_count([])), (1, 1))

    def test_another_company_records_answer_not_found(self):
        foreign, _secret = self.make_endpoint(url='https://foreign.example.com/in', company=self.other)
        foreign_dispatch = self.dispatch_of(self.emit(company=self.other), foreign)
        self.attempt(foreign_dispatch, self.now())
        foreign_row = self.Delivery.search([('endpoint_id', '=', foreign.id)])
        self.assertTrue(foreign_row)
        self.login(self.auditor)
        for method, path, body in (
            ('PATCH', f'{BASE}/endpoints/{foreign.id}', {'name': 'Taken'}),
            ('POST', f'{BASE}/endpoints/{foreign.id}/rotate', None),
            ('DELETE', f'{BASE}/endpoints/{foreign.id}', None),
            ('POST', f'{BASE}/deliveries/{foreign_row.id}/redeliver', None),
        ):
            with self.subTest(method=method, path=path):
                result = self.api(method, path, body)
                self.assertEqual((result.status_code, result.json()['code']), (404, 'not_found'), result.text)
        self.assertEqual(self.api('GET', f'{BASE}/endpoints').json(), {'items': [], 'total': 0})
        self.assertEqual(self.api('GET', f'{BASE}/deliveries').json(), {'items': [], 'total': 0})
        self.assertEqual(self.api('GET', f'{BASE}/deliveries?endpoint_id={foreign.id}').json(), {'items': [], 'total': 0})
        self.assertTrue(foreign.exists())
        self.assertEqual(len(self.opened), 1, 'nothing was sent for the foreign row')

    def test_capabilities_gate_every_route(self):
        endpoint, rows = self.seed_deliveries(outcomes=(200,))
        reads = (f'{BASE}/endpoints', f'{BASE}/event-types', f'{BASE}/deliveries')
        writes = (
            ('POST', f'{BASE}/endpoints', self.endpoint_body()),
            ('PATCH', f'{BASE}/endpoints/{endpoint.id}', {'name': 'x'}),
            ('POST', f'{BASE}/endpoints/{endpoint.id}/rotate', None),
            ('DELETE', f'{BASE}/endpoints/{endpoint.id}', None),
            ('POST', f'{BASE}/deliveries/{rows.id}/redeliver', None),
        )
        for user, readable in (
            (self.reader, {f'{BASE}/endpoints', f'{BASE}/event-types'}),
            (self.log_reader, {f'{BASE}/deliveries'}),
            (self.admin, {f'{BASE}/endpoints', f'{BASE}/event-types'}),
            (self.nobody, set()),
        ):
            self.login(user)
            for path in reads:
                with self.subTest(user=user.login, path=path):
                    status = self.api('GET', path).status_code
                    self.assertEqual(status, 200 if path in readable else 403)
            if user == self.admin:
                continue
            for method, path, body in writes:
                with self.subTest(user=user.login, method=method, path=path):
                    refused = self.api(method, path, body)
                    self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text)
        self.assertTrue(endpoint.exists())

    def test_a_closed_integrations_feature_refuses_every_route_like_keys_do(self):
        endpoint, rows = self.seed_deliveries(outcomes=(200,))
        self.login(self.auditor)
        set_probe_feature(self, key='integrations.enabled', enabled=False)
        for method, path, body in (
            ('GET', f'{BASE}/endpoints', None),
            ('POST', f'{BASE}/endpoints', self.endpoint_body()),
            ('PATCH', f'{BASE}/endpoints/{endpoint.id}', {'name': 'x'}),
            ('POST', f'{BASE}/endpoints/{endpoint.id}/rotate', None),
            ('DELETE', f'{BASE}/endpoints/{endpoint.id}', None),
            ('GET', f'{BASE}/event-types', None),
            ('GET', f'{BASE}/deliveries', None),
            ('POST', f'{BASE}/deliveries/{rows.id}/redeliver', None),
        ):
            with self.subTest(method=method, path=path):
                refused = self.api(method, path, body)
                self.assertEqual((refused.status_code, refused.json()['code']), (403, 'feature_not_included'), refused.text)
        self.assertEqual(len(self.opened), 1)

    def test_the_routes_work_in_both_commercial_modes(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                MembershipCase.set_mode(self, mode)
                created = self.post_endpoint(url=f'https://{mode.replace("_", "-")}.example.com/in')
                self.assertEqual(created.status_code, 201, created.text)
                self.assertEqual(self.api('GET', f'{BASE}/endpoints').status_code, 200)
                self.assertEqual(self.api('GET', f'{BASE}/event-types').status_code, 200)
                self.assertEqual(
                    self.api('POST', f'{BASE}/endpoints/{created.json()["endpoint"]["id"]}/rotate').status_code, 200,
                )

    def test_the_secrets_are_not_logged_by_the_routes(self):
        with self.captured_logs() as logs:
            created = self.post_endpoint().json()
            rotated = self.api('POST', f'{BASE}/endpoints/{created["endpoint"]["id"]}/rotate').json()
            self.api('PATCH', f'{BASE}/endpoints/{created["endpoint"]["id"]}', {'name': 'Renamed'})
            self.api('GET', f'{BASE}/endpoints')
        text = '\n'.join(logs.messages)
        for secret in (created['secret'], rotated['secret']):
            self.assertNotIn(secret, text)
