# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The settings routes of the connected websites (spec 2027-01-01, sections 5.3, 5.5 and 9.3)."""
from odoo import Command
from odoo.tests import tagged

from .test_integration_keys_auth import (
    BOUND,
    BOUND_MODEL,
    FORM_COMPONENT,
    ITEMS_COMPONENT,
    ORIGIN,
    IntegrationKeyCase,
    component,
    scope,
)
from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    MembershipCase,
    cover_isolation_routes,
    set_probe_feature,
)
from odoo.addons.liwan_integrations_sa.models.constants import SITE_MODEL

BASE = '/api/v1/integrations'
SITES = f'{BASE}/sites'
COMPONENTS = f'{BASE}/site-components'
VALUE = r'^liwan_pk_[A-Za-z0-9_-]{43}$'
MISSING_ID = 999999999
TURNSTILE_KEY = '0x4AAAAAAA-site-key-0123'
SITE_FIELDS = {
    'id', 'company_id', 'name', 'active', 'revision', 'created_at', 'human_check_connection', 'visitor_limit_per_minute',
    'key', 'components',
}
SITE_KEY_FIELDS = {'prefix', 'allowed_origins', 'rate_limit_per_minute', 'last_used_at', 'rotated_at'}
DEFINITION_FIELDS = {'key', 'owner', 'scopes', 'manage_capability', 'label', 'fields', 'can_manage'}
LIST_COMPONENT = 'test_sites.list'
ROWS_COMPONENT = 'test_sites.rows'
GUARDED_COMPONENT = 'test_sites.guarded'
# No built-in role carries it, so a manager of integrations does not hold it.
GUARD = 'integrations.log.read'


def field(name, kind, *, required=False, **values):
    return {'name': name, 'type': kind, 'label': f'test.{name}', 'required': required, **values}


READ_SCOPES = tuple(
    scope(f'test_sites.{name}.read', browser_safe=True, binding_model=SITE_MODEL) for name in ('list', 'rows', 'guarded')
)
SITE_COMPONENTS = (
    component(LIST_COMPONENT, 'test_sites.list.read', fields=(
        field('name', 'text', required=True), field('visitor_limit_per_minute', 'integer'), field('active', 'boolean'),
        field('human_check_connection_id', 'relation'),
    )),
    component(ROWS_COMPONENT, 'test_sites.rows.read', fields=(
        field('component_ids', 'rows', required=True, columns=(
            field('component', 'selection', required=True), field('company_id', 'relation'),
        )),
    )),
    {**component(GUARDED_COMPONENT, 'test_sites.guarded.read'), 'manage_capability': GUARD},
)
SITE_ROUTE = f'{SITES}/<int:site_id>'
cover_isolation_routes([SITE_ROUTE], 'liwan_integrations_sa test_integration_sites_api')


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationSitesApi(IntegrationKeyCase):

    def setUp(self):
        super().setUp()
        registry = type(self.env['liwan.integration.registry'])
        scopes, components = registry._liwan_key_scope_definitions, registry._liwan_site_component_definitions
        options = registry._liwan_site_component_options

        def connection_options(model, key, path):
            if (key, path) != (LIST_COMPONENT, 'human_check_connection_id'):
                return options(model, key, path)
            found = model.env['liwan.integration.connection'].search(
                [('provider', '=', 'turnstile'), ('company_id', '=', model.env.company.id)],
            )
            return [{'id': row.id, 'name': row.external_id, 'state': row.state} for row in found]

        self.patch(registry, '_liwan_key_scope_definitions', lambda model: (*scopes(model), *READ_SCOPES))
        self.patch(registry, '_liwan_site_component_definitions', lambda model: (*components(model), *SITE_COMPONENTS))
        self.patch(registry, '_liwan_site_component_options', connection_options)
        self.login(self.admin)

    def make_turnstile(self, company=None, **values):
        return self.env['liwan.integration.connection'].create({
            'company_id': (company or self.env.company).id, 'provider': 'turnstile', 'external_id': TURNSTILE_KEY,
            'state': 'connected', **values,
        })

    def create_site(self, **body):
        return self.api('POST', SITES, {'name': 'Website', 'allowed_origins': [ORIGIN], **body})

    def read_site(self, site):
        response = self.api('GET', f'{SITES}/{site.id}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def patch_site(self, site, **body):
        return self.api('PATCH', f'{SITES}/{site.id}', {'revision': site.revision, **body})

    def put_component(self, site, key, **body):
        return self.api('PUT', f'{SITES}/{site.id}/components/{key}', {'revision': site.revision, 'enabled': True, **body})

    def component_of(self, body, key):
        return next(item for item in body['components'] if item['key'] == key)

    def assertInvalid(self, response, name):
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json().get('field'), name, response.text)

    def audit_actions(self, site):
        audit = self.env['liwan.integration.key.audit'].search([('key_record_id', '=', site._liwan_key().id)])
        return audit.sorted('id').mapped('action')

    def grant(self, user, company, *keys):
        """Give ``user`` a custom role with the capabilities ``keys`` in ``company``, beside the roles it has."""
        role = self.env['liwan.access.role'].with_company(company).create({
            'key': 'sites_extra', 'name_ar': 'صلاحية إضافية', 'name_en': 'Extra', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', 'in', keys)]).ids)],
        })
        self.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': company.id})

    # --- the site ---

    def test_create_answers_the_value_once_and_the_serialized_shape(self):
        connection = self.make_turnstile(label='Main widget')
        created = self.create_site(human_check_connection_id=connection.id)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(set(created.json()), {'site', 'value'})
        site, value = created.json()['site'], created.json()['value']
        self.assertRegex(value, VALUE)
        self.assertEqual((set(site), set(site['key'])), (SITE_FIELDS, SITE_KEY_FIELDS))
        self.assertEqual(
            {name: site[name] for name in ('company_id', 'name', 'active', 'revision', 'visitor_limit_per_minute')},
            {'company_id': self.env.company.id, 'name': 'Website', 'active': True, 'revision': 1, 'visitor_limit_per_minute': 5},
        )
        self.assertEqual(
            site['human_check_connection'], {'id': connection.id, 'label': 'Main widget', 'site_key': TURNSTILE_KEY},
        )
        self.assertEqual(site['key'], {
            'prefix': value[len('liwan_pk_'):][:12], 'allowed_origins': [ORIGIN], 'rate_limit_per_minute': 60,
            'last_used_at': None, 'rotated_at': None,
        })
        self.assertTrue(site['created_at'].endswith('Z'))
        self.assertEqual(self.component_of(site, FORM_COMPONENT), {
            'key': FORM_COMPONENT, 'enabled': False, 'values': {'visitor_limit_per_minute': 5},
        })
        listed, read = self.api('GET', SITES), self.api('GET', f'{SITES}/{site["id"]}')
        self.assertEqual(listed.json(), {'items': [site], 'total': 1})
        self.assertEqual(read.json(), site)
        stored = self.env[SITE_MODEL].browse(site['id'])._liwan_key()
        for response in (listed, read):
            self.assertNotIn(value, response.text)
            self.assertNotIn(stored.value_hash, response.text)

    def test_a_site_without_a_human_check_or_a_label_still_fits_the_shape(self):
        site, _value = self.make_site()
        self.assertIsNone(self.read_site(site)['human_check_connection'])
        site.human_check_connection_id = self.make_turnstile()
        self.assertEqual(self.read_site(site)['human_check_connection']['label'], '')

    def test_create_refuses_a_bad_body_naming_the_field(self):
        foreign = self.make_turnstile(self.other)
        for body, name in (
            ({'name': ' '}, 'name'),
            ({'allowed_origins': []}, 'allowed_origins'),
            ({'allowed_origins': [f'https://s{index}.example.com' for index in range(21)]}, 'allowed_origins'),
            ({'visitor_limit_per_minute': 0}, 'visitor_limit_per_minute'),
            ({'visitor_limit_per_minute': 61}, 'visitor_limit_per_minute'),
            ({'visitor_limit_per_minute': True}, 'visitor_limit_per_minute'),
            ({'rate_limit_per_minute': 601}, 'rate_limit_per_minute'),
            ({'human_check_connection_id': 'x'}, 'human_check_connection_id'),
            ({'human_check_connection_id': MISSING_ID}, 'human_check_connection_id'),
            ({'human_check_connection_id': foreign.id}, 'human_check_connection_id'),
            ({'human_check_connection_id': self.intake.id}, 'human_check_connection_id'),
            ({'active': False}, 'active'),
            ({'kind': 'secret'}, 'kind'),
        ):
            with self.subTest(body=body):
                self.assertInvalid(self.create_site(**body), name)
        for origin in ('http://example.com', 'https://example.com/path', 'https://*.example.com'):
            with self.subTest(origin=origin):
                self.assertError(self.create_site(allowed_origins=[origin]), 422, 'invalid')
        self.assertInvalid(self.api('POST', SITES, {'name': 'No origins'}), 'allowed_origins')
        self.assertFalse(self.env[SITE_MODEL].with_context(active_test=False).search([]))

    def calls(self, site):
        """``(reads, writes)`` of every route; each write is one that its manager may make."""
        path = f'{SITES}/{site.id}'
        return (
            ('GET', SITES, None), ('GET', path, None), ('GET', COMPONENTS, None),
        ), (
            ('GET', f'{COMPONENTS}/{LIST_COMPONENT}/options/human_check_connection_id', None),
            ('POST', SITES, {'name': 'Website', 'allowed_origins': [ORIGIN]}),
            ('PATCH', path, {'revision': 1, 'name': 'Renamed'}),
            ('PUT', f'{path}/components/{LIST_COMPONENT}', {'revision': 2, 'enabled': True}),
            ('POST', f'{path}/rotate', {}),
            ('DELETE', path, None),
        )

    def assertAnswers(self, calls, status, code):
        for method, path, body in calls:
            with self.subTest(method=method, path=path):
                self.assertError(self.api(method, path, body), status, code)

    def test_reads_need_integrations_read_and_writes_integrations_manage(self):
        site, _value = self.make_site(components=())
        reads, writes = self.calls(site)
        self.login(self.reader)
        for method, path, body in reads:
            with self.subTest(method=method, path=path):
                self.assertEqual(self.api(method, path, body).status_code, 200)
        self.assertAnswers(writes, 403, 'forbidden')
        self.assertFalse(next(
            item for item in self.api('GET', COMPONENTS).json()['items'] if item['key'] == LIST_COMPONENT
        )['can_manage'])
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertAnswers((*reads, *writes), 403, 'forbidden')
        self.assertEqual((site.name, site.revision), ('Test site', 1))
        self.login(self.admin)
        for method, path, body in writes:
            with self.subTest(method=method, path=path):
                response = self.api(method, path, body)
                self.assertIn(response.status_code, (200, 201, 204), response.text)

    def test_every_route_is_closed_when_the_sites_feature_is_off(self):
        site, _value = self.make_site(components=())
        reads, writes = self.calls(site)
        for key in ('integrations.sites', 'integrations.enabled'):
            set_probe_feature(self, key='integrations.enabled')
            set_probe_feature(self, key='integrations.sites')
            set_probe_feature(self, key=key, enabled=False)
            with self.subTest(feature=key):
                self.assertAnswers((*reads, *writes), 403, 'feature_not_included')
        self.assertTrue(site.exists())

    def test_a_site_of_another_company_is_not_found(self):
        foreign, _value = self.make_site(company=self.other)
        for site_id in (foreign.id, MISSING_ID):
            path = f'{SITES}/{site_id}'
            self.assertAnswers((
                ('GET', path, None),
                ('PATCH', path, {'revision': 1, 'name': 'Taken'}),
                ('PUT', f'{path}/components/{LIST_COMPONENT}', {'revision': 1, 'enabled': True}),
                ('POST', f'{path}/rotate', {}),
                ('DELETE', path, None),
            ), 404, 'not_found')
        self.assertEqual(self.api('GET', f'{SITES}/{foreign.id}').content, self.api('GET', f'{SITES}/{MISSING_ID}').content)
        self.assertEqual(self.api('GET', SITES).json(), {'items': [], 'total': 0})
        self.assertEqual((foreign.name, foreign.revision), ('Test site', 1))

    def test_patch_changes_origins_limits_and_active_and_bumps_the_revision(self):
        site, _value = self.make_site(components=())
        connection = self.make_turnstile()
        patched = self.patch_site(
            site, name='Renamed', allowed_origins=['https://new.example.com'], visitor_limit_per_minute=9,
            rate_limit_per_minute=30, human_check_connection_id=connection.id, active=False,
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        body = patched.json()
        self.assertEqual(
            (body['name'], body['active'], body['revision'], body['visitor_limit_per_minute']), ('Renamed', False, 2, 9),
        )
        self.assertEqual((body['key']['allowed_origins'], body['key']['rate_limit_per_minute']), (['https://new.example.com'], 30))
        self.assertEqual(body['human_check_connection']['id'], connection.id)
        self.assertTrue(site._liwan_key().active, 'the switch of a website is its own')
        self.assertEqual(self.api('GET', SITES).json()['total'], 1, 'a site that is off stays listed')
        self.assertIsNone(self.patch_site(site, human_check_connection_id=None).json()['human_check_connection'])
        self.assertInvalid(self.patch_site(site), None)
        for name, value in (('active', 1), ('company_id', self.env.company.id), ('components', []), ('name', None)):
            with self.subTest(field=name):
                self.assertInvalid(self.patch_site(site, **{name: value}), name)
        self.assertEqual(site.revision, 3, 'a refused change leaves the revision')

    def test_switching_a_site_or_a_component_leaves_an_audit_row(self):
        site, _value = self.make_site(components=())
        self.assertEqual(self.audit_actions(site), ['create'])
        for active in (False, False, True):
            self.assertEqual(self.patch_site(site, active=active).status_code, 200)
        self.assertEqual(self.audit_actions(site), ['create', 'disable', 'enable'])
        for enabled in (True, False):
            self.assertEqual(self.put_component(site, LIST_COMPONENT, enabled=enabled).status_code, 200)
        self.assertEqual(self.audit_actions(site)[3:], ['update', 'update'])
        audit = self.env['liwan.integration.key.audit'].search([('key_record_id', '=', site._liwan_key().id)], limit=1)
        self.assertEqual(audit.actor_id, self.admin)

    def test_a_stale_revision_is_a_conflict(self):
        site, _value = self.make_site(components=())
        for method, path, body in (
            ('PATCH', f'{SITES}/{site.id}', {'name': 'Late'}),
            ('PUT', f'{SITES}/{site.id}/components/{LIST_COMPONENT}', {'enabled': True}),
        ):
            with self.subTest(method=method):
                self.assertError(self.api(method, path, {**body, 'revision': 2}), 409, 'conflict')
                for revision in ({}, {'revision': None}, {'revision': True}, {'revision': '1'}):
                    self.assertInvalid(self.api(method, path, {**body, **revision}), 'revision')
        self.assertEqual((site.name, site.revision, site._liwan_enabled_components()), ('Test site', 1, ()))

    def test_rotate_kills_the_old_value_at_once(self):
        site, old_value = self.make_site()
        path, headers = f'{BOUND}/{site.id}', {'Origin': ORIGIN}
        self.assertEqual(self.call(path, old_value, headers=headers).status_code, 200)
        rotated = self.api('POST', f'{SITES}/{site.id}/rotate', {})
        self.assertEqual(rotated.status_code, 200, rotated.text)
        self.assertEqual(set(rotated.json()), {'site', 'value'})
        value = rotated.json()['value']
        self.assertRegex(value, VALUE)
        self.assertEqual(rotated.json()['site']['key']['prefix'], value[len('liwan_pk_'):][:12])
        self.assertTrue(rotated.json()['site']['key']['rotated_at'])
        self.assertEqual(self.call(path, old_value, headers=headers).status_code, 404)
        self.assertEqual(self.call(path, value, headers=headers).status_code, 200)
        self.assertNotIn(value, self.api('GET', f'{SITES}/{site.id}').text)

    def test_delete_removes_the_site_and_its_key(self):
        site, value = self.make_site()
        key, bound = site._liwan_key(), f'{BOUND}/{site.id}'
        self.assertEqual(self.api('DELETE', f'{SITES}/{site.id}').status_code, 204)
        self.assertFalse(site.exists() or key.exists())
        self.assertError(self.api('DELETE', f'{SITES}/{site.id}'), 404, 'not_found')
        self.assertEqual(self.call(bound, value, headers={'Origin': ORIGIN}).status_code, 404)

    # --- the components ---

    def test_a_component_needs_both_capabilities(self):
        site, _value = self.make_site(components=())

        def can_manage():
            items = self.api('GET', COMPONENTS).json()['items']
            return next(item for item in items if item['key'] == GUARDED_COMPONENT)['can_manage']

        self.assertFalse(can_manage())
        for revision in (site.revision, MISSING_ID):
            with self.subTest(revision=revision):
                refused = self.put_component(site, GUARDED_COMPONENT, revision=revision, unknown=1)
                self.assertError(refused, 403, 'forbidden')
        self.assertEqual(site._liwan_enabled_components(), ())
        self.grant(self.admin, self.env.company, GUARD)
        self.login(self.admin)
        self.assertTrue(can_manage())
        allowed = self.put_component(site, GUARDED_COMPONENT)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertTrue(self.component_of(allowed.json(), GUARDED_COMPONENT)['enabled'])

    def test_the_component_capability_of_a_branch_does_not_reach_the_sites_of_the_company(self):
        site, _value = self.make_site(components=())
        branch = self.env['res.company'].create({'name': 'Integrations branch', 'parent_id': self.env.company.id})
        self.admin.company_ids = [Command.link(branch.id)]
        self.grant(self.admin, branch, GUARD, 'integrations.read', 'integrations.manage')
        self.login(self.admin)
        service = self.env['liwan.access.service'].with_user(self.admin)
        self.assertTrue(service._liwan_has_capability(self.admin, GUARD, company=branch))
        self.assertError(self.put_component(site, GUARDED_COMPONENT), 403, 'forbidden')
        self.assertEqual(site._liwan_enabled_components(), ())

    def test_a_component_of_a_closed_application_is_not_found_and_not_listed(self):
        site, _value = self.make_site()
        listed = self.api('GET', COMPONENTS).json()
        self.assertEqual(listed['total'], len(listed['items']))
        self.assertLessEqual(
            {FORM_COMPONENT, ITEMS_COMPONENT, LIST_COMPONENT, ROWS_COMPONENT}, {item['key'] for item in listed['items']},
        )
        by_key = {item['key']: item for item in listed['items']}
        self.assertEqual(set(by_key[ROWS_COMPONENT]), DEFINITION_FIELDS)
        self.assertEqual(by_key[FORM_COMPONENT], {
            'key': FORM_COMPONENT, 'owner': 'liwan_integrations_sa', 'scopes': ['test_keys.bound'],
            'manage_capability': 'integrations.manage', 'label': f'test.{FORM_COMPONENT}', 'can_manage': True,
            'fields': [{
                'name': 'visitor_limit_per_minute', 'type': 'integer', 'label': 'test.visitor_limit', 'required': True,
            }],
        })
        self.assertEqual(by_key[ROWS_COMPONENT]['fields'][0]['columns'], [
            {'name': 'component', 'type': 'selection', 'label': 'test.component', 'required': True},
            {'name': 'company_id', 'type': 'relation', 'label': 'test.company_id', 'required': False},
        ])
        self.assertError(self.put_component(site, 'test_sites.unknown'), 404, 'not_found')
        for retained in (False, True):
            set_probe_feature(self, PROBE_FEATURE, enabled=False, retained=retained)
            with self.subTest(retained=retained):
                self.assertError(self.put_component(site, LIST_COMPONENT), 404, 'not_found')
        set_probe_feature(self, PROBE_FEATURE, enabled=False)
        self.assertFalse([
            item for item in self.api('GET', COMPONENTS).json()['items'] if item['key'].startswith('test_')
        ])
        self.assertFalse([item for item in self.read_site(site)['components'] if item['key'].startswith('test_')])
        options = f'{COMPONENTS}/{LIST_COMPONENT}/options/human_check_connection_id'
        self.assertError(self.api('GET', options), 404, 'not_found')

    def test_component_values_are_validated_with_the_field_named(self):
        site, _value = self.make_site(components=())
        foreign = self.make_turnstile(self.other)
        for values, name in (
            ({'unknown': 1}, 'unknown'),
            ({'component_ids': []}, 'component_ids'),
            ({'company_id': self.other.id}, 'company_id'),
            ({'name': ''}, 'name'), ({'name': '  '}, 'name'), ({'name': None}, 'name'), ({'name': 5}, 'name'),
            ({'visitor_limit_per_minute': '5'}, 'visitor_limit_per_minute'),
            ({'visitor_limit_per_minute': True}, 'visitor_limit_per_minute'),
            ({'visitor_limit_per_minute': 5.5}, 'visitor_limit_per_minute'),
            ({'visitor_limit_per_minute': 2 ** 31}, 'visitor_limit_per_minute'),
            ({'active': 1}, 'active'), ({'active': None}, 'active'),
            ({'human_check_connection_id': foreign.id}, 'human_check_connection_id'),
            ({'human_check_connection_id': self.intake.id}, 'human_check_connection_id'),
            ({'human_check_connection_id': True}, 'human_check_connection_id'),
            ({'human_check_connection_id': [1]}, 'human_check_connection_id'),
        ):
            for enabled in (True, False):
                with self.subTest(values=values, enabled=enabled):
                    refused = self.put_component(site, LIST_COMPONENT, enabled=enabled, values=values)
                    self.assertInvalid(refused, f'values.{name}')
        for rows in (
            [], None, {}, ['x'], [{}], [{'component': None}], [{'component': 'nothing'}], [{'component': 1}],
            [{'component': ITEMS_COMPONENT, 'site_id': 1}], [{'component': ITEMS_COMPONENT, 'company_id': self.other.id}],
        ):
            with self.subTest(rows=rows):
                self.assertInvalid(
                    self.put_component(site, ROWS_COMPONENT, values={'component_ids': rows}), 'values.component_ids',
                )
        for body, name in (({'values': None}, 'values'), ({'values': []}, 'values'), ({'enabled': 1}, 'enabled'), ({'x': 1}, 'x')):
            with self.subTest(body=body):
                self.assertInvalid(self.put_component(site, LIST_COMPONENT, **body), name)
        with self.subTest('a required field that was never set'):
            self.assertInvalid(self.put_component(site, ROWS_COMPONENT), 'values.component_ids')
        self.assertEqual((site.revision, site.name, site._liwan_enabled_components()), (1, 'Test site', ()))

    def test_component_values_are_written_and_read_back_by_their_type(self):
        site, _value = self.make_site(components=())
        connection = self.make_turnstile()
        written = self.put_component(site, LIST_COMPONENT, values={
            'name': ' Shop ', 'visitor_limit_per_minute': 7, 'active': True, 'human_check_connection_id': connection.id,
        })
        self.assertEqual(written.status_code, 200, written.text)
        self.assertEqual(written.json()['revision'], 2)
        self.assertEqual(self.component_of(written.json(), LIST_COMPONENT), {
            'key': LIST_COMPONENT, 'enabled': True, 'values': {
                'name': 'Shop', 'visitor_limit_per_minute': 7, 'active': True,
                'human_check_connection_id': {'id': connection.id, 'name': connection.display_name},
            },
        })
        off = self.put_component(site, LIST_COMPONENT, enabled=False).json()
        self.assertFalse(self.component_of(off, LIST_COMPONENT)['enabled'])
        self.assertEqual(self.component_of(off, LIST_COMPONENT)['values']['name'], 'Shop', 'the values are kept')
        cleared = self.put_component(site, LIST_COMPONENT, values={'human_check_connection_id': None})
        self.assertIsNone(self.component_of(cleared.json(), LIST_COMPONENT)['values']['human_check_connection_id'])

    def test_rows_replace_the_whole_list(self):
        site, _value = self.make_site(components=(FORM_COMPONENT,))
        saved = self.put_component(site, ROWS_COMPONENT, values={'component_ids': [{'component': ITEMS_COMPONENT}]})
        self.assertEqual(saved.status_code, 200, saved.text)
        rows = self.component_of(saved.json(), ROWS_COMPONENT)['values']['component_ids']
        # The switch of the component itself is a row of the same field here.
        self.assertEqual({row['component'] for row in rows}, {ITEMS_COMPONENT, ROWS_COMPONENT})
        for row in rows:
            self.assertEqual(set(row), {'id', 'component', 'company_id'})
            self.assertEqual(row['company_id'], {'id': self.env.company.id, 'name': self.env.company.name})

    def test_a_record_the_reader_may_not_read_is_answered_without_its_name(self):
        site, _value = self.make_site(components=())
        site.human_check_connection_id = self.make_turnstile()
        registry = type(self.env['liwan.integration.registry'])
        original = registry._liwan_site_component_definitions
        owned = component('test_sites.owned', 'test_sites.owned.read', fields=(field('create_uid', 'relation'),))
        scopes = registry._liwan_key_scope_definitions
        self.patch(registry, '_liwan_key_scope_definitions', lambda model: (
            *scopes(model), scope('test_sites.owned.read', browser_safe=True, binding_model=SITE_MODEL),
        ))
        self.patch(registry, '_liwan_site_component_definitions', lambda model: (*original(model), owned))
        hidden = self.env['ir.rule'].create({
            'name': 'test hidden authors', 'model_id': self.env['ir.model']._get_id('res.users'),
            'domain_force': f"[('id', '!=', {site.create_uid.id})]",
        })
        self.assertTrue(hidden)
        self.login(self.reader)
        value = self.component_of(self.read_site(site), 'test_sites.owned')['values']['create_uid']
        self.assertEqual(value, {'id': site.create_uid.id, 'name': ''})

    def test_a_writing_component_needs_a_human_check_connection(self):
        site, _value = self.make_site(components=())
        self.assertInvalid(self.put_component(site, FORM_COMPONENT), 'human_check_connection_id')
        self.assertEqual(self.put_component(site, FORM_COMPONENT, enabled=False).status_code, 200)
        self.assertEqual(self.put_component(site, LIST_COMPONENT).status_code, 200, 'a reading component needs none')
        self.assertEqual(self.patch_site(site, human_check_connection_id=self.make_turnstile().id).status_code, 200)
        enabled = self.put_component(site, FORM_COMPONENT)
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertInvalid(self.patch_site(site, human_check_connection_id=None), 'human_check_connection_id')
        set_probe_feature(self, PROBE_FEATURE, enabled=False)
        self.assertInvalid(self.patch_site(site, human_check_connection_id=None), 'human_check_connection_id')
        self.assertTrue(site.human_check_connection_id)
        set_probe_feature(self, PROBE_FEATURE)
        self.assertEqual(self.put_component(site, FORM_COMPONENT, enabled=False).status_code, 200)
        self.assertEqual(self.patch_site(site, human_check_connection_id=None).status_code, 200)

    def test_options_come_from_the_owner_hook(self):
        mine = self.make_turnstile()
        self.make_turnstile(self.other)
        offered = self.api('GET', f'{COMPONENTS}/{LIST_COMPONENT}/options/human_check_connection_id')
        self.assertEqual(offered.json(), {'items': [{'id': mine.id, 'name': TURNSTILE_KEY}], 'total': 1}, offered.text)
        selection = self.api('GET', f'{COMPONENTS}/{ROWS_COMPONENT}/options/component_ids.component').json()
        self.assertIn({'id': FORM_COMPONENT, 'name': f'test.{FORM_COMPONENT}'}, selection['items'])
        self.assertEqual(selection['total'], len(selection['items']))
        for path in (
            'test_sites.unknown/options/name', f'{LIST_COMPONENT}/options/company_id', f'{ROWS_COMPONENT}/options/component_ids.site_id',
        ):
            with self.subTest(path=path):
                self.assertError(self.api('GET', f'{COMPONENTS}/{path}'), 404, 'not_found')

    # --- beside the keys ---

    def test_the_keys_routes_are_secret_only(self):
        site, _value = self.make_site()
        secret, _value = self.make_key()
        key = site._liwan_key()
        listed = self.api('GET', f'{BASE}/keys')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([item['id'] for item in listed.json()['items']], [secret.id])
        self.assertEqual(listed.json()['total'], 1)
        body = {'name': 'Key', 'scopes': ['test_keys.echo']}
        for name, value in (('kind', 'secret'), ('kind', 'publishable'), ('allowed_origins', [ORIGIN])):
            with self.subTest(field=name, value=value):
                self.assertInvalid(self.api('POST', f'{BASE}/keys', {**body, name: value}), name)
        self.assertInvalid(self.api('POST', f'{BASE}/keys', {**body, 'scopes': ['test_keys.items']}), 'scopes')
        for method, suffix, sent in (('PATCH', '', {'name': 'Taken'}), ('POST', '/rotate', {}), ('DELETE', '', None)):
            with self.subTest(method=method):
                hidden = self.api(method, f'{BASE}/keys/{key.id}{suffix}', sent)
                unknown = self.api(method, f'{BASE}/keys/{MISSING_ID}{suffix}', sent)
                self.assertError(hidden, 404, 'not_found')
                self.assertEqual(hidden.content, unknown.content)
        self.assertEqual((key.exists(), self.audit_actions(site)), (key, ['create']))
        offered = self.api('GET', f'{BASE}/key-scopes').json()['items']
        self.assertIn({'key': 'test_keys.bound', 'binding_model': BOUND_MODEL, 'needs_customer': False}, offered)
        self.assertNotIn('test_keys.items', [item['key'] for item in offered])
        self.assertError(self.api('GET', f'{BASE}/key-scopes/test_keys.items/binding-options'), 404, 'not_found')

    def test_the_site_key_value_is_not_logged_by_the_settings_routes(self):
        with self.assertLogs(level='INFO') as captured:
            created = self.create_site().json()
            rotated = self.api('POST', f'{SITES}/{created["site"]["id"]}/rotate', {}).json()
        text = '\n'.join(captured.output)
        for value in (created['value'], rotated['value']):
            self.assertNotIn(value, text)

    def test_both_commercial_modes(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                MembershipCase.set_mode(self, mode)
                created = self.create_site()
                self.assertEqual(created.status_code, 201, created.text)
                site = self.env[SITE_MODEL].browse(created.json()['site']['id'])
                self.assertEqual(self.put_component(site, LIST_COMPONENT).status_code, 200)
                self.assertEqual(self.api('GET', COMPONENTS).status_code, 200)
