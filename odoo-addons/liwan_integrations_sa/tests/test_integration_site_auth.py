# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a website's key may do: the websites feature, the preflight, the two budgets, the cache headers and the write guard
(spec 2027-01-01, sections 5.4, 9.4 and 9.7)."""
import os
import re
from types import SimpleNamespace
from unittest.mock import Mock, patch

from odoo import fields, http
from odoo.tests import tagged

from .test_integration_keys_auth import (
    BOUND_MODEL,
    ECHO,
    FORM_COMPONENT,
    ITEMS_COMPONENT,
    ORIGIN,
    REPLAY_ATTEMPTS,
    REPLAY_FAILURES,
    REPLAYED,
    WRONG_VALUE,
    IntegrationKeyCase,
    human_verdict,
)
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_integrations_sa.controllers import site_guard
from odoo.addons.liwan_integrations_sa.controllers.integration import integration_route
from odoo.addons.liwan_integrations_sa.controllers.site_guard import (
    integration_site,
    site_write_guard,
)
from odoo.addons.liwan_integrations_sa.models import integration_key
from odoo.addons.liwan_integrations_sa.models.constants import (
    BUDGET_READS,
    BUDGET_REQUESTS,
    INTEGRATION_AUTH,
    SITE_MODEL,
    SITES_FEATURE,
)
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused
from odoo.addons.liwan_integrations_sa.models.integration_key_usage import (
    CLIENT_OVERFLOW,
    charge_key,
    count_visitor,
    counter_transaction,
)
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    CORS_ROUTING,
    OK,
    READ_BUDGET,
    READS_ROUTING,
    SCOPE_ROUTING,
    IntegrationAuth,
    site_write_budget,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

ITEMS = '/api/v1/integration/test/site/items'
SLOTS = '/api/v1/integration/test/site/slots'
FORMS = '/api/v1/integration/test/site/forms'
BOTH = (FORM_COMPONENT, ITEMS_COMPONENT)
SENT = {'Origin': ORIGIN}
# The address of every request of a test, off the shared stack.
VISITOR = '127.0.0.1'
CACHED = 'private, max-age=60'
VARY_READ = 'Origin, Authorization'


class IntegrationSiteTestController(http.Controller):

    @integration_route(ITEMS, scope='test_keys.items', methods=['GET'], cors=True)
    def items(self, **_):
        return {'site_id': integration_site().id, 'items': [], 'total': 0}

    @integration_route(SLOTS, scope='test_keys.items', methods=['GET'], cors=True, cache=False)
    def slots(self, **_):
        return {'items': [], 'total': 0}

    @integration_route(FORMS, scope='test_keys.bound', methods=['POST'], cors=True)
    def forms(self, token='tok', **_):
        site_write_guard(token)
        return {'site_id': integration_site().id}


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationSiteAuth(IntegrationKeyCase):

    def read(self, value, **kwargs):
        return self.call(kwargs.pop('path', ITEMS), value, method=kwargs.pop('method', 'GET'), headers=SENT, **kwargs)

    def write(self, value, **body):
        return self.call(FORMS, value, headers=SENT, body=body)

    def preflight(self, path):
        return self.call(path, method='OPTIONS', headers=SENT)

    def suspend(self, reason):
        self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write(
            {'status': 'suspended', 'suspension_reason': reason},
        )

    def counters(self, key):
        """``{(budget, client_ip): request_count}`` of the key; ``client_ip`` is False on the key's own row."""
        buckets = self.env['liwan.integration.key.bucket'].search([('key_id', '=', key.id)])
        return {(bucket.budget, bucket.client_ip): bucket.request_count for bucket in buckets}

    def count_visitors(self, key, visitors, budget):
        with counter_transaction(self.env, key) as cr:
            for visitor in visitors:
                count_visitor(cr, key, fields.Datetime.now(), visitor, budget)

    def assertLimited(self, response):
        """A 429 that the website's page can read and that no cache keeps."""
        self.assertError(response, 429, 'rate_limited')
        self.assertTrue(1 <= int(response.headers['Retry-After']) <= 60)
        self.assertEqual(response.headers['Access-Control-Allow-Origin'], ORIGIN)
        self.assertEqual(response.headers['Access-Control-Expose-Headers'], 'Retry-After')
        self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def assertHumanCheckFailed(self, response):
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json()['field'], 'human_check')

    # --- the features and the refusals ---

    def test_a_site_key_is_refused_when_the_sites_feature_is_off(self):
        _secret, secret_value = self.make_key()
        key, value = self.make_guarded(components=BOTH)
        self.assertEqual([self.read(value).status_code, self.write(value).status_code], [200, 200])
        counted = self.counters(key)
        refusal = self.answer(self.call(ECHO))
        for retained in (False, True):
            set_probe_feature(self, SITES_FEATURE, enabled=False, retained=retained)
            with self.subTest(retained=retained):
                for answer in (self.read(value), self.write(value), self.preflight(ITEMS), self.preflight(FORMS)):
                    self.assertEqual(self.answer(answer), refusal)
                self.assertEqual(self.call(ECHO, secret_value).status_code, 200, 'a secret key needs no websites feature')
        self.assertEqual(self.counters(key), counted, 'a refused request is not counted')
        set_probe_feature(self, SITES_FEATURE, enabled=True)
        self.assertEqual(self.read(value).status_code, 200)

    def test_an_application_switched_off_stops_its_component_even_while_its_reads_are_retained(self):
        _secret, secret_value = self.make_key()
        _key, value = self.make_publishable(components=BOTH)
        self.assertEqual([self.read(value).status_code, self.preflight(ITEMS).status_code], [200, 204])
        set_probe_feature(self, enabled=False, retained=True)
        self.assertEqual([self.read(value).status_code, self.preflight(ITEMS).status_code], [404, 404])
        self.assertEqual(self.call(ECHO, secret_value, method='GET').status_code, 200, 'a system of the tenant still reads')

    def test_every_refusal_is_the_same_404_and_does_the_same_queries(self):
        _secret, secret_value = self.make_key()
        key, value = self.make_publishable(components=BOTH)
        _bare, bare_value = self.make_site(components=())
        disabled, disabled_value = self.make_site(components=BOTH)
        disabled._liwan_key().active = False
        archived, archived_value = self.make_site(components=BOTH)
        archived.active = False
        rotated, rotated_value = self.make_site(components=BOTH)
        rotated._liwan_rotate_key()
        refusal = self.answer(self.call(ECHO))
        self.assertEqual(refusal[2]['Cache-Control'], 'no-store')

        def queries(path, method, value, origin=ORIGIN):
            self.env.flush_all()
            before = self.env.cr.sql_log_count
            answer = self.call(path, value, method=method, headers={'Origin': origin})
            self.assertEqual(self.answer(answer), refusal)
            return self.env.cr.sql_log_count - before

        for path, method in ((ITEMS, 'GET'), (FORMS, 'POST')):
            with self.subTest(path=path):
                set_probe_feature(self, SITES_FEATURE, enabled=True)
                # Warm the caches the measured calls share: the access rules of the key model and of the site model.
                queries(path, method, WRONG_VALUE)
                queries(path, method, bare_value)
                counts = {
                    'no key': queries(path, method, None),
                    'wrong key': queries(path, method, WRONG_VALUE),
                    'rotated key': queries(path, method, rotated_value),
                    'disabled key': queries(path, method, disabled_value),
                    'archived site': queries(path, method, archived_value),
                    'component off': queries(path, method, bare_value),
                    'secret key without the scope': queries(path, method, secret_value),
                    'wrong origin': queries(path, method, value, origin='https://evil.example.com'),
                }
                set_probe_feature(self, SITES_FEATURE, enabled=False)
                queries(path, method, value)  # the first request after a feature change refills the entitlement caches
                counts['websites switched off'] = queries(path, method, value)
                self.assertEqual(len(set(counts.values())), 1, counts)
        self.assertEqual(self.counters(key), {}, 'a refused request charges nothing')

    # --- the preflight and the declaration of a route ---

    def test_a_read_preflight_passes_in_a_suspended_tenant_and_a_write_preflight_does_not(self):
        _key, value = self.make_guarded(components=BOTH)
        self.assertEqual([self.preflight(ITEMS).status_code, self.preflight(FORMS).status_code], [204, 204])
        self.suspend('non_payment')
        passed = self.preflight(ITEMS)
        self.assertEqual((passed.status_code, passed.headers['Access-Control-Allow-Methods']), (204, 'GET'))
        self.assertEqual(self.preflight(FORMS).status_code, 404)
        self.assertEqual([self.read(value).status_code, self.write(value).status_code], [200, 404])
        self.suspend('vendor')
        self.assertEqual([self.preflight(ITEMS).status_code, self.read(value).status_code], [404, 404], 'a full suspension')

    def test_a_cors_route_mixing_reads_and_writes_is_refused_at_declaration(self):
        for methods in (['GET', 'POST'], ['DELETE', 'HEAD']):
            with self.subTest(methods=methods), self.assertRaises(ValueError):
                integration_route('/api/v1/integration/test/mixed', scope='test_keys.items', methods=methods, cors=True)
        # A route of secret keys has no preflight to decide.
        self.assertTrue(callable(
            integration_route('/api/v1/integration/test/mixed', scope='test_keys.echo', methods=['GET', 'POST']),
        ))

    def test_no_two_scopes_share_a_url(self):
        """The preflight names a URL only: it must lead to one scope, and to either reads or writes."""
        declared = {}
        for rule in self.env['ir.http'].routing_map().iter_rules():
            routing = rule.endpoint.routing
            if routing.get('auth') != INTEGRATION_AUTH:
                continue
            url = re.sub(r'<[^<>]+>', '<>', rule.rule)
            reads = routing[READS_ROUTING] if routing[CORS_ROUTING] else None
            declared.setdefault(url, set()).add((routing[SCOPE_ROUTING], reads))
        self.assertIn(('test_keys.items', True), declared[ITEMS])
        self.assertEqual({url: found for url, found in declared.items() if len(found) > 1}, {})

    # --- reads ---

    def test_reads_spend_the_read_budget_and_never_the_write_budget(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_guarded(components=BOTH)
        self.count_visitors(key, [VISITOR] * 119, READ_BUDGET)
        self.assertEqual(self.read(value).status_code, 200, 'the 120th read')
        self.assertLimited(self.read(value))
        self.assertLimited(self.read(value))
        reads = {(BUDGET_READS, VISITOR): 121, (BUDGET_READS, False): 1}
        self.assertEqual(self.counters(key), reads, 'a visitor over its limit spends nothing of the site')
        self.assertEqual(self.write(value).status_code, 200)
        self.assertEqual(self.counters(key), {**reads, (BUDGET_REQUESTS, VISITOR): 1, (BUDGET_REQUESTS, False): 1})

    def test_on_the_shared_stack_reads_and_writes_count_the_address_the_guard_relays(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_guarded(components=BOTH)
        refusal = self.answer(self.call(ECHO))
        relayed = {**SENT, 'X-Liwan-Client-Ip': '203.0.113.9'}
        with patch.dict(os.environ, {'LIWAN_TENANCY_MODE': 'shared'}):
            for path, method in ((ITEMS, 'GET'), (FORMS, 'POST')):
                self.assertEqual(self.call(path, value, method=method, headers=relayed).status_code, 200, path)
                self.assertEqual(self.answer(self.call(path, value, method=method, headers=SENT)), refusal, path)
        self.assertEqual(self.counters(key), {
            (BUDGET_READS, '203.0.113.9'): 1, (BUDGET_READS, False): 1,
            (BUDGET_REQUESTS, '203.0.113.9'): 1, (BUDGET_REQUESTS, False): 1,
        })
        self.assertEqual(self.verify.call_args.args[2], '203.0.113.9')

    def test_the_reads_of_a_site_stop_at_the_key_budget(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_publishable(components=BOTH, rate_limit_per_minute=1)
        with counter_transaction(self.env, key) as cr:
            for _ in range(599):
                charge_key(cr, key, fields.Datetime.now(), BUDGET_READS)
        self.assertEqual(self.read(value).status_code, 200, 'the 600th read, whatever the write limit of the key')
        self.assertLimited(self.read(value))

    def test_reading_visitors_past_two_hundred_share_a_budget_of_the_key_size(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_publishable(components=BOTH)
        self.count_visitors(key, [f'10.0.{host // 250}.{host % 250 + 1}' for host in range(200)], READ_BUDGET)
        self.count_visitors(key, ['10.1.0.1'] * 599, READ_BUDGET)
        self.assertEqual(self.read(value).status_code, 200)
        self.assertLimited(self.read(value))
        counters = self.counters(key)
        self.assertEqual((counters[BUDGET_READS, CLIENT_OVERFLOW], counters[BUDGET_READS, False]), (601, 1))

    def test_a_read_answer_is_privately_cacheable_and_a_no_store_route_is_not(self):
        _key, value = self.make_guarded(components=BOTH)
        for path, method, cache_control in ((ITEMS, 'GET', CACHED), (ITEMS, 'HEAD', CACHED), (SLOTS, 'GET', 'no-store')):
            with self.subTest(path=path, method=method):
                answer = self.read(value, path=path, method=method)
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual(answer.headers['Cache-Control'], cache_control)
                self.assertEqual(answer.headers['Vary'], VARY_READ)
                self.assertEqual(answer.headers['Access-Control-Allow-Origin'], ORIGIN)
                self.assertNotIn('Set-Cookie', answer.headers)
        written = self.write(value)
        self.assertEqual((written.status_code, written.headers['Vary']), (200, 'Origin'), written.text)
        self.assertNotIn('Cache-Control', written.headers)

    def test_a_secret_key_over_its_limit_is_answered_with_no_store(self):
        self.wait_for_a_fresh_minute()
        _key, value = self.make_key(rate_limit_per_minute=1)
        self.assertEqual(self.call(ECHO, value).status_code, 200)
        limited = self.call(ECHO, value)
        self.assertEqual((limited.status_code, limited.headers['Cache-Control']), (429, 'no-store'))
        self.assertNotIn('Access-Control-Allow-Origin', limited.headers)

    # --- the write guard ---

    def test_the_guard_runs_visitor_then_human_check_then_key(self):
        self.wait_for_a_fresh_minute()
        _key, value = self.make_guarded(rate_limit_per_minute=1, visitor_limit_per_minute=3)
        steps = Mock()
        steps.attach_mock(self.verify, 'human_check')
        # The steps and not the rows: a test's counter cursor is a savepoint inside the request, so a 422 or a 429 raised by
        # the handler takes back a charge of the key that a real cursor has committed.
        with (
            patch.object(integration_key, 'count_visitor', wraps=count_visitor) as counted,
            patch.object(integration_key, 'charge_key', wraps=charge_key) as charged,
        ):
            steps.attach_mock(counted, 'visitor')
            steps.attach_mock(charged, 'key')

            def steps_of(passed):
                steps.reset_mock()
                self.verify.return_value = human_verdict(success=passed)
                answer = self.write(value)
                for call in charged.call_args_list:
                    self.assertEqual(call.args[3], BUDGET_REQUESTS)
                return answer, [name for name, _args, _kwargs in steps.mock_calls]

            failed, taken = steps_of(passed=False)
            self.assertHumanCheckFailed(failed)
            self.assertEqual(taken, ['visitor', 'human_check'], 'a failed check leaves the key alone')
            passed, taken = steps_of(passed=True)
            self.assertEqual((passed.status_code, taken), (200, ['visitor', 'human_check', 'key']))
            over_the_key_limit, taken = steps_of(passed=True)
            self.assertLimited(over_the_key_limit)
            self.assertEqual(taken, ['visitor', 'human_check', 'key'], 'the refused write is charged too')
            over_the_visitor_limit, taken = steps_of(passed=True)
            self.assertLimited(over_the_visitor_limit)
            self.assertEqual(taken, ['visitor'], 'a visitor over its limit never reaches the check')

    def test_visitors_past_fifty_share_a_budget_of_the_key_size(self):
        self.wait_for_a_fresh_minute()
        key, value = self.make_guarded(rate_limit_per_minute=3, visitor_limit_per_minute=1)
        self.count_visitors(key, [f'10.0.0.{host}' for host in range(1, 51)], site_write_budget(key, self.site))
        self.verify.return_value = human_verdict(success=False)
        for _ in range(3):
            self.assertHumanCheckFailed(self.write(value))
        for _ in range(2):
            self.assertLimited(self.write(value))
        self.assertEqual(self.verify.call_count, 3, 'the shared budget is checked before the human check')
        counters = self.counters(key)
        self.assertEqual(counters[BUDGET_REQUESTS, CLIENT_OVERFLOW], 4, 'the shared count stops one above the limit')
        self.assertNotIn((BUDGET_REQUESTS, VISITOR), counters)

    def test_a_site_without_a_connected_human_check_fails_closed(self):
        # ``setUp`` shows the identity every connection of its company; here it reads what this addon ships: connected ones.
        self.env['ir.rule'].search([('name', '=', 'test integration key binding rows')]).unlink()
        _key, value = self.make_guarded(visitor_limit_per_minute=60)
        connection = self.site.human_check_connection_id
        self.assertEqual(self.write(value).status_code, 200)
        self.verify.reset_mock()
        for state in ('disabled', 'error'):
            with self.subTest(state=state):
                connection.state = state
                self.assertHumanCheckFailed(self.write(value))
        connection.state = 'connected'
        self.site.human_check_connection_id = False
        self.assertHumanCheckFailed(self.write(value))
        self.verify.assert_not_called()

    def test_a_replayed_write_is_counted_and_charged_once(self):
        self.wait_for_a_fresh_minute()
        _key, value = self.make_guarded(rate_limit_per_minute=1, visitor_limit_per_minute=1)
        REPLAY_ATTEMPTS.clear()
        REPLAY_FAILURES[:] = [True]
        # The counters commit at once; in a test they live in the request's own transaction, which the replay rolls back, so
        # the statements are counted and not their rows.
        with (
            patch.object(integration_key, 'count_visitor', side_effect=count_visitor) as counted,
            patch.object(integration_key, 'charge_key', side_effect=charge_key) as charged,
        ):
            answer = self.call(f'{REPLAYED}/{self.site.id}', value, headers=SENT)
        self.assertEqual((answer.status_code, len(REPLAY_ATTEMPTS)), (200, 2), answer.text)
        self.assertEqual((counted.call_count, charged.call_count, self.verify.call_count), (1, 1, 1))

    def test_the_guard_refuses_a_secret_key(self):
        key, _value = self.make_key(scopes=['test_keys.bound'], bound_model=BOUND_MODEL, bound_res_id=self.intake.id)
        env = self.env(context={AUTH_CONTEXT: IntegrationAuth(OK, key.id, key.company_id.id)})
        with patch.object(site_guard, 'request', SimpleNamespace(env=env)):
            with self.assertRaises(TypeError):
                site_write_guard('tok')
            with self.assertRaises(IntegrationRefused):
                integration_site()

    def test_the_guard_reads_the_site_of_the_key(self):
        """Two websites of two companies: each key reaches its own."""
        other, other_value = self.make_site(company=self.other, components=BOTH)
        _key, value = self.make_guarded(components=BOTH)
        self.assertEqual(self.read(value).json()['site_id'], self.site.id)
        self.assertEqual(self.read(other_value).json()['site_id'], other.id)
        self.assertHumanCheckFailed(self.write(other_value))
        self.assertEqual(self.write(value).json(), {'site_id': self.site.id})
        self.assertEqual(self.env[SITE_MODEL].browse(other.id).company_id, self.other)
