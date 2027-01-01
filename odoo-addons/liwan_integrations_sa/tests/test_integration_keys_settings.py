# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The settings routes of integration keys (spec section 5) and the rules of section 8 on create and update."""
from odoo.tests import tagged

from .test_integration_keys_auth import BOUND_MODEL, ECHO, ORIGIN, IntegrationKeyCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_integrations_sa.models.constants import SITE_MODEL

BASE = '/api/v1/integrations'
KEY_FIELDS = {
    'id', 'company_id', 'name', 'scopes', 'bound_record', 'customer', 'rate_limit_per_minute', 'prefix', 'active',
    'created_at', 'last_used_at', 'rotated_at',
}
VALUE = r'^liwan_sk_[A-Za-z0-9_-]{43}$'


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationKeySettings(IntegrationKeyCase):

    def setUp(self):
        super().setUp()
        self.login(self.admin)

    def create(self, **body):
        return self.api('POST', f'{BASE}/keys', {'name': 'Server', 'scopes': ['test_keys.echo'], **body})

    def bound_body(self, **body):
        return {'scopes': ['test_keys.bound'], 'bound_record': {'model': BOUND_MODEL, 'id': self.intake.id}, **body}

    def test_create_shows_the_value_once_and_the_list_never(self):
        created = self.create()
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual(set(body), {'key', 'value'})
        self.assertRegex(body['value'], VALUE)
        key = body['key']
        self.assertEqual(set(key), KEY_FIELDS)
        self.assertEqual(key['prefix'], body['value'][len('liwan_sk_'):][:12])
        self.assertEqual(
            (key['company_id'], key['rate_limit_per_minute'], key['bound_record']),
            (self.env.company.id, 60, None),
        )
        self.assertTrue(key['created_at'].endswith('Z'))
        listed = self.api('GET', f'{BASE}/keys')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(set(listed.json()), {'items', 'total'})
        self.assertEqual(set(listed.json()['items'][0]), KEY_FIELDS)
        self.assertNotIn(body['value'], listed.text)
        stored = self.env['liwan.integration.key'].browse(key['id'])
        self.assertNotIn(body['value'], (stored.value_hash, stored.prefix))
        self.assertEqual(self.call(ECHO, body['value']).status_code, 200)
        self.assertTrue(self.api('GET', f'{BASE}/keys').json()['items'][0]['last_used_at'].endswith('Z'))

    def test_rotate_update_disable_and_delete(self):
        key_id = self.create().json()['key']['id']
        rotated = self.api('POST', f'{BASE}/keys/{key_id}/rotate')
        self.assertEqual(rotated.status_code, 200, rotated.text)
        self.assertRegex(rotated.json()['value'], VALUE)
        self.assertTrue(rotated.json()['key']['rotated_at'])
        patched = self.api('PATCH', f'{BASE}/keys/{key_id}', {'name': 'Renamed', 'rate_limit_per_minute': 10, 'active': False})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(
            {name: patched.json()[name] for name in ('name', 'rate_limit_per_minute', 'active')},
            {'name': 'Renamed', 'rate_limit_per_minute': 10, 'active': False},
        )
        self.assertEqual(self.api('DELETE', f'{BASE}/keys/{key_id}').status_code, 204)
        self.assertEqual(self.api('PATCH', f'{BASE}/keys/{key_id}', {'name': 'Gone'}).status_code, 404)
        actions = self.env['liwan.integration.key.audit'].search([('key_record_id', '=', key_id)]).mapped('action')
        self.assertEqual(sorted(actions), sorted(['create', 'rotate', 'update', 'disable', 'delete']))

    def test_the_scope_and_binding_rules(self):
        customer = self.env['res.partner'].create({'name': 'Customer', 'company_id': self.env.company.id})
        foreign_customer = self.env['res.partner'].create({'name': 'Foreign', 'company_id': self.other.id})
        site = {'model': SITE_MODEL, 'id': self.make_site()[0].id}
        refused = {
            'on a site': self.bound_body(bound_record=site),
            'browser-only scope': {'scopes': ['test_keys.items'], 'bound_record': site},
            'without a binding': self.bound_body(bound_record=None),
            'ticket without customer': {'scopes': ['test_keys.ticket']},
            'customer on another key': {'customer_id': customer.id},
            'customer of another company': {'scopes': ['test_keys.ticket'], 'customer_id': foreign_customer.id},
            'bound record of another company': self.bound_body(
                bound_record={'model': BOUND_MODEL, 'id': self.foreign_intake.id},
            ),
            'two different bindings': {
                'scopes': ['test_keys.bound', 'test_keys.partner'],
                'bound_record': {'model': BOUND_MODEL, 'id': self.intake.id},
            },
            'unregistered scope': {'scopes': ['test_keys.unknown']},
            'rate limit above 600': {'rate_limit_per_minute': 601},
        }
        for name, body in refused.items():
            with self.subTest(name):
                self.assertError(self.create(**body), 422, 'invalid')
        self.assertEqual(self.create(**self.bound_body()).status_code, 201)
        self.assertEqual(self.create(scopes=['test_keys.ticket'], customer_id=customer.id).status_code, 201)
        self.assertEqual(self.env['liwan.integration.key'].search_count([('kind', '=', 'secret')]), 2)

    def test_a_key_is_bound_only_to_a_record_every_scope_offers(self):
        offered = self.make_meta(external_id='222222222222')
        options = {'test_keys.bound': [{'id': offered.id, 'name': 'Offered'}]}
        self.patch(
            type(self.env['liwan.integration.registry']), '_liwan_key_binding_options',
            lambda model, scope_key: options.get(scope_key, []),
        )
        on_offered = {'model': BOUND_MODEL, 'id': offered.id}
        self.assertError(self.create(**self.bound_body()), 422, 'invalid')
        self.assertEqual(self.create(**self.bound_body(bound_record=on_offered)).status_code, 201)
        both = self.bound_body(scopes=['test_keys.bound', 'test_keys.bound_too'], bound_record=on_offered)
        self.assertError(self.create(**both), 422, 'invalid')
        options['test_keys.bound_too'] = options['test_keys.bound']
        self.assertEqual(self.create(**both).status_code, 201)

    def test_a_scope_of_a_closed_feature_is_refused_on_create(self):
        set_probe_feature(self, enabled=False)
        refused = self.create(**self.bound_body())
        self.assertError(refused, 422, 'invalid')
        self.assertEqual(refused.json()['field'], 'scopes')
        set_probe_feature(self, enabled=True)
        self.assertEqual(self.create(**self.bound_body()).status_code, 201)

    def test_kind_and_origins_are_refused_on_update(self):
        key_id = self.create().json()['key']['id']
        for field, value in (('kind', 'secret'), ('allowed_origins', [ORIGIN])):
            with self.subTest(field=field):
                response = self.api('PATCH', f'{BASE}/keys/{key_id}', {field: value})
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], field)

    def test_another_company_key_is_not_found(self):
        foreign, _value = self.make_key(company=self.other)
        for method, path, body in (
            ('PATCH', f'{BASE}/keys/{foreign.id}', {'name': 'Taken'}),
            ('POST', f'{BASE}/keys/{foreign.id}/rotate', None),
            ('DELETE', f'{BASE}/keys/{foreign.id}', None),
        ):
            with self.subTest(method=method, path=path):
                self.assertError(self.api(method, path, body), 404, 'not_found')
        self.assertEqual(self.api('GET', f'{BASE}/keys').json(), {'items': [], 'total': 0})
        self.assertTrue(foreign.exists())

    def test_capabilities_and_feature(self):
        key_id = self.create().json()['key']['id']
        self.login(self.reader)
        self.assertEqual(self.api('GET', f'{BASE}/keys').status_code, 200)
        self.assertEqual(self.api('GET', f'{BASE}/key-scopes').status_code, 200)
        self.assertError(self.api('GET', f'{BASE}/key-scopes/test_keys.bound/binding-options'), 403, 'forbidden')
        self.assertError(self.api('GET', f'{BASE}/key-scopes/test_keys.ticket/customer-options'), 403, 'forbidden')
        for method, path, body in (
            ('POST', f'{BASE}/keys', {'name': 'x', 'scopes': ['test_keys.echo']}),
            ('PATCH', f'{BASE}/keys/{key_id}', {'name': 'x'}),
            ('POST', f'{BASE}/keys/{key_id}/rotate', None),
            ('DELETE', f'{BASE}/keys/{key_id}', None),
        ):
            with self.subTest(method=method, path=path):
                self.assertError(self.api(method, path, body), 403, 'forbidden')
        self.login(self.employee)
        self.assertError(self.api('GET', f'{BASE}/keys'), 403, 'forbidden')
        self.login(self.admin)
        set_probe_feature(self, key='integrations.enabled', enabled=False)
        self.assertError(self.api('GET', f'{BASE}/keys'), 403, 'feature_not_included')

    def test_the_scopes_offered_and_their_binding_options(self):
        scopes = self.api('GET', f'{BASE}/key-scopes').json()
        by_key = {item['key']: item for item in scopes['items']}
        self.assertEqual(by_key['test_keys.bound'], {
            'key': 'test_keys.bound', 'binding_model': BOUND_MODEL, 'needs_customer': False,
        })
        self.assertEqual(scopes['total'], len(scopes['items']))
        options = self.api('GET', f'{BASE}/key-scopes/test_keys.bound/binding-options')
        self.assertEqual(
            options.json(), {'items': [{'id': self.intake.id, 'name': self.intake.display_name}], 'total': 1}, options.text,
        )
        self.assertError(self.api('GET', f'{BASE}/key-scopes/test_keys.unknown/binding-options'), 404, 'not_found')
        set_probe_feature(self, enabled=False)
        self.assertNotIn('test_keys.bound', {item['key'] for item in self.api('GET', f'{BASE}/key-scopes').json()['items']})

    def test_customer_options_answer_only_a_scope_that_needs_a_customer(self):
        options = self.api('GET', f'{BASE}/key-scopes/test_keys.ticket/customer-options')
        self.assertEqual(options.json(), {'items': [], 'total': 0}, options.text)
        for scope in ('test_keys.bound', 'test_keys.echo', 'test_keys.unknown'):
            with self.subTest(scope):
                self.assertError(self.api('GET', f'{BASE}/key-scopes/{scope}/customer-options'), 404, 'not_found')

    def test_a_key_names_its_customer_only_to_a_manager_who_reads_that_customer(self):
        customer = self.env['res.partner'].create({'name': 'Named customer', 'company_id': self.env.company.id})
        created = self.create(scopes=['test_keys.ticket'], customer_id=customer.id)
        self.assertEqual(created.json()['key']['customer'], {'id': customer.id, 'name': 'Named customer'}, created.text)
        customer.company_id = self.other
        listed = self.api('GET', f'{BASE}/keys')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([key['customer'] for key in listed.json()['items']], [{'id': customer.id, 'name': None}])

    def test_a_reader_of_the_keys_is_not_told_the_customer_name(self):
        customer = self.env['res.partner'].create({'name': 'Named customer', 'company_id': self.env.company.id})
        self.create(scopes=['test_keys.ticket'], customer_id=customer.id)
        self.login(self.reader)
        self.assertTrue(customer.with_user(self.reader).has_access('read'), 'stock lets the reader read the contact')
        listed = self.api('GET', f'{BASE}/keys')
        self.assertEqual([key['customer'] for key in listed.json()['items']], [{'id': customer.id, 'name': None}])
        self.assertNotIn('Named customer', listed.text)

    def test_the_key_value_is_not_logged_by_the_settings_routes(self):
        with self.assertLogs(level='INFO') as captured:
            created = self.create().json()
            rotated = self.api('POST', f'{BASE}/keys/{created["key"]["id"]}/rotate').json()
        text = '\n'.join(captured.output)
        for value in (created['value'], rotated['value']):
            self.assertNotIn(value, text)
