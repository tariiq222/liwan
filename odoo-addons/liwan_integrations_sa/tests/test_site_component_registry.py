# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The registry of website components: what an application may register and what the service refuses."""
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .test_integration_keys_auth import (
    FORM_COMPONENT,
    ITEMS_COMPONENT,
    IntegrationKeyCase,
    component,
    scope,
)
from odoo.addons.liwan_integrations_sa.models.constants import SITE_MODEL

BOUND_SCOPE = 'test_keys.bound'


def declared(name, kind, **values):
    return {'name': name, 'type': kind, 'label': f'test.{name}', 'required': False, **values}


ROWS = declared('component_ids', 'rows', columns=(declared('component', 'selection'), declared('company_id', 'relation')))


@tagged('post_install', '-at_install', 'liwan')
class TestSiteComponentRegistry(IntegrationKeyCase):

    @property
    def integration_registry(self):
        return self.env['liwan.integration.registry']

    def register(self, *components):
        self.patch(type(self.integration_registry), '_liwan_site_component_definitions', lambda _model: components)

    def assertRefused(self, *components):
        self.register(*components)
        with self.assertRaises(ValidationError):
            self.integration_registry._liwan_site_component_map()

    def test_a_valid_component_is_registered_as_it_is(self):
        item = component(FORM_COMPONENT, BOUND_SCOPE, fields=(
            declared('active', 'boolean'), declared('visitor_limit_per_minute', 'integer'), declared('name', 'text'),
            declared('human_check_connection_id', 'relation'), ROWS,
        ))
        self.register(item)
        self.assertEqual(self.integration_registry._liwan_site_component_map(), {FORM_COMPONENT: item})

    def test_a_component_with_an_unregistered_or_not_browser_safe_scope_is_refused(self):
        for listed in ('test_keys.unknown', 'test_keys.echo'):
            with self.subTest(scope=listed):
                self.assertRefused(component(FORM_COMPONENT, listed))
        with self.subTest('no scope'):
            self.assertRefused(component(FORM_COMPONENT))

    def test_a_scope_listed_by_two_components_is_refused(self):
        self.assertRefused(component(FORM_COMPONENT, BOUND_SCOPE), component(ITEMS_COMPONENT, BOUND_SCOPE))

    def test_a_malformed_or_duplicated_component_is_refused(self):
        valid = component(FORM_COMPONENT, BOUND_SCOPE)
        for key in ('form', 'Test.form', 'test.form.more', 'test.form\n', '', None):
            with self.subTest(key=key):
                self.assertRefused({**valid, 'key': key})
        for name in ('owner', 'manage_capability', 'label'):
            with self.subTest(missing=name):
                self.assertRefused({**valid, name: ''})
        with self.subTest('duplicated key'):
            self.assertRefused(valid, component(FORM_COMPONENT, 'test_keys.items'))

    def test_a_field_the_site_does_not_have_or_of_another_type_is_refused(self):
        refused = {
            'missing field': declared('no_such_field', 'boolean'),
            'another type': declared('active', 'integer'),
            'unknown type': declared('active', 'json'),
            'no label': declared('active', 'boolean', label=''),
            'required is not a boolean': declared('active', 'boolean', required='yes'),
            'columns on a boolean': declared('active', 'boolean', columns=(declared('name', 'text'),)),
            'rows without columns': declared('component_ids', 'rows'),
            'a column the rows do not have': declared('component_ids', 'rows', columns=(declared('no_such_field', 'text'),)),
            'a column of another type': declared('component_ids', 'rows', columns=(declared('component', 'text'),)),
            'rows in rows': declared('component_ids', 'rows', columns=(ROWS,)),
        }
        for name, field in refused.items():
            with self.subTest(name):
                self.assertRefused(component(FORM_COMPONENT, BOUND_SCOPE, fields=(field,)))

    def test_the_components_of_a_scope(self):
        self.assertEqual(self.integration_registry._liwan_site_scope_components(BOUND_SCOPE), (FORM_COMPONENT,))
        self.assertEqual(self.integration_registry._liwan_site_scope_components('test_keys.echo'), ())

    def test_a_selection_offers_its_own_values_and_the_rest_is_the_owners_to_answer(self):
        self.register(component(FORM_COMPONENT, BOUND_SCOPE, fields=(declared('active', 'boolean'), ROWS)))
        options = self.integration_registry._liwan_site_component_options
        self.assertEqual(options(FORM_COMPONENT, 'component_ids.component'), [{'id': FORM_COMPONENT, 'name': f'test.{FORM_COMPONENT}'}])
        for key, path in (
            (FORM_COMPONENT, 'active'), (FORM_COMPONENT, 'component_ids'), (FORM_COMPONENT, 'component_ids.company_id'),
            (FORM_COMPONENT, 'component_ids.site_id'), (FORM_COMPONENT, 'name'), ('test_keys.nothing', 'active'),
        ):
            with self.subTest(key=key, path=path):
                self.assertEqual(options(key, path), [])

    def register_scope(self, item):
        self.patch(type(self.integration_registry), '_liwan_key_scope_definitions', lambda _model: (item,))

    def test_a_browser_safe_scope_needs_no_binding_and_takes_no_customer(self):
        self.register_scope(scope('test_keys.open', browser_safe=True))
        self.assertIn('test_keys.open', self.integration_registry._liwan_key_scope_map())
        self.register_scope(scope('test_keys.open', browser_safe=True, needs_customer=True))
        with self.assertRaises(ValidationError):
            self.integration_registry._liwan_key_scope_map()

    def test_a_scope_bound_to_the_site_is_browser_only(self):
        self.register_scope(scope('test_keys.open', browser_safe=True, binding_model=SITE_MODEL))
        self.assertIn('test_keys.open', self.integration_registry._liwan_key_scope_map())
        self.register_scope(scope('test_keys.open', binding_model=SITE_MODEL))
        with self.assertRaises(ValidationError):
            self.integration_registry._liwan_key_scope_map()
