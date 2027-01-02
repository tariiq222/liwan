# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The ``integration_key`` auth method and the route guard (spec section 9).

The routes below exist for these tests only, under /api/v1/integration/test/, with test-only scopes and website
components that the tests register; the feature that owns them is the probe feature. A publishable key is the key of a
test website, so its bound record is that website; a secret key is bound to ``BOUND_MODEL``.
"""
import os
import time
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields, http
from odoo.exceptions import AccessError, ConcurrencyError, MissingError, ValidationError
from odoo.http import request
from odoo.tests import tagged

from .common import LiwanIntegrationsCase
from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    MembershipCase,
    set_probe_feature,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.controllers.site_guard import site_write_guard
from odoo.addons.liwan_integrations_sa.models.constants import (
    BUDGET_REQUESTS,
    INTEGRATION_USER,
    SITE_MODEL,
    SITE_VISITOR_LIMIT_DEFAULT,
    SITE_VISITOR_LIMIT_MAX,
    SITES_FEATURE,
)
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused
from odoo.addons.liwan_integrations_sa.models.integration_key_usage import (
    Budget,
    counter_transaction,
)
from odoo.addons.liwan_integrations_sa.models.ir_http import AUTH_CONTEXT
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

OWNER = 'liwan_integrations_sa'
ECHO = '/api/v1/integration/test/echo'
BOUND = '/api/v1/integration/test/bound'
CHARGED = '/api/v1/integration/test/charged'
ITEMS = '/api/v1/integration/test/items'
MISSING = '/api/v1/integration/test/missing'
UNREGISTERED = '/api/v1/integration/test/unregistered'
REPLAYED = '/api/v1/integration/test/replayed'
BOUND_MODEL = 'liwan.integration.connection'
ORIGIN = 'https://forms.example.com'
FORM_COMPONENT = 'test_keys.form'
ITEMS_COMPONENT = 'test_keys.items'
WRONG_VALUE = 'liwan_sk_' + 'A' * 43
VERIFY = 'odoo.addons.liwan_integrations_sa.providers.turnstile.verify'
TURNSTILE_SITE_KEY = '0x4AAAAAAA-site-key-0123'
TURNSTILE_SECRET = 'turnstile-secret-key-0123456789'


# Each entry is one attempt of ``replayed`` that fails with a failure Odoo replays; the tests fill it.
REPLAY_FAILURES = []
REPLAY_ATTEMPTS = []


def human_verdict(hostname='forms.example.com', *, success=True):
    """What Cloudflare answers about a token."""
    return {'success': success, 'hostname': hostname, 'error_codes': ()}


def visitor_requests():
    """This minute's requests of the visitor as the auth method counted them, or None for a key without visitors."""
    visitor = request.env.context[AUTH_CONTEXT].visitor
    return visitor.requests if visitor else None


def scope(key, *, browser_safe=False, binding_model=None, needs_customer=False):
    return {
        'key': key, 'owner': OWNER, 'feature': PROBE_FEATURE, 'browser_safe': browser_safe,
        'binding_model': binding_model, 'needs_customer': needs_customer,
    }


def component(key, *scopes, fields=()):
    return {
        'key': key, 'owner': OWNER, 'scopes': scopes, 'manage_capability': 'integrations.manage', 'label': f'test.{key}',
        'fields': fields,
    }


TEST_SCOPES = (
    scope('test_keys.echo'),
    scope('test_keys.spare'),
    scope('test_keys.bound', browser_safe=True, binding_model=BOUND_MODEL),
    scope('test_keys.bound_too', binding_model=BOUND_MODEL),
    scope('test_keys.items', browser_safe=True, binding_model=SITE_MODEL),
    scope('test_keys.ticket', needs_customer=True),
    scope('test_keys.partner', binding_model='res.partner'),
    scope('test_keys.settings', binding_model='liwan.integration.settings'),
)
TEST_COMPONENTS = (
    component(FORM_COMPONENT, 'test_keys.bound', fields=(
        {'name': 'visitor_limit_per_minute', 'type': 'integer', 'label': 'test.visitor_limit', 'required': True},
    )),
    component(ITEMS_COMPONENT, 'test_keys.items'),
)


def register_test_scopes(case):
    registry = type(case.env['liwan.integration.registry'])
    original, components = registry._liwan_key_scope_definitions, registry._liwan_site_component_definitions
    original_options = registry._liwan_key_binding_options
    binding_models = {item['key']: item['binding_model'] for item in TEST_SCOPES}

    def binding_options(model, scope_key):
        """Every record of the current company, of the model a test scope is bound to."""
        if not binding_models.get(scope_key):
            return original_options(model, scope_key)
        records = model.env[binding_models[scope_key]].search([('company_id', '=', model.env.company.id)])
        return [{'id': record.id, 'name': record.display_name} for record in records]

    case.patch(registry, '_liwan_key_binding_options', binding_options)
    case.patch(registry, '_liwan_key_scope_definitions', lambda model: (*original(model), *TEST_SCOPES))
    case.patch(registry, '_liwan_site_component_definitions', lambda model: (*components(model), *TEST_COMPONENTS))


class IntegrationKeyTestController(http.Controller):

    @integration_route(ECHO, scope='test_keys.echo', methods=['GET', 'POST'])
    def echo(self, **_):
        key = integration_key()
        return {'key_id': key.id, 'company_id': request.env.company.id, 'customer_id': key._liwan_customer().id or None}

    @integration_route(f'{BOUND}/<int:record_id>', scope='test_keys.bound', methods=['POST'], cors=True)
    def bound(self, record_id, **_):
        key = integration_key()
        record = key._liwan_require_bound(key.bound_model, record_id)
        return {'id': record.id, 'company_id': request.env.company.id}

    @integration_route(f'{ITEMS}/<int:record_id>', scope='test_keys.items', methods=['POST'], cors=True)
    def items(self, record_id, **_):
        return {'id': integration_key()._liwan_require_bound(SITE_MODEL, record_id).id}

    @integration_route(f'{CHARGED}/<int:record_id>', scope='test_keys.bound', methods=['POST'], cors=True)
    def charged(self, record_id, token='tok', **_):
        """A write of both kinds of key: the guard runs for a website's, the auth method charged a secret one."""
        key = integration_key()
        key._liwan_require_bound(key.bound_model, record_id)
        if key.kind == 'publishable':
            site_write_guard(token)
        return {'id': record_id, 'visitor_requests': visitor_requests()}

    @integration_route(f'{REPLAYED}/<int:record_id>', scope='test_keys.bound', methods=['POST'], cors=True)
    def replayed(self, record_id, **_):
        """A charged route that fails once with a serialization-style failure, after the counters have committed."""
        key = integration_key()
        key._liwan_require_bound(key.bound_model, record_id)
        if key.kind == 'publishable':
            site_write_guard('tok')
        REPLAY_ATTEMPTS.append(1)
        if REPLAY_FAILURES:
            REPLAY_FAILURES.pop()
            msg = 'forced replay'
            raise ConcurrencyError(msg)
        return {'visitor_requests': visitor_requests()}

    @integration_route(MISSING, scope='test_keys.echo', methods=['POST'])
    def missing(self, **_):
        msg = 'a record the handler words itself'
        raise MissingError(msg)

    @integration_route(UNREGISTERED, scope='test_keys.unregistered', methods=['POST'])
    def unregistered(self, **_):
        return {'reached': True}


class IntegrationKeyCase(LiwanIntegrationsCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The routes of this module were defined after the routing map may have been built.
        cls.env.registry.clear_cache('routing')
        cls.machine = cls.env.ref(INTEGRATION_USER)

    def setUp(self):
        super().setUp()
        register_test_scopes(self)
        # The owning application grants the machine identity what its routes read: here, the bound model and its rows.
        # Group rules are OR-ed, so these rows stay readable although this addon narrows the same model to Turnstile.
        group = self.env.ref('liwan_integrations_sa.group_integration_key')
        model_id = self.env['ir.model']._get_id(BOUND_MODEL)
        self.env['ir.model.access'].create({
            'name': 'test integration key binding', 'model_id': model_id, 'group_id': group.id, 'perm_read': True,
        })
        self.env['ir.rule'].create({
            'name': 'test integration key binding rows', 'model_id': model_id, 'groups': [Command.link(group.id)],
            'domain_force': "[('company_id', 'in', company_ids)]",
        })
        self.other = self.env['res.company'].create({'name': 'Integration keys company B'})
        self.intake = self.make_meta()
        self.foreign_intake = self.make_meta(external_id='999999999999', company=self.other)

    def make_key(self, company=None, **values):
        values = {'name': 'Test key', 'kind': 'secret', 'scopes': ['test_keys.echo'], **values}
        Key = self.env['liwan.integration.key'].with_company(company or self.env.company)
        return Key._liwan_create_key(values)

    def make_site(self, company=None, *, components=(FORM_COMPONENT,), origins=(ORIGIN,), rate_limit_per_minute=60,
                  visitor_limit_per_minute=SITE_VISITOR_LIMIT_DEFAULT):
        """A test website with ``components`` switched on; ``(site, value)``."""
        Site = self.env[SITE_MODEL].with_company(company or self.env.company)
        site, value = Site._liwan_create_site(
            {'name': 'Test site', 'visitor_limit_per_minute': visitor_limit_per_minute},
            allowed_origins=list(origins), rate_limit_per_minute=rate_limit_per_minute,
        )
        for key in components:
            site._liwan_set_component(key, True, {})
        return site, value

    def make_publishable(self, **values):
        """``(key, value)`` of a new test website, kept as ``self.site``."""
        self.site, value = self.make_site(**values)
        return self.site._liwan_key(), value

    def make_turnstile(self):
        """A connected Turnstile connection of the current company."""
        connection = self.env['liwan.integration.connection'].create({
            'company_id': self.env.company.id, 'provider': 'turnstile', 'external_id': TURNSTILE_SITE_KEY, 'state': 'connected',
        })
        connection._liwan_store_secrets({'secret_key': TURNSTILE_SECRET})
        return connection

    def make_guarded(self, **values):
        """``make_publishable`` of a website with a human check that passes; ``self.verify`` is the call to Cloudflare."""
        key, value = self.make_publishable(**values)
        self.site.human_check_connection_id = self.make_turnstile()
        self.verify = self.startPatcher(patch(VERIFY, return_value=human_verdict()))
        return key, value

    def call(self, path, value=None, *, method='POST', scheme='Bearer', headers=None, body=None):
        sent = {'Content-Type': 'application/json', **(headers or {})}
        if value is not None:
            sent['Authorization'] = f'{scheme} {value}'
        return self.url_open(path, json=(body or {}) if method == 'POST' else None, headers=sent, method=method)

    def answer(self, response):
        """Everything a caller can compare between two answers but the date."""
        headers = {name: value for name, value in response.headers.items() if name.lower() != 'date'}
        return response.status_code, response.content, headers

    def wait_for_a_fresh_minute(self):
        """Rate counters are per minute: start a counting test with enough of the minute left."""
        now = fields.Datetime.now()
        if now.second > 50:
            time.sleep(61 - now.second)


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationKeyAuth(IntegrationKeyCase):

    def test_a_valid_key_runs_in_its_company(self):
        key, value = self.make_key()
        response = self.call(ECHO, value)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'key_id': key.id, 'company_id': self.env.company.id, 'customer_id': None})
        self.assertEqual(self.call(ECHO, value, method='GET').status_code, 200)
        self.assertTrue(key.last_used_at)

    def test_every_refusal_is_the_same_404(self):
        _key, value = self.make_key()
        rotated, rotated_value = self.make_key()
        rotated._liwan_rotate()
        disabled, disabled_value = self.make_key()
        disabled.active = False
        deleted, deleted_value = self.make_key()
        deleted.unlink()
        _spare, spare_value = self.make_key(scopes=['test_keys.spare'])
        _publishable, publishable_value = self.make_publishable()
        foreign_site, _foreign_value = self.make_site(company=self.other)
        off_site, off_value = self.make_site(components=(ITEMS_COMPONENT,))
        archived_site, archived_value = self.make_site()
        archived_site.active = False
        baseline = self.answer(self.call(ECHO))
        self.assertEqual(baseline[0], 404)
        self.assertEqual(self.call(ECHO).json(), {'code': 'not_found', 'message': 'Record does not exist'})
        cases = {
            'wrong value': lambda: self.call(ECHO, WRONG_VALUE),
            'other scheme': lambda: self.call(ECHO, value, scheme='Basic'),
            'two spaces': lambda: self.call(ECHO, f' {value}'),
            'rotated-out value': lambda: self.call(ECHO, rotated_value),
            'disabled key': lambda: self.call(ECHO, disabled_value),
            'deleted key': lambda: self.call(ECHO, deleted_value),
            'missing scope': lambda: self.call(ECHO, spare_value),
            'unregistered scope': lambda: self.call(UNREGISTERED, value),
            'record outside the binding': lambda: self.call(
                f'{BOUND}/{foreign_site.id}', publishable_value, headers={'Origin': ORIGIN},
            ),
            'component switched off': lambda: self.call(f'{BOUND}/{off_site.id}', off_value, headers={'Origin': ORIGIN}),
            'archived site': lambda: self.call(f'{BOUND}/{archived_site.id}', archived_value, headers={'Origin': ORIGIN}),
            'publishable without origin': lambda: self.call(f'{BOUND}/{self.site.id}', publishable_value),
            'publishable with another origin': lambda: self.call(
                f'{BOUND}/{self.site.id}', publishable_value, headers={'Origin': 'https://evil.example.com'},
            ),
            'preflight of another origin': lambda: self.call(
                f'{BOUND}/{self.site.id}', method='OPTIONS', headers={'Origin': 'https://evil.example.com'},
            ),
        }
        for name, request_it in cases.items():
            with self.subTest(name):
                self.assertEqual(self.answer(request_it()), baseline)
        set_probe_feature(self, enabled=False)
        self.assertEqual(self.answer(self.call(ECHO, value)), baseline, 'feature off')

    def test_the_bound_record_of_another_company_is_never_reached(self):
        foreign_site, _value = self.make_site(company=self.other)
        _key, value = self.make_publishable()
        allowed = self.call(f'{BOUND}/{self.site.id}', value, headers={'Origin': ORIGIN})
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json(), {'id': self.site.id, 'company_id': self.env.company.id})
        self.assertEqual(self.call(f'{BOUND}/{foreign_site.id}', value, headers={'Origin': ORIGIN}).status_code, 404)
        _key, secret = self.make_key(scopes=['test_keys.bound'], bound_model=BOUND_MODEL, bound_res_id=self.intake.id)
        self.assertEqual(self.call(f'{BOUND}/{self.intake.id}', secret).status_code, 200)
        self.assertEqual(self.call(f'{BOUND}/{self.foreign_intake.id}', secret).status_code, 404)

    def test_a_site_key_reaches_a_route_of_an_enabled_component_only(self):
        _key, value = self.make_publishable()
        bound, items = f'{BOUND}/{self.site.id}', f'{ITEMS}/{self.site.id}'
        self.assertEqual(self.call(bound, value, headers={'Origin': ORIGIN}).status_code, 200)
        refusal = self.answer(self.call(ECHO))
        # A scope of a component that is not enabled, and a scope of no component at all.
        for url in (items, ECHO):
            with self.subTest(url=url):
                self.assertEqual(self.answer(self.call(url, value, headers={'Origin': ORIGIN})), refusal)
        self.assertEqual(self.call(items, method='OPTIONS', headers={'Origin': ORIGIN}).status_code, 404)
        self.site._liwan_set_component(ITEMS_COMPONENT, True, {})
        self.assertEqual(self.call(items, method='OPTIONS', headers={'Origin': ORIGIN}).status_code, 204)
        self.assertEqual(self.call(items, value, headers={'Origin': ORIGIN}).json(), {'id': self.site.id})

    def test_the_component_of_another_site_gives_a_key_nothing(self):
        """The preflight and the request read the components of the key's own site."""
        other_origin = 'https://other.example.com'
        site, value = self.make_site(components=(ITEMS_COMPONENT,), origins=[other_origin])
        self.make_publishable()
        for company in (self.env.company, self.other):
            self.make_site(company=company)
        self.assertEqual(self.call(f'{BOUND}/{site.id}', value, headers={'Origin': other_origin}).status_code, 404)
        self.assertEqual(self.call(f'{BOUND}/{site.id}', method='OPTIONS', headers={'Origin': other_origin}).status_code, 404)

    def test_switching_a_component_off_and_on_keeps_the_key_value(self):
        key, value = self.make_publishable()
        url, stored = f'{BOUND}/{self.site.id}', (key.value_hash, key.prefix)
        for enabled, status in ((True, 200), (False, 404), (True, 200)):
            with self.subTest(enabled=enabled):
                self.site._liwan_set_component(FORM_COMPONENT, enabled, {})
                self.assertEqual(self.call(url, value, headers={'Origin': ORIGIN}).status_code, status)
        self.assertEqual((key.value_hash, key.prefix), stored)

    def test_an_archived_site_and_a_site_of_another_company_are_the_single_404(self):
        _key, value = self.make_publishable()
        url, origin = f'{BOUND}/{self.site.id}', {'Origin': ORIGIN}
        refusal = self.answer(self.call(ECHO))
        self.assertEqual(self.call(url, value, headers=origin).status_code, 200)
        self.site.active = False
        self.assertEqual(self.answer(self.call(url, value, headers=origin)), refusal)
        self.assertEqual(self.answer(self.call(url, method='OPTIONS', headers=origin)), refusal)
        self.site.active = True
        self.assertEqual(self.call(url, value, headers=origin).status_code, 200)
        self.move_to_the_other_company(self.site)
        self.assertEqual(self.answer(self.call(url, value, headers=origin)), refusal)
        self.assertEqual(self.answer(self.call(url, method='OPTIONS', headers=origin)), refusal)

    def move_to_the_other_company(self, site):
        """The ORM refuses this move; the auth method must not depend on that."""
        self.env.flush_all()
        self.env.cr.execute('UPDATE liwan_integration_site SET company_id = %s WHERE id = %s', [self.other.id, site.id])
        self.env.invalidate_all()

    def test_a_key_of_company_b_acts_in_company_b_only(self):
        key, value = self.make_key(company=self.other)
        response = self.call(ECHO, value)
        self.assertEqual(response.json()['company_id'], self.other.id, response.text)
        self.assertEqual(key.company_id, self.other)

    def test_rotation_kills_the_old_value_at_once(self):
        key, value = self.make_key()
        self.assertEqual(self.call(ECHO, value).status_code, 200)
        new_value = key._liwan_rotate()
        self.assertNotEqual(new_value, value)
        self.assertEqual(self.call(ECHO, value).status_code, 404)
        self.assertEqual(self.call(ECHO, new_value).status_code, 200)

    def test_the_ticket_key_carries_its_customer(self):
        customer = self.env['res.partner'].create({'name': 'Customer', 'company_id': self.env.company.id})
        key, value = self.make_key(scopes=['test_keys.ticket', 'test_keys.echo'], customer_id=customer.id)
        self.assertEqual(self.call(ECHO, value).json()['customer_id'], customer.id)
        self.assertEqual(key._liwan_customer(), customer)

    def test_the_rate_limit_answers_429_and_counts_in_place(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_key(rate_limit_per_minute=2)
        self.assertEqual([self.call(ECHO, value).status_code for _ in range(2)], [200, 200])
        limited = self.call(ECHO, value)
        self.assertEqual((limited.status_code, limited.json()['code']), (429, 'rate_limited'), limited.text)
        self.assertTrue(limited.headers['Retry-After'].isdigit())
        self.assertTrue(1 <= int(limited.headers['Retry-After']) <= 60)
        buckets = self.env['liwan.integration.key.bucket'].search([('key_id', '=', key.id)])
        self.assertEqual(len(buckets), 1, 'one row per key and minute, never one per request')
        self.assertEqual(buckets.request_count, 3)

    def test_a_publishable_key_is_charged_by_its_route_after_the_human_check(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_guarded(rate_limit_per_minute=2, visitor_limit_per_minute=SITE_VISITOR_LIMIT_MAX)
        url, origin = f'{CHARGED}/{self.site.id}', {'Origin': ORIGIN}
        for _ in range(3):
            failed = self.call(url, value, headers=origin, body={'token': ''})
            self.assertEqual((failed.status_code, failed.json()['field']), (422, 'human_check'), failed.text)
        Bucket = self.env['liwan.integration.key.bucket']
        self.assertFalse(Bucket.search([('key_id', '=', key.id), ('client_ip', '=', False)]), 'failed checks charge nothing')
        answers = [self.call(url, value, headers=origin) for _ in range(2)]
        self.assertEqual([answer.status_code for answer in answers], [200, 200])
        # The route reads the count the counter statement itself returned: this request included.
        self.assertEqual([answer.json()['visitor_requests'] for answer in answers], [4, 5])
        self.assertEqual(Bucket.search([('key_id', '=', key.id), ('client_ip', '=', False)]).request_count, 2)
        limited = self.call(url, value, headers=origin)
        self.assertEqual((limited.status_code, limited.json()['code']), (429, 'rate_limited'), limited.text)
        self.assertTrue(1 <= int(limited.headers['Retry-After']) <= 60)
        self.assertEqual(limited.headers['Access-Control-Allow-Origin'], ORIGIN)
        client = Bucket.search([('key_id', '=', key.id), ('client_ip', '!=', False)])
        self.assertEqual((len(client), client.request_count), (1, 6), 'every request counts its client')

    def test_a_secret_key_is_charged_once_by_the_auth_method(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_key(
            scopes=['test_keys.bound'], bound_model=BOUND_MODEL, bound_res_id=self.intake.id, rate_limit_per_minute=2,
        )
        url = f'{CHARGED}/{self.intake.id}'
        answers = [self.call(url, value) for _ in range(2)]
        self.assertEqual([answer.status_code for answer in answers], [200, 200])
        self.assertEqual([answer.json()['visitor_requests'] for answer in answers], [None, None], 'a secret key has no visitor')
        limited = self.call(url, value)
        self.assertEqual((limited.status_code, limited.json()['code']), (429, 'rate_limited'), limited.text)
        buckets = self.env['liwan.integration.key.bucket'].search([('key_id', '=', key.id)])
        self.assertEqual([(bucket.client_ip, bucket.request_count) for bucket in buckets], [(False, 3)])

    def shared_stack(self, mode='shared'):
        """Run the request as the shared stack's Odoo container does: the deployment's environment, not the request, says so."""
        return patch.dict(os.environ, {'LIWAN_TENANCY_MODE': mode})

    def test_on_the_shared_stack_the_client_is_the_header_the_guard_relays(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_guarded()
        url, Bucket = f'{CHARGED}/{self.site.id}', self.env['liwan.integration.key.bucket']
        sent = {'Origin': ORIGIN}
        with self.shared_stack():
            first = self.call(url, value, headers={**sent, 'X-Liwan-Client-Ip': '203.0.113.9'})
            self.assertEqual((first.status_code, first.json()['visitor_requests']), (200, 1), first.text)
            other = self.call(url, value, headers={**sent, 'X-Liwan-Client-Ip': '2001:db8:0:1::7'})
            self.assertEqual((other.status_code, other.json()['visitor_requests']), (200, 1), other.text)
            self.assertEqual(self.call(url, value, headers={**sent, 'X-Liwan-Client-Ip': '203.0.113.9'}).json()['visitor_requests'], 2)
        buckets = Bucket.search([('key_id', '=', key.id), ('client_ip', '!=', False)])
        self.assertEqual({bucket.client_ip: bucket.request_count for bucket in buckets}, {'203.0.113.9': 2, '2001:db8:0:1::': 1})

    def test_on_the_shared_stack_a_publishable_key_without_a_valid_client_is_the_single_404(self):
        _key, value = self.make_guarded()
        url, sent = f'{CHARGED}/{self.site.id}', {'Origin': ORIGIN}
        refusal = self.call(url, value, headers={'Origin': 'https://evil.example.com'})
        self.assertEqual(refusal.status_code, 404)
        with self.shared_stack():
            self.call(url, value, headers={**sent, 'X-Liwan-Client-Ip': '203.0.113.9'})  # warms the caches the measured calls share
            Bucket = self.env['liwan.integration.key.bucket']
            before = Bucket.search_count([])
            queries = {}
            for label, headers in {
                'missing': sent, 'empty': {**sent, 'X-Liwan-Client-Ip': ''}, 'not an address': {**sent, 'X-Liwan-Client-Ip': 'not-an-ip'},
                'a list': {**sent, 'X-Liwan-Client-Ip': '203.0.113.9, 198.51.100.7'}, 'scoped': {**sent, 'X-Liwan-Client-Ip': 'fe80::1%eth0'},
                'wrong origin': {'Origin': 'https://evil.example.com', 'X-Liwan-Client-Ip': '203.0.113.9'},
            }.items():
                before_queries = self.env.cr.sql_log_count
                answer = self.call(url, value, headers=headers)
                queries[label] = self.env.cr.sql_log_count - before_queries
                self.assertEqual(self.answer(answer), self.answer(refusal), label)
        self.assertEqual(len(set(queries.values())), 1, queries)
        self.assertEqual(Bucket.search_count([]), before, 'a refused request writes nothing')

    def test_on_the_shared_stack_a_secret_key_needs_no_client_address(self):
        _key, value = self.make_key()
        with self.shared_stack():
            self.assertEqual(self.call(ECHO, value).status_code, 200)

    def test_off_the_shared_stack_a_forged_client_header_is_ignored(self):
        """Whatever ``Host`` a direct caller sends, only the deployment's tenancy mode makes the header count."""
        self.wait_for_a_fresh_minute()
        key, value = self.make_guarded(visitor_limit_per_minute=SITE_VISITOR_LIMIT_MAX)
        url = f'{CHARGED}/{self.site.id}'
        for mode in ('', 'dedicated'):
            for forged in ('198.51.100.1', '198.51.100.2', 'not-an-ip'):
                with self.shared_stack(mode):
                    answer = self.call(url, value, headers={'Origin': ORIGIN, 'Host': self.env.cr.dbname, 'X-Liwan-Client-Ip': forged})
                self.assertEqual(answer.status_code, 200, answer.text)
        buckets = self.env['liwan.integration.key.bucket'].search([('key_id', '=', key.id), ('client_ip', '!=', False)])
        self.assertEqual({bucket.client_ip: bucket.request_count for bucket in buckets}.keys() & {'198.51.100.1', '198.51.100.2'}, set())
        self.assertEqual(sum(buckets.mapped('request_count')), 6, 'one direct client, counted by REMOTE_ADDR')

    def test_a_replayed_request_is_charged_once(self):
        """Odoo's retry runs the whole request again, authentication included, after the counters committed."""
        self.wait_for_a_fresh_minute()
        Key = type(self.env['liwan.integration.key'])
        publishable, publishable_value = self.make_guarded()
        secret, secret_value = self.make_key(
            scopes=['test_keys.bound'], bound_model=BOUND_MODEL, bound_res_id=self.intake.id,
        )
        for key, value, headers in ((publishable, publishable_value, {'Origin': ORIGIN}), (secret, secret_value, {})):
            with self.subTest(kind=key.kind):
                REPLAY_ATTEMPTS.clear()
                REPLAY_FAILURES[:] = [True]
                with (
                    patch.object(Key, '_liwan_record_use', autospec=True, side_effect=Key._liwan_record_use) as used,
                    patch.object(Key, '_liwan_charge_request', autospec=True, side_effect=Key._liwan_charge_request) as charged,
                ):
                    answer = self.call(f'{REPLAYED}/{key.bound_res_id}', value, headers=headers)
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual(len(REPLAY_ATTEMPTS), 2, 'the request was replayed once')
                self.assertEqual(used.call_count, 1, 'the use and its counters are written once')
                self.assertEqual(charged.call_count, 1 if key.kind == 'publishable' else 0)

    def test_a_use_is_marked_at_most_once_a_minute_and_never_raises(self):
        key, _value = self.make_key()
        now = fields.Datetime.now().replace(microsecond=0)
        counted = {'budget': Budget(BUDGET_REQUESTS, 5, 60, 50), 'charge': False}
        for moment in (now, now + timedelta(seconds=10), now + timedelta(seconds=10)):
            self.assertEqual(key._liwan_record_use(moment, **counted), (0, None))
        self.env['liwan.integration.key.usage'].invalidate_model()
        self.assertEqual(key.usage_ids.last_used_at, now)
        key._liwan_record_use(now + timedelta(seconds=61), **counted)
        self.env['liwan.integration.key.usage'].invalidate_model()
        self.assertEqual(key.usage_ids.last_used_at, now + timedelta(seconds=61))
        self.assertEqual(len(key.usage_ids), 1)

    def test_the_counters_run_on_a_cursor_of_their_own(self):
        key, _value = self.make_key()
        with counter_transaction(self.env, key) as cr:
            self.assertIsNot(cr, self.env.cr)

    def test_a_refused_request_writes_nothing(self):
        self.wait_for_a_fresh_minute()
        key, _value = self.make_publishable()
        _other, value = self.make_key(scopes=['test_keys.spare'])
        Bucket, Usage = self.env['liwan.integration.key.bucket'], self.env['liwan.integration.key.usage']
        before = (Bucket.search_count([]), Usage.search_count([]))
        for headers in ({}, {'Origin': 'https://evil.example.com'}):
            self.call(f'{BOUND}/{self.site.id}', value, headers=headers)
        self.call(ECHO, WRONG_VALUE)
        self.assertEqual((Bucket.search_count([]), Usage.search_count([])), before)
        self.assertFalse(key.last_used_at)

    def test_every_refusal_does_the_same_queries(self):
        _known, known_value = self.make_key()
        _spare, spare_value = self.make_key(scopes=['test_keys.spare'])
        disabled, disabled_value = self.make_key()
        disabled.active = False
        self.call(ECHO, WRONG_VALUE)  # warms the caches the measured calls share

        def queries(value, **kwargs):
            before = self.env.cr.sql_log_count
            response = self.call(ECHO, value, **kwargs)
            self.assertEqual(response.status_code, 404)
            return self.env.cr.sql_log_count - before

        counts = {
            'no header': queries(None),
            'wrong value': queries(WRONG_VALUE),
            'other scheme': queries(known_value, scheme='Basic'),
            'missing scope': queries(spare_value),
            'disabled key': queries(disabled_value),
        }
        self.assertEqual(len(set(counts.values())), 1, counts)

    def test_every_refusal_of_a_website_route_does_the_same_queries(self):
        _secret, secret_value = self.make_key()
        _key, value = self.make_publishable()
        _off, off_value = self.make_site(components=(ITEMS_COMPONENT,))
        _bare, bare_value = self.make_site(components=())
        archived, archived_value = self.make_site()
        archived.active = False
        moved, moved_value = self.make_site()
        self.move_to_the_other_company(moved)
        url = f'{BOUND}/{self.site.id}'

        def queries(value, origin=ORIGIN):
            self.env.flush_all()
            before = self.env.cr.sql_log_count
            response = self.call(url, value, headers={'Origin': origin})
            self.assertEqual(response.status_code, 404)
            return self.env.cr.sql_log_count - before

        # Warm the caches the measured calls share: the access rules of the key model and of the site model.
        queries(WRONG_VALUE)
        queries(off_value)
        counts = {
            'no header': queries(None),
            'wrong value': queries(WRONG_VALUE),
            'secret key without the scope': queries(secret_value),
            'another origin': queries(value, origin='https://evil.example.com'),
            'component switched off': queries(off_value),
            'no component at all': queries(bare_value),
            'archived site': queries(archived_value),
            'site of another company': queries(moved_value),
        }
        set_probe_feature(self, SITES_FEATURE, enabled=False)
        queries(value)  # the first request after a feature change refills the entitlement caches
        counts['websites switched off'] = queries(value)
        self.assertEqual(len(set(counts.values())), 1, counts)

    def test_a_disabled_key_is_refused_with_its_id_in_the_log(self):
        key, value = self.make_key()
        key.active = False
        with self.assertLogs('odoo.addons.liwan_integrations_sa.integration_audit', level='INFO') as captured:
            self.assertEqual(self.call(ECHO, value).status_code, 404)
        self.assertTrue(any(f'key={key.id} ' in line and 'outcome=refused' in line for line in captured.output))

    def test_a_404_of_the_handler_is_exactly_the_single_refusal(self):
        _key, value = self.make_key()
        baseline = self.answer(self.call(ECHO))
        for language in ('en-US', 'ar', 'ar-SA,ar;q=0.9'):
            with self.subTest(language=language):
                answer = self.answer(self.call(MISSING, value, headers={'Accept-Language': language}))
                self.assertEqual(answer, baseline)
        self.assertEqual(self.call(MISSING, value).json(), {'code': 'not_found', 'message': 'Record does not exist'})

    def test_every_preflight_refusal_does_the_same_queries(self):
        key, _value = self.make_publishable()
        url = f'{BOUND}/{self.site.id}'

        def queries(origin):
            self.env.flush_all()
            before = self.env.cr.sql_log_count
            response = self.call(url, method='OPTIONS', headers={'Origin': origin})
            self.assertEqual(response.status_code, 404)
            return self.env.cr.sql_log_count - before

        self.call(url, method='OPTIONS', headers={'Origin': 'https://warm.example.com'})
        refused = queries('https://evil.example.com')
        self.assertEqual(self.call(url, method='OPTIONS', headers={'Origin': ORIGIN}).status_code, 204)
        self.site._liwan_set_component(FORM_COMPONENT, False, {})
        self.assertEqual(queries(ORIGIN), refused, 'an allowed origin whose site has the component switched off')
        self.site._liwan_set_component(FORM_COMPONENT, True, {})
        self.site.active = False
        self.assertEqual(queries(ORIGIN), refused, 'an allowed origin whose site is archived')
        self.site.active = True
        self.move_to_the_other_company(self.site)
        self.assertEqual(queries(ORIGIN), refused, 'an allowed origin whose site left the key company')
        set_probe_feature(self, SITES_FEATURE, enabled=False)
        queries(ORIGIN)  # the first request after a feature change refills the entitlement caches
        self.assertEqual(queries(ORIGIN), refused, 'the websites switched off')
        set_probe_feature(self, enabled=False)
        queries(ORIGIN)
        self.assertEqual(queries(ORIGIN), refused, 'a closed feature')
        key.unlink()
        self.assertEqual(queries(ORIGIN), refused, 'no publishable key at all')

    def test_a_read_is_answered_in_a_tenant_suspended_for_non_payment(self):
        key, value = self.make_key()
        self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write(
            {'status': 'suspended', 'suspension_reason': 'non_payment'},
        )
        answer = self.call(ECHO, value, method='GET')
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json()['key_id'], key.id)

    def test_an_origin_is_matched_whole(self):
        for origin in (f'{ORIGIN}\n', f'{ORIGIN}/', f' {ORIGIN}', 'http://forms.example.com', 'https://*.example.com'):
            with self.subTest(origin=origin), self.assertRaises(ValidationError):
                self.make_publishable(origins=[origin])

    def test_the_audit_trail_is_read_by_the_manage_capability(self):
        manage = self.env.ref('liwan_integrations_sa.group_cap_integrations_manage')
        rows = self.env['ir.model.access'].search([
            ('model_id.model', '=', 'liwan.integration.key.audit'), ('group_id', '=', manage.id), ('perm_read', '=', True),
        ])
        self.assertTrue(rows)

    def test_a_company_is_created_without_the_machine_identity(self):
        self.env['ir.model.data'].search([('module', '=', 'liwan_integrations_sa'), ('name', '=', 'user_integration_key')]).unlink()
        self.env.registry.clear_cache()
        self.assertTrue(self.env['res.company'].create({'name': 'Company without the identity'}))

    def test_a_failure_of_the_decision_is_the_single_refusal(self):
        """A bound model the machine identity cannot read must not leak as a 403 or 500."""
        settings = self.env['liwan.integration.settings'].create({'company_id': self.env.company.id})
        _key, value = self.make_key(
            scopes=['test_keys.echo', 'test_keys.settings'], bound_model=settings._name, bound_res_id=settings.id,
        )
        baseline = self.answer(self.call(ECHO))
        with self.assertLogs('odoo.addons.liwan_integrations_sa.integration_audit', level='WARNING') as captured:
            answer = self.answer(self.call(ECHO, value))
        self.assertEqual(answer, baseline)
        self.assertEqual(answer[0], 404)
        failure = [line for line in captured.output if 'error=AccessError' in line]
        self.assertEqual(len(failure), 1, captured.output)
        self.assertIn('outcome=refused', failure[0])
        self.assertNotIn(value, failure[0])
        self.assertNotIn('Bearer', failure[0])

    def test_the_payload_company_is_the_keys_company(self):
        key, value = self.make_key()
        allowed = self.call(ECHO, value, body={'company_id': key.company_id.id})
        self.assertEqual(allowed.status_code, 200, allowed.text)
        foreign = self.call(ECHO, value, body={'company_id': self.other.id})
        self.assertEqual((foreign.status_code, foreign.json()['code']), (404, 'not_found'), foreign.text)
        foreign_key, foreign_value = self.make_key(company=self.other)
        self.assertEqual(self.call(ECHO, foreign_value, body={'company_id': self.other.id}).status_code, 200)
        self.assertEqual(self.call(ECHO, foreign_value, body={'company_id': key.company_id.id}).status_code, 404)
        self.assertEqual(foreign_key.company_id, self.other)

    def test_a_bound_record_must_stay_in_the_keys_company(self):
        partner = self.env['res.partner'].create({'name': 'Bound', 'company_id': self.env.company.id})
        key, _value = self.make_key(scopes=['test_keys.partner'], bound_model='res.partner', bound_res_id=partner.id)
        self.assertEqual(key._liwan_require_bound('res.partner', partner), partner)
        for refused in (partner.id + 1, 0, True, 'x'):
            with self.subTest(record=refused), self.assertRaises(IntegrationRefused):
                key._liwan_require_bound('res.partner', refused)
        partner.company_id = self.other
        with self.assertRaises(IntegrationRefused):
            key._liwan_require_bound('res.partner', partner)
        partner.company_id = self.env.company
        partner.active = False
        with self.assertRaises(IntegrationRefused):
            key._liwan_require_bound('res.partner', partner)

    def test_a_request_for_a_record_moved_to_another_company_is_refused(self):
        _key, value = self.make_key(scopes=['test_keys.bound'], bound_model=BOUND_MODEL, bound_res_id=self.intake.id)
        url = f'{BOUND}/{self.intake.id}'
        self.assertEqual(self.call(url, value).status_code, 200)
        self.intake.company_id = self.other
        self.assertEqual(self.call(url, value).status_code, 404)

    def test_old_buckets_are_purged(self):
        key, _value = self.make_key()
        Bucket = self.env['liwan.integration.key.bucket']
        old = Bucket.create({'key_id': key.id, 'minute': fields.Datetime.now() - timedelta(hours=25), 'request_count': 1})
        recent = Bucket.create({'key_id': key.id, 'minute': fields.Datetime.now() - timedelta(hours=1), 'request_count': 1})
        Bucket._liwan_purge_old()
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())

    def test_cors_preflight_and_answer_headers(self):
        _key, value = self.make_publishable()
        preflight = self.call(f'{BOUND}/{self.site.id}', method='OPTIONS', headers={'Origin': ORIGIN})
        self.assertEqual(preflight.status_code, 204, preflight.text)
        self.assertEqual(preflight.headers['Access-Control-Allow-Origin'], ORIGIN)
        self.assertEqual(preflight.headers['Access-Control-Allow-Methods'], 'POST')
        self.assertEqual(preflight.headers['Access-Control-Allow-Headers'], 'Authorization, Content-Type')
        self.assertEqual(preflight.headers['Vary'], 'Origin')
        self.assertNotIn('Access-Control-Allow-Credentials', preflight.headers)
        answer = self.call(f'{BOUND}/{self.site.id}', value, headers={'Origin': ORIGIN})
        self.assertEqual(answer.headers['Access-Control-Allow-Origin'], ORIGIN)
        self.assertEqual(answer.headers['Access-Control-Expose-Headers'], 'Retry-After')
        self.assertNotIn('Set-Cookie', answer.headers)

    def test_the_key_value_never_reaches_a_log(self):
        with self.assertLogs(level='INFO') as captured:
            key, value = self.make_key()
            self.call(ECHO, value)
            self.call(ECHO, WRONG_VALUE)
            new_value = key._liwan_rotate()
            self.call(ECHO, value)
            self.call(ECHO, new_value)
        text = '\n'.join(captured.output)
        for secret in (value, new_value, WRONG_VALUE, key.value_hash, 'Bearer '):
            self.assertNotIn(secret, text)
        audit = [line for line in captured.output if 'integration_audit' in line]
        self.assertTrue(any(f'key={key.id} ' in line and 'outcome=ok' in line for line in audit), audit)
        self.assertTrue(any('key=none ' in line and 'outcome=refused' in line for line in audit), audit)

    def test_both_commercial_modes(self):
        _key, value = self.make_key()
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                MembershipCase.set_mode(self, mode)
                self.assertEqual(self.call(ECHO, value).status_code, 200)


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationKeyMachineIdentity(IntegrationKeyCase):

    def as_machine(self, model, company=None):
        return self.env[model].with_user(self.machine).with_context(allowed_company_ids=[(company or self.env.company).id])

    def test_the_identity_cannot_sign_in_and_has_no_password(self):
        self.assertFalse(self.machine.active)
        self.assertIn(self.env.ref('liwan_integrations_sa.group_integration_key'), self.machine.group_ids)
        self.assertFalse(self.machine.has_group('base.group_user'))

    def test_the_identity_only_reads_keys_and_counters(self):
        key, _value = self.make_key()
        Key = self.as_machine('liwan.integration.key')
        self.assertEqual(Key.browse(key.id).name, key.name)
        for operation in ('write', 'unlink', 'create'):
            with self.subTest(operation=operation), self.assertRaises(AccessError):
                Key.check_access(operation)
        for model in ('liwan.integration.key.usage', 'liwan.integration.key.bucket'):
            records = self.as_machine(model)
            records.check_access('read')
            for operation in ('write', 'create', 'unlink'):
                with self.subTest(model=model, operation=operation), self.assertRaises(AccessError):
                    records.check_access(operation)

    def test_pinned_to_one_company_the_identity_sees_only_its_keys(self):
        mine, _value = self.make_key()
        foreign, _value = self.make_key(company=self.other)
        everywhere = self.env['liwan.integration.key'].with_user(self.machine).search([])
        self.assertEqual(everywhere & (mine | foreign), mine | foreign, 'the lookup sees every company')
        pinned = self.as_machine('liwan.integration.key', self.other).search([])
        self.assertEqual(pinned & (mine | foreign), foreign)

    def test_the_addon_grants_the_identity_keys_counters_sites_modules_and_turnstile(self):
        """What this addon guarantees by itself: an application grants what its own routes read, in its own rows."""
        group = self.env.ref('liwan_integrations_sa.group_integration_key')
        self.assertFalse(group.implied_ids)
        shipped = self.env['ir.model.data'].search([('module', '=', OWNER), ('model', '=', 'ir.model.access')])
        rows = self.env['ir.model.access'].browse(shipped.mapped('res_id'))
        granted = rows.filtered(lambda row: row.group_id == group or not row.group_id)
        self.assertEqual(sorted(granted.mapped('model_id.model')), [
            'ir.module.module', 'liwan.integration.connection', 'liwan.integration.key', 'liwan.integration.key.bucket',
            'liwan.integration.key.usage', 'liwan.integration.secret', 'liwan.integration.site',
            'liwan.integration.site.component',
        ])

    def test_the_identity_reads_nothing_else(self):
        for model in ('liwan.integration.key.audit', 'liwan.integration.sender'):
            with self.subTest(model=model), self.assertRaises(AccessError):
                self.as_machine(model).check_access('read')

    def test_the_identity_reads_no_meta_secret_and_no_contact_of_another_company(self):
        foreign = self.env['res.partner'].create({'name': 'Foreign contact', 'company_id': self.other.id})
        for records in (self.intake.secret_ids, self.foreign_intake.secret_ids, foreign):
            self.assertTrue(records)
            with self.subTest(model=records._name, ids=records.ids), self.assertRaises(AccessError):
                self.as_machine(records._name).browse(records.ids).check_access('read')

    def test_the_identity_is_a_protected_technical_account(self):
        service = self.env['liwan.access.service']
        self.assertIn(self.machine.id, service._liwan_technical_user_ids())
        with self.assertRaises(LiwanAccessRule) as refused:
            service._liwan_assert_account_reactivation(self.machine)
        self.assertEqual((refused.exception.code, refused.exception.status), ('protected_user', 403))
        with self.assertRaises(LiwanAccessRule) as refused:
            service._liwan_assert_user_scope(self.machine)
        self.assertEqual((refused.exception.code, refused.exception.status), ('not_found', 404))
        self.assertNotIn(self.machine, self.env['res.users'].search(service._liwan_account_user_domain({})))

    def test_the_company_grant_needs_the_inactive_account(self):
        service = self.env['liwan.access.service']
        acting = service.with_user(self.machine).with_context(allowed_company_ids=self.env.company.ids)
        self.assertEqual(acting._liwan_model_company_ids('liwan.integration.key', 'read'), self.env.company.ids)
        self.assertEqual(acting._liwan_model_company_ids('liwan.integration.sender', 'read'), [])
        self.machine.active = True
        self.assertFalse(acting._liwan_acting_integration_user())

    def test_the_identity_is_a_member_of_every_company(self):
        third = self.env['res.company'].create({'name': 'Integration keys company C'})
        self.assertIn(third, self.machine.company_ids)
        self.assertIn(self.other, self.machine.company_ids)
